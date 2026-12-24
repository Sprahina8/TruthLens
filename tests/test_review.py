import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from streamlit.testing.v1 import AppTest

from review import ReviewIssue, ReviewReport, ReviewUnavailable, review_article, review_blocks, review_document


ARTICLE = "共有10人参加测试，其中8人通过，因此通过率为90%。"
REPORT = ReviewReport(
    summary="文中的通过率计算有误。",
    issues=[ReviewIssue(
        category="数字冲突",
        quote="通过率为90%",
        explanation="8 ÷ 10 × 100% = 80%，与原文90%不符。",
        suggestion="将通过率改为80%。",
    )],
)


def response(report=REPORT, status="completed", output=None):
    return SimpleNamespace(
        output_parsed=report, status=status, output=output or [],
    )


class ReviewTests(unittest.TestCase):
    def test_request_and_parsed_report(self):
        client = Mock()
        client.responses.parse.return_value = response()
        self.assertEqual(review_article(client, ARTICLE), REPORT)
        args = client.responses.parse.call_args.kwargs
        self.assertEqual(args["model"], "gpt-4.1-mini")
        self.assertEqual(args["input"], ARTICLE)
        self.assertIs(args["text_format"], ReviewReport)

    def test_incomplete_empty_and_refusal_are_not_success(self):
        refusal = [SimpleNamespace(content=[SimpleNamespace(type="refusal")])]
        for result in (response(status="incomplete"), response(report=None),
                       response(output=refusal)):
            with self.subTest(result=result):
                client = Mock()
                client.responses.parse.return_value = result
                with self.assertRaises(ReviewUnavailable):
                    review_article(client, ARTICLE)

    def test_long_article_gets_whole_context_and_every_block(self):
        article = "研究纳入 120 人。\n\n" + "本文采用了统一的测验流程。\n" * 12 + "结论称纳入 100 人。"
        issue = ReviewIssue(category="数字冲突", quote="结论称纳入 100 人。", related_quotes=["研究纳入 120 人。"],
                            explanation="全文两处的纳入人数不同。", suggestion="核对纳入人数。")
        client = Mock()
        client.responses.parse.side_effect = lambda **kwargs: response(
            ReviewReport(summary="已核对。", issues=[issue] if kwargs["input"] == article else []))
        with patch("review.REVIEW_BLOCK_SIZE", 75):
            result = review_document(client, article)
        self.assertTrue(result.complete)
        self.assertEqual(result.report.issues[0].related_quotes, ["研究纳入 120 人。"])
        blocks = [article[start:end] for start, end in review_blocks(article, 75)]
        self.assertEqual("".join(blocks), article)
        self.assertCountEqual([call.kwargs["input"] for call in client.responses.parse.call_args_list], [article, *blocks])

    def test_failed_block_is_reported_without_discarding_completed_work(self):
        article = "这是一段需要核对的项目说明。\n" * 5 + "这里的结论需要根据原始记录核对。"
        missing = next(iter(review_blocks(article, 30)))
        client = Mock()
        client.responses.parse.side_effect = lambda **kwargs: response(
            ReviewReport(summary="已核对部分。", issues=[]),
            status="incomplete" if kwargs["input"] == article[slice(*missing)] else "completed",
        )
        with patch("review.REVIEW_BLOCK_SIZE", 30):
            result = review_document(client, article)
        self.assertFalse(result.complete)
        self.assertTrue(result.reviewed_whole)
        self.assertTrue(result.skipped_paragraphs)


class PageTests(unittest.TestCase):
    def setUp(self):
        self.factory = patch("openai.OpenAI")
        self.client = self.factory.start().return_value
        self.client.api_key = "test-placeholder-credential-only"
        self.addCleanup(self.factory.stop)
        self.client.responses.parse.return_value = response()
        self.page = AppTest.from_file(
            str(Path(__file__).resolve().parents[1] / "app.py"),
            default_timeout=15,
        ).run()
        self.page.switch_page("views/single.py").run()
        self.page.sidebar.text_input[0].set_value("test-placeholder-credential-only")
        self.page.text_area(key="article_input").set_value(ARTICLE)

    def submit(self):
        self.page.button(key="review_article").click().run()
        self.assertFalse(self.page.exception)
        self.finish_content()

    def finish_content(self):
        try:
            run = self.page.session_state["manuscript_result"]
        except KeyError:
            return
        if run.task is not None:
            run.task.future.result(timeout=8)
            self.page.run()
            self.assertFalse(self.page.exception)

    def test_cards_persist_and_edited_article_hides_old_report(self):
        self.submit()
        self.assertEqual(self.page.metric[0].value, "1")
        values = [item.value for item in self.page.text]
        self.assertIn(REPORT.issues[0].quote, values)
        self.assertIn(REPORT.issues[0].explanation, values)
        self.assertIn(REPORT.issues[0].suggestion, values)
        self.page.run()
        self.assertEqual(len(self.page.success), 1)
        self.client.responses.parse.assert_called_once()
        self.page.text_area(key="article_input").set_value("修改后的另一篇文章").run()
        self.assertFalse(self.page.metric)
        self.assertIn("文章已修改", self.page.info[0].value)

    def test_no_issues_has_explicit_message(self):
        self.client.responses.parse.return_value = response(
            ReviewReport(summary="未发现明显问题。", issues=[]))
        self.submit()
        self.assertEqual(self.page.metric[0].value, "0")
        self.assertIn("未发现明显逻辑问题", self.page.info[0].value)

    def test_examples_replace_input_clear_results_and_do_not_call_api(self):
        self.submit()
        for name, fragment in (("正确文本", "80%"), ("逻辑矛盾", "16周岁"), ("数字冲突", "90%")):
            self.page.button(key="example_" + name).click().run()
            self.assertFalse(self.page.exception)
            self.assertIn(fragment, self.page.text_area(key="article_input").value)
            self.assertFalse(self.page.metric)
            self.assertFalse(self.page.code)
            self.assertFalse(self.page.success)
        self.client.responses.parse.assert_called_once()

    def test_unmatched_quote_is_flagged(self):
        invalid_quote = REPORT.model_copy(deep=True)
        invalid_quote.issues[0].quote = "原文没有出现过的内容"
        self.client.responses.parse.return_value = response(invalid_quote)
        self.submit()
        self.assertIn("未能在原文中逐字匹配", self.page.warning[0].value)

    def test_failed_retry_clears_previous_success(self):
        self.submit()
        self.client.responses.parse.side_effect = RuntimeError(
            "test failure " + self.client.api_key)
        self.submit()
        self.assertFalse(self.page.success)
        self.assertFalse(self.page.metric)
        self.assertEqual(len(self.page.error), 1)
        self.assertNotIn(self.client.api_key, self.page.code[0].value)

    def test_missing_input_or_short_key_does_not_call_api(self):
        self.page.text_area(key="article_input").set_value(" ")
        self.submit()
        self.assertTrue(self.page.warning)
        self.page.text_area(key="article_input").set_value(ARTICLE)
        self.page.sidebar.text_input[0].set_value("x")
        self.submit()
        self.assertTrue(self.page.error)
        self.client.responses.parse.assert_not_called()

    def test_refusal_shows_warning_without_success(self):
        self.client.responses.parse.return_value = response(output=[
            SimpleNamespace(content=[SimpleNamespace(type="refusal")])])
        self.submit()
        self.assertTrue(self.page.warning)
        self.assertFalse(self.page.success)

    def test_local_check_works_without_key_or_api(self):
        self.page.sidebar.text_input[0].set_value("")
        self.page.button(key="check_numbers").click().run()
        self.assertFalse(self.page.exception)
        self.client.responses.parse.assert_not_called()
        self.assertIn("8 ÷ 10 × 100% = 80%", [item.value for item in self.page.code])
        self.assertTrue(any("数值不一致" in item.value for item in self.page.markdown))
        self.assertFalse(self.page.error)

    def test_local_check_updates_and_hides_stale_formula(self):
        self.page.button(key="check_numbers").click().run()
        self.page.text_area(key="article_input").set_value(ARTICLE.replace("90%", "80%")).run()
        self.assertFalse(self.page.code)
        self.page.button(key="check_numbers").click().run()
        self.assertFalse(self.page.exception)
        self.assertTrue(any("✅ 数值一致" in item.value for item in self.page.markdown))

    def test_local_check_survives_api_failure(self):
        self.client.responses.parse.side_effect = RuntimeError("test failure")
        self.submit()
        self.assertEqual(len(self.page.error), 1)
        self.assertIn("8 ÷ 10 × 100% = 80%", [item.value for item in self.page.code])

    def test_unsupported_sentence_is_explicit(self):
        self.page.text_area(key="article_input").set_value("文章没有可计算的比例。")
        self.page.button(key="check_numbers").click().run()
        self.assertFalse(self.page.exception)
        self.assertTrue(any("暂未匹配" in item.value for item in self.page.caption))
        self.assertFalse(self.page.code)

    def test_widget_sends_all_paragraphs_and_displays_both_locations(self):
        first, last = "受试者共有 120 人。", "结论写的是 100 人。"
        text = f"样本情况\n\n{first}\n\n研究使用统一问卷。\n\n{last}"
        self.page.text_area(key="article_input").set_value(text)
        self.client.responses.parse.return_value = response(ReviewReport(summary="样本人数需核对。", issues=[ReviewIssue(
            category="数字冲突", quote=last, related_quotes=[first], explanation="两个数字不同。", suggestion="核对样本口径。",
        )]))
        self.submit()
        self.assertEqual(self.client.responses.parse.call_args.kwargs["input"], text)
        captions = [item.value for item in self.page.caption]
        self.assertIn("原文位置 · 第 4 段", captions)
        self.assertIn("相关原文 · 第 2 段", captions)

    def test_format_result_is_available_while_content_review_waits(self):
        release = Event()

        def delayed_response(**kwargs):
            release.wait(timeout=8)
            return response()

        self.client.responses.parse.side_effect = delayed_response
        self.page.text_area(key="article_input").set_value(ARTICLE + "\n结果见图2。")
        self.page.checkbox(key="manuscript_format").set_value(True)
        try:
            self.page.button(key="review_article").click().run()
            self.assertFalse(self.page.exception)
            self.assertTrue(any("AI 内容审查进行中" in item.value for item in self.page.info))
            self.assertIn("图2", self.page.radio(key="proof_item").options[0])
        finally:
            release.set()
        self.finish_content()
        self.page.session_state["manuscript_result_view"] = "内容审查"
        self.page.run()
        self.assertIn(REPORT.issues[0].quote, [item.value for item in self.page.text])
        self.assertFalse(self.page.exception)

    def test_report_can_carry_pasted_manuscript_to_comparison(self):
        self.page.button(key="check_numbers").click().run()
        next(button for button in self.page.button if button.label == "用当前稿件去对照").click().run()
        self.assertFalse(self.page.exception)
        self.assertEqual(self.page.text_area(key="compare_a").value, ARTICLE)
        self.assertEqual(self.page.text_area(key="compare_b").value, "")


if __name__ == "__main__":
    unittest.main()
