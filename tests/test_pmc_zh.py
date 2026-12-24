from pathlib import Path
import gzip
import json
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

import build_pmc_zh as pmc
import chinese_fulltext as full
from chinese_sources import LICENSE, LICENSE_3, article_url, valid_source
from build_chinese_journals import clean, verified_name
from source_scope import scope_html


def article():
    return ET.fromstring(f"""<article xml:lang="zh" article-type="research-article">
    <front><journal-meta><journal-id journal-id-type="pmc-domain">cjlc</journal-id>
    <journal-id journal-id-type="nlm-ta">Zhongguo Fei Ai Za Zhi</journal-id></journal-meta>
    <article-meta><article-id pub-id-type="pmcid">PMC12345</article-id>
    <article-id pub-id-type="doi">10.1234/ABCDE</article-id>
    <title-group><article-title>样本分析与<italic>记录</italic></article-title></title-group>
    <contrib-group><contrib contrib-type="author"><name-alternatives>
    <name><surname>Li</surname><given-names>Hua</given-names></name>
    <name><surname>李</surname><given-names>华</given-names></name></name-alternatives></contrib>
    <contrib contrib-type="author"><collab-alternatives><collab>研究组</collab>
    </collab-alternatives></contrib></contrib-group>
    <pub-date pub-type="ppub"><year>2020</year></pub-date>
    <permissions><license><license_ref>{LICENSE_3}</license_ref></license></permissions>
    <abstract><p>单独摘要</p></abstract></article-meta></front>
    <body><sec><title>分析</title><p>{'统计结果和模型评估数据。'*150}</p><p>这里是<bold>保留</bold>的文字</p>
    <table-wrap><table><tr><td>样本总数</td><td>125</td></tr></table></table-wrap>
    <fn-group><fn><p>脚注</p></fn></fn-group></sec></body>
    <back><ref-list><ref>文末书目</ref></ref-list></back></article>""")


class PMCImportTests(unittest.TestCase):
    def test_review_and_case_report_require_the_same_body_and_license(self):
        for kind in ("systematic-review ", "case-report"):
            a=article()
            a.set("article-type",kind)
            self.assertTrue(valid_source(pmc.parse_article(a)))
            a.find(".//license_ref").text=LICENSE.replace("/by/","/by-nc/")
            with self.assertRaisesRegex(ValueError,"license"):
                pmc.parse_article(a)
        a=article()
        a.set("article-type","correction")
        with self.assertRaises(ValueError):
            pmc.parse_article(a)

    def test_extract(self):
        row = pmc.parse_article(article())
        self.assertEqual(row["authors"], "李华、研究组")
        self.assertEqual(row["title"], "样本分析与记录")
        self.assertEqual(row["doi"], "10.1234/abcde")
        self.assertIn("这里是保留的文字", row["body"])
        self.assertIn("样本总数 125", row["body"])
        self.assertNotRegex(row["body"], "文末书目|脚注|单独摘要")
        self.assertTrue(valid_source(row))
        self.assertFalse(valid_source(dict(row, url="https://example.com/PMC12345/")))
        self.assertIn("CC BY 3.0", full.record(row).attribution)
        self.assertIn("XML", full.record(row).attribution)
        report = scope_html([dict(title=row["title"],url=row["url"],provider=full.PROVIDER,
                                  kind="全文",attribution=full.record(row).attribution)], [])
        self.assertIn(LICENSE_3, report)
        self.assertNotIn(LICENSE, report)

    def test_ojs_name_order_and_bracketed_references(self):
        self.assertEqual(verified_name("小明 王", "研究题名王小明"), "王小明")
        self.assertEqual(verified_name("小明 王", "研究题名"), "小明 王")
        body = "文献整理方法\n摘要:数据集\n" + "测试正文"*400
        self.assertEqual(clean([body+"\n【参考文献】\n[1] 文献"], "文献整理方法"),
                         body.split("\n",1)[1])

    def test_deny_unknown_or_conflicting_license(self):
        for bad in ("", LICENSE.replace("/by/", "/by-nc/"), "https://example.org/licenses/by/4.0/"):
            a = article()
            a.find(".//license_ref").text = bad
            with self.assertRaisesRegex(ValueError, "license"):
                pmc.parse_article(a)
        a = article()
        ET.SubElement(a.find(".//license"), "license_ref").text = LICENSE
        with self.assertRaisesRegex(ValueError, "license"):
            pmc.parse_article(a)
        self.assertFalse(valid_source(dict(pmc.parse_article(article()), journal="jyxb",
                                          url=article_url("jyxb", "2020", "12345"))))

    def test_reject_non_body_or_wrong_source(self):
        for path in ("body", "front/article-meta/contrib-group", "front/article-meta/permissions"):
            a = article()
            a.find(path).clear()
            with self.assertRaises(ValueError):
                pmc.parse_article(a)
        a = article()
        a.set("article-type", "retraction")
        with self.assertRaises(ValueError):
            pmc.parse_article(a)
        a = article()
        a.find("front/journal-meta/journal-id").text = "unregistered"
        with self.assertRaises(ValueError):
            pmc.parse_article(a)

    def test_local_search_and_deduplication(self):
        row = pmc.parse_article(article())
        another = dict(row, number="12346", url=article_url("cjlc", "2020", "12346"))
        with TemporaryDirectory() as d, patch.object(full, "ROOT", Path(d)):
            (Path(d)/"paper.json.gz").write_bytes(gzip.compress(json.dumps([row,another]).encode()))
            self.assertEqual(len(full.inventory()[0]), 1)
            for q in ("pmc12345", "PMC12346", row["doi"], row["url"], "中国肺癌杂志 李华"):
                self.assertEqual(full.search(q)[0].full_text, row["body"])
            with patch.object(full,"_abstracts",return_value=([],full.TextIndex([]))):
                hits, _ = full.candidates("这是不同的正文，参考文献标为 PMC12345 及 10.1234/abcde。")
                self.assertEqual([r.url for r in hits], [row["url"]])
                self.assertFalse(full.candidates("这是一段新的内容，字符串 fakePMC12345 不属于标识符。")[0])

    def test_catalog_checks_body_and_recovers_from_damage(self):
        row = pmc.parse_article(article())
        with TemporaryDirectory() as d, patch.object(full, "ROOT", Path(d)):
            path = Path(d)/"text.json.gz"
            path.write_bytes(gzip.compress(json.dumps([row]).encode()))
            full.save_catalog(full.inventory()[0])
            full._load.cache_clear()
            self.assertIn("_compact", full.inventory()[0][0])
            row["body"] += "新版本的文字"
            row["sha256"] = pmc.sha256(row["body"].encode()).hexdigest()
            path.write_bytes(gzip.compress(json.dumps([row]).encode()))
            self.assertEqual(full.search("新版本的文字")[0].url, row["url"])
            (Path(d)/"catalog-v1.gz").write_bytes(b"damaged")
            self.assertEqual(full._read_catalog(), {})

    def test_download_is_resumable_and_validates_ids(self):
        xml = b"<pmc-articleset>"+ET.tostring(article())+b"</pmc-articleset>"
        with TemporaryDirectory() as d, patch.object(pmc, "request", return_value=xml) as req:
            root=Path(d)
            (root/"ids.txt").write_text("12345")
            pmc.fetch(root)
            pmc.fetch(root)
            self.assertEqual(req.call_count, 1)
        with TemporaryDirectory() as d, patch.object(pmc, "request", return_value=xml):
            (Path(d)/"ids.txt").write_text("87654")
            with self.assertRaisesRegex(ValueError, "incomplete"):
                pmc.fetch(Path(d))
            self.assertFalse(list(Path(d).glob("*.gz")))
