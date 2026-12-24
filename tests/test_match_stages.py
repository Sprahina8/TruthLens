import os
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch, Mock

from streamlit.testing.v1 import AppTest

from academic_db import Record
from citation_audit import audit_references, lookup
from discovery import discover_scope
from library_center import add_saved_material, add_source, fetch_source, source_choices, save_snapshot
from source_scope import Materials
from paper_match import compare_passages
from paper_sections import body_stats, chapter_queries, internal_matches
from project_store import database
from report_evidence import highlight, paint
from semantic_review import semantic_review, assess

TEXT="通过即时反馈可以帮助学生识别错误并调整学习策略"
OTHER="独立测量各个阶段的实际变化有助于排除干扰因素"
FORM="from paper_ui import render_paper_check\nrender_paper_check()"


def decisions(*items):
    return NS(status="completed",output_parsed=NS(items=list(items)))


class MatchStages(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,LOCALAPPDATA=tmp.name,OPENAI_API_KEY="")
        env.start()
        self.addCleanup(env.stop)

    def test_body_exclusions_and_internal_offsets(self):
        paper="目录\n第一章 …… 1\n致谢 …… 8\n摘要\n"+TEXT+"\n参考文献\n[1] "+OTHER+"\n致谢\n"+TEXT
        sources=[("研究",TEXT),("摘要",OTHER)]
        _,mask,_=compare_passages(paper,sources,detailed=True)
        body=body_stats(paper,sources,mask)
        self.assertEqual((body["hits"],body["total"]),(len(TEXT),len(TEXT)+2))
        self.assertEqual(internal_matches(paper),(0,[]))
        hits,samples=internal_matches(paper,include_tail=True)
        self.assertEqual(hits,len(TEXT))
        self.assertEqual(samples[0][:2],(paper.index(TEXT),paper.rindex(TEXT)))
        self.assertEqual(body_stats(paper,sources,mask,include_tail=True)["hits"],len(TEXT)*2)

    def test_match_must_not_cross_reference_boundary(self):
        paper="较短正文片段\n参考文献\n非常长的书目记录可以生成连续匹配"
        sources=[("文献",paper)]
        _,mask,_=compare_passages(paper,sources,detailed=True)
        self.assertGreater(sum(mask),0)
        self.assertEqual(body_stats(paper,sources,mask)["hits"],0)

    def test_rank_retrieves_late_candidate_and_chapters(self):
        records=[Record("Crossref",str(i),"无关材料","",OTHER+str(i)) for i in range(6)]
        records.append(Record("Crossref","7","反馈","",TEXT))
        with patch.dict("discovery.FIELDS",{"测试":(("Crossref",),"")}),patch(
                "discovery.search_records",return_value=records):
            sources,_,_,_=discover_scope(TEXT,"测试")
        self.assertEqual(len(sources),4)
        self.assertEqual(sources[0][1],TEXT)
        queries=chapter_queries("第一章\n"+TEXT+"\n第二章\n"+OTHER+"\n参考文献\n不应作为章节关键词的内容")
        self.assertEqual(len(queries),2)
        self.assertIn(OTHER[:8],queries[1])

    def test_translation_evidence_is_grounded_and_optional(self):
        client=Mock()
        reference="Feedback helps students recognise mistakes and adjust learning strategies."
        client.embeddings.create.return_value=NS(data=[NS(index=i,embedding=[1,0]) for i in (1,0)])
        result=NS(index=0,label="跨语言重合",quote="recognise mistakes",reason="含义接近")
        client.responses.parse.return_value=decisions(result)
        rows,_=semantic_review(client,TEXT,[("文章",reference)])
        self.assertEqual(rows[0]["label"],"跨语言重合")
        self.assertFalse(client.responses.parse.call_args.kwargs["store"])
        self.assertEqual(semantic_review(client,TEXT,[("文章",reference)],cross=False)[0],[])
        result.quote="invented evidence"
        self.assertEqual(assess(client,[(TEXT,reference)]),{})

    def test_bibliography_and_claims(self):
        client=Mock()
        doi="10.1234/abc"
        record=dict(title=["课堂即时反馈的影响"],DOI=doi,issued={"date-parts":[[2023]]},
                    author=[{"family":"王"}],abstract=TEXT)
        client.responses.parse.return_value=decisions(NS(index=0,label="支持",quote=TEXT[:10],reason="一致"))
        paper=TEXT+"[1,2]。\n参考文献\n[1] https://doi.org/"+doi
        with patch("citation_audit.api_json",return_value={"message":{"items":[record]}}):
            items,_=audit_references(paper,client)
            self.assertEqual(items[0]["status"],"缺少对应的文末编号")
            self.assertEqual(items[1]["support"],"支持")
            self.assertEqual(items[1]["evidence"],TEXT[:10])
            self.assertIn("年份不同",lookup("陈. 数据采集的过程. 2022. "+doi)["status"])
        with patch("citation_audit.api_json",side_effect=OSError) as api:
            items,_=audit_references("参考文献\n"+"\n".join(f"[{i}] {TEXT}" for i in range(10)))
            self.assertEqual(len(items),8)
            self.assertEqual(api.call_count,2)
            self.assertIn("暂停",items[-1]["status"])

    def test_export_escapes_user_text_and_prioritizes_quotes(self):
        paper="<script>危险</script>"
        mask=bytearray(len(paper))
        mask[8]=1
        colors=paint(paper,mask,{"semantic":[dict(start=8,original="危险",label="跨语言重合")]},
                     [],[NS(start=8,stop=9)],{0})
        self.assertEqual(colors[8:10],bytes([4,5]))
        self.assertNotIn("<script>",highlight(paper,colors))

    def test_library_preserves_abstract_and_doi(self):
        record=Record("Crossref","10.1234/example","反馈","",TEXT)
        self.assertTrue(add_source(record.label,TEXT,record.url,record))
        batch=Materials()
        label,uid=next(iter(source_choices().items()))
        add_saved_material(batch,label,uid)
        batch.add_record(record,TEXT)
        sources,_,_,scope=batch.unpack()
        self.assertEqual(len(sources),1)
        self.assertEqual(scope[0]["kind"],"摘要")
        self.assertEqual(scope[0]["provider"],"Crossref")

    def test_no_key_saves_only_when_requested_and_compares_snapshots(self):
        self.assertTrue(add_source("本地文献",TEXT))
        self.assertFalse(add_source("重复",TEXT))
        label,uid=next(iter(source_choices().items()))
        self.assertEqual(fetch_source(uid)["body"],TEXT)
        app=AppTest.from_string(FORM,default_timeout=30).run()
        app.selectbox(key="match_mode").set_value("深度查重").run()
        app.text_area[0].set_value(TEXT)
        app.multiselect(key="personal_selection").set_value([label])
        app.radio(key="paper_scope").set_value("只查指定资料")
        app.checkbox(key="paper_ai").check()
        with patch("paper_ui.discover_scope") as search,patch("check_options.OpenAI") as model:
            next(b for b in app.button if b.label=="开始论文查重").click().run()
            search.assert_not_called()
            model.assert_not_called()
        self.assertFalse(app.exception)
        self.assertTrue(any("AI 复核未执行" in i.value for i in app.info))
        with database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM match_reports").fetchone()[0],0)
        next(b for b in app.button if b.label=="保存到报告中心").click().run()
        self.assertFalse(app.exception)
        with database() as db:
            row=db.execute("SELECT * FROM match_reports").fetchone()
            self.assertIn("正文重复率",row["html"])
        import json
        summary=json.loads(row["summary"])
        save_snapshot("二稿",row["html"],summary,[("改名",TEXT)])
        history=AppTest.from_string("from library_center import report_page\nreport_page()",default_timeout=30).run()
        self.assertFalse(history.exception)
        self.assertTrue(any("百分点" in m.value for m in history.markdown))
        save_snapshot("三稿",row["html"],summary,[("改名",OTHER)])
        history.run()
        self.assertTrue(any("来源文本" in w.value for w in history.warning))
