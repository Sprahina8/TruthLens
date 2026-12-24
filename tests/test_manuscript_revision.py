from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from streamlit.navigation.page import calc_hash
from streamlit.testing.v1 import AppTest

from author_review import findings, Review
from manuscript_revision import (comment_entries, edits_for, original, rate_edit, recheck, revision_summary, save_edit)
from project_store import database, database_path, read_version, save
from proofreading import audit, extract_doc, read_manuscript, W
from word_revision import word_copy


def sample():
    rows = read_manuscript(None,"试算 3/10=50%。又有 3/10=50%。\n附录")[0]
    with ZipFile(BytesIO(word_copy(None,rows))) as z:
        parts = {n:z.read(n) for n in z.namelist()}
    xml = parts["word/document.xml"].decode()
    xml = xml.replace("试算 3/10=50%",'  试算 3/</w:t></w:r><w:r><w:rPr><w:b/></w:rPr><w:t>10=50%')
    xml = xml.replace("</w:body>",'<w:tbl><w:tr><w:tc><w:p><w:r><w:t>数值</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body>')
    parts["word/document.xml"] = xml.encode()
    parts["word/media/image1.png"] = b"unchanged"
    out = BytesIO()
    with ZipFile(out,"w") as z:
        for name,body in parts.items():
            z.writestr(name,body)
    return out.getvalue()


class WordRevisionTests(unittest.TestCase):
    def test_rate_at_selected_offset_and_invalid_denominator(self):
        rows = read_manuscript(None,"试算 3/10=50%。又有 3/10=50%。\n1/0=20%。\n3人中，1人通过，通过率为50.0%。")[0]
        items = findings(dict(rows=rows,issues=audit(rows,[])),{})
        self.assertEqual(rate_edit(rows,items[1],rows[0][0]),("30%","试算 3/10=50%。又有 3/10=30%。"))
        self.assertIsNone(rate_edit(rows,items[2],rows[1][0]))
        self.assertEqual(rate_edit(rows,items[3],rows[2][0])[0],"33.3%")

    def test_ranges_repeat_across_runs_and_preserve_prior_comments(self):
        raw = sample()
        rows,tables = extract_doc(raw)
        items = findings(dict(rows=rows,issues=audit(rows,tables)),{})
        first,second = [i for i in items if i.quote=="3/10=50%"]
        states = {first.key:Review("已核实","保留 & <证据>")}
        self.assertEqual(len(comment_entries(items,states)),len(items)-1)
        old = word_copy(raw,rows,entries=comment_entries([first],states,True))
        new = word_copy(old,rows,entries=comment_entries([second],{}))
        self.assertEqual(extract_doc(new),(rows,tables))
        with ZipFile(BytesIO(new)) as z:
            root = ET.fromstring(z.read("word/document.xml"))
            comments = ET.fromstring(z.read("word/comments.xml"))
            self.assertEqual(z.read("word/media/image1.png"),b"unchanged")
            self.assertIn("保留 & <证据>","".join(comments.itertext()))
            self.assertEqual([c.get(W+"id") for c in comments],["0","1"])
            self.assertEqual(z.read("word/_rels/document.xml.rels").count(b'/comments"'),1)
            self.assertIn(b'/word/comments.xml',z.read("[Content_Types].xml"))
            spans,buf = [],""
            for el in root.iter():
                if el.tag==W+"t":
                    buf+=el.text or ""
                if el.tag==W+"commentRangeStart":
                    start = len(buf)
                if el.tag==W+"commentRangeEnd":
                    spans.append((start,buf[start:]))
            self.assertEqual(spans,[(i.offset+2,i.quote) for i in (first,second)])
            self.assertEqual(len(list(root.iter(W+"commentReference"))),2)
            self.assertTrue(list(root.iter(W+"b")))

    def test_cross_paragraph_source(self):
        rows = read_manuscript(None,"甲乙丙\n丁戊己")[0]
        items = findings(dict(rows=rows,issues=[]),{"sources":[("来源","乙丙丁戊")],
                         "fresh":{"items":[("来源",1,6,0,4)]}})
        result = word_copy(None,rows,entries=comment_entries(items,{}))
        with ZipFile(BytesIO(result)) as z:
            p,q = ET.fromstring(z.read("word/document.xml")).findall(".//"+W+"p")
            self.assertIsNotNone(p.find(W+"commentRangeStart"))
            self.assertIsNotNone(q.find(W+"commentRangeEnd"))
            self.assertIn("来源",z.read("word/comments.xml").decode())


class RevisionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ,LOCALAPPDATA=temp.name,OPENAI_API_KEY="")
        env.start()
        self.addCleanup(env.stop)

    def create(self,raw=None,source=b""):
        args = (*extract_doc(raw),raw,"docx") if raw else read_manuscript(None,"结果\n试算 3/10=50%。")
        with database() as db:
            self.pid,self.vid,_ = save(db,None,"复检测试","数学与物理",*args,source=source)
            version = db.execute("SELECT project,digest,created,payload FROM versions").fetchone()
            self.data = read_version(version[3])
            self.key = (database_path(),self.vid,tuple(version[:3]))

    def test_recheck_and_delete(self):
        raw = sample()
        self.create(raw)
        before = self.data["rows"][0][0]
        after = before.replace("50%","30%")
        with database() as db:
            save_edit(db,self.key,1,after,before)
            with self.assertRaises(ValueError):
                save_edit(db,self.key,1,"冲突",before)
        with database() as db:
            self.assertEqual(edits_for(db,self.vid),{1:after})
            self.assertEqual(original(db,self.vid),raw)
            new,_ = recheck(db,self.key,{1:after})
            self.assertEqual(original(db,self.vid),raw)
            data = read_version(db.execute("SELECT payload FROM versions WHERE id=?",(new[1],)).fetchone()[0])
            self.assertEqual(data["rows"][0][0],after)
            self.assertEqual(data["tables"],self.data["tables"])
            self.assertEqual(data["revision_of"],self.vid)
            self.assertEqual(revision_summary(self.data,data),(0,2,0))
            self.assertEqual(extract_doc(original(db,new[1]))[0][0][0],after)
            with self.assertRaises(ValueError):
                recheck(db,self.key,{1:after})
            db.execute("DELETE FROM projects")
            self.assertEqual(edits_for(db,self.vid),{})
            self.assertIsNone(original(db,self.vid))

    def test_csv_recheck_requires_same_evidence(self):
        from research_checks import TEMPLATE
        source = TEMPLATE.encode()
        self.create(source=source)
        with database() as db:
            save_edit(db,self.key,1,"新结果","结果")
            for invalid in (b"",source+b"\n"):
                with self.assertRaises(ValueError):
                    recheck(db,self.key,{1:"新结果"},invalid)
            recheck(db,self.key,{1:"新结果"},source)

    def test_website_save_restore_and_recheck(self):
        self.create()
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/"app.py"),default_timeout=25)
        app._page_hash = calc_hash("edit")
        app.query_params.update(p=str(self.pid),v=str(self.vid))
        app.run()
        self.assertFalse(app.exception)
        def click(label):
            next(b for b in app.button if b.label==label).click().run()
            self.assertFalse(app.exception)
        self.assertEqual(app.text_area[0].value,"试算 3/10=50%。")
        app.text_area[0].input("试算 3/10=30%。")
        click("保存本段")
        self.assertEqual(app.text_area[0].value,"试算 3/10=30%。")
        click("恢复本段原文")
        self.assertEqual(app.text_area[0].value,"试算 3/10=50%。")
        click("已核对原始数量，改为 30% 并暂存")
        self.assertEqual(app.text_area[0].value,"试算 3/10=30%。")
        click("保存并复检")
        self.assertTrue(any("第 2 稿复检" in x.value for x in app.markdown))
        with database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM versions").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT mode FROM scan_meta").fetchone()[0],"skip")
