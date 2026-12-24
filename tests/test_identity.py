import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from academic_db import Record
from discovery import read_group
from library_center import add_source, fetch_source
from project_store import database
from source_identity import canonical_doi, canonical_url
from source_scope import candidate_groups, Materials


TEXT = "本研究记录了课堂活动的多种学习形式和师生互动情况。"


class IdentityTests(unittest.TestCase):
    def test_duplicate_results_do_not_use_up_the_per_provider_limit(self):
        from discovery import discover_scope
        records = [Record("Crossref", str(i), "同源论文", "", TEXT, "10.1234/work") for i in range(8)]
        records.append(Record("Crossref", "9", "不同来源", "", TEXT + "不同内容", "10.1234/other"))
        with patch("discovery.search_records", side_effect=lambda db, q: records if db == "Crossref" else []), \
             patch("discovery.chinese_fulltext.candidates", return_value=([], "test")):
            sources, _, notes, _ = discover_scope(TEXT)
        self.assertEqual(len(sources), 2)
        self.assertTrue(any("去重后 2 条" in n for n in notes))

    def test_transitive_aliases_and_body_preference(self):
        abstract = Record("Crossref", "10.1234/X", "论文", "", TEXT)
        original = Record("期刊", "19", "论文", "https://EXAMPLE.org/A/?utm_source=a", full_text=TEXT*80)
        bridge = Record("DOAJ", "24", "论文", "http://example.org/A", TEXT, "doi:10.1234/x")
        for items in ((abstract, original, bridge), (bridge, original, abstract)):
            scope = Materials()
            for item in items:
                scope.add_record(item, item.full_text or item.abstract)
            sources, _, notes, _ = scope.unpack()
            self.assertEqual(sources, [(original.label, TEXT*80)])
            self.assertIn("合并 3 条", notes[-1])
            self.assertEqual(scope.unpack()[2], notes)
            group, = candidate_groups(items)
            self.assertEqual(group[0], original)
            picked, text = read_group(group, [])
            again = Materials()
            again.add_record(picked, text)
            again.add_record(abstract, TEXT)
            self.assertEqual(len(again.unpack()[0]), 1)

    def test_distinct_documents_with_same_title_and_page_anchors(self):
        scope = Materials()
        for page, val in enumerate(("−1.5", "1.5", "15"), 1):
            text = TEXT*60 + val
            item = Record("法学", str(page), "司法研究", f"https://example.org/a.pdf#page={page}", full_text=text)
            scope.add_record(item, text)
        scope.add_custom("排版差异", (TEXT*60).replace("课堂", "课\n堂") + "15")
        self.assertEqual(len(scope.unpack()[0]), 3)
        self.assertNotEqual(canonical_url("https://x.org/a?id=1"), canonical_url("https://x.org/a?id=2"))
        self.assertEqual(canonical_doi("DOI: https://doi.org/10.1234/A(B))."), "10.1234/a(b)")

    def test_retrieval_falls_back_if_article_unavailable(self):
        abstract = Record("Crossref", "10.1234/X", "论文", "", TEXT)
        full = Record("Europe PMC", "PMC100", "论文", "", doi="doi:10.1234/x")
        group, = candidate_groups([abstract, full])
        self.assertEqual(group[0], full)
        notes = []
        with patch("discovery.article_body", side_effect=OSError):
            record, text = read_group(group, notes)
            self.assertEqual((record.label, text), (abstract.label, TEXT))
        self.assertIn("未取得", notes[0])
        self.assertIn("采用 Crossref 摘要", notes[-1])

    def test_personal_library_preserves_prior_versions(self):
        with TemporaryDirectory() as root, patch.dict(os.environ, LOCALAPPDATA=root):
            old = TEXT.replace("课堂", "课\n堂")
            with database() as db:
                db.execute("INSERT INTO personal_sources VALUES(1,'旧稿',?,'','original','today')", (old,))
            self.assertFalse(add_source("排版改动", TEXT))
            self.assertTrue(add_source("修订版", TEXT+"新增结论"))
            self.assertEqual(fetch_source(1)["body"], old)
