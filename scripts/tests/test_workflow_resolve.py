"""The resolve stage of the deliver workflow, run with its agents stubbed: who is asked
what, what the reader is and is not told, and what the stage hands to `conclude`."""
import json
import pathlib
import shutil
import subprocess
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
WORKFLOW = HERE.parent.parent / "workflows" / "deliver.js"
RUNNER = HERE / "fixtures" / "run_workflow.mjs"

THREADS = [{"id": "T1", "where": "src/a.py:2", "text": "ten must be refused"},
           {"id": "T2", "where": None, "text": "this can wait", "deferred": True},
           {"id": "T4", "where": "tests/test_a.py:7", "text": "nothing tests the small case"}]


def thread(id_, outcome, **kw):
    return {"id": id_, "outcome": outcome, "what": f"SECRET-REASONING of {id_}",
            "reply": f"SECRET-REPLY of {id_}", **kw}


def resolved(*threads, **kw):
    return {"threads": list(threads), "files": ["src/a.py", "tests/test_guard.py"], "related_tests": ["tests/test_a.py"],
            "follow_ups": [{"what": "the limit is a literal", "where": "src/a.py:2"}], "skipped": [], "reused": [],
            "tests_run": {"command": "run", "red_first": True, "green": True}, "blocked": None,
            "commit_message": "refuse ten", "lines_changed": 9, **kw}


ALL = resolved(thread("T1", "fixed", test="test_guard_refuses", address="src/a.py:2"),
               thread("T2", "deferred"), thread("T4", "refuted", address="tests/test_a.py:7"))
READ = {"threads": [{"id": "T1", "verdict": "answered", "reason": "r", "where": "src/a.py:2"},
                    {"id": "T4", "verdict": "answered", "reason": "r", "where": None}],
        "regressions": [], "follow_ups": []}


def arguments(**over):
    base = {"package": "/pkg", "repo": "repo-x", "stage": "resolve", "shape": "bug", "plan_depth": "reproduce",
            "item": {"id": "ITEM-1", "kind": "behaviour-change"}, "delivery": {}, "workdir": "/work",
            "base": {"name": "reviewed", "sha": "abc123"}, "item_base": "base000", "branch": "reviewed",
            "commands": {"tests": "run {tests}"}, "conventions": [], "agent_prefix": "prumo:",
            "answers_review": True, "outside_review": True,
            "inline": {"item.md": "- refuse ten", "threads.json": json.dumps(THREADS)}}
    return {**base, **over}


@unittest.skipUnless(shutil.which("node"), "the workflow is JavaScript: no node, no run")
class TestTheResolveStage(unittest.TestCase):
    def run_stage(self, args, answers, fails=False):
        with tempfile.TemporaryDirectory() as tmp:
            case = pathlib.Path(tmp) / "case.json"
            case.write_text(json.dumps({"args": args, "answers": answers}), encoding="utf-8")
            done = subprocess.run(["node", str(RUNNER), str(WORKFLOW), str(case)],
                                  capture_output=True, text=True)
        if fails:
            # Read in the text, never in the exit code: a node that runs wrapped in a
            # container answers 0 with the error on its output.
            with self.assertRaises(ValueError, msg="an error hands no result"):
                json.loads(done.stdout)
            return done.stdout + done.stderr
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        out = json.loads(done.stdout)
        self.labels = [c["label"] for c in out["calls"]]
        self.prompts = {c["label"]: c["prompt"] for c in out["calls"]}
        self.agents = {c["label"]: c for c in out["calls"]}
        return out["result"]

    def test_one_resolver_then_one_reader_and_nothing_else(self):
        result = self.run_stage(arguments(), {"review-resolver": ALL, "resolution-reader": READ})
        self.assertEqual(self.labels, ["review-resolver", "resolution-reader"])
        self.assertEqual(result["stage"], "resolve")
        self.assertEqual(result["measure"]["proving_tests"], ["test_guard_refuses"])
        self.assertEqual(result["measure"]["related_tests"], ["tests/test_a.py"])
        self.assertEqual(result["written"]["commit_message"], "refuse ten")
        self.assertEqual([x["id"] for x in result["resolution"]["threads"]], ["T1", "T2", "T4"])
        self.assertEqual(result["reading"], READ)
        self.assertIsNone(result["refutation"])

    def test_the_resolver_gets_the_threads_the_head_the_review_read_and_what_it_may_not_do(self):
        self.run_stage(arguments(), {"review-resolver": ALL, "resolution-reader": READ})
        prompt = self.prompts["review-resolver"]
        for part in ("ten must be refused", "its head when the round began is abc123", "the item began at base000",
                     "A thread marked `deferred: true` by the review is NOT written",
                     "git diff abc123 > /pkg/resolution.diff", "Do NOT commit", "Post nothing and push nothing",
                     "run {tests}"):
            self.assertIn(part, prompt)

    def test_the_reader_is_told_which_answer_each_claim_got_and_none_of_the_reasoning(self):
        self.run_stage(arguments(), {"review-resolver": ALL, "resolution-reader": READ})
        prompt = self.prompts["resolution-reader"]
        self.assertIn("- T1: fixed\n- T4: refuted", prompt)
        self.assertNotIn("- T2:", prompt, "a deferred thread claims nothing of the code")
        self.assertNotIn("SECRET-REASONING", prompt)
        self.assertNotIn("SECRET-REPLY", prompt)
        self.assertIn("/pkg/resolution.diff", prompt)
        self.assertIn("ten must be refused", prompt, "the reader starts from the thread")

    def test_a_thread_set_aside_and_written_reaches_the_reader_as_a_claim_to_check(self):
        """The reader is told WHICH thread it was written beside, never why: the link is
        the claim it checks on its own."""
        sibling = resolved(thread("T1", "fixed", test="test_guard_refuses", address="src/a.py:2"),
                           thread("T2", "fixed", test="test_guard_refuses", address="src/a.py:2", sibling_of="T1"),
                           thread("T4", "refuted", address="tests/test_a.py:7"))
        reading = {"threads": READ["threads"] + [{"id": "T2", "verdict": "answered", "reason": "r",
                                                  "where": None, "sibling": "holds"}],
                   "regressions": [], "follow_ups": []}
        result = self.run_stage(arguments(), {"review-resolver": sibling, "resolution-reader": reading})
        prompt = self.prompts["resolution-reader"]
        self.assertIn("- T2: fixed — set aside by the review, written as the same defect as T1", prompt)
        self.assertIn("`does_not_hold` with the reason", prompt)
        self.assertNotIn("SECRET-REASONING", prompt)
        self.assertEqual(result["resolution"]["threads"][1]["sibling_of"], "T1")
        self.assertEqual(result["reading"]["threads"][-1]["sibling"], "holds")

    def test_the_resolver_is_told_the_one_ground_for_writing_what_was_set_aside(self):
        self.run_stage(arguments(), {"review-resolver": ALL, "resolution-reader": READ})
        prompt = self.prompts["review-resolver"]
        for part in ("with ONE exception", "the same kind of defect, on the same path of code",
                     "`sibling_of` naming that thread", "Anything less is `deferred`."):
            self.assertIn(part, prompt)

    def test_the_reviewer_s_summary_travels_as_context_and_not_as_a_thread(self):
        args = arguments()
        args["inline"]["review-summary.md"] = "## Review\n\n1. ten must be refused"
        self.run_stage(args, {"review-resolver": ALL, "resolution-reader": READ})
        prompt = self.prompts["review-resolver"]
        self.assertIn("1. ten must be refused", prompt)
        self.assertIn("context, NOT a thread: it gets no answer", prompt)
        self.run_stage(arguments(), {"review-resolver": ALL, "resolution-reader": READ})
        self.assertNotIn("review-summary.md", self.prompts["review-resolver"])

    def test_the_resolver_is_told_to_lint_what_it_touched_and_to_read_what_it_prints(self):
        args = arguments(commands={"tests": "run {tests}", "lint_files": "fmt --check {files}"})
        self.run_stage(args, {"review-resolver": ALL, "resolution-reader": READ})
        prompt = self.prompts["review-resolver"]
        self.assertIn("fmt --check {files}", prompt)
        self.assertIn("an output thrown away, or a command that did not run, checked nothing", prompt)

    def test_each_fix_is_asked_for_its_lesson_and_the_lesson_comes_back_whole(self):
        taught = resolved(thread("T1", "fixed", test="test_guard_refuses", address="src/a.py:2",
                                 lesson={"kind": "unhandled_state", "scope": "repository",
                                         "rule": "When a limit is compared, test at the limit."}),
                          thread("T2", "deferred"),
                          thread("T4", "fixed", test="t", address="src/a.py:9", lesson={"again": "L3"}))
        result = self.run_stage(arguments(), {"review-resolver": taught, "resolution-reader": READ})
        prompt = self.prompts["review-resolver"]
        for part in ("Each thread you answer `fixed` leaves a `lesson`", '"When X, do Y"',
                     "naming no item, proposal or commit", "sibling_unreached, unhandled_state, contract, proof",
                     '`{"again": "<its id>"}`', "A lesson holds nothing"):
            self.assertIn(part, prompt)
        self.assertEqual([x.get("lesson") for x in result["resolution"]["threads"]],
                         [{"kind": "unhandled_state", "scope": "repository",
                           "rule": "When a limit is compared, test at the limit."}, None, {"again": "L3"}])

    def test_the_lessons_on_file_reach_whoever_writes_as_a_check_and_never_the_reader(self):
        args = arguments()
        args["inline"]["writing-lessons.md"] = "- [L1 · proof · seen once] When a limit is compared, test at the limit."
        self.run_stage(args, {"review-resolver": ALL, "resolution-reader": READ})
        prompt = self.prompts["review-resolver"]
        self.assertIn("- [L1 · proof · seen once] When a limit is compared, test at the limit.", prompt)
        self.assertIn("A check on what you write, never a requirement of the item and never a reason to widen it", prompt)
        self.assertNotIn("[L1 · proof", self.prompts["resolution-reader"],
                         "the reader judges the code, not the writer's homework")
        self.run_stage(arguments(), {"review-resolver": ALL, "resolution-reader": READ})
        self.assertNotIn("writing-lessons.md —", self.prompts["review-resolver"].split("Each thread you answer")[0])

    def test_with_nothing_fixed_or_refuted_no_reader_is_paid(self):
        nothing = resolved(thread("T1", "needs_person", question="q"), thread("T2", "deferred"),
                           thread("T4", "deferred"), files=[])
        result = self.run_stage(arguments(), {"review-resolver": nothing})
        self.assertEqual(self.labels, ["review-resolver"])
        self.assertEqual(result["reading"], {"threads": [], "regressions": [], "follow_ups": []})
        self.assertEqual(result["measure"]["proving_tests"], [])

    def test_a_resolver_that_stopped_is_read_by_nobody(self):
        result = self.run_stage(arguments(), {"review-resolver": dict(ALL, blocked="the tests cannot be run")})
        self.assertEqual(self.labels, ["review-resolver"])
        self.assertIsNone(result["reading"])
        self.assertEqual(result["written"]["blocked"], "the tests cannot be run")

    def test_a_reader_that_does_not_answer_leaves_the_round_unread(self):
        result = self.run_stage(arguments(), {"review-resolver": ALL})
        self.assertEqual(self.labels, ["review-resolver", "resolution-reader"])
        self.assertIsNone(result["reading"])

    def test_a_second_attempt_starts_from_the_reason_the_first_was_held(self):
        held = {"reason": "the reader showed the defect survives its answer — T1 (src/b.py:7)", "output": ""}
        self.run_stage(arguments(previous=held), {"review-resolver": ALL, "resolution-reader": READ})
        prompt = self.prompts["review-resolver"]
        self.assertIn("A PREVIOUS ATTEMPT AT THIS ROUND WAS HELD", prompt)
        self.assertIn("T1 (src/b.py:7)", prompt)
        self.assertIn("answers every thread again", prompt)

    def test_both_agents_run_on_the_heavy_tier(self):
        self.run_stage(arguments(models={"heavy": "the-heavy-one", "standard": "s"}),
                       {"review-resolver": ALL, "resolution-reader": READ})
        self.assertEqual({self.agents[a]["model"] for a in ("review-resolver", "resolution-reader")},
                         {"the-heavy-one"})

    def test_the_stage_with_no_threads_and_a_silent_resolver_are_errors_not_empty_rounds(self):
        without = arguments(inline={"item.md": "- refuse ten"})
        self.assertIn("was given no threads", self.run_stage(without, {}, fails=True))
        self.assertIn("review-resolver returned nothing", self.run_stage(arguments(), {}, fails=True))


if __name__ == "__main__":
    unittest.main()
