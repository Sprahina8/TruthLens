import unittest
from unittest.mock import patch
from types import SimpleNamespace

from online_validation import run_checks, check_connection, key_notice, failure_notice
from compare import Difference


class OnlineChecks(unittest.TestCase):
    def test_nested_and_direct_errors_are_classified_without_echoing_secrets(self):
        for msg, category in [
            ("Incorrect API key provided", "未认可"),
            ("You have insufficient permissions. Missing scopes: api.model.read", "权限"),
            ("IP not authorized", "网络"),
            ("You must be a member of an organization", "加入"),
            ("Project does not match", "项目与密钥"),
            ("Organization mismatch", "组织与密钥"),
            ("Missing bearer authentication", "授权头"),
            ("Account deactivated", "停用"),
            ("Other", "访问限制"),
        ]:
            for nested in (True,False):
                body = {"message":msg+" private-data"}
                err = SimpleNamespace(status_code=401, body={"error":body} if nested else body)
                result = failure_notice(err)
                self.assertIn(category,result)
                self.assertNotIn("private-data",result)

    def test_connection_check_does_not_run_generation_or_expose_server_details(self):
        from unittest.mock import Mock
        client = Mock()
        exc = RuntimeError("do not expose")
        exc.status_code, exc.code = 401, "invalid_api_key"
        client.models.retrieve.side_effect = exc
        result = check_connection(client)
        self.assertIn("401",result)
        self.assertIn("签发平台",result)
        self.assertNotIn("do not expose",result)
        client.models.retrieve.assert_called_once_with("gpt-4.1-mini")
        self.assertFalse(client.responses.mock_calls)

    def test_malformed_paste_is_not_echoed(self):
        for value in ("Bearer test_value","'test_value'","test_value...","test_value 123"):
            self.assertTrue(key_notice(value))
            self.assertNotIn("test_value",key_notice(value))
        self.assertEqual(key_notice("test_value"),"")

    def test_model_error_does_not_leak_or_attempt_second_call(self):
        error = RuntimeError("sensitive")
        error.status_code = 401
        with patch("online_validation.review_document", side_effect=error), patch("online_validation.compare_images") as call:
            results = run_checks(None, (b"a", b"b"))
        call.assert_not_called()
        self.assertIn("授权失败",results["稿件审查"])
        self.assertNotIn("sensitive", str(results))

    def test_evidence_required_for_both_checks(self):
        issue = SimpleNamespace(quote="78人通过", related_quotes=[], explanation="65%", suggestion="")
        review = SimpleNamespace(complete=True, report=SimpleNamespace(issues=[issue]))
        image = SimpleNamespace(unreadable=False)
        diff = Difference("日期", "12月21日", "12月23日", "", "A图1", "B图1")
        with patch("online_validation.review_document",return_value=review), \
             patch("online_validation.read_material"), \
             patch("online_validation.compare_images",return_value=([diff],0,{"A图1":image,"B图1":image})):
            a = run_checks(None,(b"a",b"b"))
            self.assertIn("需复核",a["稿件审查"])
            self.assertIn("通过",a["图文对照"])
            issue.related_quotes = ["120人参加","通过率为75%"]
            image.unreadable=True
            b = run_checks(None,(b"a",b"b"))
            self.assertIn("通过",b["稿件审查"])
            self.assertIn("需复核",b["图文对照"])
