"""Long manuscripts, document order, table boundaries and native Word evidence."""
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from streamlit.testing.v1 import AppTest

from author_review import findings
from manuscript_revision import comment_entries
from paper_match import compare_passages
from paper_sections import internal_matches, sections
from paper_upload import read_upload, CELL_BREAK, word_scan
from project_store import database, overlap, read_scan, read_version, save
from proofreading import W, read_manuscript
from scan_worker import start_scan, scan_status
from word_revision import word_copy


CELL = "定量记录各组反馈的时间和范围以复查研究结果"
AFTER = "针对研究样本采用分层抽样方法进行差异检验"


def document(before="实验说明",after=AFTER,cell=CELL):
    rows = [(s,) for s in (before,after) if s]
    with ZipFile(BytesIO(word_copy(None,rows))) as z:
        parts = {n:z.read(n) for n in z.namelist()}
    table = ('<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="3000"/><w:gridCol w:w="4500"/></w:tblGrid>'
             '<w:tr><w:tc><w:p><w:r><w:t>甲乙丙丁戊己</w:t></w:r></w:p></w:tc>'
             '<w:tc><w:p><w:r><w:t>庚辛壬癸子丑寅</w:t></w:r></w:p></w:tc></w:tr>'
             '<w:tr><w:tc><w:p/></w:tc><w:tc><w:p/><w:p><w:r><w:t xml:space="preserve">  '+
             cell[:5]+'</w:t></w:r><w:r><w:rPr><w:b/></w:rPr><w:t>'+cell[5:]+'</w:t></w:r></w:p>'
             '</w:tc></w:tr></w:tbl>')
    doc = parts["word/document.xml"].decode()
    if not rows:
        doc = doc.replace("<w:body/>","<w:body></w:body>")
    pos = doc.index("</w:p>")+6 if before else doc.index("<w:body>")+8
    parts["word/document.xml"] = (doc[:pos]+table+doc[pos:]).encode()
    out = BytesIO()
    with ZipFile(out,"w") as z:
        for name,data in parts.items():
            z.writestr(name,data)
    out.name = "表格审查.docx"
    out.size = len(out.getvalue())
    return out


class RegressionTests(unittest.TestCase):
    def test_sections_conserve_offsets_and_counts(self):
        for n in (1799,1800,1801,20_000,200_000):
            text = ("甲"*99+"\n")*(n//100)+"乙"*(n%100)
            blocks = list(sections(text))
            self.assertEqual("".join(text[a:b] for _,a,b in blocks),text)
            result = overlap(text,[("样本","甲"*99)])
            self.assertEqual(sum(r["hits"] for r in result["chapters"]),result["hits"])
            self.assertEqual(sum(r["total"] for r in result["chapters"]),result["total"])
        self.assertEqual(list(sections("甲"*1799+"\n乙"))[-1],("正文（续）",1800,1801))
        self.assertEqual(list(sections("甲"*2100+"\n第二章 结果\n乙"))[-1][0],"第二章 结果")

    def test_no_synthetic_cross_cell_matches(self):
        paper = read_upload(document())
        self.assertTrue(paper.index("实验说明")<paper.index(CELL)<paper.index(AFTER))
        bridge = "甲乙丙丁戊己庚辛壬癸子丑寅"
        for left,right in ((paper,bridge),(bridge,paper)):
            for by_token in (False,True):
                self.assertEqual(compare_passages(left,[("样本",right)],by_token=by_token)[0],0)
        self.assertEqual(internal_matches(bridge+CELL_BREAK+paper)[0],0)

    def project_scan(self,file):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name)/"projects.sqlite3"
        inputs = read_manuscript(file,"")
        with database(path) as db:
            _,vid,_ = save(db,None,"测试","教育学",*inputs)
            version = db.execute("SELECT project,digest,created,payload FROM versions").fetchone()
        key = path,vid,tuple(version[:3])
        sources = [("表格来源",CELL),("正文来源",AFTER)]
        with patch("project_store.discover_scope",return_value=(sources,{},[],[])) as discover:
            rid = start_scan(key,inputs[0],"教育学",None,"offline")
            for _ in range(300):
                if not scan_status(key):
                    break
                time.sleep(.02)
            self.assertEqual(discover.call_args.args[0],read_upload(file))
        with database(path) as db:
            report = read_scan(db,vid,rid)
        self.assertEqual(report["state"],"done")
        fresh = report["fresh"]
        self.assertEqual((fresh["hits"],fresh["total"]),compare_passages(read_upload(file),sources)[:2])
        return read_version(version[3]),report

    def test_body_and_table_comments_are_separate(self):
        file = document()
        data,report = self.project_scan(file)
        items = [i for i in findings(data,report) if i.source]
        self.assertEqual(len(items),2)
        cell = next(i for i in items if i.cell)
        self.assertEqual(cell.location,"表 1 · 第 2 行第 2 列")
        self.assertEqual(cell.quote,CELL)
        body = next(i for i in items if not i.cell)
        self.assertEqual((body.line,body.offset,body.quote),(2,len("实验说明\n"),AFTER))
        result = word_copy(file.getvalue(),data["rows"],entries=comment_entries(items,{}))
        self.assertEqual(word_scan(result),word_scan(file.getvalue()))
        with ZipFile(BytesIO(result)) as z:
            root = ET.fromstring(z.read("word/document.xml")).find(W+"body")
            target = root.find(W+"tbl").findall(W+"tr")[1].findall(W+"tc")[1]
            self.assertIsNotNone(target.find(".//"+W+"commentRangeStart"))
            self.assertIsNotNone(root.findall(W+"p")[1].find(W+"commentRangeStart"))
            self.assertIn(cell.location,z.read("word/comments.xml").decode())

    def test_table_only_word_file(self):
        data,report = self.project_scan(document("",""))
        self.assertFalse(data["rows"])
        self.assertEqual(report["fresh"]["hits"],len(CELL))
        self.assertTrue(next(i for i in findings(data,report) if i.source).cell)

    def test_long_standalone_report(self):
        body="\n".join(f"研究结果{i}。"+CELL+AFTER for i in range(52))
        with TemporaryDirectory() as folder,patch.dict(os.environ,LOCALAPPDATA=folder,OPENAI_API_KEY=""):
            app=AppTest.from_string("from paper_ui import render_paper_check\nrender_paper_check()",default_timeout=35)
            app.run()
            next(s for s in app.text_area if s.label=="待查论文").input(body)
            next(s for s in app.text_area if s.label=="参考资料").input(CELL)
            app.radio(key="paper_scope").set_value("只查指定资料")
            next(b for b in app.button if b.label=="开始论文查重").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            self.assertTrue(any(b.label=="保存到报告中心" for b in app.button))
