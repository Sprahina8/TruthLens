"""Offline, synthetic tests. No API key, network, or user manuscripts."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import gzip
import json
import os
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from academic_db import search_records
from build_chinese_journals import journal_item, trim_bibliography
from chinese_sources import article_url, issue_url, LICENSE
import chinese_fulltext as papers
import chinese_journals as journals
from discovery import discover_scope
from library_center import source_choices, fetch_source
from openalex_zh import build, convert, read, FILENAME, reconstruct
from project_store import overlap

TEXT = ("采用分层抽样方法收集三个地区的课堂观察数据，并对教学活动建立统一的评价标准。"
        "为比较不同教学方式的实施效果，研究人员在学期结束时对同一批学生进行了跟踪调查，"
        "对调查问卷进行了独立复核，结果显示课后讨论时间存在明显差异。")
DOI = "10.1234/oa.paper"
TITLE = "区域课堂互动方式差异研究"
WORK = {
    "id":"https://openalex.org/W123", "doi":"https://doi.org/"+DOI, "title":TITLE,
    "language":"zh", "is_retracted":False, "publication_year":2025,
    "primary_location":{"license":"cc-by", "version":"publishedVersion", "is_oa":True,
                        "source":{"type":"journal","id":"https://openalex.org/S42","display_name":"测试学刊"}},
    "abstract_inverted_index":{TEXT:[0]}, "authorships":[{"raw_author_name":"甲某"}]
}


class OpenAlexTests(unittest.TestCase):
    def setUp(self):
        ctx = ExitStack()
        self.addCleanup(ctx.close)
        self.root = Path(ctx.enter_context(TemporaryDirectory()))
        ctx.enter_context(patch.dict(os.environ, LOCALAPPDATA=str(self.root), OPENAI_API_KEY=""))
        ctx.enter_context(patch.object(papers,"ROOT",self.root/"papers"))
        ctx.enter_context(patch.object(journals,"INDEX",self.root/"journals"))
        self.index = journals.INDEX/FILENAME

    def ingest(self, *items):
        page = {"results": list(items)}
        (self.root/"000.gz").write_bytes(gzip.compress(json.dumps(page).encode()))
        build(self.root, journals.INDEX)

    def test_terms_and_language(self):
        self.assertEqual(reconstruct({"word":[0,2],"other":[1]}),"word other word")
        for invalid in ({"one":[1]}, {"one":[0],"two":[0]}, {"one":[0,2]}):
            with self.assertRaises(ValueError):
                reconstruct(invalid)
        for fields in ({"is_retracted":True}, {"language":"en"}, {"authorships":[]},
                       {"abstract_inverted_index":{"English text only "*20:[0]}},
                       {"doi":"10.1234/missing("}, {"publication_year":3001}):
            with self.assertRaises(ValueError):
                convert(dict(WORK, **fields))
        for change in ({"license":"cc-by-nc"}, {"is_oa":False}, {"version":"submittedVersion"}):
            with self.assertRaises(ValueError):
                convert(dict(WORK,primary_location=dict(WORK["primary_location"], **change)))

    def test_keyword_bitmap_repeats_and_byte_boundaries(self):
        records = {f"10.1234/item{i}": ("样例", 2025, 1, "共同题名", "课堂课堂" + chr(0x6000+i)+"教案") for i in range(25)}
        with patch.object(journals, "_load", return_value=(records, {})):
            self.assertEqual(len(list(journals.search("课堂",limit=30))),25)
            for i in (0, 7, 8, 15, 16, 24):
                hit, = journals.search(chr(0x6000+i)+"教")
                self.assertEqual(hit[0],f"10.1234/item{i}")
            self.assertFalse(list(journals.search("以外的其他内容")))

    def test_inline_bibliography_requires_evidence(self):
        main = TEXT*5 + "请参见参考文献[11]的附表。"
        self.assertEqual(trim_bibliography(main), main)
        self.assertEqual(trim_bibliography(main+" 参考文献:\n[1] 引用文章"),main)
        self.assertEqual(trim_bibliography(main+"\n[1] 文献[J]. [2] 图书[M]. [3] 论文[D]."), main)

    def test_merges_doi_and_body_and_prevents_duplicate_issue_counts(self):
        self.ingest(WORK, dict(WORK,doi=DOI.upper()), dict(WORK,doi=DOI+"a"))
        self.assertEqual(len(list(read(self.index))),2)
        rows, counts = journals.inventory()
        self.assertEqual(len(rows),1)
        self.assertEqual(counts["测试学刊"],0)
        self.assertEqual(journals.coverage()[0]["OpenAlex 补充"],1)
        self.assertEqual(list(journals.search("",journal_name="测试学刊"))[0][0], DOI)
        self.assertFalse(list(journals.search(DOI,journal_name="其他刊物")))
        native = ["地理学报",2025,1,{DOI:[TITLE, TEXT]}]
        (journals.INDEX/"native.json.gz").write_bytes(gzip.compress(json.dumps(native).encode()))
        journals._load.cache_clear()
        self.assertEqual(journals.inventory()[0][DOI][:3], ("地理学报",2025,1))
        self.assertEqual(len(journals.inventory()[0]),1)

    def test_invalid_digest_skipped_and_previous_file_survives_empty_import(self):
        self.ingest(WORK)
        with self.assertRaises(ValueError):
            self.ingest(dict(WORK, is_retracted=True))
        self.assertEqual(len(list(read(self.index))),1)
        row = convert(WORK)
        row["abstract"] += "篡改"
        self.index.write_bytes(gzip.compress(json.dumps([row]).encode()))
        self.assertFalse(list(read(self.index)))
        self.index.write_bytes(b'broken')
        self.assertFalse(list(read(self.index)))

    def test_offline_search_and_evidence(self):
        self.ingest(WORK)
        with patch("socket.socket.connect", side_effect=AssertionError) as connect:
            item, = search_records(journals.PROVIDER,"甲某")
            self.assertIn("OpenAlex",item.title)
            self.assertNotIn("第 0 期",item.title)
            self.assertEqual(item.kind,"摘要")
            quote=TEXT[27:77]
            found, links, _, scope = discover_scope(quote,local_only=True)
            self.assertEqual(len(found),1)
            result = overlap(quote,found)
            self.assertEqual(result["total"],sum(c.isalnum() for c in quote))
            self.assertEqual(result["hits"],result["total"])
            self.assertEqual(scope[0]["kind"],"摘要")
            self.assertEqual(list(links.values()),["https://doi.org/"+DOI])
            from validation_search import journal_trial
            sample, = [r for r in journal_trial() if r["批次"]=="OpenAlex 抽样"]
            self.assertTrue(sample["前四条找回并完整命中"])
            connect.assert_not_called()

    def test_local_library_abstract_and_full_text_choice(self):
        self.ingest(WORK)
        page = AppTest.from_string("from library_center import library_page\nlibrary_page()", default_timeout=25)
        page.run()
        page.text_input(key="abstract_query").set_value(DOI).run()
        self.assertFalse(page.exception)
        page.button(key="save_abstract").click().run()
        self.assertFalse(page.exception)
        self.assertEqual(fetch_source(next(iter(source_choices().values())))["kind"],"摘要")
        with patch("chinese_fulltext.search") as lookup:
            from academic_db import Record
            lookup.return_value=[Record(papers.PROVIDER,"paper",TITLE,"https://doi.org/"+DOI,
                                        full_text=TEXT*20,doi=DOI,attribution="甲某")]
            page.run()
            page.button(key="save_abstract").click().run()
            self.assertFalse(page.exception)
            self.assertEqual({fetch_source(uid)["kind"] for uid in source_choices().values()}, {"全文","摘要"})

    def test_new_publisher_checks_article_author_and_issue(self):
        url=article_url("rwsk","20","423")
        self.assertEqual(url,"https://wisvora.org/index.php/rwsk/article/view/423")
        html = "".join(f'<meta name="DC.{k}" content="{v}"/>' for k,v in [
            ("Rights",LICENSE), ("Title",TITLE), ("Source","人文与社会科学学刊"),
            ("Identifier.URI",url), ("Identifier.DOI","10.70693/rwsk.v2i4.423"), ("Creator.PersonalName","甲某")])
        pdf=self.root/"rwsk-20-423.pdf"
        xml=pdf.with_suffix(".html")
        xml.write_text(html, encoding="utf8")
        page=TITLE+"\n甲某\n摘要:"+TEXT*20
        with patch("build_chinese_journals.read_pdf",return_value=[page]):
            with self.assertRaisesRegex(ValueError,"metadata"):
                journal_item(pdf)
            xml.write_text(html+f'<a href="{issue_url("rwsk","20")}">目录</a>', encoding="utf8")
            self.assertEqual(journal_item(pdf)["title"],TITLE)
        with patch("build_chinese_journals.read_pdf",return_value=[page.replace("甲某","乙某")]):
            with self.assertRaisesRegex(ValueError,"metadata"):
                journal_item(pdf)
