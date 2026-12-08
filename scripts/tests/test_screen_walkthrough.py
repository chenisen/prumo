"""The walk of the screen: a delivery that changed a screen is approved by somebody who
has seen that screen.

The usability reader writes the steps; a person takes them on the running interface and
says so, or waives them for this delivery with a reason. Until one of the two is on
record the approval waits — and the record is a person's, never the review's own."""
import argparse
import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import common
import review
import run
from common import (EXPERIENCE_FILE, EXPERIENCE_REVIEWER, PRUMO_ROOT, WALKED, WALKTHROUGH_FILE,
                    WALKTHROUGH_ITEM, WALK_SKIPPED, screen_walk)
from i18n import t
from judge import APPROVED, INTERVENTION, judge_delivery
from render import build_report

try:
    from tests.test_validate_profile import minimal_profile
except ImportError:
    from test_validate_profile import minimal_profile

STEPS = [{"screen": "Orders, the renewal of a customer with a mobile plan", "do": "open the catalogue",
          "look_at": "the notice above the list", "expect": "it says how many lines the order takes"},
         {"screen": "the same catalogue, with the limit reached", "do": "click another mobile plan",
          "look_at": "the card", "expect": "it does not select, and the notice says why"}]
PROFILE = {"profile": "repo-x", "status": "confirmed"}


def judged(walkthrough, resolutions=()):
    return judge_delivery(PROFILE, [], [], [], {"suite": "green"}, {}, list(resolutions),
                          "2026-12-08", walkthrough=walkthrough)


def walk(steps=STEPS, asked=True, record=None):
    return {"steps": list(steps), "asked": asked, "record": record}


class TestTheApprovalWaitsForThePersonWhoWalks(unittest.TestCase):
    def test_a_walk_nobody_took_holds_the_approval_as_one_route_of_its_own(self):
        v = judged(walk())
        self.assertEqual(v["verdict"], INTERVENTION)
        self.assertEqual([(r["type"], r["items"], r["origin"]) for r in v["routes"]],
                         [("screen_walkthrough", [WALKTHROUGH_ITEM], "delivery")])
        closed = [g["number"] for g in v["gates"] if not g["passed"]]
        self.assertEqual(closed, [5])

    def test_a_walk_a_person_took_holds_nothing(self):
        self.assertEqual(judged(walk(record={"state": WALKED, "by": "someone"}))["verdict"], APPROVED)

    def test_a_walk_a_person_waived_for_this_delivery_holds_nothing(self):
        v = judged(walk(record={"state": WALK_SKIPPED, "by": "someone", "reason": "copy only"}))
        self.assertEqual(v["verdict"], APPROVED)

    def test_a_review_prepared_without_it_is_not_held_by_it(self):
        self.assertEqual(judged(walk(asked=False))["verdict"], APPROVED)

    def test_a_delivery_with_no_screen_to_walk_is_not_held(self):
        self.assertEqual(judged(walk(steps=[]))["verdict"], APPROVED)

    def test_a_caller_that_does_not_know_charges_nothing(self):
        self.assertEqual(judged(None)["verdict"], APPROVED)

    def test_the_evidence_recorded_on_the_item_closes_it_like_any_other_route(self):
        v = judged(walk(), resolutions=[{"type": "evidence", "item": WALKTHROUGH_ITEM,
                                         "text": "walked in dev"}])
        self.assertEqual(v["verdict"], APPROVED)

    def test_the_route_says_whose_it_is_and_what_closes_it(self):
        route = judged(walk())["routes"][0]
        self.assertEqual(route["owner"], t("verdict.routes.screen_walkthrough"))
        self.assertIn("review.py walkthrough", route["closes_when"])
        self.assertIn("2 step(s)", " ".join(route["details"]))


class Installation(unittest.TestCase):
    """A whole installation on disk, with one package already concluded: the walk is
    recorded by the same scripts a person's review runs."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        for d in ("repositories/repo-x", "reports", "profiles", "packages/pkg-1"):
            (root / d).mkdir(parents=True)
        (root / "profiles" / "repo-x.yml").write_text(yaml.safe_dump(minimal_profile(
            status="confirmed", confirmed_by="someone", confirmed_at="2026-10-28")), encoding="utf-8")
        (root / "prumo.yml").write_text(
            "prumo: 1\nlanguage: en\nowner: Jane Doe\n"
            "paths:\n  repositories: ./repositories\n  profiles: ./profiles\n  reports: ./reports\n"
            "tracker:\n  type: businessmap\n  url: \"https://example.invalid/cards/{id}\"\n"
            "forge:\n  type: gitlab\n", encoding="utf-8")
        self.root, self.package = root, root / "packages" / "pkg-1"
        self.env = dict(os.environ)
        os.environ["PRUMO_CONFIG"] = str(root / "prumo.yml")
        os.environ.pop("TASK_REVIEW_RESPONSAVEL", None)
        common.cfg.cache_clear()
        self.put("manifest.json", {
            "repo": "repo-x", "origin": "feature", "merge_base": "8c75e543bed3549a",
            "head_sha": "12ebb32366c0b30b", "item": {"id": "12345"},
            "base": {"ref": "origin/main", "sha": "8c75e543bed3549a", "source": "profile"}})
        self.put("classes.json", [])
        self.put("size.json", {"lines": 40, "band": "ideal"})
        self.put("capabilities.json", {"checks": {}, "proof_registry": {"type": "absent"},
                                       "conventions": [], "warnings": []})
        self.put("evidence.json", {"suite": "green"})
        self.put("findings.json", [])
        self.put("plan.json", {"reviewers": [{"agent": EXPERIENCE_REVIEWER, "slice": "interface"}],
                               "skipped": []})
        self.put(EXPERIENCE_FILE, {"journey": "an attendant renewing a contract",
                                   "reading": "the limit is said before the refusal",
                                   "strengths": [], "on_screen": [], "walkthrough": STEPS, "round": 1})

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)
        common.cfg.cache_clear()
        self.tmp.cleanup()

    def put(self, name, data, package=None):
        (pathlib.Path(package or self.package) / name).write_text(json.dumps(data), encoding="utf-8")

    def read(self, name):
        return json.loads((self.package / name).read_text(encoding="utf-8"))

    def script(self, name):
        done = subprocess.run([sys.executable, str(PRUMO_ROOT / "scripts" / name),
                               "--package", str(self.package)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr[-1500:])

    def judge_and_render(self):
        self.script("judge.py")
        self.script("render.py")

    def record(self, **kw):
        args = argparse.Namespace(package=str(self.package), done=False, skip=False,
                                  note=None, reason=None)
        vars(args).update(kw)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = review.walkthrough(args)
        return code, out.getvalue()


class TestAPersonRecordsTheWalk(Installation):
    def test_until_they_do_the_package_is_held_and_the_report_prints_the_steps(self):
        self.judge_and_render()
        self.assertEqual(self.read("verdict.json")["verdict"], INTERVENTION)
        first = (self.package / "report.md").read_text(encoding="utf-8").split("\n---\n")[0]
        self.assertIn(t("report.walk_pending", n=2), first)
        self.assertIn("open the catalogue", first)
        self.assertIn("it says how many lines the order takes", first)
        self.assertIn(t("item_meaning.screen_walkthrough"), first)

    def test_done_signs_the_record_approves_and_files_the_report_again(self):
        self.judge_and_render()
        code, out = self.record(done=True, note="saw the notice on both lists")
        self.assertEqual(code, 0)
        kept = self.read(WALKTHROUGH_FILE)
        self.assertEqual((kept["state"], kept["by"], kept["head_sha"], kept["steps"]),
                         (WALKED, "Jane Doe", "12ebb32366c0b30b", 2))
        self.assertEqual(self.read("verdict.json")["verdict"], APPROVED)
        report = (self.package / "report.md").read_text(encoding="utf-8")
        first = report.split("\n---\n")[0]
        self.assertIn("Jane Doe", first)
        self.assertIn("saw the notice on both lists", first)
        self.assertNotIn("open the catalogue", first)
        self.assertIn("open the catalogue", report.split("## 9e.")[1])
        filed = list((self.root / "reports" / "repo-x").rglob("review-*.md"))
        self.assertEqual(len(filed), 1)
        self.assertIn("Jane Doe", filed[0].read_text(encoding="utf-8"))

    def test_a_waiver_needs_its_reason_and_then_approves(self):
        self.judge_and_render()
        with self.assertRaises(common.UsageError):
            self.record(skip=True)
        self.assertFalse((self.package / WALKTHROUGH_FILE).exists())
        code, _ = self.record(skip=True, reason="only a label changed")
        self.assertEqual(code, 0)
        self.assertEqual(self.read(WALKTHROUGH_FILE)["state"], WALK_SKIPPED)
        self.assertEqual(self.read("verdict.json")["verdict"], APPROVED)
        first = (self.package / "report.md").read_text(encoding="utf-8").split("\n---\n")[0]
        self.assertIn("only a label changed", first)

    def test_a_review_with_no_walk_has_nothing_to_record(self):
        self.put(EXPERIENCE_FILE, {"journey": "j", "reading": "r", "walkthrough": []})
        self.judge_and_render()
        code, out = self.record(done=True)
        self.assertEqual(code, 1)
        self.assertFalse((self.package / WALKTHROUGH_FILE).exists())

    def test_it_is_recorded_only_over_a_verdict(self):
        with self.assertRaises(common.UsageError):
            self.record(done=True)

    def test_a_review_prepared_without_the_walk_says_so_and_still_carries_the_steps(self):
        self.put("manifest.json", {**self.read("manifest.json"), "walkthrough": False})
        self.judge_and_render()
        self.assertEqual(self.read("verdict.json")["verdict"], APPROVED)
        report = (self.package / "report.md").read_text(encoding="utf-8")
        self.assertIn(t("report.walk_not_asked", n=2), report.split("\n---\n")[0])
        self.assertIn("open the catalogue", report.split("## 9e.")[1])

    def test_the_prepare_takes_the_waiver_as_a_flag(self):
        source = (PRUMO_ROOT / "scripts" / "review.py").read_text(encoding="utf-8")
        self.assertIn('a.add_argument("--no-walkthrough"', source)
        self.assertIn('man["walkthrough"] = False', source)


class TestTheWalkSpeaksForTheScreenItWasTakenOn(Installation):
    NEW = {"screen": "the drawer", "do": "open it", "look_at": "the notice", "expect": "it is there"}

    def absorb(self, head, steps=STEPS):
        self.put("manifest.json", {**self.read("manifest.json"), "head_sha": head,
                                   "round": {"n": 2, "mode": "delta"}})
        with contextlib.redirect_stdout(io.StringIO()):
            review.absorb_workflow_result(self.package, {
                "findings": [], "experience": {"journey": "j", "reading": "r", "walkthrough": steps}})

    def test_a_push_is_not_a_way_out_of_a_walk_nobody_took(self):
        self.absorb("ffff000011112222", steps=[self.NEW, STEPS[0]])
        self.assertEqual(screen_walk(self.package)["steps"], [*STEPS, self.NEW])

    def test_a_walk_already_taken_is_asked_again_only_for_what_the_push_changed(self):
        self.put(WALKTHROUGH_FILE, {"state": WALKED, "by": "Jane Doe", "head_sha": "12ebb32366c0b30b"})
        self.absorb("ffff000011112222", steps=[self.NEW])
        walk = screen_walk(self.package)
        self.assertEqual((walk["steps"], walk["record"]), ([self.NEW], None))

    def test_a_push_whose_reader_found_no_screen_to_walk_leaves_the_record(self):
        self.put(WALKTHROUGH_FILE, {"state": WALKED, "by": "Jane Doe", "head_sha": "12ebb32366c0b30b"})
        self.absorb("ffff000011112222", steps=[])
        self.assertEqual(screen_walk(self.package)["record"]["state"], WALKED)

    def test_a_push_that_changed_the_screen_asks_for_the_walk_again(self):
        self.put(WALKTHROUGH_FILE, {"state": WALKED, "by": "Jane Doe", "head_sha": "12ebb32366c0b30b"})
        self.absorb("ffff000011112222")
        self.assertIsNone(screen_walk(self.package)["record"])

    def test_a_waiver_is_of_the_delivery_and_survives_the_push(self):
        self.put(WALKTHROUGH_FILE, {"state": WALK_SKIPPED, "by": "Jane Doe", "reason": "r",
                                    "head_sha": "12ebb32366c0b30b"})
        self.absorb("ffff000011112222")
        self.assertEqual(screen_walk(self.package)["record"]["state"], WALK_SKIPPED)

    def test_a_later_round_whose_push_touched_no_screen_carries_the_walk(self):
        import delta
        self.assertIn(WALKTHROUGH_FILE, delta.CARRIED)
        self.assertIn(EXPERIENCE_FILE, delta.CARRIED)


class TestWhatIsPublishedFollowsTheVerdictAsItStands(Installation):
    """`runs.jsonl` is written once, at `conclude`. The walk is recorded after it, and
    the question asked before publishing has to hear it."""

    def line(self, **kw):
        return {"date": "2026-12-08", "repo": "repo-x", "origin": "feature",
                "head_sha": "12ebb32366c0b30b", "verdict": INTERVENTION,
                "package": str(self.package), **kw}

    def test_a_package_judged_again_answers_for_its_line(self):
        self.put("verdict.json", {"verdict": APPROVED})
        self.assertEqual(review.standing_verdict(self.line()), APPROVED)

    def test_a_package_that_is_gone_leaves_the_line_standing(self):
        self.assertEqual(review.standing_verdict(self.line(package=str(self.root / "gone"))),
                         INTERVENTION)

    def test_a_package_about_another_head_does_not_answer(self):
        self.put("verdict.json", {"verdict": APPROVED})
        self.assertEqual(review.standing_verdict(self.line(head_sha="0" * 16)), INTERVENTION)

    def test_a_line_from_before_packages_were_recorded_stands(self):
        line = self.line()
        del line["package"]
        self.assertEqual(review.standing_verdict(line), INTERVENTION)


class TestTheRunStopsForThePerson(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "item.md").write_text("# x\n", encoding="utf-8")
        self.d, self.r, self.tree = (self.root / n for n in ("d", "r", "wt"))
        for folder in (self.d, self.r, self.tree):
            folder.mkdir()
        self.state = {"repo": "repo-x", "item": "ITEM-1", "deliver_package": str(self.d),
                      "review_package": str(self.r)}
        self.put(self.d, "deliver-manifest.json", {"in_worktree": True, "workdir": str(self.tree)})
        self.put(self.d, "delivery.json", {"state": "delivered", "branch": {"name": "b"}})
        self.put(self.r, "manifest.json", {})

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, where, name, data):
        (where / name).write_text(json.dumps(data), encoding="utf-8")

    def verdict(self, *kinds):
        self.put(self.r, "verdict.json", {"verdict": INTERVENTION, "routes": [
            {"type": k, "items": ["x"], "owner": "o", "closes_when": "c", "origin": "delivery"}
            for k in kinds]})
        return run.decide(self.state, self.root)

    def test_held_by_the_walk_alone_it_stops_and_keeps_the_tree_the_evidence_needs(self):
        out = self.verdict("screen_walkthrough")
        self.assertEqual((out["kind"], out["class"]), ("stop", "intervention"))
        self.assertIn(f"review.py walkthrough --package {self.r} --done", out["text"])

    def test_held_by_more_than_the_walk_the_tree_goes_and_both_doors_are_named(self):
        self.assertEqual(self.verdict("author_fix", "screen_walkthrough")["text"],
                         f"deliver.py release --package {self.d}")
        self.tree.rmdir()
        out = self.verdict("author_fix", "screen_walkthrough")
        self.assertIn("--fix", out["text"])
        self.assertIn("review.py walkthrough", out["text"])


class TestTheReaderIsAskedForTheWalk(unittest.TestCase):
    def test_the_workflow_requires_the_steps_of_the_one_reader_that_writes_them(self):
        workflow = (PRUMO_ROOT / "workflows" / "task-review.js").read_text(encoding="utf-8")
        self.assertIn("required: ['journey', 'reading', 'strengths', 'walkthrough', 'on_screen']",
                      workflow)
        self.assertIn("required: ['screen', 'do', 'look_at', 'expect']", workflow)

    def test_the_agent_is_told_what_a_step_is(self):
        agent = (PRUMO_ROOT / "agents" / f"{EXPERIENCE_REVIEWER}.md").read_text(encoding="utf-8")
        for field in ("`walkthrough`", "`screen`", "`do`", "`look_at`", "`expect`"):
            self.assertIn(field, agent)


if __name__ == "__main__":
    unittest.main(verbosity=2)
