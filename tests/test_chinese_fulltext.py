import gzip
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import chinese_journals
import chinese_fulltext as corpus
from academic_db import search_records
from build_chinese_fulltext import extract
from build_chinese_journals import journal_item, clean, law_items, merge_editions
from chinese_sources import article_url
from collections import Counter
from discovery import discover_scope
from project_store import overlap
from source_scope import scope_html

QUOTE = "同一课堂连续记录学习过程有助于解释各组反馈差异"
URL = "https://aclanthology.org/2024.ccl-1.88/"


def row(body, url=URL):
    return dict(title="课堂反馈分析",authors="Example, Author",volume="2024.ccl-1",
                url=url,license=corpus.LICENSE,body=body,
                sha256=hashlib.sha256(body.encode()).hexdigest())


class FullTextTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        for obj,key,path in [(corpus,"ROOT",root),(chinese_journals,"INDEX",root/"journals")]:
            mock=patch.object(obj,key,path)
            mock.start()
            self.addCleanup(mock.stop)
        self.body="结果与讨论"*350+QUOTE+"。结论。"
        self.write([row(self.body)])

    def write(self,rows):
        (corpus.ROOT/"sample.json.gz").write_bytes(gzip.compress(json.dumps(rows).encode()))

    def test_late_chapter_without_relevant_keywords(self):
        paper="关键词：遥感地理\n"+"正文。"*5000+"\n第五章\n"+QUOTE[:7]+"，"+QUOTE[7:]
        with patch("socket.socket.connect",side_effect=AssertionError) as connect:
            sources,links,notes,scope=discover_scope(paper,local_only=True)
            connect.assert_not_called()
        self.assertEqual(list(links.values()),[URL])
        self.assertEqual(scope[0]["kind"],"全文")
        self.assertIn("Example, Author",scope_html(scope,notes))
        match=overlap(paper,sources)
        self.assertEqual(match["hits"],len(QUOTE))
        self.assertEqual(match["ranking"][0]["hits"],len(QUOTE))
        self.assertGreater(match["items"][0][1],12000)
        self.assertIn("中文索引初筛",notes[0])

    def test_short_text_and_overlap_union(self):
        self.assertFalse(corpus.candidates(QUOTE[:12])[0])
        self.assertEqual(len(corpus.candidates(QUOTE[:13])[0]),1)
        self.write([row(self.body),row("不同开头"+self.body,URL.replace("88/","89/"))])
        recs,_=corpus.candidates(QUOTE)
        result=overlap(QUOTE,[(r.label,r.full_text) for r in recs])
        self.assertEqual(result["hits"],len(QUOTE))
        self.assertEqual(len(result["ranking"]),2)

    def test_every_exact_source_is_compared_not_just_the_top_16_or_32(self):
        fragments=[chr(0x5b00+i)*60 for i in range(40)]
        self.write([row(self.body+s,URL.replace("88/",f"{i}/")) for i,s in enumerate(fragments,1)])
        for deep in (False,True):
            for order in (fragments,fragments[::-1]):
                paper="\n".join(order)
                records,note=corpus.candidates(paper,deep=deep)
                self.assertEqual(len(records),40,note)
                result=overlap(paper,[(r.label,r.full_text) for r in records])
                self.assertEqual((result["hits"],result["total"]),(2400,2400))
                self.assertEqual(len(result["ranking"]),40)

    def test_prepared_index_cannot_mix_corpora(self):
        corpus.prepared([self.body],"test",save=True)
        keys=corpus.fingerprints(QUOTE)
        self.assertEqual(corpus.prepared([self.body],"test").top(keys,1)[1],1)
        self.assertEqual(corpus.prepared(["新的数据源"*100],"test").top(keys,1)[1],0)

    def test_cross_journal_ids_do_not_collide(self):
        items = []
        for key in ("gse","finance","jyyjx","zgfx"):
            link = article_url(key,"66","1234")
            items.append(dict(row(key+self.body,link),journal=key,volume="66",number="1234"))
        self.write(items+[dict(items[0],url=items[0]["url"]+"?wrong=1"),
                          dict(items[0],journal="unknown"),dict(items[0],license="")])
        self.assertEqual(corpus.inventory()[1],3)
        sources,links,notes,scope=discover_scope(QUOTE,local_only=True)
        self.assertEqual(set(links.values()),{r["url"] for r in items})
        self.assertEqual(overlap(QUOTE,sources)["hits"],len(QUOTE))
        for key in ("gse","finance","jyyjx","zgfx"):
            field,name=corpus.JOURNALS[key]
            for q in (field,name,f"{key}-66-1234"):
                self.assertEqual(corpus.search(q)[0].url,article_url(key,"66","1234"))
            self.assertIn(name,scope_html(scope,notes))

    def test_volume_article_boundaries_and_license(self):
        pages=["封面","CC BY 4.0","总目录\n法学文章.....1\n甲\n法理研究.....3\n乙\nAbstracts.....5","留白",
               "法学文章\n摘要\n"+self.body,"第一篇结尾","法理研究\n摘要\n"+self.body,"第二篇结尾","Abstracts"]
        with patch("build_chinese_journals.read_pdf",return_value=pages):
            first,second=list(law_items(None,"2024-1",Counter()))
            self.assertIn("第一篇结尾",first["body"])
            self.assertNotIn("第二篇结尾",first["body"])
            self.assertTrue(second["url"].endswith("#page=7"))
            pages[1]="CC BY-NC 4.0"
            with self.assertRaisesRegex(ValueError,"license"):
                list(law_items(None,"2024-1",Counter()))

    def test_journal_quality_and_licensing(self):
        text="课堂反馈分析\n摘要\n"+self.body+"\n教育与教法 · 高等教育和终身教育 第九期第 1 卷\n参考文献\n无关内容"
        body=clean([text],"课堂反馈分析")
        self.assertTrue(body.endswith("结论。"))
        with patch("build_chinese_journals.read_pdf",return_value=[text]):
            with self.assertRaisesRegex(ValueError,"license"):
                journal_item(corpus.ROOT/"finance-10-123.pdf")
        with self.assertRaisesRegex(ValueError,"short"):
            clean(["课堂反馈分析\n摘要\n"+QUOTE],"课堂反馈分析")
        with self.assertRaisesRegex(ValueError,"title"):
            clean([text],"另一研究")
        with self.assertRaisesRegex(ValueError,"empty"):
            clean([text,""],"课堂反馈分析")

    def test_editions_and_footnotes(self):
        first=dict(row("".join(f"研究编号{i}" for i in range(800))),number="10",doi="10.1234/a")
        second=dict(first,body=first["body"].replace("编号99","编号1001"),number="20",doi="10.1234/b")
        other=dict(first,body=self.body,number="30",doi="10.1234/c")
        combined=merge_editions([first,second,other])
        self.assertEqual(len(combined),2)
        self.assertEqual(combined[0]["editions"],[{"number":"20","doi":"10.1234/b"}])
        self.write(combined)
        self.assertEqual(corpus.search("10.1234/b")[0].doi,"10.1234/a")
        paper="课堂反馈分析\n摘要\n"+self.body+"\n[1] A. Author, Cambridge University Press, 2025.\n"
        cleaned=clean([paper,"第二页继续论证"],"课堂反馈分析",law=True)
        self.assertNotIn("Press",cleaned)
        self.assertIn("第二页继续论证",cleaned)

    def test_manual_and_corrupt(self):
        self.write([row(self.body),row(self.body,URL.replace("88/","89/")),
                    dict(row(self.body),license=""),dict(row(self.body),body="damaged")])
        records,bad=corpus.inventory()
        self.assertEqual((len(records),bad),(1,2))
        for q in ("2024.ccl-1.88","课堂反馈分析",QUOTE):
            item,=search_records(corpus.PROVIDER,q)
            self.assertEqual(item.full_text,self.body)
            self.assertEqual(item.url,URL)

    def test_reject_unlicensed_and_wrong_page(self):
        content="课堂反馈分析\n摘要\n"+self.body
        with self.assertRaisesRegex(ValueError,"license"):
            extract([content],"课堂反馈分析")
        licensed=content+"\nCreative Commons Attribution 4.0 International License"
        with self.assertRaisesRegex(ValueError,"title"):
            extract([licensed],"别的论文")
        with self.assertRaisesRegex(ValueError,"empty"):
            extract([licensed,""],"课堂反馈分析")
        self.assertIn(QUOTE,extract([licensed],"课堂反馈分析"))

    def test_multi_term_search_and_cross_file_aliases(self):
        item = dict(row(self.body), authors="张三", doi="10.1234/Study.23")
        alt = dict(row(self.body.replace("结果", "结\n果"), URL.replace("88/", "89/")),
                   authors="李四", title="另一题名", doi="10.1234/reprint")
        self.write([item])
        (corpus.ROOT/"z.json.gz").write_bytes(gzip.compress(json.dumps([alt]).encode()))
        self.assertEqual(len(corpus.inventory()[0]), 1)
        for q in ("ＤＯＩ：１０．１２３４／ＳＴＵＤＹ．２３", "李四 另一题名", "张三 课堂",
                  "https://dx.doi.org/10.1234%2Freprint?utm_source=a", "2024.ccl-1.89",
                  alt["url"] + "?utm_medium=link", "中国计算语言学大会 分析"):
            found, = corpus.search_rows(q, field="计算语言学", require_all=True)
            self.assertEqual(found["url"], URL)
        self.assertFalse(corpus.search_rows("张三 其他内容", require_all=True))
        self.assertFalse(corpus.search_rows("10.1234/unknown"))
        self.assertFalse(corpus.search_rows("李四", journal="环球社科评论"))
        self.assertIn(QUOTE, corpus.snippet(self.body, QUOTE))
        records, note = corpus.candidates("此处是没有任何逐字引用的原始正文。\n[1] DOI:10.1234/reprint。")
        self.assertEqual([r.url for r in records], [URL])
        self.assertIn("DOI 补选 1 篇", note)

    def test_new_journal_import_verifies_notice_and_extracts_doi(self):
        url = article_url("environment","99","1463")
        path = corpus.ROOT/"environment-99-1463.pdf"
        (corpus.ROOT/"environment-issue99.html").write_text(
            f'<div class="obj_article_summary"><a href="{url}">课堂反馈分析</a>'
            '<div class="authors">张三, 李四 (Author)</div></div>', encoding="utf8")
        page = "课堂反馈分析\nDOI: 10.62836/environment.v3i3.1463\n摘要\n" + self.body
        with patch("build_chinese_journals.read_pdf", return_value=[page, "CC BY 4.0 " + corpus.LICENSE]):
            sample = journal_item(path)
        self.assertEqual(sample["authors"],"张三, 李四")
        self.assertEqual(sample["doi"], "10.62836/environment.v3i3.1463")
        with patch("build_chinese_journals.read_pdf", return_value=[page,corpus.LICENSE.replace("/by/","/by-nc/")]):
            with self.assertRaisesRegex(ValueError, "license"):
                journal_item(path)

    def test_journal_front_matter_is_not_a_match_source(self):
        page = ("课堂反馈分析\n摘要:本研究探讨课堂反馈。\n关键词:课堂;反馈\n"
                "Feedback in the Classroom\nAbstract: Analysis of classroom feedback.\n"
                "通讯作者简介:甲某,研究方向为教育。\nKeywords: classroom; feedback\n"
                "1 引言\n" + self.body)
        text = clean([page], "课堂反馈分析")
        self.assertNotIn("作者简介", text)
        self.assertNotIn("Keywords", text)
        self.assertIn("关键词:课堂;反馈\n1 引言", text)
        self.assertIn(QUOTE, text)

    def test_library_local_search_save_and_reuse_without_network(self):
        from streamlit.testing.v1 import AppTest
        from library_center import add_saved_material, source_choices
        from source_scope import Materials
        self.write([dict(row(self.body), doi="10.1234/MyPaper")])
        with patch.dict(os.environ, LOCALAPPDATA=str(corpus.ROOT), OPENAI_API_KEY=""), \
                patch("academic_db.fetch", side_effect=AssertionError) as fetch:
            app = AppTest.from_string("from library_center import library_page\nlibrary_page()", default_timeout=20).run()
            app.text_input(key="local_query").set_value("https://doi.org/10.1234/mypaper").run()
            self.assertFalse(app.exception)
            self.assertTrue(any(QUOTE in block.value for block in app.text) or
                            any("结果与讨论" in block.value for block in app.text))
            for _ in range(2):
                app.button(key="save_local_paper").click().run()
                self.assertFalse(app.exception)
            (label, uid), = source_choices().items()
            scope = Materials()
            add_saved_material(scope, label, uid)
            self.assertEqual(scope.unpack()[0][0][1], self.body)
            self.assertIn("CC BY 4.0", scope.unpack()[3][0]["attribution"])
            fetch.assert_not_called()

