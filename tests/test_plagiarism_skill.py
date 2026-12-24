import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest
from academic_db import Record, search_records
from discovery import supplement
from integrity_review import review
from paper_match import compare_passages
from plagiarism_skill import bibliography_entries, citation_matches, extra_queries
from source_scope import Materials


TEXT = "在相同条件下重复实验可以更好地考察结果的一致性"
OTHER = "独立测量各个阶段的实际变化有助于排除干扰因素"
FORM = "from paper_ui import render_paper_check\nrender_paper_check()"


class PlagiarismSkillTests(unittest.TestCase):
    def test_token_rule_boundaries_offsets_and_union(self):
        sentence = "Ｍodels learn from very different examples"
        source = "Notice: models LEARN from very different examples."
        (hits, total, findings), mask, counts = compare_passages(
            sentence, [("a",source),("b",source)], by_token=True, detailed=True)
        self.assertEqual(hits, total)
        self.assertEqual([hits,hits], counts)
        self.assertEqual(sum(mask), hits)
        m = findings[0][2][0]
        self.assertEqual(m.length, 6)
        self.assertEqual(sentence[m.start:m.stop],sentence)
        self.assertEqual(source[m.source_start:m.source_stop],source[8:-1])
        self.assertEqual(compare_passages(sentence,[("a",source.replace("models","remodels"))],by_token=True)[0],0)
        self.assertEqual(compare_passages(TEXT,[("a",TEXT[:12])],by_token=True)[0],0)
        self.assertEqual(compare_passages(TEXT,[("a",TEXT[:13])],by_token=True)[0],13)

    def test_bib_does_not_swallow_appendix_or_exempt_whole_paragraph(self):
        paper = "目录\n参考文献\n正文\n"+TEXT+"。"+OTHER+"。[1]\n参考文献\n[1] "+TEXT+"\n附录A 数据\n"+OTHER
        (_,_,_),mask,_ = compare_passages(paper,[("a",TEXT),("b",OTHER)],detailed=True)
        bib, candidates = citation_matches(paper,mask)
        self.assertEqual(bib,len(TEXT))
        self.assertEqual(bibliography_entries(paper),[TEXT])
        self.assertEqual([paper[m.start:m.stop] for m in candidates],[OTHER])

    def test_confirm_then_resubmit_and_download(self):
        app = AppTest.from_string(FORM, default_timeout=20).run()
        key = next(b.key for b in app.button if b.label=="开始论文查重")
        app.text_area[0].set_value("“"+TEXT+"”[1]。")
        app.radio(key="paper_scope").set_value("只查指定资料")
        app.text_area[1].set_value(TEXT)
        with patch("discovery.search_records") as search, patch("similarity_report.st.download_button") as export:
            app.button(key=key).click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.metric[0].value,app.metric[1].value)
            self.assertEqual(app.metric[2].value,"0.00%")
            app.multiselect(key="confirmed_citations").set_value([0]).run()
            self.assertFalse(app.exception)
            self.assertEqual(app.metric[1].value,"0.00%")
            self.assertEqual(app.metric[0].value,app.metric[2].value)
            self.assertIn("去除已确认引文和文献列表后 0.00%",export.call_args.args[1].decode())
            app.text_area[0].set_value("“"+OTHER+"”[1]。")
            app.text_area[1].set_value(OTHER)
            app.button(key=key).click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.metric[2].value,"0.00%")
            search.assert_not_called()

    def test_fuzzy_match_separate_from_exact(self):
        original = "课堂教学中的及时反馈有助于提高学生的学习效率和主动参与程度"
        source = "课堂教学中的实时反馈有助于提升学生的学习效率及主动参与程度"
        pairs,_ = review(original,[("a",source)])
        self.assertEqual(len(pairs),1)
        self.assertGreaterEqual(pairs[0][-1],.35)
        self.assertLess(pairs[0][-1],1)
        self.assertEqual(compare_passages(original,[("a",source)])[0],0)

    def test_crossref_uses_doi_filter_instead_of_free_text(self):
        with patch("academic_db.fetch",return_value=b'{"message":{"items":[]}}') as fetch:
            search_records("Crossref", "10.1234/example")
            path = fetch.call_args.args[0]
            self.assertNotIn("query.bibliographic",path)
            self.assertIn("doi%3A10.1234%2Fexample",path)

    def test_supplement_bounded_deduplicated_and_failure_isolated(self):
        paper = TEXT+"。"+OTHER+"\nReferences\n"+"\n".join(f"[{i}] 10.1234/item{i}" for i in range(1,9))
        self.assertEqual(len(list(extra_queries(paper))),5)
        batch = Materials()
        batch.add_custom("自备",TEXT)
        def search(db,q):
            if db=="OpenAlex":
                raise OSError()
            return [Record(db,"10.1234/item1","Title","",OTHER)]
        with patch("discovery.search_records",side_effect=search) as lookup:
            supplement(batch,paper)
        self.assertEqual(lookup.call_count,4)
        self.assertEqual(len(batch.unpack()[0]),2)
        self.assertTrue(any("检索失败" in n for n in batch.notes))

    def test_supplement_and_token_rule_reach_report(self):
        app = AppTest.from_string(FORM, default_timeout=20).run()
        app.selectbox(key="match_mode").set_value("自定义查重").run()
        app.checkbox(key="paper_local").uncheck()
        app.text_area[0].set_value("Models learn from very different examples")
        app.text_area[1].set_value(TEXT)
        app.radio[0].set_value("中英文词元匹配")
        app.checkbox(key="paper_extended").check()
        record = Record("OpenAlex","W123","Title","","Models learn from very different examples")
        with patch("discovery.search_records",return_value=[record]) as search, patch("similarity_report.st.download_button") as export:
            next(b for b in app.button if b.label=="开始论文查重").click().run()
            self.assertFalse(app.exception)
            search.assert_called_once()
            self.assertEqual(app.metric[0].value,"100.00%")
            html = export.call_args.args[1].decode()
            self.assertIn("连续至少 6 个相同词元",html)
            self.assertIn("补充检索 · OpenAlex",html)
