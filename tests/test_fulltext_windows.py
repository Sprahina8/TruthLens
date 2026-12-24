import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import fulltext_windows as windows
from discovery import discover_scope
from integrity_review import review
from local_semantic import installed, local_review, distinct_evidence
from paper_match import compare_passages, normalize
from paper_upload import CELL_BREAK
from passage_alignment import bridges, Alignment
from report_evidence import paint, semantic_item

A = "课堂教学中的及时反馈有助于提高学生的学习效率和主动参与程度"
B = "课堂教学中的实时反馈有助于提升学生的学习效率及主动参与程度"
LONG = ("课堂教学中的及时反馈有助于提高学生的学习效率和主动参与程度"
        "研究人员采用分层抽样方法对多个班级开展独立测量并记录课堂活动"
        "进一步比较两组学生在整个学期学习过程中的参与度以及成绩变化"
        "在相同条件下重复实验可以更好地考察结果的一致性并排除其他因素")
CHANGED = "".join("误" if i%12==11 else c for i,c in enumerate(LONG))


def row(i,text):
    return dict(body=text,sha256=hashlib.sha256(text.encode()).hexdigest(),title=str(i),
                url=f"https://aclanthology.org/2024.ccl-1.{i}/",authors="Author",volume="2024.ccl-1")


class WindowTests(unittest.TestCase):
    def test_anchor_offsets_and_wrapping_both_sides(self):
        paper = CHANGED[:58]+"\r\n"+CHANGED[58:]
        source = "前言"*65+LONG[:16]+"\n"+LONG[16:75]+"\n"+LONG[75:]+"后文"*80
        self.assertEqual(compare_passages(paper,[("ref",source)])[0],0)
        matches = list(Alignment([CHANGED]).matches(source))
        self.assertEqual(matches[0][1],130)
        self.assertEqual(normalize(matches[0][2])[0],LONG)
        pairs = review(paper,[("ref",source)])[0]
        self.assertTrue(any(a==paper and normalize(b)[0]==LONG for _,a,b,_ in pairs))
        self.assertEqual(paint(paper,bytearray(len(paper)),{},pairs,[],set()).count(2),len(paper))

    def test_structural_boundaries_and_short_lines(self):
        for gap in (CELL_BREAK,"\n第二章 调查\n","\n6. 参考文献\n","\n附录A\n"):
            self.assertEqual(list(bridges(A[:8]+gap+A[8:])),[])
            self.assertFalse(list(Alignment([A]).matches(B[:14]+gap+B[14:])))
        text = "每次课后\n学生都会\n收到教师的反馈"
        self.assertIn((0,text),list(bridges(text)))
        text = A+"。\n\n"+B+"。"
        self.assertIn((0,text),list(bridges(text)))

    def test_late_chapter_and_distinct_sources(self):
        self.assertEqual([r[2] for r in windows.balanced(
            [(.99,0,3,2),(.90,0,2,0),(.92,0,3,1),(.7,1,1,0)],[0,5],2)],[3,1])

    def test_overlap_keeps_other_sources_and_conflicts(self):
        long = dict(source="A",label="近义改写",original=A,reference=B,start=0,reference_start=5,score=.87)
        short = dict(long,start=2,reference_start=7,original=A[2:],reference=B[2:],score=.89)
        conflict = dict(short,label="表述冲突待核")
        other = dict(short,source="B")
        self.assertEqual(list(distinct_evidence([short,long,conflict,other])),[long,conflict,other])

    def test_public_index_and_stale_stamp(self):
        records = [row(1,"无关背景"*100+LONG+"后续内容"*80),row(2,"工业废水深度处理与资源再利用"*42)]
        with TemporaryDirectory() as folder, patch.object(windows,"BUCKETS",1<<14),patch.object(
                windows.ft,"_load",return_value=(records,0)):
            path = Path(folder)/"windows.npz"
            windows.save(records,path)
            try:
                _,index = windows._load((),path,1)
                hits = windows.shortlist(index,[(0,CHANGED)],["中文"])
                best = max(hits,key=lambda k:hits[k][0])
                doc,start,end = index["spans"][best[1]]
                self.assertEqual(doc,0)
                self.assertGreater(end,400)
                records[0] = row(1,"新版本"+LONG)
                with self.assertRaises(ValueError):
                    windows._load((),path,2)
            finally:
                windows._load.cache_clear()

    def test_dense_candidates_without_shared_postings(self):
        with patch.object(windows,"BUCKETS",32):
            index=dict(matrix=np.eye(3,dtype=np.float32),terms=np.tile([0,1,0],(32,1)),
                       pointers=np.zeros(33,dtype=int))
            self.assertEqual(windows.shortlist(index,[(0,B)],["中文"])[0,1],(0,1.))

    def test_failure_keeps_exact_material_and_no_remote_calls(self):
        rec=windows.ft.record(row(8,A))
        with patch("socket.socket.connect",side_effect=AssertionError),patch(
                "discovery.chinese_fulltext.candidates",return_value=([rec],"已取得全文")),patch(
                "fulltext_windows.corpus",side_effect=ValueError),patch(
                "journal_vectors.semantic_sources",return_value=[]),patch("discovery.search_records",return_value=[]):
            sources,_,notes,_=discover_scope(A,local_only=True,local_semantics=True)
            self.assertEqual(sources[0][1],A)
            self.assertTrue(any("不可用" in n for n in notes))

    def test_context_winner_does_not_displace_lexical_evidence(self):
        records = [row(1,A+"\n第二章\n"+LONG)]
        index = dict(spans=np.array([[0,0,len(A)],[0,len(A)+5,len(records[0]["body"])]]))
        draft = ([(0,B)],[],[0],np.array([[0.,1.]]),["中文"])
        with patch("fulltext_windows.corpus",return_value=(records,index)),patch(
                "local_semantic.prepare_draft",return_value=draft),patch(
                "fulltext_windows.shortlist",return_value={(0,0):(.32,0.),(0,1):(.18,.9)}),patch(
                "local_semantic.embed",side_effect=lambda values:np.tile([1.,0.],(len(values),1))) as embed:
            found,_=windows.semantic_fulltexts(B)
            self.assertEqual(len(found),1)
            self.assertEqual(len(embed.call_args.args[0]),2)

    def test_technical_passage_can_survive_common_term_filter(self):
        records = [row(1,LONG)]
        index = dict(spans=np.array([[0,0,len(LONG)]]))
        draft = ([(0,CHANGED)],[],[0],np.array([[0.,1.]]),["中文"])
        with patch("fulltext_windows.corpus",return_value=(records,index)),patch(
                "local_semantic.prepare_draft",return_value=draft),patch(
                "fulltext_windows.shortlist",return_value={(0,0):(.15,.6)}),patch(
                "local_semantic.embed",return_value=np.array([[1.,0.]])):
            self.assertEqual(len(windows.semantic_fulltexts(CHANGED)[0]),1)
            records[0]["body"]="不相关的文献内容与上述样本没有联系"*8
            self.assertFalse(windows.semantic_fulltexts(CHANGED)[0])

    @unittest.skipUnless(installed(),"本机模型未安装")
    def test_real_neural_review_raw_rate_unchanged(self):
        source=A[:10]+"\n"+A[10:]
        paper=B[:9]+"\n"+B[9:]
        docs=[row(1,source)]
        with patch.object(windows,"BUCKETS",1<<14),patch("socket.socket.connect",side_effect=AssertionError):
            index=windows.build(docs)
            with patch("fulltext_windows.corpus",return_value=(docs,index)):
                found,note=windows.semantic_fulltexts(paper)
                self.assertEqual([r.full_text for r in found],[source])
                self.assertEqual(windows.semantic_fulltexts(paper,exclude={docs[0]["url"]})[0],[])
        sources=[("原文",source)]
        matches,_=local_review(paper,sources)
        both=[m for m in matches if m["original"]==paper and m["reference"]==source]
        self.assertTrue(both)
        self.assertEqual(both[0]["label"],"近义改写")
        self.assertIn("跨行复核",semantic_item(both[0]))
        self.assertEqual(compare_passages(paper,sources)[0],0)
