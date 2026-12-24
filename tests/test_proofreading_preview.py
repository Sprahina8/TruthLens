from io import BytesIO
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from streamlit.testing.v1 import AppTest

from format_profiles import CustomStandard, JOURNAL, W, check_template
from proofreading import extract_doc, read_manuscript
from proofreading_ui import check_paper


class ProofreadingPreviewTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict("os.environ", {"LOCALAPPDATA": directory}))

    def test_plain_text_without_comparable_evidence_is_not_a_pass(self):
        args = read_manuscript(None, "本研究介绍课堂反馈工具的设计。")
        report = check_paper(*args, "general")
        self.assertFalse(report["checked"])
        self.assertEqual([item.status for item in report["items"]], ["未检查"])

    def test_report_keeps_actual_positive_evidence_and_applies_template(self):
        args = read_manuscript(None, "关键词：教学\n共有120人参加测试，其中78人通过，因此通过率为65%。")
        report = check_paper(*args, JOURNAL)
        self.assertEqual((report["errors"], report["review"]), (0, 1))
        template_finding, numeric_match, word = report["items"]
        self.assertEqual((template_finding.line, template_finding.status), (1, "模板格式待核实"))
        self.assertEqual((numeric_match.line, numeric_match.status), (2, "已检查，未见异常"))
        self.assertEqual(word.status, "未检查")

    def test_panel_locates_selected_result_and_hides_stale_report(self):
        app = AppTest.from_string("from proofreading_ui import render_proof\nrender_proof()", default_timeout=15).run()
        app.text_area(key="article_input").set_value("1 研究方法\n1.2.3 实验结果\n结果见图2。")
        app.button(key="review_article").click().run()
        self.assertFalse(app.exception)
        self.assertIn("<mark>1.2.3 实验结果</mark>", app.get("html")[0].proto.body)
        app.radio(key="proof_item").set_value(1).run()
        self.assertIn("<mark>图2</mark>", app.get("html")[0].proto.body)
        app.selectbox(key="proof_profile").set_value(JOURNAL).run()
        self.assertNotIn("<mark>", app.get("html")[0].proto.body)
        self.assertIn("稿件或格式标准已变更", app.info[0].value)

    def test_custom_standard_is_selected_applied_and_kept_for_another_session(self):
        script = "from proofreading_ui import render_proof\nrender_proof()"
        app = AppTest.from_string(script, default_timeout=15).run()
        app.text_input[0].set_value("本地自定义规则")
        next(field for field in app.number_input if field.label == "关键词最少数量").set_value(2)
        next(button for button in app.button if button.label == "保存并使用").click().run()
        picker = app.selectbox(key="proof_profile")
        self.assertEqual(picker.format_func(picker.value), "自定义 · 本地自定义规则")
        app.text_area(key="article_input").set_value("关键词：阅读")
        app.button(key="review_article").click().run()
        self.assertFalse(app.exception)
        self.assertIn("<mark>关键词：阅读</mark>", app.get("html")[0].proto.body)
        fresh = AppTest.from_string(script, default_timeout=15).run()
        self.assertIn("自定义 · 本地自定义规则", fresh.selectbox(key="proof_profile").options)

    def test_custom_word_rules_detect_selected_fields_and_skip_on_plain_text(self):
        raw = BytesIO()
        document = (f'<w:document xmlns:w="{W[1:-1]}"><w:body>'
                    '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
                    '<w:r><w:rPr><w:sz w:val="24"/></w:rPr><w:t>1 标题</w:t></w:r></w:p>'
                    '<w:sectPr><w:pgMar w:left="1440"/></w:sectPr></w:body></w:document>')
        with ZipFile(raw, "w") as archive:
            archive.writestr("word/document.xml", document)
        rows, _ = extract_doc(raw.getvalue())
        standard = CustomStandard("个人格式", heading_sizes=(14, None, None), margins=(None, None, 3, None))
        issues, notes = check_template(standard, rows, raw.getvalue(), "docx")
        self.assertEqual(len(issues), 2)
        self.assertIn("14 磅", issues[0][3])
        self.assertIn("左 2.54 cm", issues[1][3])
        self.assertEqual(len(notes), 2)
        issues, notes = check_template(standard, rows, b"", "txt")
        self.assertEqual(issues, [])
        self.assertEqual(len([note for note in notes if "未取得" in note]), 2)

    def test_custom_abstract_rule_checks_through_next_heading_without_keywords(self):
        rows, _, raw, kind = read_manuscript(None, "摘要：正文内容[1]\n研究方法\n这里不属于摘要。")
        standard = CustomStandard("摘要规则", abstract=(None, 4), no_abstract_refs=True)
        issues, notes = check_template(standard, rows, raw, kind)
        self.assertEqual([item[0] for item in issues], [1, 1])
        self.assertIn("本次计得 5 字", issues[0][3])
        self.assertEqual(issues[1][2], "[1]")
        self.assertEqual(len(notes), 2)
