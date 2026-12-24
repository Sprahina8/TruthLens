import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from project_store import database, save


def open_workbench(resume=False):
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    if resume:
        app.query_params["workspace"] = "resume"
    app.run(timeout=20)
    assert not app.exception, [exc.message for exc in app.exception]
    return app


def write_version(project, text):
    rows = [(s, "", None, (), None) for s in text.splitlines()]
    with database() as db:
        return save(db, project, "复核测试", "数学与物理", rows, [], text.encode(), "粘贴文本")[:2]


class WorkbenchReviewTest(unittest.TestCase):
    def test_step_across_chapters_and_save_in_one_action(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, LOCALAPPDATA=directory):
            write_version(None, "第一章 方法\n试算 3/10=50%。\n第二章 结果\n复算 78/120=75%。")
            app = open_workbench(resume=True)
            next(t for t in app.text_area if t.label == "复核备注或证据出处").input("保留的暂存备注")
            next(b for b in app.button if b.label == "下一条 →").click().run()
            self.assertEqual(app.selectbox[0].value, "第二章 结果")
            next(b for b in app.button if b.label == "← 上一条").click().run()
            self.assertEqual(app.selectbox[0].value, "第一章 方法")
            self.assertEqual(app.text_area[0].value, "保留的暂存备注")
            app.radio[0].set_value("已核实")
            next(b for b in app.button if b.label == "保存并看下一条").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.selectbox[0].value, "第二章 结果")
            with database() as db:
                saved = db.execute("SELECT note FROM author_reviews WHERE status='已核实'").fetchone()
                self.assertIsNotNone(saved)
                self.assertEqual(saved["note"], "保留的暂存备注")

    def test_review_resume_and_new_draft_from_page(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, LOCALAPPDATA=directory):
            first = "第一章 方法\n试算 3/10=50%。\n第二章 结果\n复算 78/120=75%。"
            project, version = write_version(None, first)
            app = open_workbench(resume=True)
            app.selectbox(key=f"section_{version}").select("第二章 结果").run()
            next(r for r in app.radio if r.label == "作者判断").set_value("已核实")
            next(t for t in app.text_area if t.label == "复核备注或证据出处").input("已核对表 2")
            next(b for b in app.button if b.label == "保存本条复核").click().run()
            self.assertFalse(app.exception)

            reopened = open_workbench(resume=True)
            self.assertEqual(reopened.selectbox(key=f"section_{version}").value, "第二章 结果")
            self.assertEqual(reopened.radio[0].value, "已核实")
            self.assertEqual(next(t.value for t in reopened.text_area if t.label == "复核备注或证据出处"), "已核对表 2")
            reopened.checkbox(key=f"pending_{version}").check().run()
            self.assertEqual(reopened.selectbox(key=f"section_{version}").value, "第一章 方法")

            _, version2 = write_version(project, first.replace("75%", "74%"))
            # The new version is selectable. Resume still opens the last version actually read.
            app = open_workbench(resume=True)
            self.assertEqual(str(app.query_params["v"][0]), str(version))
            app.query_params["v"] = str(version2)
            app.run()
            app.selectbox(key=f"section_{version2}").select("第二章 结果").run()
            self.assertFalse(app.exception)
            self.assertEqual(app.radio[0].value, "待核实")
            self.assertTrue(any(t.value == "已核对表 2" for t in app.text))
            app.query_params["v"] = str(version)
            app.run()
            app.selectbox(key=f"section_{version}").select("第二章 结果").run()
            self.assertEqual(app.radio[0].value, "已核实")
