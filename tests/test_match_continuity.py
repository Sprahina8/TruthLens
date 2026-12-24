import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from streamlit.navigation.page import calc_hash
from streamlit.testing.v1 import AppTest

from citation_audit import references
from paper_match import compare_passages
from paper_sections import body_stats
from paper_upload import CELL_BREAK
from plagiarism_skill import bibliography_entries, bibliography_range, citation_matches
from proofreading import audit, read_manuscript

QUOTE = "课堂教学中的及时反馈有助于提高学生的学习效率和主动参与程度"
BODY = "对照组学生在实验结束以后完成了所有独立测量任务和问卷"
SOURCES = [("文献",QUOTE)]


class ReferenceBoundaries(unittest.TestCase):
    def test_titles_and_tail(self):
        for title in ("参考文献","6. 参考文献","第六章 参考文献","[参考文献]",
                      "【参 考 文 献】 ：","（六）参考文献","6.2 References","Chapter 6. Bibliography"):
            with self.subTest(title=title):
                paper = f"{BODY}\r\n{title}\r\n[1] {QUOTE}\r\n第七章 附录A 数据\r\n{QUOTE}"
                (hits,_,_),mask,_ = compare_passages(paper,SOURCES,detailed=True)
                self.assertEqual(hits,2*len(QUOTE))
                self.assertEqual(bibliography_entries(paper),[QUOTE])
                self.assertEqual(references(paper),[(1,QUOTE)])
                self.assertEqual(citation_matches(paper,mask),(len(QUOTE),[]))
                stats = body_stats(paper,SOURCES,mask)
                self.assertEqual((stats["hits"],stats["total"]),(0,len(BODY)))
                self.assertEqual(body_stats(paper,SOURCES,mask,include_tail=True)["hits"],len(QUOTE))

    def test_toc_and_running_text(self):
        for title in ("目录\n参考文献\n正文","第六章 参考文献研究方法","参考文献 …… 16","见[参考文献]"):
            paper = title + "\n" + BODY
            self.assertEqual(bibliography_range(paper),(len(paper),len(paper)))

    def test_list_is_not_a_trailing_citation_and_appendix_has_no_entries(self):
        paper = QUOTE+"\n[1] "+BODY
        _,mask,_ = compare_passages(paper,SOURCES,detailed=True)
        self.assertEqual(citation_matches(paper,mask),(0,[]))
        text = BODY+"[1][2][3]\n6. 参考文献\n1．甲\n［2］乙\n致谢\n[3] 丙"
        self.assertEqual(references(text),[(1,"甲"),(2,"乙")])
        findings = audit(*read_manuscript(None,text)[:2])
        self.assertEqual([r[2] for r in findings if "编号条目" in r[3]],["[3]"])

    def test_wraps_are_not_double_counted(self):
        for gap in ("", "\n", "\r\n", "\n  "):
            raw = QUOTE[:12]+gap+QUOTE[12:]
            for text in ("“"+raw+"”[1]",'"'+raw+'" [1]',"「"+raw+"」","『"+raw+"』",raw+"[1]",raw+"\n[1]"):
                paper = BODY+"。\n"+text
                _,mask,_ = compare_passages(paper,SOURCES*2,detailed=True)
                bib,items = citation_matches(paper,mask)
                self.assertEqual(bib,0)
                self.assertEqual([(paper[c.start:c.stop],c.hits) for c in items],[(raw,len(QUOTE))])

    def test_missing_page_blank_paragraph_cell_and_chapter(self):
        for gap in (CELL_BREAK, "\n\n", "\r\n  \r\n", "\n第二章 方法\n"):
            paper = "“"+QUOTE+gap+QUOTE+"”"
            _,mask,_ = compare_passages(paper,SOURCES,detailed=True)
            self.assertFalse(citation_matches(paper,mask)[1])


class MatchNavigation(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ,LOCALAPPDATA=folder,OPENAI_API_KEY=""))
        self.enterContext(patch("chinese_fulltext.warm_public_indexes"))
        self.enterContext(patch("paper_ui.discover_scope",side_effect=AssertionError("unexpected lookup")))
        self.app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/"app.py"),default_timeout=60)
        self.visit("match")
        self.app.radio(key="paper_scope").set_value("只查指定资料")
        self.app.checkbox(key="paper_offline").check()

    def visit(self,path):
        self.app._page_hash = calc_hash(path)
        self.app.query_params.clear()
        self.app.run()
        self.assertFalse(self.app.exception)

    def submit(self):
        self.app.button(key="match_submit").click().run()
        self.assertFalse(self.app.exception)
        self.assertFalse(self.app.error)

    def test_draft_and_confirmations_follow_report(self):
        app = self.app
        text = "“"+QUOTE[:14]+"\n"+QUOTE[14:]+"”"
        app.text_area(key="match_text").input(text)
        app.text_area(key="match_reference_text").input(QUOTE).run()
        self.visit("compare")
        self.visit("match")
        self.assertEqual(app.text_area(key="match_text").value,text)
        self.assertEqual(app.text_area(key="match_reference_text").value,QUOTE)
        self.assertFalse(app.metric)
        self.submit()
        app.multiselect(key="confirmed_citations").set_value([0]).run()
        self.visit("compare")
        self.visit("match")
        self.assertTrue(app.checkbox(key="paper_offline").value)
        self.assertEqual(app.radio(key="paper_scope").value,"只查指定资料")
        self.assertEqual([m.value for m in app.metric[:3]],["100.00%","0.00%","100.00%"])
        app.text_area(key="match_text").input(text+"。"+BODY).run()
        self.assertTrue(any("上次提交" in msg.value for msg in app.info))
        self.assertEqual(app.metric[1].value,"0.00%")
        self.submit()
        self.assertEqual(app.metric[2].value,"0.00%")
        app.button(key="match_clear").click().run()
        self.assertFalse(app.metric)
        self.assertFalse(app.text_area(key="match_text").value)
        self.assertFalse(app.text_area(key="match_reference_text").value)
        self.assertTrue(app.checkbox(key="paper_offline").value)

    def test_changed_indices_keep_only_same_evidence(self):
        app = self.app
        app.text_area(key="match_text").input("“"+BODY+"”\n第二章 讨论\n“"+QUOTE+"”")
        app.text_area(key="match_reference_text").input(BODY+"另一篇文章"+QUOTE)
        self.submit()
        app.multiselect(key="confirmed_citations").set_value([1]).run()
        app.selectbox(key="evidence_index").set_value(1).run()
        app.text_input(key="match_bib_input").input("1-1")
        next(b for b in app.button if b.label=="应用书目范围").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.multiselect(key="confirmed_citations").value,[0])
        self.assertEqual(app.metric[1].value,"0.00%")
        self.visit("compare")
        self.visit("match")
        self.assertEqual(app.selectbox(key="evidence_index").value,1)
        self.assertEqual(app.multiselect(key="confirmed_citations").value,[0])
        self.assertEqual(app.text_input(key="match_bib_input").value,"1-1")
        self.assertEqual(app.metric[1].value,"0.00%")

    def test_custom_settings_and_explicit_file_clear(self):
        app = self.app
        app.selectbox(key="match_mode").set_value("自定义查重").run()
        app.radio(key="custom_scope").set_value("只查指定资料")
        app.checkbox(key="paper_include").check()
        app.checkbox(key="paper_local").uncheck()
        app.radio(key="match_rule").set_value("中英文词元匹配").run()
        self.visit("compare")
        self.visit("match")
        self.assertEqual(app.radio(key="custom_scope").value,"只查指定资料")
        self.assertTrue(app.checkbox(key="paper_include").value)
        self.assertFalse(app.checkbox(key="paper_local").value)
        self.assertEqual(app.radio(key="match_rule").value,"中英文词元匹配")
        app.file_uploader(key="paper_file").set_value(("draft.txt",QUOTE.encode(),"text/plain")).run()
        self.assertTrue(app.session_state.match_uploads)
        app.file_uploader(key="paper_file").set_value(None).run()
        self.assertFalse(app.session_state.match_uploads)
        app.file_uploader(key="paper_file").set_value(("draft.txt",QUOTE.encode(),"text/plain")).run()
        app.button(key="match_clear").click().run()
        self.assertFalse(app.exception)
        self.assertFalse(app.session_state.match_uploads)

    def test_file_draft_and_removal(self):
        app = self.app
        app.file_uploader(key="paper_file").set_value(("draft.txt",QUOTE.encode(),"text/plain"))
        app.file_uploader(key="match_files").set_value([("book.txt",QUOTE.encode(),"text/plain")]).run()
        self.visit("compare")
        self.visit("match")
        self.submit()
        self.assertEqual(app.metric[0].value,"100.00%")
        app.button(key="forget_paper_file").click().run()
        app.button(key="forget_match_files").click().run()
        self.visit("compare")
        self.visit("match")
        self.assertFalse(app.session_state.match_uploads)
        self.assertTrue(any("上次提交" in msg.value for msg in app.info))

    def test_correct_range_and_export(self):
        app = self.app
        app.text_area(key="match_text").input(BODY+"\n书目资料\n[1] "+QUOTE)
        app.text_area(key="match_reference_text").input(QUOTE)
        self.submit()
        def apply(value):
            app.text_input(key="match_bib_input").input(value)
            next(b for b in app.button if b.label=="应用书目范围").click().run()
            self.assertFalse(app.exception)
        with patch("similarity_report.downloads") as export:
            apply("2-3")
            self.assertEqual(app.metric[1].value,"0.00%")
            self.assertIn("手动修正的参考文献范围",export.call_args.args[0])
            self.assertIn(f"正文命中 0/{len(BODY)}",export.call_args.args[0])
            apply("3-1")
            self.assertTrue(app.error)
            self.visit("compare")
            self.visit("match")
            self.assertEqual(app.metric[1].value,"0.00%")
            apply("0")
            self.assertEqual(app.metric[1].value,app.metric[0].value)
            apply("")
            self.assertEqual(app.metric[1].value,app.metric[0].value)
