from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from streamlit.testing.v1 import AppTest

from author_review import findings
from chapter_review import Pair,PairedReport,prepare,run,validate
from paper_figures import C,W,RID
from project_store import database,read_version,save
from proofreading import read_manuscript
from research_checks import evaluate,parse_source,OBSERVATIONS,TEMPLATE


TEXT="研究方法\n本研究采用横断面调查。\n结果\n实验组平均得分低于对照组。\n结论\n实验组平均得分高于对照组。\n调查证明学习时长导致分数升高。"
PAIR=Pair(kind="因果外推",line=7,quote="调查证明学习时长导致分数升高。",other_line=2,
          other_quote="本研究采用横断面调查。",reason="调查未给出时间先后。",suggestion="请改为相关性表述。")


def sample_doc(external=False):
    out=BytesIO()
    out.name="核对.docx"
    def p(t):
        return f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>"
    table="<w:tbl>"
    for row in (["组别","人数","通过人数","通过率"],["实验组","120","78","70%"]):
        table+="<w:tr>"+"".join(f"<w:tc>{p(c)}</w:tc>" for c in row)+"</w:tr>"
    table+="</w:tbl>"
    body=(p("表2 两组结果")+table+p("表2显示，实验组通过率为75%。")
          +'<w:p><w:r><w:drawing><c:chart r:id="rId7"/></w:drawing></w:r></w:p>'
          +p("图3 各组通过率")+p("图3显示，实验组通过率为75%。"))
    with ZipFile(out,"w") as doc:
        doc.writestr("word/document.xml",
                     f'<w:document xmlns:w="{W[1:-1]}" xmlns:c="{C[1:-1]}" xmlns:r="{RID[1:-3]}"><w:body>{body}</w:body></w:document>')
        mode=' TargetMode="External"' if external else ""
        doc.writestr("word/_rels/document.xml.rels",
                     f'<Relationships><Relationship Id="rId7" Target="charts/chart4.xml"{mode}/></Relationships>')
        doc.writestr("word/charts/chart4.xml",f"""<c:chartSpace xmlns:c="{C[1:-1]}"><c:chart>
        <c:plotArea><c:barChart><c:ser><c:tx><c:v>通过率</c:v></c:tx>
        <c:cat><c:strLit><c:pt idx="0"><c:v>实验组</c:v></c:pt><c:pt idx="2"><c:v>对照组</c:v></c:pt></c:strLit></c:cat>
        <c:val><c:numLit><c:formatCode>0.0%</c:formatCode>
        <c:pt idx="2"><c:v>0.75</c:v></c:pt><c:pt idx="0"><c:v>0.65</c:v></c:pt>
        </c:numLit></c:val></c:ser></c:barChart></c:plotArea></c:chart></c:chartSpace>""")
    out.size=len(out.getvalue())
    return out


class LocalResearchTests(unittest.TestCase):
    def test_demo(self):
        root=Path(__file__).resolve().parents[1]/"docs"
        text=(root/"跨章节核验示例.txt").read_text("utf8")
        raw=(root/"核对记录示例.csv").read_bytes()
        inputs=read_manuscript(None,text)
        issues,scope=evaluate(*inputs,raw)
        self.assertEqual(len(issues),7)
        self.assertEqual((scope["linked"],scope["provided"]),(6,6))
        self.assertEqual(len(findings(dict(rows=inputs[0],issues=issues),{})),7)
        self.assertIn("20%"," ".join(x[3] for x in issues))

    def test_docx_chart_and_table_separate(self):
        args=read_manuscript(sample_doc(),"")
        issues,stats=evaluate(*args)
        self.assertEqual(stats["values"],5)
        self.assertEqual(stats["counts"]["图表与正文"],2)
        self.assertEqual(len(issues),3)
        self.assertIn("78 ÷ 120",issues[0][-1])
        self.assertIn("70%",issues[1][-1])
        self.assertIn("65%",issues[2][-1])
        self.assertEqual(len(findings(dict(rows=args[0],issues=issues),{})),3)

    def test_external_file_not_loaded(self):
        with patch("socket.socket.connect",side_effect=AssertionError):
            issues,stats=evaluate(*read_manuscript(sample_doc(True),""))
        self.assertEqual(stats["values"],3)
        self.assertIn("未访问外部链接","".join(stats["notes"]))
        self.assertFalse(any("图3" in i[2] for i in issues))

    def test_explicit_chart_table_comparison(self):
        args=read_manuscript(sample_doc(),"")
        args[0].append(("图3与表2的数据一致。","",None,(),None))
        issues,stats=evaluate(*args)
        self.assertEqual(stats["counts"]["图表相互核对"],1)
        item=next(i for i in issues if i[0]==5)
        self.assertIn("70%",item[3])
        self.assertIn("65%",item[3])

    def test_csv_and_rounding(self):
        rows="实验组通过率为66.7%。\n对照组通过率为50%。\n实验组共有3人。"
        issues,stats=evaluate(*read_manuscript(None,rows),OBSERVATIONS.encode())
        self.assertEqual(len(issues),1)
        self.assertIn("CSV 汇总",issues[0][3])
        self.assertEqual(stats["linked"],3)
        for txt in ("", "标题\n1",OBSERVATIONS+"对照组,未知",TEMPLATE+"实验组,通过率,99,%"):
            with self.subTest(txt=txt),self.assertRaises(ValueError):
                parse_source(("\ufeff"+txt).encode())

    def test_ambiguous_units_and_scope(self):
        text="表1 实验数据\n组别|通过率\n实验组|67%\n实验组|68%\n实验组通过率为77%。\n2024年营业收入为123亿元。"
        issues,stats=evaluate(*read_manuscript(None,text),TEMPLATE.encode())
        self.assertEqual(stats["linked"],1)
        self.assertFalse(any(i[1]=="图表数值待核实" for i in issues))
        self.assertIn("多条","".join(stats["notes"]))
        self.assertFalse(any("亿元" in i[2] for i in issues))

    def test_change_and_logic(self):
        issues,stats=evaluate(*read_manuscript(None,TEXT+"\n由50%提高至60%，提高10个百分点。\n从100万元增长至120万元，增长30%。"))
        self.assertEqual({i[1] for i in issues},{"跨章节结论方向待核实","因果推断待核实","变化幅度计算有误"})
        self.assertEqual(stats["counts"]["变化幅度"],2)
        safe=TEXT.replace("实验组平均得分高于对照组","对照组平均得分高于实验组").replace("调查证明","调查不能证明")
        self.assertFalse(evaluate(*read_manuscript(None,safe))[0])

    def test_source_change_and_privacy(self):
        text="实验组通过率为77%。"
        args=read_manuscript(None,text)
        with TemporaryDirectory() as folder,database(Path(folder)/"draft.db") as db:
            pid,vid,_=save(db,None,"样本","数学",*args,source=TEMPLATE.encode())
            payload=db.execute("SELECT payload FROM versions WHERE id=?",(vid,)).fetchone()[0]
            self.assertNotIn("营业收入",payload)
            self.assertIn("CSV 第 2 行",payload)
            db.commit()
            self.assertNotEqual(vid,save(db,pid,"样本","数学",*args,source=TEMPLATE.replace("65","77").encode())[1])
            db.commit()
            self.assertNotEqual(vid,save(db,pid,"样本","数学",*args)[1])


class ChapterTests(unittest.TestCase):
    def test_only_verifiable_pairs(self):
        parts,_,_=prepare(read_manuscript(None,TEXT+"\n参考文献\n这段不应发出")[0])
        self.assertNotIn(9,parts)
        accepted=validate([PAIR,PAIR,PAIR.model_copy(update={"quote":"虚构的整段研究结论。"}),
                           PAIR.model_copy(update={"line":2}),PAIR.model_copy(update={"other_line":42})],parts)
        self.assertEqual(len(accepted),1)
        self.assertIn("第 2 段",accepted[0][3])
        self.assertIn("跨章节",accepted[0][1])
        long=read_manuscript(None,"研究方法\n"+"前文示例"*32000+"\n结论\n这一段必须留在预览中。")[0]
        part,_,cut=prepare(long)
        self.assertIn(4,part)
        self.assertEqual(cut,1)

    def test_session_persists_verified_issues_only(self):
        with TemporaryDirectory() as folder,patch("chapter_review.openai.OpenAI") as factory:
            path=Path(folder)/"versions.db"
            args=read_manuscript(None,TEXT)
            with database(path) as db:
                _,vid,_=save(db,None,"test","生物",*args,source=TEMPLATE.encode())
                identity=tuple(db.execute("SELECT project,digest,created FROM versions").fetchone())
            client=factory.return_value.__enter__.return_value
            client.responses.parse.return_value=SimpleNamespace(status="completed",output_parsed=PairedReport(issues=[PAIR]))
            for _ in range(2):
                self.assertTrue(run((path,vid,identity),"unused",*prepare(args[0])))
            self.assertNotIn("营业收入",client.responses.parse.call_args.kwargs["input"])
            with database(path) as db:
                data=read_version(db.execute("SELECT payload FROM versions").fetchone()[0])
            self.assertEqual(len([i for i in findings(data,{}) if i.kind.startswith("AI")]),1)
            self.assertFalse(run((path,vid,(1,"stale","stale")),"unused",*prepare(args[0])))

    def test_workbench_opt_in(self):
        with TemporaryDirectory() as folder,patch.dict(os.environ,LOCALAPPDATA=folder,OPENAI_API_KEY=""),patch(
                "chapter_review.openai.OpenAI") as factory:
            app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"app.py"),default_timeout=25)
            app.query_params["workspace"]="new"
            app.run()
            app.session_state["draft_mode_0"]="粘贴正文"
            app.run()
            app.text_area[0].set_value(TEXT)
            app.checkbox(key="match_0").uncheck().run()
            app.button(key="submit_draft_0").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(app.button(key="chapter_start_1").disabled)
            factory.assert_not_called()
            factory.return_value.__enter__.return_value.responses.parse.return_value=SimpleNamespace(
                status="completed",output_parsed=PairedReport(issues=[PAIR]))
            app.sidebar.text_input[0].set_value("mock-credential-for-tests").run()
            app.button(key="chapter_start_1").click().run()
            if "chapter_job_1" in app.session_state:
                app.session_state["chapter_job_1"][1].result(timeout=8)
            app.run()
            self.assertFalse(app.exception)
            self.assertTrue(any("1 条已定位" in c.value for c in app.caption))
            factory.assert_called_once()
