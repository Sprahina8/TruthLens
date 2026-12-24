import unittest

from numeric_check import check_pass_rates


def article(total, passed, rate):
    return f"共有{total}人参加测试，其中{passed}人通过，因此通过率为{rate}%。"


class NumericTests(unittest.TestCase):
    def test_incorrect_rate_has_reproducible_formula(self):
        result, = check_pass_rates(article(10, 8, 90))
        self.assertEqual(result.status, "mismatch")
        self.assertEqual(result.formula, "8 ÷ 10 × 100% = 80%")
        self.assertIn("原文为90%", result.explanation)

    def test_correct_zero_and_all_pass(self):
        for total, passed, rate in [(10, 8, 80), (10, 0, 0), (10, 10, 100)]:
            with self.subTest(total=total, passed=passed, rate=rate):
                self.assertEqual(check_pass_rates(article(total, passed, rate))[0].status, "match")

    def test_rounding_uses_claimed_precision(self):
        for total, passed, rate in [(3, 2, "66.7"), (3, 2, "66.67"), (8, 1, "13")]:
            with self.subTest(rate=rate):
                result, = check_pass_rates(article(total, passed, rate))
                self.assertEqual(result.status, "match")
                self.assertIn("≈", result.formula)

    def test_wrong_rounding_is_not_accepted(self):
        self.assertEqual(check_pass_rates(article(3, 2, "66.6"))[0].status, "mismatch")

    def test_zero_denominator_and_impossible_counts(self):
        for total, passed, rate in [(0, 0, 0), (10, 11, 100), (10, 8, 120)]:
            with self.subTest(total=total, passed=passed, rate=rate):
                result, = check_pass_rates(article(total, passed, rate))
                self.assertEqual(result.status, "invalid")
                self.assertEqual(result.formula, "")

    def test_ambiguous_or_unsupported_inputs_are_not_guessed(self):
        examples = [
            "共有10人参加测试。8人通过，通过率为90%。",
            "共有10人参加测试，其中8人未通过，因此通过率为80%。",
            "共有约10人参加测试，其中8人通过，因此通过率为80%。",
            "共有10人参加测试，其中8人通过，因此通过率至少为70%。",
            "共有10人参加测试，其中8人通过；另一组通过率为90%。",
            "A组共有10人参加测试，B组有8人通过，因此通过率为80%。",
            article(-10, 8, 80), article("10.5", 8, 80),
            "共有十人参加测试，其中八人通过，因此通过率为80%。",
            "错误示例：" + article(10, 8, 90),
            "", "这篇文章没有数字。",
        ]
        for text in examples:
            with self.subTest(text=text):
                self.assertEqual(check_pass_rates(text), [])

    def test_separate_complete_sentences_are_checked_independently(self):
        results = check_pass_rates(article(10, 8, 90) + article(20, 10, 50))
        self.assertEqual([item.status for item in results], ["mismatch", "match"])
        self.assertIn("10 ÷ 20", results[1].formula)

    def test_spacing_and_supported_variants(self):
        text = "本次考试，共 20 人参加考试,其中 10 人通过,所以通过率为50.00％。"
        result, = check_pass_rates(text)
        self.assertEqual(result.status, "match")
        self.assertEqual(result.formula, "10 ÷ 20 × 100% = 50.00%")

    def test_large_counts_and_fine_precision(self):
        result, = check_pass_rates(article(999999999999, 333333333333, "33.333333"))
        self.assertEqual(result.status, "match")


if __name__ == "__main__":
    unittest.main()
