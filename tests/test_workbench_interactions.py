"""Navigation and temporary text must not mix versions or submit unfinished work."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from streamlit.navigation.page import calc_hash
from streamlit.testing.v1 import AppTest

from project_store import database, save
from proofreading import read_manuscript


class WorkspaceInteractions(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ,LOCALAPPDATA=temp.name,OPENAI_API_KEY="")
        env.start()
        self.addCleanup(env.stop)
        self.app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/"app.py"),default_timeout=25)

    def show(self,path,**params):
        self.app._page_hash = calc_hash(path)
        self.app.query_params.clear()
        self.app.query_params.update(params)
        self.app.run()
        self.assertFalse(self.app.exception)

    def create(self,title):
        with database() as db:
            return save(db,None,title,"教育学",*read_manuscript(None,"第一组 3/10=50%。\n第二组 4/10=60%。"))[:2]

    def click(self,label):
        next(b for b in self.app.button if b.label==label).click().run()
        self.assertFalse(self.app.exception)

    def test_session_paste_and_clear(self):
        self.show("new")
        self.app.session_state["draft_mode_0"]="粘贴正文"
        self.app.run()
        self.app.text_area[0].input("还没提交的正文").run()
        self.show("")
        self.show("new")
        self.assertEqual(self.app.text_area[0].value,"还没提交的正文")
        self.assertEqual(self.app.session_state["draft_mode_0"],"粘贴正文")
        self.click("确认清空粘贴内容")
        self.assertEqual(self.app.text_area[0].value,"")

    def test_unsaved_paragraphs_are_recoverable(self):
        p,v = self.create("测试修改")
        self.show("edit",p=str(p),v=str(v))
        self.app.text_area[0].input("第一组 3/10=30%。").run()
        self.click("下一问题段 →")
        self.assertTrue(next(b for b in self.app.button if b.label=="保存并复检").disabled)
        self.click("回到第 1 段")
        self.assertEqual(self.app.text_area[0].value,"第一组 3/10=30%。")
        self.click("保存本段")
        self.click("下一问题段 →")
        self.assertFalse(next(b for b in self.app.button if b.label=="保存并复检").disabled)
        self.show("project",p=str(p),v=str(v))
        self.assertTrue(any("检测报告" in h.value for h in self.app.header))

    def test_search_and_page(self):
        for i in range(9):
            self.create(f"测试论文 {i}")
        self.show("")
        self.assertEqual(len(self.app.selectbox[0].options),2)
        self.app.text_input(key="project_search").input("未命中").run()
        self.assertTrue(any("没有找到" in x.value for x in self.app.info))
        self.app.text_input(key="project_search").input("教育学").run()
        self.assertEqual(len(self.app.selectbox[0].options),2)
        self.assertFalse(self.app.exception)
