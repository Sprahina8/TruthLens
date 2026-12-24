import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import academic_db as db
import chinese_fulltext as ft
import research_archives as a
from build_chinese_journals import journal_item
from chinese_sources import LICENSE,article_url,issue_url
from discovery import FIELDS, discover_scope
from source_scope import candidate_groups

BODY="基于多历元恒星位置和自行测量数据，比较天体测量误差随观测年限变化的情况并讨论长期轨道模型在观测中的适用性。"
CXHTML="""<input name="title" value="恒星观测"><input name="csoaid" value="202512.00277">
<input name="version" value="2"><div><b>摘要: </b>"""+BODY+"""</div>DOI:10.12074/202512.00277V2"""


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        for mod,k,v in ((a,"CACHE",self.root/"archives.gz"),(ft,"ROOT",self.root),
                        (ft.journals,"INDEX",self.root/"empty")):
            p=patch.object(mod,k,v)
            p.start()
            self.addCleanup(p.stop)

    def test_chinaxiv_identifiers(self):
        for q in ["202512.00277","ChinaXiv:202512.00277V2","https://doi.org/10.12074/202512.00277v2",
                  "https://chinaxiv.org/abs/202512.00277"]:
            with patch.object(db,"fetch",return_value=CXHTML.encode()) as fetch:
                r,=db.search_records(a.CX,q)
                self.assertEqual(r.kind,"摘要")
                self.assertEqual(r.doi,"10.12074/202512.00277v2")
                self.assertEqual(r.abstract,BODY)
                self.assertEqual(fetch.call_args.args[1],"https://chinaxiv.org/abs/")
        self.assertIsNone(a.china_article(CXHTML,"202512.00277v1"))
        self.assertIsNone(a.china_article(CXHTML,"202512.00278"))
        with patch.object(db,"fetch",side_effect=AssertionError):
            for bad in ["https://example.com/abs/202512.00277","202513.01234","../abc"]:
                self.assertFalse(a.cx_id(bad))
                self.assertEqual(db.search_records(a.CX,bad),[])

    def test_offline_samples_are_matchable_and_keep_scope(self):
        target=self.root/"cxitems"
        target.mkdir()
        (target/"202512.00277.html").write_text(CXHTML,encoding="utf8")
        self.assertEqual(a.build(self.root,a.CACHE),1)
        with patch("socket.socket.connect",side_effect=AssertionError):
            r,=db.search_records(a.CX,"天体测量")
            self.assertEqual(r.identifier,"202512.00277v2")
            candidates,_=ft.candidates("关于观测的其他论证 ChinaXiv:202512.00277")
            self.assertEqual(candidates,[r])
            _,links,_,scope=discover_scope(BODY,local_only=True)
            self.assertIn(r.url,links.values())
            self.assertEqual(scope[0]["kind"],"摘要")

    def test_repository_handles_and_retraction(self):
        work={"id":"https://openalex.org/W123","title":"测量方法",
              "locations":[{"source":{"id":"https://openalex.org/S4406923049"},
                            "landing_page_url":"http://ir.lzu.edu.cn/handle/262010/100"}],
              "abstract_inverted_index":{BODY:[0,1]},"doi":"https://doi.org/10.1234/Abc"}
        r=a.university(work)
        self.assertEqual(r.url,"https://hdl.handle.net/262010/100")
        self.assertEqual(r.kind,"摘要")
        self.assertIsNone(a.university(dict(work,is_retracted=True)))
        self.assertIsNone(a.university(dict(work,abstract_inverted_index={BODY:[1]})))
        self.assertEqual(len(candidate_groups([r,db.Record("OpenAlex","W123","题名","",BODY,r.doi)])),1)
        work["locations"][0]["landing_page_url"]="https://example.org/download"
        self.assertIsNone(a.university(work))

    def test_ntu_selects_chinese_abstract(self):
        obj=dict(name="测量",handle="123456789/33",
                 metadata={"dc.description.abstract":[{"value":"English "*100},{"value":BODY}]})
        data={"_embedded":{"searchResult":{"_embedded":{"objects":[{"_embedded":{"indexableObject":obj}}]}}}}
        with patch.object(db,"api_json",return_value=data):
            rec,=db.search_records(a.NTU,"测量")
            self.assertEqual(rec.abstract,BODY)
            self.assertEqual(rec.kind,"摘要")
        for name in ("数学与物理","工程技术","计算机与信息工程"):
            for provider in (a.CX,a.CAMPUS,a.NTU):
                self.assertIn(provider,FIELDS[name][0])

    def test_engineering_attribution_and_license(self):
        url=article_url("eesp","14","134")
        page=self.root/"eesp-14-134.html"
        html="".join(f'<meta name="DC.{k}" content="{v}"/>' for k,v in [
            ("Rights",LICENSE), ("Title","测量模型"),("Source","工程科学与实践"),
            ("Identifier.URI",url),("Identifier.DOI","10.63221/eesp.v2i1.1-8"),("Creator.PersonalName","李华")])
        html+=f'<a href="{issue_url("eesp","14")}">卷期</a>'
        with patch("build_chinese_journals.read_pdf",return_value=["测量模型\n李华\n摘要\n"+BODY*35]):
            page.write_text(html,encoding="utf8")
            self.assertEqual(journal_item(page.with_suffix(".pdf"))["url"],url)
            page.write_text(html.replace("/by/","/by-nc/"),encoding="utf8")
            with self.assertRaisesRegex(ValueError,"license"):
                journal_item(page.with_suffix(".pdf"))
