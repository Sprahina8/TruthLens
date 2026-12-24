import os
import random
import socket
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from integrity_review import review
from match_guidance import numeric_alert
from paper_match import compare_passages, normalize
from paper_upload import CELL_BREAK
from report_evidence import paint
import chinese_fulltext as corpus
from pathlib import Path

A="课堂教学中的及时反馈有助于提高学生的学习效率和主动参与程度"
B="课堂教学中的实时反馈有助于提升学生的学习效率及主动参与程度"


class PrecisionTests(unittest.TestCase):
    def test_warmup_is_local_and_runs_once(self):
        with TemporaryDirectory() as tmp,patch.object(corpus,"ROOT",Path(tmp)),patch.object(
                corpus,"_warm_thread",None),patch.object(corpus,"_public_indexes") as index,patch.object(
                corpus.journals,"prepare_keywords") as keywords:
            corpus.warm_public_indexes()
            self.assertIsNone(corpus._warm_thread)
            for name in ("papers","abstracts","archives"):
                (Path(tmp)/(name+".npz")).touch()
            corpus.warm_public_indexes()
            corpus.warm_public_indexes()
            corpus._warm_thread.join(5)
            index.assert_called_once_with()
            keywords.assert_called_once()

    def test_independent_brute_force_union_and_evidence(self):
        rng=random.Random(1515)
        for _ in range(100):
            def sample():
                return "".join(rng.choices("甲乙乙丙丁。 Ａ",k=65))
            paper=sample()
            sources=[(str(i),sample()) for i in range(4)]
            (hits,total,findings),mask,counts=compare_passages(paper,sources,minimum=4,detailed=True)
            norm,offsets=normalize(paper)
            covered=set()
            for i,(_,text) in enumerate(sources):
                reference=normalize(text)[0]
                expected=set()
                for j in range(len(norm)-3):
                    if norm[j:j+4] in reference:
                        expected.update(offsets[j:j+4])
                evidence=set()
                for match in findings[i][2]:
                    quote=paper[match.start:match.stop]
                    value,pos=normalize(quote)
                    self.assertEqual(value,normalize(text[match.source_start:match.source_stop])[0])
                    evidence.update(match.start+p for p in pos)
                self.assertEqual(evidence,expected)
                self.assertEqual(counts[i],len(expected))
                covered.update(expected)
            self.assertEqual((hits,total),(len(covered),len(norm)))
            self.assertEqual({i for i,x in enumerate(mask) if x},covered)

    def test_repetitive_and_table_boundaries(self):
        text="甲"*1500+CELL_BREAK+"乙"*8
        for token in (False,True):
            (hits,total,_),mask,counts=compare_passages(text,[("A","甲"*800),("B","甲"*8+CELL_BREAK+"乙"*8)],
                                                       by_token=token,detailed=True)
            self.assertEqual((hits,total,counts),(1500,1508,[1500,0]))
            self.assertEqual(sum(mask),hits)

    def test_fuzzy_cue_hidden_behind_exact_supersets(self):
        # Four containing sentences used to exhaust the candidate shortlist.
        source="。".join([A+str(i) for i in range(4)]+[B])
        self.assertEqual(review(A,[("资料",source)])[0][0][2],B)

    def test_frequent_trigrams_and_late_best(self):
        many="。".join(B+str(i) for i in range(40))
        self.assertTrue(review(A,[("资料",many)])[0])
        sources=[(str(i),B) for i in range(31)]+[("末篇",A.replace("提高","提升"))]
        pairs,_=review(A,sources)
        self.assertEqual(len(pairs),30)
        self.assertEqual(pairs[0][0],"末篇")

    def test_same_sentence_does_not_color_bibliography(self):
        paper=f"{A}。\n{A}。\n参考文献\n{A}。"
        pairs,_=review(paper,[("资料",B)])
        colors=paint(paper,bytearray(len(paper)),{},pairs,[],set())
        self.assertEqual(colors.count(2),2*(len(A)+1))
        self.assertFalse(any(colors[paper.index("参考文献"):]))

    def test_numeric_alert_does_not_change_literal_score(self):
        for left,right,diff in [("3.14","31.4",True),("−30%","30%",True),
                                ("1,200","1200",False),("５０％","50%",False)]:
            p=left+"是该课程结课阶段报告中的统计结果"
            s=right+"是该课程结课阶段报告中的统计结果"
            hits,total,rows=compare_passages(p,[("材料",s)])
            self.assertEqual(hits,total)
            self.assertEqual(bool(numeric_alert(p,s,rows[0][2][0])),diff)

    def test_quick_offline_and_clear_stale_result(self):
        with TemporaryDirectory() as tmp,patch.dict(os.environ,LOCALAPPDATA=tmp,OPENAI_API_KEY=""):
            app=AppTest.from_string("from paper_ui import render_paper_check\nrender_paper_check()",default_timeout=30).run()
            def submit():
                next(b for b in app.button if b.label=="开始论文查重").click().run()
                self.assertFalse(app.exception)
                self.assertFalse(app.get("progress"))
            app.text_area[0].input("本次课程教学效果评价采用了3.14作为测量指标")
            app.text_area[1].input("本次课程教学效果评价采用了31.4作为测量指标")
            app.checkbox(key="paper_offline").check()
            app.checkbox(key="paper_extended").check()
            app.radio(key="paper_scope").set_value("只查指定资料")
            connect=socket.socket.connect
            def local_only(sock,address):
                # Windows builds its asyncio socket pair over the loopback interface.
                self.assertIn(address[0],("127.0.0.1","::1","localhost"))
                return connect(sock,address)
            with patch("socket.socket.connect",local_only),patch("report_export.st.download_button") as export:
                submit()
                self.assertTrue(any("数字写法不同" in item.value for item in app.warning))
                self.assertIn("数值待核",export.call_args.args[1].decode())
                self.assertTrue(any("检测用时" in item.value for item in app.caption))
                app.selectbox(key="match_mode").set_value("深度查重").run()
                self.assertTrue(any("上次提交" in item.value for item in app.info))
                app.text_area[0].input("")
                submit()
                self.assertTrue(app.error)
                self.assertFalse(app.metric)
