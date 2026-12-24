"""Checks for the difference between shared style and shared evidence."""
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest
import os
from tempfile import TemporaryDirectory

from streamlit.testing.v1 import AppTest

from academic_phrases import common_kind
from author_review import findings
from integrity_review import review
from local_semantic import local_review, installed
from match_guidance import review_points, common_literals
from paper_match import compare_passages
from plagiarism_skill import citation_matches
from project_store import overlap
from report_evidence import paint
from semantic_review import semantic_review

METHOD = "本研究采用定性与定量相结合的方法"
GENERIC = METHOD+"，对数据进行分析，并在最后讨论研究的局限性。"
REF = "研究的局限包括依赖自报数据和横断面研究设计，未来应通过纵向研究和客观测量予以补充。"
DETAIL = "研究人员对同一组学生连续六周记录每周反馈后的阅读速度变化"


def groups(paper,sources,cells=()):
    (_,_,items),mask,_ = compare_passages(paper,sources,detailed=True)
    _,candidates = citation_matches(paper,mask)
    points = review_points(paper,items,mask,cells,candidates)
    return points,common_literals(points,paper,sources),mask


class AcademicPhrases(unittest.TestCase):
    def test_review_transitions_with_and_without_findings(self):
        for text in ("本论文主要采用调查问卷法进行分析", "纵观国内外研究现状，相关研究仍存在不足",
                     "研究结果可为后续相关研究提供参考", "首先对国内外相关研究进行综述"):
            with self.subTest(text=text):
                self.assertTrue(common_kind(text+"。"))
                self.assertFalse(common_kind(text+"，发现开馆时间影响周末借阅量。"))
                self.assertFalse(common_kind(text+"，纳入48篇论文。"))

    def test_whole_clauses_only(self):
        for text in (GENERIC, "本文首先介绍研究背景和研究意义，然后阐述研究方法。",
                     "本研究采用定量分析与定性分析相结合的方法。",
                     "多组间比较采用单因素方差分析", "本研究也存在一定的局限性。",
                     "本文采用多元线性回归分析方法。", "本研究采用文献研究法与问卷调查法展开研究。",
                     "本研究采用定性与定量\n相结合的方法", "There are several limitations to this study."):
            self.assertTrue(common_kind(text),text)
        for text in ("本文采用多元线性回归分析，发现海拔升高会降低夏季气温。",
                     METHOD+"，选取３６名被试。",METHOD+"[1]", "所有受试者均签署知情同意书",
                     "实验组的睡眠时长明显增加，对照组的睡眠时长未变。", "肺癌是最常见的恶性肿瘤之一",
                     "多组间比较采用单因素方差分析，P<0.05。", "本研究采用定性与定量相结合的方法并未取得预期结果",
                     "本研究采用定性与定量相结合的方法，涉及校内三个年级。",DETAIL):
            self.assertFalse(common_kind(text),text)

    def test_grouped_positions_preserve_raw_and_highlights(self):
        sources=[("全文",METHOD),("第二来源",METHOD[3:]),("实质",DETAIL)]
        text=METHOD+"。另有材料。\n"+DETAIL
        points,common,mask=groups(text,sources)
        self.assertEqual([bool(p.common) for p in points],[True,False])
        self.assertEqual(common[0]["source_count"],2)
        self.assertEqual(common[0]["hits"],len(METHOD))
        self.assertEqual(sum(mask),len(METHOD)+len(DETAIL))
        colors=paint(text,mask,{},[],[],set(),common)
        self.assertEqual(colors.count(7),len(METHOD))
        self.assertEqual(colors.count(1),len(DETAIL))

    def test_discourse_links_do_not_swallow_a_conclusion(self):
        for stem in ("综上所述，可以得出以下结论", "在已有研究的基础上，本文提出了相关建议",
                     "在未来的研究中，可以进一步扩大样本量", "本文以文献分析法为主要研究方法"):
            self.assertTrue(common_kind(stem),stem)
            self.assertFalse(common_kind(stem+"，低温会降低薄膜的透光率。"))

    def test_no_overlap_with_citations_tables_or_bibliography(self):
        for text in ("“"+METHOD+"”[1]", METHOD+"[2]", "第六章 参考文献\n[2] "+METHOD):
            self.assertFalse(groups(text,[("来源",METHOD)])[1])
        self.assertFalse(groups(METHOD,[("来源",METHOD)],[(0,len(METHOD),"表 1 · 单元格")])[1])
        self.assertFalse(groups(METHOD+DETAIL,[("来源",METHOD+DETAIL)])[1])

    def test_wording_separate_before_ranking(self):
        a="本研究采用描述性统计分析方法对数据进行分析。"
        b="本研究采用描述性统计方法对所得数据进行统计分析。"
        common=[]
        pairs,_=review(a+"。\n"+DETAIL,[("一",b),("二",DETAIL.replace("每周","每次"))],common=common)
        self.assertTrue(common)
        self.assertTrue(pairs)
        self.assertEqual({p[0] for p in pairs},{"二"})

    def test_project_report_keeps_secondary_evidence(self):
        sources=[("常见",METHOD),("具体",DETAIL)]
        text=METHOD+"。\n"+DETAIL
        fresh=overlap(text,sources)
        self.assertEqual(fresh["hits"],len(METHOD)+len(DETAIL))
        self.assertEqual(fresh["common"][0]["original"],METHOD)
        data={"rows":[(r,"",None,(),None) for r in text.splitlines()],"issues":[]}
        report={"fresh":fresh,"sources":sources}
        self.assertEqual([i.source for i in findings(data,report)],["具体"])
        old=dict(fresh)
        del old["common"]
        self.assertEqual(len(findings(data,dict(report,fresh=old))),2)

    @unittest.skipUnless(installed(),"需要本机 MiniLM")
    def test_local_generic_and_conflicting_data(self):
        stats={}
        rows,_=local_review(GENERIC,[("一",REF)],stats=stats)
        self.assertFalse(rows)
        self.assertEqual(stats["common"][0]["reference"],REF)
        rows,_=local_review("实验组课程完成率由62%提高到81%。",[("二","实验组课程完成率从62%提高到71%。")])
        self.assertEqual(rows[0]["label"],"表述冲突待核")

    def test_online_does_not_reintroduce_template(self):
        client=Mock()
        client.embeddings.create.return_value=SimpleNamespace(data=[
            SimpleNamespace(index=i,embedding=[1,0]) for i in range(2)])
        candidate=SimpleNamespace(index=0,label="近义改写",quote=REF,reason="相似")
        client.responses.parse.return_value=SimpleNamespace(status="completed",
            output_parsed=SimpleNamespace(items=[candidate]))
        common=[]
        rows,_=semantic_review(client,GENERIC,[("资料",REF)],common=common)
        self.assertEqual(rows,[])
        self.assertEqual(common[0]["channel"],"在线语义")

    def test_panel_export_and_opt_in(self):
        with TemporaryDirectory() as tmp,patch.dict(os.environ,LOCALAPPDATA=tmp,OPENAI_API_KEY=""):
            app=AppTest.from_string("from paper_ui import render_paper_check\nrender_paper_check()",default_timeout=60).run()
            app.radio(key="paper_scope").set_value("只查指定资料")
            app.text_area(key="match_text").input(GENERIC)
            app.text_area(key="match_reference_text").input(METHOD)
            with patch("similarity_report.downloads") as export:
                app.button(key="match_submit").click().run()
                self.assertFalse(app.exception)
                self.assertEqual(app.metric[0].value,"45.71%")
                self.assertEqual(app.metric[1].value,"45.71%")
                self.assertNotIn("evidence_index",[s.key for s in app.selectbox])
                self.assertIn("剩余文字重合 0/35",export.call_args.args[0])
                app.checkbox(key="match_review_include_common").check().run()
                self.assertEqual(app.selectbox(key="evidence_index").value,0)
                self.assertEqual(app.metric[0].value,"45.71%")
                self.assertIn("常见表述，按需核对",export.call_args.args[0])
