import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import chinese_journals as journal
from academic_db import search_records
from discovery import discover_scope
from local_semantic import conflicts, installed, local_review
from match_validation import run_local_checks
from validation_samples import SAMPLES

TEXT="采用分层抽样能够改善不同年龄段在问卷样本中的代表性。"
DOI="10.1234/example"
ISSUE=f'<div class="j-title-1"><a href="https://doi.org/{DOI}">调查方法</a></div><a class="j-doi" href="https://doi.org/{DOI}">论文</a><div class="j-abstract"><p>{TEXT*3}</p></div>'


class OfflineTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for ctx in (patch.dict(os.environ,LOCALAPPDATA=tmp.name,OPENAI_API_KEY=""),
                    patch.object(journal,"INDEX",Path(tmp.name)/"index")):
            ctx.start()
            self.addCleanup(ctx.stop)
        journal._load.cache_clear()
        self.addCleanup(journal._load.cache_clear)
        journal.index_issue("地理学报",2025,6,ISSUE)

    def test_index_filters_tracks_and_deduplicates(self):
        journal.index_issue("地理学报",2025,5,ISSUE)
        self.assertEqual(journal.coverage()[0]["去重摘要"],1)
        self.assertFalse(search_records(journal.PROVIDER,"天文学与星体"))
        item,=search_records(journal.PROVIDER,DOI)
        self.assertEqual(item.kind,"摘要")
        self.assertEqual(item.abstract,TEXT*3)
        self.assertIn("地理学报",item.title)
        with patch("academic_db.fetch",side_effect=AssertionError),patch("discovery.supplement") as supplement:
            matches,_,_,scope=discover_scope(TEXT,deep=True,extended=True,local_only=True)
            supplement.assert_not_called()
            self.assertEqual(len(matches),1)
            self.assertEqual(scope[0]["provider"],journal.PROVIDER)

    def test_old_issue_template_and_missing_neighbour(self):
        link='<a href="https://example.org/CN/10.1234/{}" class="biaoti">{}</a>'
        body='<div id="Abstract4" class="white_content zhaiyao"><p>'+TEXT*2+'</p></div>'
        html=link.format("no-text","无摘要论文")+link.format("B","<div>抽样方法探究</div>")+body
        self.assertEqual(journal.parse_issue(html),{"10.1234/b":("抽样方法探究",TEXT*2)})
        mismatch=link.format("wrong","不应读取下一篇")+"getElementById('Abstract3')"+body
        self.assertFalse(journal.parse_issue(mismatch))

    def test_local_doi_can_retrieve_an_abstract_without_a_literal_match(self):
        from chinese_fulltext import candidates
        found, note = candidates("与题名无关的独立表述。\n[1] https://dx.doi.org/10.1234/EXAMPLE。")
        self.assertIn(DOI, [r.doi for r in found])
        self.assertIn("补选 0 篇全文、1 条摘要", note)
        self.assertEqual(len(list(journal.search("ＤＯＩ：１０．１２３４／ＥＸＡＭＰＬＥ"))), 1)

    def test_filter_keeps_scoring_and_date_coverage(self):
        for n in (5,8):
            journal.index_issue("地理学报",2025,n,ISSUE.replace(DOI,DOI+str(n)))
        self.assertEqual(journal.coverage()[0]["收录年份与期号"],"2025 年 5–6、8 期")
        self.assertEqual(len(list(journal.search("抽样"))),3)
        self.assertEqual(len(list(journal.search("采用分层调查问卷"))),3)
        self.assertFalse(list(journal.search("分采用")))
        self.assertEqual(len(list(journal.search("https://doi.org/"+DOI))),1)

    def test_offline_form_blocks_all_network_calls(self):
        app=AppTest.from_string("from paper_ui import render_paper_check\nrender_paper_check()",default_timeout=40).run()
        app.selectbox(key="match_mode").set_value("自定义查重").run()
        app.text_area[0].set_value(TEXT)
        for key in ("paper_offline","paper_extended","paper_chapters","paper_verify","paper_ai"):
            app.checkbox(key=key).check()
        with patch("academic_db.fetch") as fetch,patch("check_options.audit_references") as cite,patch("check_options.OpenAI") as ai:
            next(b for b in app.button if b.label=="开始论文查重").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.metric[0].value,"100.00%")
            self.assertTrue(any("仅使用本机" in r.value for r in app.info))
            fetch.assert_not_called()
            cite.assert_not_called()
            ai.assert_not_called()

    def test_conflict_guards(self):
        self.assertTrue(conflicts("收入增加了31%","收入增加了23%"))
        self.assertTrue(conflicts("价格下降","prices increased"))
        self.assertTrue(conflicts("实验组下降，对照组不变","对照组下降，实验组不变"))
        self.assertTrue(conflicts("有三成学生","有七成学生"))
        self.assertFalse(conflicts("有三成学生","30% of students"))

    @unittest.skipUnless(installed(),"本机模型未安装")
    def test_model_is_offline_and_cross_language_is_optional(self):
        s=SAMPLES[0]
        with patch("socket.socket.connect",side_effect=AssertionError):
            refs=[("论文",s.original)]
            self.assertEqual(local_review(s.translation,refs,cross=False)[0],[])
            self.assertEqual(local_review(s.original,refs)[0],[])
            hit,=local_review(s.translation,refs)[0]
            self.assertEqual(hit["label"],"跨语言重合")
            self.assertEqual(hit["reference"],s.original)
            outcomes=run_local_checks()
            self.assertEqual(len(outcomes),36)
            self.assertFalse(any(row["结果"]=="误列为相似候选" for row in outcomes))

    @unittest.skipUnless(installed(),"本机模型未安装")
    def test_real_report_keeps_literal_percentage_independent(self):
        s=SAMPLES[0]
        app=AppTest.from_string("from paper_ui import render_paper_check\nrender_paper_check()",default_timeout=40).run()
        app.selectbox(key="match_mode").set_value("深度查重").run()
        app.text_area[0].set_value(s.translation)
        app.text_area[1].set_value(s.original)
        app.radio(key="paper_scope").set_value("只查指定资料")
        with patch("similarity_report.st.download_button") as export,patch("check_options.OpenAI") as ai:
            next(b for b in app.button if b.label=="开始论文查重").click().run()
            ai.assert_not_called()
            self.assertFalse(app.exception)
            self.assertEqual(app.metric[0].value,"0.00%")
            self.assertIn("本地 MiniLM · 跨语言重合",export.call_args.args[1].decode())
