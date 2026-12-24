from io import BytesIO
from pathlib import Path
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile
from xml.etree import ElementTree as ET

from streamlit.testing.v1 import AppTest
from academic_db import Record
from author_review import findings
from chinese_fulltext import TextIndex, fingerprints
from manuscript_revision import comment_entries
from paper_match import compare_passages, normalize
from paper_upload import word_scan, W, scan_layout
from plagiarism_skill import tokenize
from project_store import database, save, overlap
from proofreading import extract_doc
from word_revision import word_copy

A = "本研究对不同城市的桥梁开展长期监测"
B = "通过加速度传感器识别桥梁结构损伤"


def p(s):
    return f"<w:p><w:r><w:t>{s}</w:t></w:r></w:p>"


def control(xml, placeholder=False):
    props = "<w:showingPlcHdr/>" if placeholder else ""
    return f"<w:sdt><w:sdtPr>{props}</w:sdtPr><w:sdtContent>{xml}</w:sdtContent></w:sdt>"


def doc(xml):
    buf = BytesIO()
    with ZipFile(BytesIO(word_copy(None, []))) as orig, ZipFile(buf, "w") as out:
        for name in orig.namelist():
            data = orig.read(name)
            if name == "word/document.xml":
                data = data.replace(b"<w:body/>", ("<w:body>"+xml+"</w:body>").encode())
            out.writestr(name, data)
    return buf.getvalue()


def table(*cells):
    return "<w:tbl><w:tr>"+"".join("<w:tc>"+x+"</w:tc>" for x in cells)+"</w:tr></w:tbl>"


class RecallTests(unittest.TestCase):
    def test_width(self):
        x = "研究采用ＡＢＣ方法评价桥梁结构的稳定性"
        y = x.replace("ＡＢＣ","ABC")
        for a,b in ((x,y),(y,x)):
            self.assertEqual(TextIndex([b]).top(fingerprints(a))[1], 1)
            for token in (True,False):
                hits,n,items = compare_passages(a,[("来源",b)],by_token=token)
                self.assertEqual((hits,n),(19,19))
                match = items[0][2][0]
                self.assertEqual(a[match.start:match.stop], a)
        self.assertEqual(normalize("２０２６")[0],"2026")
        self.assertNotEqual(normalize("x²")[0],normalize("x2")[0])
        self.assertNotEqual(tokenize("x ²")[0],tokenize("x 2")[0])
        self.assertEqual(compare_passages(x[:12],[("来源",y)])[0],0)

    def check_export(self, raw):
        rows,tables = extract_doc(raw)
        scan,parts = word_scan(raw)
        sources = [("来源",B)]
        report = dict(sources=sources, fresh=overlap(scan,sources), table_parts=parts)
        matches = [f for f in findings(dict(rows=rows,tables=tables,issues=[]),report) if f.source]
        self.assertEqual(len(matches),1)
        self.assertEqual(matches[0].quote.replace("\n",""),B)
        result = word_copy(raw,rows,entries=comment_entries(matches,{}))
        self.assertEqual(word_scan(result), (scan,parts))
        with ZipFile(BytesIO(result)) as package:
            return ET.fromstring(package.read("word/document.xml"))

    def test_controls(self):
        raw = doc(p(A)+control(p("请输入正文"), True)+control(control(p(B))))
        preview = []
        rows,_ = extract_doc(raw,preview=preview)
        self.assertEqual([r[0] for r in rows],[A,B])
        self.assertEqual(preview,[(1,A),(2,B)])
        self.assertEqual(word_scan(raw)[0], A+"\n"+B)
        result = self.check_export(raw)
        self.assertIsNotNone(result.find(".//"+W+"sdtContent/"+W+"p/"+W+"commentRangeStart"))

    def test_cell(self):
        u,v = p(B[:8]),p(B[8:])
        raw = doc(p(A)+table(u+v))
        same = word_scan(raw)[0]
        split = word_scan(doc(table(u,v)))[0]
        for token in (False,True):
            for a,b,hits in ((same,B,16),(split,B,0),(same,A[-8:]+B[:8],0)):
                for x,y in ((a,b),(b,a)):
                    self.assertEqual(compare_passages(x,[("来源",y)],by_token=token)[0], hits)
        result = self.check_export(raw)
        self.assertIsNotNone(result.find(".//"+W+"tc/"+W+"p/"+W+"commentRangeStart"))
        final = result.find(".//"+W+"tc").findall(W+"p")[1]
        self.assertIsNotNone(final.find(W+"commentRangeEnd"))
        self.assertEqual(word_scan(doc(control(table(u+v))))[0], B[:8]+"\n"+B[8:])

    def test_legacy_control_reimport(self):
        raw=doc(p(A)+control(p(B)))
        rows,tables=extract_doc(raw)
        with self.assertRaisesRegex(ValueError,"重新上传"):
            word_scan(raw,expected_rows=rows[:1])
        with TemporaryDirectory() as folder, database(Path(folder)/"test.db") as db:
            def store(project,body):
                return save(db,project,"旧模板","工学",body,tables,raw,"docx",content=False,formatting=False)
            pid,old,_=store(None,rows[:1])
            _,new,created=store(pid,rows)
            self.assertTrue(created)
            self.assertNotEqual(old,new)
            self.assertEqual(store(pid,rows),(pid,new,False))
            self.assertEqual(db.execute("SELECT count(*) FROM versions").fetchone()[0],2)

    def test_legacy_cell_and_new_second_paragraph(self):
        raw=doc(table(p(A)+p(B)))
        for parts in ([(0,1,1,1,0,A),(0,1,1,1,1,B)],word_scan(raw)[1]):
            scan,_=scan_layout([],parts)
            sources=[("来源",B)]
            report=dict(sources=sources,fresh=overlap(scan,sources),table_parts=parts)
            items=findings(dict(rows=[],issues=[]),report)
            self.assertEqual(items[0].quote,B)
            result=word_copy(raw,[],entries=comment_entries(items,{}))
            with ZipFile(BytesIO(result)) as z:
                paragraphs=ET.fromstring(z.read("word/document.xml")).find(".//"+W+"tc").findall(W+"p")
                self.assertIsNone(paragraphs[0].find(W+"commentRangeStart"))
                self.assertIsNotNone(paragraphs[1].find(W+"commentRangeStart"))

    def test_inline_placeholders_and_rows(self):
        text="<w:r><w:t>请填写这一栏</w:t></w:r>"
        inline="<w:p>"+control(text,True)+"<w:r><w:t>"+B+"</w:t></w:r></w:p>"
        raw=doc(control(inline)+"<w:tbl>"+control("<w:tr>"+control("<w:tc>"+p(A)+"</w:tc>")+"</w:tr>")+"</w:tbl>")
        rows,tables=extract_doc(raw)
        self.assertEqual([r[0] for r in rows],[B])
        self.assertEqual(tables,[[[A]]])
        self.check_export(raw)

    def form(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ,LOCALAPPDATA=folder.name,OPENAI_API_KEY="")
        env.start()
        self.addCleanup(env.stop)
        app = AppTest.from_string("from paper_ui import render_paper_check\nrender_paper_check()",default_timeout=60).run()
        app.text_area[0].set_value(A+B)
        app.text_area[1].set_value(A)
        return app

    def submit(self,app):
        next(b for b in app.button if b.label=="开始论文查重").click().run()
        self.assertFalse(app.exception)

    def test_merge(self):
        app = self.form()
        records = [Record("Crossref","x","文献","",B)]
        with patch("discovery.chinese_fulltext.candidates",return_value=(records,"本机")),patch("discovery.search_records",return_value=[]):
            self.submit(app)
            self.assertEqual(app.metric[0].value,"100.00%")
            self.assertEqual(len(app.session_state["paper_coverage"]),2)

    def test_only_and_empty(self):
        app = self.form()
        app.radio(key="paper_scope").set_value("只查指定资料")
        app.checkbox(key="paper_extended").check()
        with patch("paper_ui.discover_scope",side_effect=AssertionError),patch("paper_ui.supplement",side_effect=AssertionError):
            self.submit(app)
            self.assertEqual(app.metric[0].value,"51.52%")
            app.text_area[1].set_value("")
            self.submit(app)
            self.assertTrue(app.error)
            self.assertFalse(app.metric)

    def test_partial_and_failure(self):
        app=self.form()
        with patch("paper_ui.discover_scope",side_effect=OSError):
            self.submit(app)
            self.assertEqual(app.metric[0].value,"51.52%")
            self.assertTrue(any("部分资料" in w.value for w in app.warning))
            app.text_area[1].set_value("")
            self.submit(app)
            self.assertFalse(app.metric)
            self.assertTrue(any("未取得可比对文本" in i.value for i in app.info))

    def test_invalid_supplied_keeps_automatic(self):
        app=self.form()
        app.text_area[1].set_value("太短")
        with patch("discovery.chinese_fulltext.candidates",return_value=([Record("Crossref","x","自动来源","",A+B)],"本机")),patch("discovery.search_records",return_value=[]):
            self.submit(app)
            self.assertEqual(app.metric[0].value,"100.00%")
            self.assertTrue(any("已跳过指定资料" in n for n in app.session_state["discovery_notes"]))
            self.assertTrue(app.warning)

    def test_custom_default_and_offline(self):
        app=self.form()
        app.selectbox(key="match_mode").set_value("自定义查重").run()
        app.checkbox(key="paper_local").uncheck()
        app.text_area[0].set_value(A+B)
        app.text_area[1].set_value(A)
        with patch("paper_ui.discover_scope",side_effect=AssertionError):
            self.submit(app)
            self.assertEqual(app.metric[0].value,"51.52%")
        app.radio(key="custom_scope").set_value("自动检索并合并指定资料")
        for key in ("paper_offline","paper_ai","paper_extended","paper_chapters","paper_verify"):
            app.checkbox(key=key).check()
        records = [Record("Crossref","x","样本","",B)]
        with patch("discovery.chinese_fulltext.candidates",return_value=(records,"本机")),patch(
                "academic_db.fetch",side_effect=AssertionError),patch("discovery.supplement",side_effect=AssertionError):
            self.submit(app)
            self.assertEqual(app.metric[0].value,"100.00%")

    def test_deep_merge_and_deduplicate(self):
        app=self.form()
        app.selectbox(key="match_mode").set_value("深度查重").run()
        app.checkbox(key="paper_local").uncheck()
        app.text_area[0].set_value(A+B)
        app.text_area[1].set_value(A)
        records = [Record("Crossref","x","样本","",B),Record("Crossref","x","副本","",B)]
        with patch("discovery.chinese_fulltext.candidates",return_value=(records,"本机")),patch(
                "discovery.search_records",return_value=[]),patch("discovery.supplement") as extra:
            self.submit(app)
            extra.assert_called_once()
            self.assertEqual(app.metric[0].value,"100.00%")
            self.assertEqual(len(app.session_state["paper_coverage"]),2)

