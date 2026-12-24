import io
import json
import os
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from zipfile import ZipFile
from unittest.mock import patch
from streamlit.testing.v1 import AppTest

from format_profiles import COLLEGE, GENERAL, JOURNAL, W, check_template
from project_store import database, database_path, overlap, read_version, save
from proofreading import extract_doc
from report_validation import validation_cases
from scan_worker import scan_status
from source_scope import report_rate


class UnifiedReportTests(unittest.TestCase):
    def test_submit_without_project_name_and_open_report(self):
        source = "课堂上连续使用同一份量表来记录每名学生的变化"
        body = "问卷研究\n发出320份问卷，收回286份，回收率为92%。\n关键词：课堂；学习\n"+source
        scope = [{"title":"核验材料","label":"核验材料","kind":"摘要","provider":"测试","url":""}]
        release = Event()

        def discover(*args):
            release.wait(10)
            return [("核验材料",source)],{},[],scope

        with TemporaryDirectory() as tmp, patch.dict(os.environ,LOCALAPPDATA=tmp), patch(
                "project_store.discover_scope",side_effect=discover):
            app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/"app.py"))
            app.query_params["workspace"] = "new"
            app.run(timeout=20)
            self.assertFalse(app.exception)
            app.session_state["draft_mode_0"] = "粘贴正文"
            app.run(timeout=20)
            next(s for s in app.selectbox if s.label=="格式标准").set_value(JOURNAL)
            next(s for s in app.text_area if s.label=="粘贴正文").set_value(body)
            next(b for b in app.button if b.label=="开始检测").click().run(timeout=20)
            self.assertFalse(app.exception)
            metrics = {m.label:m.value for m in app.metric}
            self.assertEqual(metrics["内容问题"],"1 项")
            self.assertEqual(metrics["格式提示"],"1 项")
            self.assertEqual(metrics["本次逐字重复率"],"正在检索")
            with database() as db:
                self.assertEqual(db.execute("SELECT name FROM projects").fetchone()[0],"问卷研究")
                v = db.execute("SELECT id,project,digest,created FROM versions").fetchone()
            scan_key = (database_path(), v["id"], (v["project"],v["digest"],v["created"]))
            release.set()
            deadline = monotonic() + 5
            while scan_status(scan_key) == "running" and monotonic() < deadline:
                sleep(.05)
            app.run(timeout=20)
            metrics = {m.label:m.value for m in app.metric}
            self.assertEqual(metrics["本次逐字重复率"],f"{len(source)/sum(c.isalnum() for c in body):.2%}")
            review = AppTest.from_file(str(Path(__file__).resolve().parents[1]/"app.py"))
            review.query_params["workspace"] = "resume"
            review.run(timeout=20)
            review.query_params["group"] = "format"
            review.run(timeout=20)
            self.assertFalse(review.exception)
            selected = next(s for s in review.selectbox if s.label=="定位问题")
            self.assertEqual(len(selected.options),1)
            self.assertIn("关键词",selected.options[0])
            self.assertTrue(any(e.label == "展开原文" for e in review.expander))
            review.query_params["group"] = "content"
            review.run(timeout=20)
            selected = next(s for s in review.selectbox if s.label=="定位问题")
            self.assertEqual(len(selected.options),1)
            self.assertIn("问卷",selected.options[0])

    def test_word_template_actual_values_inherited_style_and_section_anchor(self):
        def paragraph(text, props="", run=""):
            return f"<w:p><w:pPr>{props}</w:pPr><w:r>{run}<w:t>{text}</w:t></w:r></w:p>"
        correct = '<w:pgMar w:top="1440" w:bottom="1440" w:left="1701" w:right="1247"/>'
        section = "<w:sectPr>"+correct+"</w:sectPr>"
        text = (paragraph("第一章 方法",'<w:pStyle w:val="H"/>') + paragraph("研究设计",section)
                + paragraph("第二章 结果",'<w:pStyle w:val="H"/>','<w:rPr><w:sz w:val="24"/></w:rPr>')
                + section.replace('w:left="1701"','w:left="900"'))
        raw = io.BytesIO()
        with ZipFile(raw,"w") as f:
            ns = W[1:-1]
            f.writestr("word/document.xml", f'<w:document xmlns:w="{ns}"><w:body>{text}</w:body></w:document>')
            f.writestr("word/styles.xml", f'<w:styles xmlns:w="{ns}"><w:style w:styleId="H"><w:basedOn w:val="base"/></w:style><w:style w:styleId="base"><w:rPr><w:sz w:val="32"/></w:rPr></w:style></w:styles>')
        rows, _ = extract_doc(raw.getvalue())
        issues, notes = check_template(COLLEGE, rows, raw.getvalue(),"docx")
        self.assertEqual([r[0] for r in issues], [3,3])
        self.assertIn("12 磅",issues[0][3])
        self.assertIn("第 2 节",issues[1][3])
        self.assertTrue(any("中文摘要篇幅：未" in n for n in notes))

    def test_profiles_are_versioned_and_legacy_drafts_keep_their_findings(self):
        text = "摘要：研究[1]。\n关键词：课堂；反馈"
        rows = [(s,"",None,(),None) for s in text.splitlines()]
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"data.sqlite"
            with database(path) as db:
                p, a, _ = save(db,None,"测试","教育学",rows,[],text.encode(),"txt")
            with database(path) as db:
                _, b, _ = save(db,p,"测试","教育学",rows,[],text.encode(),"txt",JOURNAL)
                payload = read_version(db.execute("SELECT payload FROM versions WHERE id=?",(b,)).fetchone()[0])
            with database(path) as db:
                self.assertEqual(save(db,p,"测试","教育学",rows,[],text.encode(),"txt",JOURNAL),(p,b,False))
        self.assertNotEqual(a,b)
        self.assertEqual(len(payload["format_indices"]),3)
        legacy = read_version(json.dumps(dict(rows=rows,tables=[],issues=[],rules=2)))
        self.assertEqual((legacy["profile"], legacy["format_indices"], legacy["issues"]),(GENERAL,[],[]))

    def test_fresh_zero_cached_and_chapter_denominators(self):
        paper = "第一章 绪论\n连续使用完全相同的仪器对试样进行三次重复测量\n第二章 结果\n这项研究另有独立观察。"
        source = paper.splitlines()[1]
        result = overlap(paper,[("甲",source),("乙",source)])
        self.assertEqual(result["hits"],len(source))
        self.assertEqual(sum(c["hits"] for c in result["chapters"]),result["hits"])
        self.assertEqual(sum(c["total"] for c in result["chapters"]),result["total"])
        self.assertEqual(report_rate({})[0],"待检测")
        self.assertEqual(report_rate({"fresh":None})[0],"未能计算")
        self.assertEqual(report_rate({"fresh":result,"cached":True})[0],"未能计算")
        self.assertEqual(report_rate({"fresh":{"hits":0,"total":5}})[0],"0.00%")
        self.assertTrue(all(r["结果"]=="符合预期" for r in validation_cases()))
