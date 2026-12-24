import sqlite3
import unittest

from author_review import (
    findings, history, init_review, last_position, remember_position,
    save_review, sync_reviews,
)


def manuscript(lines, issues):
    return {"rows": [(line, "", None, (), None) for line in lines], "issues": issues}


class AuthorReviewTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE projects(id INTEGER PRIMARY KEY);
            CREATE TABLE versions(id INTEGER PRIMARY KEY, project INTEGER REFERENCES projects ON DELETE CASCADE);
            INSERT INTO projects VALUES (1),(2);
            INSERT INTO versions VALUES (10,1),(11,1),(20,2);
        """)
        init_review(self.db)
        init_review(self.db)

    def test_duplicate_positions_and_uncertain_inheritance(self):
        data = manuscript(["参见表2，另见表2。"], [(1, "待核实", "表2", "缺题注")] * 2)
        items = findings(data, {})
        self.assertEqual([x.start for x in items], [2, 7])
        self.assertNotEqual(items[0].key, items[1].key)
        save_review(self.db, 10, items[1], "已核实", "附件二")
        self.assertEqual(sync_reviews(self.db, 10, items)[items[0].key].note, "")
        new = findings(manuscript(["参见表2，另见表2。"], [(1, "待核实", "表2", "缺题注")]), {})
        state = sync_reviews(self.db, 11, new, 10, items)[new[0].key]
        self.assertEqual((state.status, state.previous_note), ("待核实", ""))

    def test_moved_and_changed_notes_are_frozen(self):
        old = findings(manuscript(["结果。78/120=75%。", "见表2。"], [
            (1, "确定错误", "78/120=75%", "应为65%"), (2, "待核实", "表2", "缺题注")
        ]), {})
        for item in old:
            save_review(self.db, 10, item, "已核实", "上稿备注")
        new = findings(manuscript(["见表2。", "结果。78/120=74%。"], [
            (2, "确定错误", "78/120=74%", "应为65%"), (1, "待核实", "表2", "缺题注")
        ]), {})
        states = sync_reviews(self.db, 11, new, 10, old)
        unchanged, changed = new
        self.assertEqual((states[unchanged.key].status, states[unchanged.key].origin_version), ("已核实", 10))
        self.assertEqual((states[changed.key].status, states[changed.key].previous_note), ("待核实", "上稿备注"))
        save_review(self.db, 10, old[0], "待修改", "后来补充")
        again = sync_reviews(self.db, 11, new, 10, old)
        self.assertEqual(again[changed.key].previous_note, "上稿备注")
        save_review(self.db, 11, changed, "待修改", "新稿备注")
        self.assertEqual(sync_reviews(self.db, 11, new)[changed.key].previous_note, "上稿备注")

    def test_source_order_and_missing_sources(self):
        data = manuscript(["结果与开放来源高度重合。"], [])
        def scan(names):
            return {"sources": [(n, data["rows"][0][0]) for n in names],
                    "fresh": {"items": [(n, 0, 8, 0, 8) for n in names]}}
        old = findings(data, scan(["乙", "甲"]))
        marked = next(x for x in old if x.source == "甲")
        save_review(self.db, 10, marked, "待修改", "引注")
        shuffled = findings(data, scan(["甲", "乙"]))
        states = sync_reviews(self.db, 10, shuffled)
        self.assertEqual(states[marked.key].note, "引注")
        rest = findings(data, scan(["乙"]))
        self.assertEqual([r["note"] for r in history(self.db, 10, rest)], ["引注"])
        self.assertFalse(history(self.db, 10, shuffled))
        new = findings(data, scan(["甲", "丙"]))
        self.assertEqual(sync_reviews(self.db, 11, new, 10, old)[marked.key].status, "待修改")

    def test_cursor_and_cascade(self):
        remember_position(self.db, 10, "first")
        remember_position(self.db, 20, "")
        remember_position(self.db, 11, "second")
        remember_position(self.db, 10, "first")
        self.assertEqual(last_position(self.db), (1, 10, "first"))
        self.assertEqual(last_position(self.db, project=2), (2, 20, ""))
        self.assertEqual(last_position(self.db, version=11), (1, 11, "second"))
        self.db.execute("DELETE FROM projects WHERE id=1")
        self.assertEqual(last_position(self.db), (2, 20, ""))

    def test_minor_edit_keeps_prior_note_for_new_review(self):
        old = findings(manuscript(["全部样本的通过率见表2。"], [(1, "待核实", "表2", "缺少题注")]), {})
        save_review(self.db, 10, old[0], "已核实", "在附表")
        new = findings(manuscript(["全部样本的总体通过率见表2。"], [(1, "待核实", "表2", "缺少题注")]), {})
        review = sync_reviews(self.db, 11, new, 10, old)[new[0].key]
        self.assertEqual((review.status, review.note, review.previous_note), ("待核实", "", "在附表"))


if __name__ == "__main__":
    unittest.main()
