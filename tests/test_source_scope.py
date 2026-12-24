from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from academic_db import Record
from discovery import discover_scope
from project_store import database, save, scan
from source_scope import Materials, saved_scope, scope_summary


TEXT = "在相同条件下重复实验可以更好地考察结果的一致性。"
FORM = "from paper_ui import render_paper_check\nrender_paper_check()"


class SourceScopeTests(unittest.TestCase):
    def test_auto_selection_prefers_full_text_and_reports_failed_database(self):
        abstract = Record("Crossref", "10.1234/Test", "研究", "https://doi.org/10.1234/Test", TEXT)
        full = Record("Europe PMC", "PMC123", "研究", "https://europepmc.org/articles/PMC123",
                      doi="https://doi.org/10.1234/test")

        def search(provider, query):
            if provider == "DataCite":
                raise OSError()
            return {"Crossref":[abstract],"Europe PMC":[full]}.get(provider, [])

        with patch("discovery.search_records", side_effect=search), patch("discovery.article_body",return_value=TEXT*2):
            sources, links, notes, coverage = discover_scope(TEXT)
        self.assertEqual(sources, [(full.label,TEXT*2)])
        self.assertEqual(links[full.label],full.url)
        self.assertEqual(scope_summary(coverage), "摘要 0 篇 · 全文 1 篇")
        self.assertIn("DataCite：检索失败",notes)

    def test_manual_coverage_in_ui_and_download_then_empty_scope(self):
        app = AppTest.from_string(FORM, default_timeout=15).run()
        submit_key = next(b.key for b in app.button if b.label == "开始论文查重")
        app.radio(key="paper_scope").set_value("只查指定资料")
        app.text_area[0].set_value(TEXT)
        app.text_area[1].set_value(TEXT)
        with patch("similarity_report.st.download_button") as download:
            app.button(key=submit_key).click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.metric[0].value, "100.00%")
        summary = "摘要 0 篇 · 全文 0 篇 · 自备资料 1 份"
        self.assertIn(summary,[caption.value for caption in app.caption])
        self.assertIn(summary,download.call_args.args[1].decode())
        app.text_area[1].set_value("短")
        app.button(key=submit_key).click().run()
        self.assertFalse(app.exception)
        self.assertFalse(app.metric)
        self.assertIn("本次未取得可比对文本。",[info.value for info in app.info])

    def test_cache_and_baseline_scope_survive_retries(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"test.sqlite"
            with database(path) as db:
                _, version, _ = save(db,None,"测试","综合",[(TEXT,"",None,(),None)],[],TEXT.encode(),"txt")
            batch = Materials()
            batch.add_custom("测试资料",TEXT)
            first = batch.unpack()
            empty = ([],{},["Crossref：检索失败"],[])
            with patch("project_store.discover_scope",side_effect=[first,empty,empty]):
                tested = scan(version,TEXT,"综合",first[0],path,previous_scope=first[3])
                self.assertFalse(tested["cached"])
                for _ in range(2):
                    cached = scan(version,TEXT,"综合",[],path)
                    self.assertTrue(cached["cached"])
                    self.assertEqual(cached["notes"],empty[2])
                    self.assertEqual(cached["coverage"],first[3])
                    self.assertEqual(cached["baseline_coverage"],first[3])

    def test_duplicate_filenames_and_legacy_scope(self):
        batch = Materials()
        batch.add_custom("a.txt",TEXT)
        batch.add_custom("a.txt",TEXT*2)
        sources,_,_,coverage = batch.unpack()
        self.assertEqual([name for name,_ in sources], ["a.txt","a.txt（2）"])
        self.assertIn("自备资料 2 份",scope_summary(coverage))
        self.assertIn("类型未记录 2 份",scope_summary(saved_scope(sources)))
