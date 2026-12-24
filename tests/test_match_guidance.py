import os
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from match_guidance import review_points, suggestion, trial
from match_review_ui import chapter_markup, review_html
from paper_match import compare_passages
from plagiarism_skill import citation_matches

DATA = "本次测试共计120人参加，其中78人通过了全部课程考核"
METHOD = "研究人员采用分层抽样方法验证各组实验数据的一致性"


def groups(text, sources, cells=(), confirmed=()):
    (_,_,found),mask,_ = compare_passages(text,sources,detailed=True)
    _,candidates = citation_matches(text,mask)
    return review_points(text,found,mask,cells,candidates,confirmed)


class ReviewTests(unittest.TestCase):
    def test_export_after_stale_browser_evidence_label(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, LOCALAPPDATA=tmp, OPENAI_API_KEY=""):
            app = AppTest.from_string(
                "import streamlit as st\nfrom paper_ui import render_paper_check\n"
                "if 'old_label' in st.session_state:\n"
                "    st.session_state.evidence_index = st.session_state.pop('old_label')\n"
                "render_paper_check()", default_timeout=45).run()
            app.text_area(key="match_text").input(DATA+"。\n另一章\n"+METHOD)
            app.text_area(key="match_reference_text").input(DATA+"，补充材料。\n"+METHOD)
            app.radio(key="paper_scope").set_value("只查指定资料")
            app.checkbox(key="paper_offline").check()
            app.button(key="match_submit").click().run()
            app.session_state.old_label = "#2 · 待核引文 · 原标签"
            with patch("report_export.as_pdf", return_value=b"%PDF-test") as convert:
                next(b for b in app.button if b.label=="生成 PDF 报告").click().run()
                self.assertFalse(app.exception)
                convert.assert_called_once()
            self.assertEqual(app.selectbox(key="evidence_index").value, 1)
            app.session_state.old_label = "#999 · 已不在当前页"
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual(app.selectbox(key="evidence_index").value, 0)

    def test_overlap_union_keeps_exact_positions_and_multiple_sources(self):
        sources = [("A", DATA[:19]), ("B",DATA[9:]), ("C",DATA[:19])]
        points = groups(DATA,sources)
        self.assertEqual(len(points),1)
        point = points[0]
        self.assertEqual(point.hits,sum(c.isalnum() for c in DATA))
        self.assertEqual(point.sources,[0,2,1])
        for i,m in point.evidence:
            self.assertEqual(DATA[m.start:m.stop],sources[i][1])
        self.assertIn("78", point.advice)

    def test_preserve_101st_position_in_report_and_no_unescaped_html(self):
        paper = (METHOD+"。\n不同内容\n")*115
        sources = [("<script>source</script>",METHOD)]
        points = groups(paper,sources)
        self.assertEqual(len(points),115)
        html = review_html(points,{0},paper,sources,0)
        self.assertIn('id="item-115"',html)
        self.assertNotIn("<script>",html)
        marked = "".join(chapter_markup(paper,bytearray(len(paper)),[("正文",0,len(paper))],points))
        self.assertIn('href="#item-115"',marked)
        self.assertEqual(len(re.findall('id="spot-',marked)),115)
        report,mask,_ = compare_passages(paper,sources,detailed=True,evidence_limit=1)
        self.assertEqual(sum(mask),115*len(METHOD))
        self.assertEqual(report[2][0][1],115)
        self.assertEqual(len(report[2][0][2]),1)

    def test_confirmed_citations_and_bibliography(self):
        paper = f'引言\n“{METHOD}”。\n参考文献\n{DATA}'
        sources = [("A",METHOD),("B",DATA)]
        a,b = groups(paper,sources)
        self.assertEqual(a.citation,"待核实")
        self.assertEqual(b.citation,"文献列表")
        confirmed = groups(paper,sources,confirmed={0})[0]
        self.assertEqual(confirmed.citation,"已确认")
        self.assertIn("保留",confirmed.action)

    def test_page_span_and_table_location(self):
        paper = METHOD[:9]+"\n"+METHOD[9:]
        sources = [("A",METHOD)]
        point = groups(paper,sources,[(0,9,"PDF 第 2 页 · OCR"),(10,len(paper),"PDF 第 3 页 · 文字层")])[0]
        self.assertIn("第 2 页 · OCR 至 PDF 第 3 页",point.location)
        cell = groups(METHOD,sources,[(0,len(METHOD),"表 1 · 第 3 行第 2 列")])[0]
        self.assertIn("第 3 行",cell.location)
        self.assertIn("表格",cell.action)

    def test_local_trial_uses_report_threshold_and_only_related_sources(self):
        sources = [("A",METHOD),("B",DATA)]
        point = groups(METHOD,sources)[0]
        self.assertEqual(trial(DATA,point,sources,0)[0],0)
        self.assertEqual(trial(METHOD,point,sources,0)[0],len(METHOD))
        with self.assertRaises(ValueError):
            trial("太短",point,sources,0)
        english = "different people choose different methods in practice"
        sources = [("A",english)]
        point = groups(english,sources)[0]
        self.assertEqual(trial(english,point,sources,6)[0],sum(c.isalnum() for c in english))
        with self.assertRaises(ValueError):
            trial("one long word and another",point,sources,6)

    def test_semantic_advice(self):
        self.assertIn("翻译",suggestion(METHOD,kind="跨语言重合")[1])
        self.assertIn("方向",suggestion(METHOD,kind="表述冲突待核")[0])

    def test_long_report_last_page_and_chapter_filter(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ,LOCALAPPDATA=tmp,OPENAI_API_KEY=""):
            app=AppTest.from_string("from paper_ui import render_paper_check\nrender_paper_check()",default_timeout=45).run()
            app.text_area[0].input("第一章 样本\n"+(METHOD+"。院校\n")*100+"第二章 结论\n"+METHOD)
            app.text_area[1].input(METHOD)
            app.radio(key="paper_scope").set_value("只查指定资料")
            next(b for b in app.button if b.label=="开始论文查重").click().run()
            self.assertFalse(app.exception)
            app.selectbox(key="match_review_page").set_value(1).run()
            self.assertIn("#101",app.selectbox(key="evidence_index").options[0])
            app.selectbox(key="match_review_chapter").set_value(1).run()
            self.assertFalse(app.exception)
            self.assertIn("第二章",app.selectbox(key="evidence_index").options[0])
            self.assertEqual(len(app.selectbox(key="evidence_index").options),1)

    def test_switch_review_trial_export_reset(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ,LOCALAPPDATA=tmp,OPENAI_API_KEY=""):
            app=AppTest.from_string("from paper_ui import render_paper_check\nrender_paper_check()",default_timeout=45).run()
            def click(label):
                next(b for b in app.button if b.label==label).click().run()
                self.assertFalse(app.exception)
            app.text_area[0].input("第一章 结果\n"+DATA+"。\n第二章 方法\n"+METHOD)
            app.text_area[1].input(DATA+"，补充材料。\n"+METHOD)
            app.radio(key="paper_scope").set_value("只查指定资料")
            click("开始论文查重")
            old=app.metric[0].value
            app.text_area[-1].input("试改后的示例用来观察局部复检的输出")
            click("复检试改文字")
            self.assertEqual(old,app.metric[0].value)
            self.assertTrue(any("数字或编号" in w.value for w in app.warning))
            click("标记已复核")
            click("下一处 →")
            self.assertEqual(app.selectbox(key="report_block").value,1)
            self.assertEqual(app.text_area[-1].value,METHOD)
            app.selectbox(key="match_review_order").select("仅待复核").run()
            with patch("report_export.st.download_button") as download:
                click("标记已复核")
                html=download.call_args.args[1].decode()
            self.assertIn("已复核 2 / 2",html)
            self.assertNotIn("试改后的示例",html)
            self.assertTrue(set(re.findall('href="#([^"]+)"',html)) <= set(re.findall('id="([^"]+)"',html)))
            click("开始论文查重")
            self.assertFalse(app.session_state["match_review_done"])
            self.assertFalse(app.session_state["match_review_trials"])
            self.assertEqual(app.text_area[-1].value,DATA)
