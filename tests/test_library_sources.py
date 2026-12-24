import unittest
from unittest.mock import patch
from streamlit.testing.v1 import AppTest

from academic_db import (
    BANK, CAMBRIDGE, DATAVERSE, ENCYCLOPEDIA, FEDERAL_REGISTER, LIBRARY, OPENAIRE,
    PLOS, TEXTBOOKS, ZENODO, Record, search_records,
)
from discovery import FIELDS, discover_scope, material_text
from paper_match import compare_passages
from source_scope import Materials, scope_html, scope_summary


TEXT = "高等教育的发展影响着社会公共资源的配置方式。"


class LibrarySourcesTest(unittest.TestCase):
    def test_new_catalogues_supply_comparable_text_and_merge_across_dois(self):
        doi = "10.1371/journal.pone.0217850"
        with patch("academic_db.api_json", side_effect=[
            {"results": [
                {"id": "doi_dedup___::123", "mainTitle": "研究文献", "descriptions": [TEXT],
                 "pids": [{"scheme": "doi", "value": doi}]},
                {"id": "missing", "mainTitle": "只有题录", "descriptions": []},
            ]},
            {"hits": {"hits": [{"id": 19, "metadata": {
                "title": "会议论文", "description": f"<p>{TEXT}</p>", "doi": "10.5281/zenodo.19",
            }}]}},
            {"response": {"docs": [{"id": doi, "title_display": "跨学科期刊论文", "body": TEXT * 2}]}},
        ]):
            catalogue, = search_records(OPENAIRE, "higher education")
            deposit, = search_records(ZENODO, "higher education")
            journal, = search_records(PLOS, "higher education")
        self.assertEqual(catalogue.kind, "摘要或简介")
        self.assertEqual(material_text(deposit), TEXT)
        self.assertEqual(journal.kind, "期刊正文")
        batch = Materials()
        for record in (catalogue, deposit, journal):
            batch.add_record(record, material_text(record))
        sources, _, _, coverage = batch.unpack()
        self.assertNotIn(catalogue.label, dict(sources))
        self.assertEqual(dict(sources)[journal.label], TEXT * 2)
        self.assertIn("期刊正文 1 份 · 摘要或简介 1 份", scope_summary(coverage))

    def test_federal_register_reads_the_public_body_only_for_selected_records(self):
        site = "https://www.federalregister.gov"
        path = "/documents/full_text/text/2025/09/15/2025-17783.txt"
        item = {"document_number": "2025-17783", "title": "公共政策公告",
                "html_url": site + "/documents/2025/09/15/2025-17783/notice", "raw_text_url": site + path}
        with patch("academic_db.api_json", return_value={"results": [
            item, {**item, "raw_text_url": "https://example.org" + path},
        ]}), patch("academic_db.fetch", return_value=f"<html><title>题录</title><pre>{TEXT}</pre></html>".encode()) as fetch:
            public_doc, = search_records(FEDERAL_REGISTER, "education policy")
            fetch.assert_not_called()
            self.assertEqual(material_text(public_doc), TEXT)
            fetch.assert_called_once_with(path, site, FEDERAL_REGISTER)
        self.assertIn(FEDERAL_REGISTER, FIELDS["法学"][0])
        self.assertEqual(public_doc.kind, "政府公报正文")

    def test_thesis_repository_requires_a_real_abstract_and_thesis_type(self):
        def hit(number, item_type, abstract):
            return {"_embedded":{"indexableObject":{
                "handle":f"1810/{number}", "name":f"Item {number}",
                "metadata":{"dc.type":[{"value":item_type}],
                            "dc.description.abstract":[{"value":abstract}],
                            "dc.identifier.doi":[{"value":"10.2/thesis"}]},
            }}}

        results = {"_embedded":{"searchResult":{"_embedded":{"objects":[
            hit(1,"Thesis",TEXT), hit(2,"Thesis",""), hit(3,"Article",TEXT),
        ]}}}}
        with patch("academic_db.api_json",return_value=results) as api:
            records = search_records(CAMBRIDGE,"education")
            self.assertEqual(api.call_args.args[1]["f.itemtype"],"Thesis,equals")
        self.assertEqual([r.identifier for r in records],["1810/1"])
        batch = Materials()
        batch.add_record(records[0],material_text(records[0]))
        textbook = Record(TEXTBOOKS,"5","教学读本","https://zh.wikibooks.org/?curid=5")
        batch.add_record(textbook,TEXT)
        _,_,_,scope = batch.unpack()
        self.assertIn("学位论文摘要 1 份",scope_summary(scope))
        self.assertIn("教材正文节选 1 份",scope_summary(scope))
        self.assertIn("全文 0 篇",scope_summary(scope))

    def test_manual_library_selection_reaches_report_and_download(self):
        record = Record(LIBRARY,"7","教育文献","https://zh.wikisource.org/?curid=7")
        app = AppTest.from_string("from paper_ui import render_paper_check\nrender_paper_check()",default_timeout=15).run()
        app.multiselect[0].set_value([LIBRARY])
        next(t for t in app.text_input if t.label=="论文题名或关键词").set_value("教育")
        with patch("paper_ui.search_records", return_value=[record]) as search:
            next(b for b in app.button if b.label=="检索文献").click().run()
            search.assert_called_once_with(LIBRARY,"教育")
        next(t for t in app.text_area if t.label=="待查论文").set_value(TEXT)
        app.multiselect(key="academic_selection").set_value([record.label])
        app.radio(key="paper_scope").set_value("只查指定资料")
        with patch("discovery.wiki_excerpt",return_value=TEXT), patch("similarity_report.st.download_button") as export:
            next(b for b in app.button if b.label=="开始论文查重").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.metric[0].value,"100.00%")
        self.assertIn("文库原文节选 1 份",export.call_args.args[1].decode())
        self.assertIn(record.url,export.call_args.args[1].decode())

    def test_cross_library_selection_explains_merged_results(self):
        app = AppTest.from_string("from paper_ui import academic_search\nacademic_search()",default_timeout=15).run()
        app.multiselect[0].set_value(["Crossref", "DataCite"])
        app.text_input[0].set_value("教育")
        with patch("paper_ui.search_records", side_effect=lambda db, q:
                   [Record(db, "10.1234/X", "教育", "https://doi.org/10.1234/X", TEXT)]):
            app.button[0].click().run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.session_state.academic_records), 1)
        self.assertEqual(set(app.dataframe[0].value["来源"]), {"Crossref", "DataCite"})

    def test_wiki_search_preserves_rank_and_reads_an_excerpt_on_demand(self):
        pages = [{"pageid":8,"title":"教育史","index":2},
                 {"pageid":7,"title":"教育","index":1},
                 {"pageid":6,"title":"消歧义","pageprops":{"disambiguation":""},"index":0}]
        with patch("academic_db.api_json", side_effect=[
            {"query":{"pages":pages}},
            {"query":{"pages":[{"pageid":7,"extract":TEXT}]}},
        ]) as api:
            candidates = search_records(LIBRARY,"教育")
            self.assertEqual([r.identifier for r in candidates],["7","8"])
            self.assertEqual(api.call_count,1)
            self.assertEqual(material_text(candidates[0]),TEXT)
            self.assertEqual(api.call_args.args[1]["pageids"],"7")
        batch = Materials()
        batch.add_record(candidates[0],TEXT)
        encyclopaedia = Record(ENCYCLOPEDIA,"7","教育","https://zh.wikipedia.org/?curid=7")
        batch.add_record(encyclopaedia,TEXT)
        with self.assertRaises(ValueError):
            batch.add_record(candidates[1],"")
        sources, links,notes,coverage = batch.unpack()
        hits,total,_ = compare_passages(TEXT,sources)
        self.assertEqual(hits,total)
        self.assertIn("全文 0 篇",scope_summary(coverage))
        self.assertIn("百科条目节选 1 份",scope_summary(coverage))
        self.assertIn(links[candidates[0].label],scope_html(coverage,notes))

    def test_indexed_abstract_reconstruction_and_cross_catalogue_doi(self):
        words = TEXT.split("影响")
        with patch("academic_db.api_json",return_value={"results":[{
                "id":"https://openalex.org/W12","title":"中文论文","doi":"https://doi.org/10.2/example",
                "abstract_inverted_index":{words[1]:[2],words[0]:[0],"影响":[1]}},
                {"id":"https://openalex.org/W13","title":"只有题录","abstract_inverted_index":None}]}) as api:
            works = search_records("OpenAlex","高等教育")
        self.assertEqual(api.call_args.args[1]["filter"],"has_abstract:true,language:zh")
        self.assertEqual(len(works),1)
        self.assertEqual(works[0].abstract.replace(" ",""),TEXT)
        batch = Materials()
        for record in (works[0],Record("DOAJ","abc","同一篇论文","",TEXT,"10.2/Example")):
            batch.add_record(record,record.abstract)
        self.assertEqual(len(batch.unpack()[0]),1)

    def test_chinese_search_fallback_and_dataset_coverage(self):
        with patch("academic_db.api_json",return_value={"results":[]}) as api:
            self.assertEqual(search_records("OpenAlex","社会调查"),[])
        self.assertEqual([call.args[1]["filter"] for call in api.call_args_list],
                         ["has_abstract:true,language:zh","has_abstract:true"])
        with patch("academic_db.api_json",return_value={"data":{"items":[
            {"global_id":"doi:10.7910/DVN/HK123","name":"Survey","description":f"<p>{TEXT}</p>"},
            {"global_id":"doi:10.7910/DVN/NO_TEXT","name":"Empty","description":""},
        ]}}) as api:
            dataset, = search_records(DATAVERSE,"China survey")
        self.assertEqual(api.call_args.args[1]["q"],'("China survey")^4 OR ("China" AND "survey")')
        self.assertEqual(dataset.abstract,TEXT)
        registry_record = Record("DataCite",dataset.doi,"Survey","",TEXT,dataset.doi.lower())
        batch = Materials()
        batch.add_record(registry_record,TEXT)
        batch.add_record(dataset,dataset.abstract)
        sources,links,notes,coverage = batch.unpack()
        self.assertEqual(len(sources),1)
        self.assertEqual(scope_summary(coverage),"摘要 0 篇 · 全文 0 篇 · 数据集说明 1 份")
        self.assertIn(f"<tr><td>{DATAVERSE}</td><td>数据集说明</td><td>1</td></tr>",scope_html(coverage,notes))
        self.assertEqual(links[dataset.label],"https://doi.org/10.7910/DVN/HK123")

    def test_bank_and_subject_routing(self):
        with patch("academic_db.api_json",return_value={"documents":{
               "1":{"id":"5","display_title":"教育支出","abstracts":{"cdata!":TEXT},
                    "url":"http://documents.worldbank.org/curated/en/123"},
               "2":{"id":"8","display_title":"题录","abstracts":{},"url":"https://documents.worldbank.org/curated/en/456"},
               "facets":{}}}):
            rows = search_records(BANK,"education")
        self.assertEqual([r.kind for r in rows],["报告摘要"])
        self.assertTrue(rows[0].url.startswith("https://"))
        self.assertIn("ERIC",FIELDS["教育学"][0])
        self.assertIn(BANK,FIELDS["经济与管理"][0])
        with patch("discovery.search_records",return_value=[]) as find:
            discover_scope("关键词：高等教育\nKeywords: higher education","教育学")
        self.assertIn((LIBRARY,"高等教育"),[c.args for c in find.call_args_list])
        self.assertIn(("ERIC","higher education"),[c.args for c in find.call_args_list])
