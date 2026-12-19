"""What reviews of delivered code taught whoever writes: counted per repository and for
the method, with no identifier of any delivery, and handed back to the writers."""
import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
import unittest.mock

import lessons
from i18n import t


def left(thread, rule=None, again=None, kind="unhandled_state", scope="repository"):
    return {"thread": thread, "again": again, "rule": rule or "", "kind": kind, "scope": scope}


EMPTY = "When a list can come back empty, render the empty state before the first row is read."
SIBLING = "When a comparison is fixed at one call, search the module for the same comparison."


class Ledgers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.env = dict(os.environ)
        os.environ["TASK_REVIEW_HOJE"] = "2026-12-20"

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)
        self.tmp.cleanup()

    def record(self, item, found, repo="repo-x", **kw):
        return lessons.record(repo, item, found, root=self.root, **kw)

    def ledger(self, name="repo-x"):
        return json.loads((self.root / f"{name}.lessons.json").read_text(encoding="utf-8"))["lessons"]


class TestWhatARoundLeaves(unittest.TestCase):
    def test_only_a_fixed_thread_that_carries_a_lesson_leaves_one(self):
        threads = [
            {"id": "T1", "outcome": "fixed", "lesson": {"again": None, "rule": EMPTY, "kind": "unhandled_state",
                                                        "scope": "repository"}},
            {"id": "T2", "outcome": "refuted", "lesson": {"rule": "never mind", "kind": "other"}},
            {"id": "T3", "outcome": "fixed", "lesson": None},
            {"id": "T4", "outcome": "fixed", "lesson": {"again": "L3"}},
            {"id": "T5", "outcome": "fixed", "lesson": {"rule": "  ", "again": ""}},
            {"id": "T6", "outcome": "fixed", "lesson": {"rule": "x", "kind": "made-up", "scope": "galaxy"}}]
        self.assertEqual(lessons.of_round(threads), [
            left("T1", EMPTY), left("T4", again="L3", kind="other"),
            left("T6", "x", kind="other", scope="repository")])


class TestCounting(Ledgers):
    def test_a_new_lesson_is_filed_under_the_repository_with_an_id_and_no_identifier(self):
        out = self.record("ITEM-1", [left("T1", EMPTY)])
        self.assertEqual((out["new"], out["again"], out["lessons"]), (1, 0, [{"id": "L1", "thread": "T1", "new": True}]))
        (entry,) = self.ledger()
        self.assertEqual((entry["id"], entry["kind"], entry["rule"], entry["seen"], entry["first"], entry["state"]),
                         ("L1", "unhandled_state", EMPTY, 1, "2026-12-20", "standing"))
        self.assertNotIn("ITEM-1", json.dumps(self.ledger()), "the delivery is counted, never named")
        self.assertEqual(out["paths"], [str(self.root / "repo-x.lessons.json")])

    def test_what_names_one_delivery_is_redacted_from_the_rule(self):
        self.record("52468", [left("T1", "As item 52468 showed in !820 at a1b2c3d4e5, check   the empty list; "
                                         "the 3 callers and the facade agree.")],
                    identifiers=(("52468", "<item>"), ("820", "<proposal>")))
        self.assertEqual(self.ledger()[0]["rule"], "As item <item> showed in !<proposal> at <sha>, check the empty "
                         "list; the 3 callers and the facade agree.")

    def test_the_same_round_concluded_twice_teaches_nothing_twice(self):
        self.record("ITEM-1", [left("T1", EMPTY)])
        out = self.record("ITEM-1", [left("T1", EMPTY)])
        self.assertEqual((out["new"], out["again"], out["paths"], self.ledger()[0]["seen"]), (0, 0, [], 1))

    def test_named_again_or_said_again_in_the_same_words_it_is_counted_not_written_twice(self):
        self.record("ITEM-1", [left("T1", EMPTY)])
        out = self.record("ITEM-2", [left("T3", again="L1"), left("T4", EMPTY.upper().replace(",", " ,"))])
        self.assertEqual((out["new"], out["again"]), (0, 2))
        (entry,) = self.ledger()
        self.assertEqual((entry["seen"], len(entry["deliveries"])), (3, 2))

    def test_twice_on_one_delivery_is_one_delivery(self):
        self.record("ITEM-1", [left("T1", EMPTY), left("T2", again="L1")])
        (entry,) = self.ledger()
        self.assertEqual((entry["seen"], len(entry["deliveries"])), (2, 1), "an incident twice is not a pattern")

    def test_again_naming_nothing_on_file_falls_back_to_its_rule_or_is_dropped(self):
        out = self.record("ITEM-1", [left("T1", SIBLING, again="L9"), left("T2", again="L8")])
        self.assertEqual((out["new"], [e["rule"] for e in self.ledger()]), (1, [SIBLING]))

    def test_a_lesson_of_the_method_is_kept_apart_and_numbered_apart(self):
        out = self.record("ITEM-1", [left("T1", EMPTY), left("T2", SIBLING, kind="sibling_unreached", scope="method")])
        self.assertEqual([x["id"] for x in out["lessons"]], ["L1", "M1"])
        self.assertEqual([e["id"] for e in self.ledger("_method")], ["M1"])
        self.assertEqual(sorted(out["paths"]), sorted(str(self.root / f"{n}.lessons.json") for n in ("repo-x", "_method")))


class TestWhatAWriterIsHanded(Ledgers):
    def test_nothing_on_file_is_nothing_handed(self):
        self.assertEqual(lessons.reading_for_writers("repo-x", self.root), "")

    def test_the_repository_s_and_the_method_s_with_what_recurs_first(self):
        self.record("ITEM-1", [left("T1", EMPTY), left("T2", SIBLING, kind="sibling_unreached", scope="method")])
        self.record("ITEM-2", [left("T1", again="M1")])
        self.record("ITEM-9", [left("T1", "A lesson of another repository.")], repo="repo-y")
        self.assertEqual(lessons.reading_for_writers("repo-x", self.root),
                         f"- [M1 · sibling_unreached · {t('lessons.deliveries', n=2)}] {SIBLING}\n"
                         f"- [L1 · unhandled_state · {t('lessons.once')}] {EMPTY}\n")
        self.assertEqual(lessons.reading_for_writers("repo-y", self.root).count("\n"), 2,
                         "its own lesson and the method's — never another repository's")

    def test_it_is_cut_by_whole_lines_and_says_how_many_it_left_out(self):
        self.record("ITEM-1", [left(f"T{i}", f"Rule number {i}: " + "word " * 30) for i in range(1, 9)])
        handed = lessons.reading_for_writers("repo-x", self.root, cap=600)
        kept = [x for x in handed.splitlines() if x.startswith("- [L")]
        self.assertTrue(0 < len(kept) < 8)
        self.assertEqual(handed.splitlines()[-1], t("lessons.left_out", n=8 - len(kept)))
        self.assertTrue(all(x.endswith("word") for x in kept), "no line cut in the middle")

    def test_a_retired_lesson_is_not_handed_and_stands_again_when_a_review_meets_it_again(self):
        self.record("ITEM-1", [left("T1", EMPTY)])
        lessons.retire("repo-x", "L1", "the writer agent says it", root=self.root)
        self.assertEqual(lessons.reading_for_writers("repo-x", self.root), "")
        self.assertEqual(self.ledger()[0]["retired"], {"on": "2026-12-20", "reason": "the writer agent says it"})
        out = self.record("ITEM-2", [left("T1", again="L1")])
        self.assertEqual((out["again"], self.ledger()[0]["state"], self.ledger()[0]["came_back"]),
                         (1, "standing", "2026-12-20"))
        self.assertIn("[L1 ", lessons.reading_for_writers("repo-x", self.root))
        with self.assertRaises(KeyError):
            lessons.retire("repo-x", "L7", "x", root=self.root)


class TestTheCommand(Ledgers):
    def run_it(self, *argv):
        out = io.StringIO()
        with unittest.mock.patch.object(lessons, "dir_knowledge", return_value=self.root), \
                unittest.mock.patch.object(sys, "argv", ["lessons.py", *argv]), contextlib.redirect_stdout(out):
            code = lessons.main()
        return code, out.getvalue()

    def test_list_prints_every_ledger_with_the_method_s_last_and_says_what_a_pattern_is_for(self):
        self.assertEqual(self.run_it("list"), (0, t("lessons.none") + "\n"))
        self.record("ITEM-1", [left("T1", EMPTY), left("T2", SIBLING, scope="method")])
        code, out = self.run_it("list")
        self.assertEqual(code, 0)
        self.assertLess(out.index("repo-x  ·"), out.index(t("lessons.of_method")))
        self.assertIn(f"[L1 · unhandled_state · {t('lessons.once')}] {EMPTY}", out)
        self.assertIn(t("lessons.candidates", n=2), out)

    def test_retire_takes_one_out_and_list_all_still_shows_it(self):
        self.record("ITEM-1", [left("T1", EMPTY)])
        self.assertEqual(self.run_it("retire", "--repo", "repo-x", "--id", "L1", "--reason", "in the profile"),
                         (0, t("lessons.retired", id="L1", rule=EMPTY) + "\n"))
        self.assertEqual(self.run_it("list")[1], t("lessons.none") + "\n")
        self.assertIn(t("lessons.is_retired", reason="in the profile"), self.run_it("list", "--all")[1])
        code, out = self.run_it("retire", "--method", "--id", "M4", "--reason", "x")
        self.assertEqual((code, out), (1, t("lessons.unknown", id="M4", path=self.root / "_method.lessons.json") + "\n"))


if __name__ == "__main__":
    unittest.main()
