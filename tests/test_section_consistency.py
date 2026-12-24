import json
import unittest

from author_review import findings
from project_store import read_version
from proofreading import audit
from section_consistency import cross_section_issues


def rows(text):
    return [(p, "", None, (), None) for p in text.splitlines()]


class SectionConsistencyTests(unittest.TestCase):
    def test_reported_rates_keep_both_quotes_in_reader(self):
        data = rows("摘要：本研究通过率为75%。\n结果\n通过率为65%。")
        issue, = audit(data, [])
        self.assertEqual(issue[:3], (3, "跨章节数据待核实", "通过率为65%。"))
        current, = findings(dict(rows=data, issues=[issue]), {})
        self.assertEqual(current.section, "结果")
        self.assertIn("摘要 · 第 1 段", current.evidence)
        self.assertIn("本研究通过率为75%。", current.evidence)

    def test_counts_yield_auditable_rate(self):
        issue, = cross_section_issues(rows("摘要\n通过率为75%。\n研究结果\n120人参加，78人通过。"))
        self.assertIn("78 ÷ 120", issue[3])
        self.assertIn("65.00%", issue[3])

    def test_same_stage_count_different_across_sections(self):
        issue, = cross_section_issues(rows("研究方法\n本研究最终纳入120人。\n结论\n最终纳入108人。"))
        self.assertIn("最终纳入120人", issue[3])
        group_issue, = cross_section_issues(rows("方法\n实验组共60人。\n结果\n实验组59人。"))
        self.assertIn("实验组样本量", group_issue[3])

    def test_ignore_incomparable_or_equivalent_claims(self):
        pairs = [
            ("本研究招募120人。", "最终纳入108人。"),
            ("实验组通过率为75%。", "对照组通过率为65%。"),
            ("通过率为67%。", "3人参加，2人通过。"),
            ("样本量为100。", "样本量为100。"),
            ("既往研究通过率为75%。", "通过率为65%。"),
            ("通过率为75%。", "参考文献\n通过率为65%。"),
            ("通过率为75%。", "随访期\n通过率为65%。"),
            ("通过率为75%。通过率为80%。", "通过率为65%。"),
        ]
        for first, second in pairs:
            with self.subTest(first=first, second=second):
                self.assertFalse(cross_section_issues(rows(f"摘要\n{first}\n结果\n{second}")))

    def test_legacy_record_gains_check_without_duplicating_or_replacing_notes(self):
        data = rows("摘要：通过率为75%。\n结论：通过率为65%。")
        old_issue = [1, "待核实", "75%", "既有依据"]
        legacy = dict(rows=data, issues=[old_issue], rules=1)
        updated = read_version(json.dumps(legacy))
        self.assertEqual(len(updated["issues"]), 2)
        self.assertIn(old_issue, updated["issues"])
        self.assertEqual(updated, read_version(json.dumps(updated)))
