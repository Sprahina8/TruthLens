import json
import os
from io import BytesIO
from zipfile import ZipFile
from pathlib import Path
import tempfile
from threading import Event
import time
import unittest
from streamlit.testing.v1 import AppTest
from unittest.mock import patch

from author_review import findings, init_review, save_review, sync_reviews
from format_profiles import CustomStandard, W
from proofreading import read_manuscript
from project_store import database, latest, read_version, save
import project_store as store
import scan_worker as worker
from source_scope import report_rate

TEXT = "摘要：本研究调查了课堂阅读与学生学习反馈。\n关键词：课堂；学习\n试算 3/10=50%。"
ROWS = [(s,"",None,(),None) for s in TEXT.splitlines()]
MATERIAL = ([("甲",TEXT)], {}, [], [dict(title="甲",label="甲",kind="摘要",provider="期刊",url="")])


class CenterTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"db"
        with database(self.path) as db:
            self.pid,self.vid,_ = save(db,None,"测试","教育学",ROWS,[],TEXT.encode(),"txt")
            row = db.execute("SELECT project,digest,created FROM versions").fetchone()
            self.key = self.path,self.vid,tuple(row)

    def run_check(self,mode):
        rid = worker.start_scan(self.key,ROWS,"教育学",None,mode)
        for _ in range(200):
            if worker.scan_status(self.key) != "running":
                break
            time.sleep(.02)
        with database(self.path) as db:
            return store.read_scan(db,self.vid,rid)

    def test_profiles(self):
        rule = CustomStandard("校规", keywords=(3,None))
        def add(**opts):
            with database(self.path) as db:
                _,v,_ = save(db,self.pid,"测试","教育学",ROWS,[],TEXT.encode(),"txt",rule,**opts)
                return v,read_version(db.execute("SELECT payload FROM versions WHERE id=?",(v,)).fetchone()[0])
        v,rec = add(content=False)
        self.assertEqual(store.version_profile(rec),rule)
        self.assertTrue(rec["issues"])
        self.assertEqual(len(rec["issues"]),len(rec["format_indices"]))
        self.assertEqual(v,add(content=False)[0])
        self.assertNotEqual(v,add()[0])
        self.assertFalse(add(content=False,formatting=False)[1]["issues"])
        self.assertFalse(add(formatting=False)[1]["format_indices"])

    def test_offline_skip_history_and_notes(self):
        with patch("project_store.discover_scope",return_value=MATERIAL) as lookup:
            first = self.run_check("offline")
            self.assertEqual(lookup.call_args.kwargs,{"local_only":True})
            second = self.run_check("fast")
            skipped = self.run_check("skip")
            self.assertEqual(lookup.call_count,2)
        self.assertEqual(skipped["state"],"skipped")
        with database(self.path) as db:
            self.assertFalse(latest(db,self.vid).get("fresh"))
            self.assertEqual(store.read_scan(db,self.vid,first["run_id"]),first)
            data = read_version(db.execute("SELECT payload FROM versions").fetchone()[0])
            a,b = [next(f for f in findings(data,r) if f.source) for r in (first,second)]
            init_review(db)
            save_review(db,self.vid,a,"已核实","只属于第一次")
            self.assertFalse(sync_reviews(db,self.vid,[b])[b.key].note)

    def test_failed_retry_and_deep(self):
        with patch("project_store.discover_scope",return_value=MATERIAL) as lookup, patch(
            "local_semantic.local_review",side_effect=RuntimeError):
            deep = self.run_check("deep")
            self.assertTrue(lookup.call_args.kwargs["deep"])
            self.assertEqual(deep["state"],"partial")
            self.assertTrue(deep["fresh"])
            lookup.side_effect = OSError("检索失败")
            failed = self.run_check("fast")
            self.assertEqual(report_rate(failed)[0],"未能计算")
            self.assertFalse(failed.get("sources"))

    def test_docx_rule_snapshot_and_coverage(self):
        upload = BytesIO()
        upload.name = "学校测试.docx"
        with ZipFile(upload,"w") as doc:
            doc.writestr("word/document.xml",f'<w:document xmlns:w="{W[1:-1]}"><w:body>'
                         '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
                         '<w:r><w:rPr><w:sz w:val="24"/></w:rPr><w:t>1 研究方法</w:t></w:r></w:p>'
                         '<w:p><w:r><w:t>试算 3/10=50%。</w:t></w:r></w:p></w:body></w:document>')
        upload.size=len(upload.getvalue())
        inputs=read_manuscript(upload,"")
        rule=CustomStandard("自定字号",heading_sizes=(16,None,None))
        with database(self.path) as db:
            _,v,_=save(db,self.pid,"测试","教育学",*inputs,rule)
        with database(self.path) as db:
            data=read_version(db.execute("SELECT payload FROM versions WHERE id=?",(v,)).fetchone()[0])
            self.assertEqual(store.version_profile(data),rule)
            self.assertEqual(len(data["issues"]),2)
            self.assertEqual(data["format_indices"],[0])
            self.assertIn("比例与通过率",data["checked"])

    def test_short_and_interrupted(self):
        with patch("project_store.discover_scope") as lookup:
            rid=worker.start_scan(self.key,[("太短",)],"教育学",None,"fast")
            lookup.assert_not_called()
        with database(self.path) as db:
            self.assertEqual(latest(db,self.vid)["state"],"short")
            db.execute("UPDATE scan_meta SET state='running' WHERE scan=?",(rid,))
        worker.recover_interrupted(self.key)
        with database(self.path) as db:
            self.assertEqual(latest(db,self.vid)["state"],"interrupted")
            self.assertFalse(store.read_scan(db,self.vid+1,rid))

    def test_real_offline_lookup_without_network(self):
        rows=[("关键词：人工智能；机器学习。这是一段论文示例，用来检查离线数据来源。",)]
        with patch("socket.socket.connect",side_effect=AssertionError("网络连接")) as connect:
            worker.start_scan(self.key,rows,"教育学",None,"offline")
            # This integration test includes cold loading of the real local
            # corpora. Keep the network guard active until the worker finishes.
            deadline=time.monotonic()+60
            while worker.scan_status(self.key)=="running":
                self.assertLess(time.monotonic(),deadline,"离线查重 60 秒内未完成")
                time.sleep(.05)
            connect.assert_not_called()
        with database(self.path) as db:
            record=latest(db,self.vid)
            self.assertIn(record["state"],("done","failed"))
            self.assertTrue(record["notes"])
            self.assertFalse(any("任务遇到错误" in s for s in record["notes"]))

    def test_race_and_delete(self):
        release = Event()
        def slow(*args):
            release.wait(5)
            return MATERIAL
        with patch("project_store.discover_scope",side_effect=slow) as lookup:
            rid=worker.start_scan(self.key,ROWS,"教育学",None,"fast")
            self.assertEqual(worker.start_scan(self.key,ROWS,"教育学",None,"fast"),rid)
            with database(self.path) as db:
                db.execute("DELETE FROM projects")
            release.set()
            for _ in range(200):
                if worker.scan_status(self.key)!="running":
                    break
                time.sleep(.02)
            self.assertEqual(lookup.call_count,1)
            with database(self.path) as db:
                self.assertFalse(latest(db,self.vid))

    def test_skip_then_supplement(self):
        with patch.dict(os.environ,LOCALAPPDATA=str(self.path.parent)), patch(
                "project_store.discover_scope",return_value=MATERIAL) as lookup:
            app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"app.py"),default_timeout=25)
            app.query_params["workspace"]="new"
            app.run()
            app.session_state["draft_mode_0"]="粘贴正文"
            app.run()
            app.text_area[0].set_value(TEXT)
            app.checkbox(key="match_0").uncheck().run()
            self.assertEqual(app.text_area[0].value,TEXT)
            app.button(key="submit_draft_0").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.metric[-1].value,"未选择")
            lookup.assert_not_called()
            app.radio(key="retry_mode_1").set_value("offline").run()
            app.button(key="scan_1").click().run()
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual(lookup.call_args.kwargs,{"local_only":True})
            self.assertEqual(app.metric[-1].value,"100.00%")
            self.assertEqual(len(app.selectbox(key="history_1").options),2)
            app.selectbox(key="history_1").set_value(1).run()
            self.assertEqual(app.metric[-1].value,"未选择")
            self.assertEqual(lookup.call_count,1)

