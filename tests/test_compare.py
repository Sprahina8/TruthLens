from io import BytesIO
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zipfile import ZipFile

from PIL import Image
from streamlit.testing.v1 import AppTest

from compare import CompareReport, DEMO_A, DEMO_B, ImageCompareReport, compare_ai, compare_images, compare_local
from compare_inputs import DRAWING, RELATION, WORD, Material, Picture, word_material


def png(color):
    data = BytesIO()
    Image.new("RGB", (20, 12), color).save(data, "PNG")
    return data.getvalue()


def word_with_photo():
    archive = BytesIO()
    with ZipFile(archive, "w") as docx:
        docx.writestr("word/document.xml", f'''<w:document xmlns:w="{WORD[1:-1]}" xmlns:a="{DRAWING[1:-1]}"
                         xmlns:r="{RELATION[1:-1]}"><w:body>
                         <w:p><w:r><w:t>活动报名公告</w:t></w:r></w:p>
                         <w:p><w:r><w:drawing><a:blip r:embed="rLocal"/></w:drawing></w:r></w:p>
                         <w:p><w:r><w:drawing><a:blip r:link="rRemote"/></w:drawing></w:r></w:p>
                         </w:body></w:document>''')
        docx.writestr("word/_rels/document.xml.rels", f'''<Relationships>
                         <Relationship Id="rLocal" Type="{RELATION[1:-1]}/image" Target="media/poster.png"/>
                         <Relationship Id="rRemote" Type="{RELATION[1:-1]}/image"
                                       TargetMode="External" Target="https://example.invalid/poster.png"/>
                         </Relationships>''')
        docx.writestr("word/media/poster.png", png("green"))
    return archive.getvalue()


def image_response():
    diff = dict(label="报名日期", source_a="A图1", quote_a="截止：12月21日",
                source_b="B正文", quote_b="截止：12月23日", explanation="两份材料的报名日期不同。")
    return SimpleNamespace(status="completed", output_parsed=ImageCompareReport(
        images=[dict(source="A图1", transcription="截止：12月21日", observations="", unreadable=False)],
        differences=[diff, {**diff, "source_a": "B图1"}, {**diff, "quote_a": "截止：12月25日"}],
    ))


class CompareTests(unittest.TestCase):
    def test_simulated_deadline_diff_has_exact_evidence(self):
        status, differences = compare_local(DEMO_A, DEMO_B)
        item, = differences
        self.assertEqual(status, "compared")
        self.assertEqual((item.quote_a, item.quote_b), ("报名截止：12月21日", "报名截止：12月23日"))
        self.assertEqual(compare_local(DEMO_A, DEMO_A), ("compared", []))

    def test_scope_mismatch_duplicate_and_missing_fields_are_not_compared(self):
        self.assertEqual(compare_local(DEMO_A, DEMO_B.replace("DEMO-01", "DEMO-02")), ("different_scope", []))
        self.assertEqual(compare_local(DEMO_A + "\n活动编号：", DEMO_B), ("missing_scope", []))
        self.assertEqual(compare_local("活动编号：DEMO-01", DEMO_B), ("missing_fields", []))

    def test_model_result_requires_two_verbatim_quotes(self):
        client = Mock()
        items = [
            dict(label="日期", quote_a="报名截止：12月21日", quote_b="报名截止：12月23日", explanation="截止日期不同"),
            dict(label="无依据", quote_a="报名截止：12月30日", quote_b="报名截止：12月23日", explanation="应被丢弃"),
        ]
        client.responses.parse.return_value = SimpleNamespace(status="completed", output_parsed=CompareReport(differences=items))
        retained, rejected = compare_ai(client, DEMO_A, DEMO_B)
        self.assertEqual(([item.label for item in retained], rejected), (["日期"], 1))

    def test_demo_runs_without_api_and_editing_hides_old_evidence(self):
        with patch("compare_ui.OpenAI") as api:
            app = AppTest.from_file("../app.py", default_timeout=15).run().switch_page("views/compare.py").run()
            self.assertEqual(len(app.exception), 0)
            app.button(key="compare_load").click().run()
            app.button(key="compare_local").click().run()
            self.assertEqual(len(app.exception), 0)
            self.assertIn("报名截止：12月23日", [element.value for element in app.text])
            app.text_area(key="compare_b").set_value(DEMO_A).run()
            self.assertNotIn("报名截止：12月23日", [element.value for element in app.text])
            self.assertIn("材料已修改，请重新对照。", [element.value for element in app.info])
            api.assert_not_called()

    def test_word_embedded_photo_is_read_and_external_link_is_reported(self):
        material = word_material(word_with_photo(), "公告.docx", 6)
        self.assertIn("活动报名公告", material.text)
        photo, = material.pictures
        self.assertEqual(photo.paragraph, 2)
        self.assertEqual(Image.open(BytesIO(photo.data)).format, "JPEG")
        self.assertEqual(len(material.notes), 1)
        self.assertIn("第 3 段图片未嵌入", material.notes[0])

    def test_multimodal_request_and_source_checked_evidence(self):
        client = Mock()
        client.responses.parse.return_value = image_response()
        a = Material("活动报名公告", (Picture("报名照片.jpg", b"jpeg"),))
        b = Material("报名截止：12月23日")
        items, rejected, readings = compare_images(client, a, b)
        item, = items
        self.assertEqual((item.source_a, item.source_b), ("A图1", "B正文"))
        self.assertEqual((rejected, list(readings)), (2, ["A图1"]))
        content = client.responses.parse.call_args.kwargs["input"][0]["content"]
        self.assertEqual(content[-1], {"type": "input_image", "detail": "high", "image_url": "data:image/jpeg;base64,anBlZw=="})

    def test_word_photo_to_text_comparison_renders_image_evidence(self):
        with patch("compare_ui.OpenAI") as api:
            client = api.return_value.__enter__.return_value
            client.responses.parse.return_value = image_response()
            app = AppTest.from_string(
                'from compare_ui import render_compare\nrender_compare("fake-key-for-local-test")', default_timeout=15
            ).run()
            app.file_uploader(key="compare_files_a_0").set_value([
                ("公告.docx", word_with_photo(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
            ])
            app.text_area(key="compare_b").set_value("报名截止：12月23日")
            app.button(key="compare_local").click().run()
            self.assertTrue(any("已发现图片" in element.value for element in app.info))
            api.assert_not_called()
            app.button(key="compare_ai").click().run()
            self.assertFalse(app.exception)
            self.assertIn("截止：12月21日", [element.value for element in app.text])
            self.assertTrue(app.image)
            self.assertTrue(any("第 3 段图片未嵌入" in element.value for element in app.warning))
            app.file_uploader(key="compare_files_a_0").set_value(None).run()
            self.assertFalse(app.image)
            self.assertTrue(any("材料已修改" in element.value for element in app.info))

    def test_manuscript_handoff_keeps_word_file_images_for_comparison(self):
        with patch("compare_ui.OpenAI") as api:
            client = api.return_value.__enter__.return_value
            client.responses.parse.return_value = image_response()
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            app = AppTest.from_file(str(app_path), default_timeout=15).run().switch_page("views/single.py").run()
            app.session_state["article_mode"] = "上传文章"
            app.file_uploader[0].set_value(
                ("公告.docx", word_with_photo(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
            )
            app.button(key="check_numbers").click().run()
            self.assertFalse(app.exception)
            next(button for button in app.button if button.label == "用当前稿件去对照").click().run()
            self.assertIn("从稿件审查带入 · 公告.docx", [element.value for element in app.text])
            app.switch_page("views/compare.py").run()
            app.sidebar.text_input[0].set_value("fake-key-for-local-test")
            app.text_area(key="compare_b").set_value("报名截止：12月23日")
            app.button(key="compare_ai").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any(part["type"] == "input_image"
                                for part in client.responses.parse.call_args.kwargs["input"][0]["content"]))
