"""Bounded reuse, complete manuscript coverage and recoverable secondary checks."""
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import numpy as np
from streamlit.testing.v1 import AppTest

from local_semantic import ReferenceMemo, installed, local_review
from match_review_ui import review_html
from paper_match import normalize, compare_passages
from plagiarism_skill import fold_width
from semantic_passages import _units
from similarity_report import review_layout
from validation_samples import SAMPLES


TEXT="研究人员分别在春季和秋季记录了学生每周的图书借阅情况"


class MatchPerformance(unittest.TestCase):
    def test_normalization_and_end_of_limit(self):
        for s in ("Ａ９ＢİΣΟΣ！Ω二〇二五", "I" * 5000 + "Ａ９㊣", "中文，🙂\nEnglish。"):
            value=fold_width(s)
            offsets=[i for i,c in enumerate(value) if c.isalnum()]
            self.assertEqual(normalize(s),("".join(value[i].lower()[0] for i in offsets),offsets))
        paper="甲"*(200000-len(TEXT))+TEXT
        (hits,total,rows),mask,counts=compare_passages(paper,[("末段",TEXT)],detailed=True)
        self.assertEqual((hits,total,rows[0][2][0].stop),(len(TEXT),200000,200000))
        self.assertEqual(sum(mask),counts[0])
        self.assertEqual(list(_units("！"*199988+"正文"*6)),[(0,200000)])

    def test_memo_is_order_sensitive_bounded_and_not_shared(self):
        a,b=ReferenceMemo(16),ReferenceMemo(16)
        stats={"reused":0}
        with patch("local_semantic._unique_vectors",return_value=np.zeros((2,2),np.float32)) as encode:
            a.vectors(["A","B"],stats)
            a.vectors(["A","B"],stats)
            a.vectors(["B","A"],stats)
            a.vectors(["A","B"],stats)
            b.vectors(["A","B"],stats)
            self.assertEqual(encode.call_count,4)
            self.assertEqual(stats["reused"],2)
            self.assertEqual((len(a.items),a.size),(1,16))

    @unittest.skipUnless(installed(),"需要本地 MiniLM")
    def test_duplicate_chapters_and_changed_reference(self):
        s=SAMPLES[0]
        paper="第一章 引言\n"+s.translation+"\n第二章 研究\n"+s.translation
        memo=ReferenceMemo()
        stats={}
        def run(text):
            return local_review(paper,[("一",text)],cache={"reference_memo":memo},stats=stats)[0]
        rows=run(s.original)
        self.assertEqual({r["start"] for r in rows},{paper.index(s.translation),paper.rindex(s.translation)})
        self.assertEqual({r["chapter_index"] for r in rows},{0,1})
        self.assertEqual(run(s.original),rows)
        self.assertGreater(stats["reused"],0)
        run(s.control)
        self.assertEqual(stats["reused"],0)

    def test_chunked_export_and_invalidation(self):
        paper=(TEXT+"。其他\n")*250
        sources=[("原始资料",TEXT)]
        (_,_,found),mask,_=compare_passages(paper,sources,detailed=True)
        state={}
        def build(bib):
            return review_layout(state,paper,sources,found,mask,(),(),set(),bib,{},())
        layout=build((len(paper),len(paper)))
        self.assertIs(build((len(paper),len(paper))),layout)
        points,chunks=layout[0],layout[-1]
        review_html(points,set(),paper,sources,0,chunks=chunks)
        old=chunks[0]
        html=review_html(points,{125},paper,sources,0,chunks=chunks)
        self.assertIs(chunks[0],old)
        self.assertEqual(html,review_html(points,{125},paper,sources,0))
        self.assertIsNot(build((0,len(paper))),layout)

    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,LOCALAPPDATA=tmp.name,OPENAI_API_KEY="")
        env.start()
        self.addCleanup(env.stop)

    def app(self):
        app=AppTest.from_string("from paper_ui import render_paper_check\nrender_paper_check()",default_timeout=90).run()
        app.selectbox(key="match_mode").set_value("深度查重").run()
        app.radio(key="paper_scope").set_value("只查指定资料")
        app.text_area(key="match_text").input(TEXT)
        app.text_area(key="match_reference_text").input(TEXT)
        return app

    def test_exceptions_keep_literal_and_warn_in_export(self):
        app=self.app()
        app.checkbox(key="paper_verify").check()
        with patch("paper_ui.review",side_effect=MemoryError),patch("check_options.local_review",side_effect=RuntimeError), \
             patch("check_options.audit_references",side_effect=OSError),patch("similarity_report.downloads") as output:
            app.button(key="match_submit").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.metric[0].value,"100.00%")
            self.assertTrue(any("未完成" in e.value for e in app.warning))
            html=output.call_args.args[0]
            for msg in ("本地模型未能运行","措辞复核未完成","参考文献核查未完成"):
                self.assertIn(msg,html)
            self.assertFalse(app.get("progress"))
            self.assertIn("match_review_layout",app.session_state)
            app.button(key="match_clear").click().run()
            for key in ("match_review_layout","match_reference_memo","match_times"):
                self.assertNotIn(key,app.session_state)

    @unittest.skipUnless(installed(),"需要本地 MiniLM")
    def test_retry_never_requeries_or_discards_marks(self):
        app=self.app()
        app.checkbox(key="paper_offline").check()
        with patch("check_options.local_review",side_effect=RuntimeError):
            app.button(key="match_submit").click().run()
        self.assertFalse(app.exception)
        app.button(key="match_review_toggle_0").click().run()
        with patch("paper_ui.discover_scope",side_effect=AssertionError) as fetch, \
             patch("paper_ui.compare_passages",side_effect=AssertionError) as exact:
            app.button(key="match_retry_local").click().run()
        self.assertFalse(app.exception)
        fetch.assert_not_called()
        exact.assert_not_called()
        self.assertFalse(app.session_state["paper_extra"]["incomplete"])
        self.assertEqual(app.session_state["match_review_done"],{0})
        self.assertIn("最近一次语义重试",app.session_state["match_times"])
        self.assertIn("首次生成报告",app.session_state["match_times"])

    @unittest.skipUnless(installed(),"需要本地 MiniLM")
    def test_rerun_uses_source_only_and_no_old_paper(self):
        app=self.app()
        app.checkbox(key="paper_offline").check()
        app.button(key="match_submit").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["paper_extra"]["semantic_stats"]["reused"],0)
        app.text_area(key="match_text").input("在偏远的山区开展实地勘探需要提前做好充足的准备工作。")
        app.button(key="match_submit").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.metric[0].value,"0.00%")
        self.assertGreater(app.session_state["paper_extra"]["semantic_stats"]["reused"],0)
        self.assertTrue(any("文字比对" in e.value for e in app.caption))

