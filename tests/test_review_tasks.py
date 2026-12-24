"""Phase 19: navigate the measured evidence, independently of any revision."""
import os
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from match_guidance import review_points, reading_span, numeric_alert
from paper_match import compare_passages
from review_tasks import (matches_query, pending_html, plan, revision_notes,
                          semantic_advice, trial_warnings)

METHOD="研究人员采用分层抽样方法验证各组实验数据的一致性"
RESULT="第一批样本中有近半数受访者在周末到访当地社区图书馆"
NUM="本次调查中实验组的年增长率为12.5%"
ORIGINAL="实验组课程完成率从62%提高到81%。"
SOURCE="实验组课程完成率从62%提高到71%。"


def report_fixture():
    paper="第一章 研究方法\n"+METHOD+"\n第二章 数据\n"+ORIGINAL
    sources=[("报告 A",METHOD),("记录 B",SOURCE)]
    report,mask,counts=compare_passages(paper,sources,detailed=True)
    row=dict(start=paper.index(ORIGINAL),original=ORIGINAL,source="记录 B",reference=SOURCE,
             reference_start=0,label="表述冲突待核",chapter="第二章 数据",score=.9,reason="数字不同")
    return paper,sources,report,mask,counts,dict(semantic=[row],internal=(0,[]),notes=[],references=[])


class RevisionTests(unittest.TestCase):
    def test_partial_boundary_preserves_complete_figures_without_extending_hit(self):
        text=NUM.replace("12.5%","−12.5%")
        ref=NUM.replace("12.5%","−12.8%")
        (_,_,found),mask,_=compare_passages(text,[("数据",ref)],detailed=True)
        p=review_points(text,found,mask)[0]
        self.assertLess(p.stop,len(text))
        self.assertEqual(reading_span(text,p.start,p.stop),(0,len(text)))
        self.assertIn("−12.5%",p.advice)
        self.assertIn("-12.8%",numeric_alert(text,ref,p.evidence[0][1]))
        self.assertFalse(any(mask[p.stop:]))

    def test_alert_advice_and_edited_claim(self):
        row=report_fixture()[-1]["semantic"][0]
        action,why=semantic_advice(row)
        self.assertEqual(action,"核对数据出处")
        self.assertIn("81%",why)
        self.assertIn("71%",why)
        self.assertTrue(list(trial_warnings("实际增长率为-12.5%","实际增长率为12.5%")))
        self.assertTrue(list(trial_warnings("完成时间为16秒","完成时间为16分钟")))
        self.assertTrue(list(trial_warnings("培训提高阅读速度","培训降低阅读速度")))
        self.assertFalse(list(trial_warnings("用时１２分钟","用时12分钟")))

    def test_priority_finds_nonfirst_source_and_notes_do_not_change_report(self):
        paper=METHOD+"。另有说明。\n"+NUM
        sources=[("方法",METHOD),("数据",NUM),("<数据>",NUM.replace("12.5","125"))]
        (_,_,found),mask,_=compare_passages(paper,sources,detailed=True)
        points=review_points(paper,found,mask)
        tasks=plan(points,paper,sources)
        self.assertEqual(tasks[1],(0,"数字写法不同",1))
        html=pending_html(points,tasks,set(),[],set())
        self.assertLess(html.index('item-2'),html.index('item-1'))
        self.assertNotIn('item-2',pending_html(points,tasks,{1},[],set()))
        self.assertTrue(matches_query("#2","#2",paper))
        self.assertFalse(matches_query("#2","#20",paper))
        p=points[1]
        notes=revision_notes(points,paper,sources,{(p.start,p.stop):("修订后的段落",(0,6,b""))})
        self.assertIn("数字或编号",notes)
        self.assertNotIn(METHOD,notes)
        self.assertNotIn("修订后的段落",html)

    def test_full_flow_over_page_boundary_and_search(self):
        with TemporaryDirectory() as folder,patch.dict(os.environ,LOCALAPPDATA=folder,OPENAI_API_KEY=""):
            app=AppTest.from_string("from paper_ui import render_paper_check\nrender_paper_check()",default_timeout=60).run()
            app.radio(key="paper_scope").set_value("只查指定资料")
            app.text_area(key="match_text").input("第一章 方法\n"+(METHOD+"。附加\n")*100+"第二章 结果\n"+RESULT+NUM)
            app.text_area(key="match_reference_text").input(METHOD+"另一条资料"+RESULT+NUM)
            app.button(key="match_submit").click().run()
            self.assertFalse(app.exception)
            rate=app.metric[0].value
            app.selectbox(key="evidence_index").set_value(99).run()
            app.button(key="match_review_next").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.selectbox(key="match_review_page").value,1)
            block=app.selectbox(key="report_block")
            self.assertIn("第二章 结果",block.options[block.value])
            self.assertEqual(app.session_state["match_review_done"],{99})
            app.button(key="evidence_index_back").click().run()
            self.assertEqual(app.selectbox(key="evidence_index").value,99)
            app.text_input(key="match_review_query").input("社区图书馆").run()
            self.assertIn("#101", app.selectbox(key="evidence_index").options[0])
            app.text_input(key="match_review_query").input("12.5%").run()
            self.assertIn("#101", app.selectbox(key="evidence_index").options[0])
            app.text_input(key="match_review_query").input("#999").run()
            app.button(key="match_review_clear").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.text_input(key="match_review_query").value)
            self.assertEqual(rate,app.metric[0].value)

    def test_semantic_focus_and_bidirectional_links(self):
        code="""from test_review_tasks import report_fixture
from similarity_report import render_details
import streamlit as st
paper,sources,report,mask,counts,extra=report_fixture()
st.session_state.output=render_details(paper,sources,report,mask,counts,[],{},extra=extra)
"""
        app=AppTest.from_string(code,default_timeout=60).run()
        self.assertFalse(app.exception)
        app.radio(key="match_review_mode").set_value("语义线索").run()
        self.assertFalse(app.exception)
        self.assertEqual(app.selectbox(key="report_block").value,1)
        app.button(key="match_review_sem_toggle_0").click().run()
        html,info=app.session_state["output"]
        self.assertIn('href="#spos-1"',html)
        self.assertIn('href="#sem-1"',html)
        self.assertIn("81%",html)
        self.assertIn("71%",html)
        self.assertEqual(info["semantic_reviewed"],1)
        self.assertEqual(info["reviewed"],0)
        self.assertTrue(set(re.findall('href="#([^"]+)"',html))<=set(re.findall('id="([^"]+)"',html)))
        app.radio(key="match_review_mode").set_value("文字重合").run()
        self.assertEqual(app.selectbox(key="report_block").value,0)

