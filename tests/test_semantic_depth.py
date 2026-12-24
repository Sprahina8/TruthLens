import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch,Mock
from types import SimpleNamespace

import numpy as np
from streamlit.testing.v1 import AppTest

from local_semantic import engine,installed,local_review,prepare_draft
from match_validation import depth_checks
from paper_upload import CELL_BREAK
from semantic_passages import language,conflicts,passages
from semantic_review import semantic_review
from validation_samples import SAMPLES,CONTRASTS


class DirectionTests(unittest.TestCase):
    def test_mixed_scripts(self):
        self.assertEqual(language("Generative AI improves writing, according to 李明."),"英文")
        self.assertEqual(language("生成式 AI 的使用会改变学术写作吗？"),"中文")
        self.assertEqual(conflicts("实验组占比为３５％[12]。","The experimental group represents 35 percent."),"")
        self.assertTrue(conflicts("实验组人数上升，对照组未变。","The control group increased; the experimental group was unchanged."))

    def test_conflict_overrules_online_label(self):
        source,query=CONTRASTS[0]
        client=Mock()
        client.embeddings.create.return_value=SimpleNamespace(data=[
            SimpleNamespace(index=i,embedding=[1,0]) for i in range(2)])
        candidate=SimpleNamespace(index=0,label="近义改写",quote=source,reason="相似")
        client.responses.parse.return_value=SimpleNamespace(status="completed",
            output_parsed=SimpleNamespace(items=[candidate]))
        rows,_=semantic_review(client,query,[("样本",source)])
        self.assertEqual(rows[0]["label"],"表述冲突待核")


@unittest.skipUnless(installed(),"需要本机 MiniLM")
class DepthTests(unittest.TestCase):
    def test_full_and_reverse(self):
        with patch("socket.socket.connect",side_effect=AssertionError):
            result=depth_checks()
        self.assertEqual(list(result.values()),["6 / 6","100 / 100","400 / 400","已找回"])

    def test_untruncated_offsets_and_long_line(self):
        tok=engine()[0]
        text=("本文采用横断面研究并结合分层抽样方法收集反馈数据"*23+
              "，"+"this is a long scientific statement about rainfall measurements "*34+
              "研究过程中的全部数据均已核实并且能够追溯。")
        spans=list(passages(text,tok))
        self.assertGreater(len(spans),3)
        covered=set()
        for start,s in spans:
            self.assertEqual(text[start:start+len(s)],s)
            self.assertFalse(tok.encode(s).overflowing)
            covered.update(range(start,start+len(s)))
        self.assertTrue(all(i in covered for i,c in enumerate(text) if c.isalnum()))

    def test_multiple_chapters_and_literal_independence(self):
        s=SAMPLES[0]
        text="第一章\n"+s.translation+"\n第二章\n"+s.original+"\n参考文献\n"+s.translation
        stats={}
        matches,_=local_review(text,[("英文",s.original),("中文",s.translation)],stats=stats)
        self.assertEqual({r["direction"] for r in matches},{"英译中","中译英"})
        self.assertEqual([r["segments"] for r in stats["chapters"]],[1,1])
        for row in matches:
            self.assertEqual(row["start"],text.index(row["original"]))
            self.assertEqual(row["reference_start"],0)
        self.assertEqual(stats["total"]-stats["covered"],6)
        self.assertEqual(local_review(text,[("英文",s.original)],False)[0],[])

    def test_cross_conflict_preserves_original(self):
        source,query=CONTRASTS[2]
        pairs,_=local_review(query,[("原文",source)])
        self.assertEqual(len(pairs),1)
        self.assertEqual(pairs[0]["label"],"表述冲突待核")
        self.assertEqual(pairs[0]["reference"],source)
        self.assertIn("方向相反",pairs[0]["reason"])
        self.assertFalse(local_review(query,[("原文",source)],False)[0])

    def test_more_than_thirty_and_last_source(self):
        s=SAMPLES[0]
        paper="\n".join([s.translation]*42)
        stats={}
        pairs,_=local_review(paper,[(str(i),s.control) for i in range(390)]+[("最后",s.original)],stats=stats)
        self.assertEqual((len(pairs),stats["sources"]),(42,391))
        self.assertEqual(pairs[-1]["start"],paper.rindex(s.translation))
        self.assertEqual({r["source"] for r in pairs},{"最后"})

    def test_draft_cache_and_cell_boundaries(self):
        cache={}
        s=SAMPLES[0]
        paper="仅仅几个字"+CELL_BREAK+"文本很短"+CELL_BREAK+s.translation+"\n附录\n"+s.original
        first=prepare_draft(paper,cache=cache)
        self.assertIs(first,prepare_draft(paper,cache=cache))
        self.assertEqual(len(first[0]),1)
        self.assertEqual(len(prepare_draft(paper,True,cache)[0]),2)

    def test_journal_uses_all_chapters_and_filters_language(self):
        from journal_vectors import semantic_sources
        paper="第一章\n"+"\n".join([SAMPLES[1].translation]*87)+"\n第二章\n"+SAMPLES[0].translation
        cache={}
        draft=prepare_draft(paper,cache=cache)
        ids=np.array(["a","b"])
        langs=np.array(["中文","英文"])
        matrix=draft[3][[0,-1]]
        rows={uid:("期刊",2025,6,uid,SAMPLES[0].original) for uid in ids}
        with patch("journal_vectors._corpus",return_value=(ids,langs,matrix)),patch(
                "journal_vectors.inventory",return_value=(rows,{})),patch("journal_vectors.FILE") as file:
            file.stat.return_value.st_mtime_ns=1
            self.assertEqual({r.doi for r in semantic_sources(paper,cache=cache)},{"a","b"})
            self.assertEqual({r.doi for r in semantic_sources(paper,False,cache=cache)},{"a"})

    def test_report_keeps_entire_export_with_pagination(self):
        with TemporaryDirectory() as folder,patch.dict(os.environ,LOCALAPPDATA=folder,OPENAI_API_KEY=""):
            app=AppTest.from_string("from paper_ui import render_paper_check\nrender_paper_check()",default_timeout=90).run()
            app.selectbox(key="match_mode").set_value("深度查重").run()
            app.radio(key="paper_scope").set_value("只查指定资料")
            app.text_area[0].set_value("\n".join([SAMPLES[0].translation]*12))
            app.text_area[1].set_value(SAMPLES[0].original)
            with patch("paper_ui.discover_scope",side_effect=AssertionError),patch(
                    "similarity_report.st.download_button") as export:
                next(b for b in app.button if b.label=="开始论文查重").click().run()
                self.assertFalse(app.exception)
                self.assertEqual(app.metric[0].value,"0.00%")
                self.assertEqual(app.session_state["paper_extra"]["semantic_stats"]["segments"],12)
                html=export.call_args.args[1].decode()
                self.assertEqual(html.count("本地 MiniLM · 跨语言重合"),12)
                self.assertIn("分章语义覆盖",html)
                next(s for s in app.selectbox if s.label=="语义候选页").set_value(1).run()
                self.assertFalse(app.exception)
                self.assertEqual(sum("本地 MiniLM · 跨语言重合" in t.value for t in app.text),2)

