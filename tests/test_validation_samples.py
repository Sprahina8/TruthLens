import json
from pathlib import Path
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from academic_db import PLOS, Record, search_records
from discovery import query_terms
from match_validation import local_cases, run_ai_trial, summarize
from validation_samples import SAMPLES
from validation_search import EXCERPTS, probe, retrieval_summary


class PublicSampleTests(unittest.TestCase):
    def test_reuse_real_matchers(self):
        rows=local_cases()
        self.assertEqual(len(rows),30)
        self.assertEqual(len(summarize(rows)),5)
        for r in rows:
            if r["场景"] in ("直接复制","带出处的引文","独立对照"):
                self.assertTrue(r["符合检查条件"],r["主题"])
            if r["场景"]=="带出处的引文":
                self.assertEqual(r["确认后剩余命中"],0)
        self.assertTrue(any(r["场景"]=="英文改写" and r["原来源逐字命中"] and not r["原来源近似候选"] for r in rows))

    def test_plos_body_does_not_discard_or_duplicate_abstract(self):
        sample=SAMPLES[0]
        for body in ("This is a separate passage in the main text.",sample.original+"\nSome research methods."):
            payload={"response":{"docs":[{"id":sample.doi,"abstract":sample.original,"body":body}]}}
            with patch("academic_db.api_json",return_value=payload):
                record,=search_records(PLOS,"academic writing")
            self.assertEqual(record.full_text.count(sample.original),1)
            self.assertIn("research methods" if "methods" in body else "separate passage",record.full_text)

    def test_terms_and_doi_blind_retrieval(self):
        self.assertEqual(query_terms("关键词：人工智能；计算机视觉"),"人工智能 计算机视觉")
        self.assertIn("高铁枢纽",query_terms("高铁枢纽是引导城市空间发展的重要要素之一").split())
        self.assertNotIn("our",query_terms(SAMPLES[2].original).split())
        s=SAMPLES[0]
        r=Record("Crossref",s.doi,"AI","",s.original,s.doi)
        with patch("validation_search.search_records",return_value=[r]) as search:
            item=probe("Crossref",s.doi,s.original)
        self.assertNotIn(s.doi,search.call_args.args[1])
        self.assertEqual(item["hits"],item["total"])
        self.assertTrue(retrieval_summary([item])[0]["完整命中原句"])
        item["rank"]=5
        self.assertFalse(retrieval_summary([item])[0]["完整命中原句"])
        self.assertEqual(retrieval_summary([item])[0]["选入原文的库"],"结果不完整")

    def test_snapshot_has_rows_for_every_provider(self):
        path=Path(__file__).resolve().parents[1]/"assets"/"retrieval_check.json"
        snapshot=json.loads(path.read_text(encoding="utf8"))
        for key in ("baseline","rows"):
            self.assertEqual(len(snapshot[key]),3*len(EXCERPTS))
            self.assertTrue(all(r["有响应的库"]==3 for r in retrieval_summary(snapshot[key])))

    def test_ai_uses_no_labels_and_exposes_wrong_doi(self):
        sample=SAMPLES[0]
        cases=[dict(original=sample.translation,source=SAMPLES[1].doi,reason="测试")]
        with patch("match_validation.semantic_review",return_value=(cases,"测试")) as review:
            results,_=run_ai_trial(object())
        self.assertEqual(len(results),18)
        self.assertNotIn("10.1371",review.call_args.args[1])
        self.assertEqual(results[1]["结果"],"指向其他来源")

    def test_page_never_auto_sends_samples(self):
        with patch("validation_ui.OpenAI") as ai,patch("academic_db.fetch") as fetch:
            page=AppTest.from_string("from validation_ui import render_benchmark\nrender_benchmark()",default_timeout=30).run()
            self.assertFalse(page.exception)
            self.assertEqual([m.value for m in page.metric],["6 / 6","1 / 3"])
            page.selectbox[1].set_value("带出处的引文").run()
            self.assertFalse(page.exception)
            self.assertTrue(any("模拟确认后剩余 0 字" in m.value for m in page.markdown))
            ai.assert_not_called()
            fetch.assert_not_called()
