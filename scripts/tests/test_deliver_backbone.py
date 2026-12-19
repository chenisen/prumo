"""The spine of `deliver`, end to end over a throwaway repository: prepare cuts the
branch and reads the baseline; the writer's work is simulated on disk; conclude proves
by mutation, compares the suite by name, judges, commits with a pathspec and hands the
next command. A second run shows the other side: a test that does not prove the guard
survives the mutation, and the delivery is blocked with nothing committed.

The repository, its suite and its profile are built here, in a temporary directory, with
a configuration of their own — the way an installation would have them. Nothing in this
file names a stack: the runner is three lines of Python so the output can carry the two
lines the profile's patterns read.
"""
import argparse
import contextlib
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
import unittest.mock
from unittest import mock

import jsonschema

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import common
import deliver
from i18n import t

PRUMO_ROOT = pathlib.Path(__file__).resolve().parent.parent.parent

RUNNER = textwrap.dedent('''\
    import sys, unittest
    suite = unittest.defaultTestLoader.discover("tests")
    result = unittest.TextTestRunner(stream=open("/dev/null", "w")).run(suite)
    print("%d / %d (100%%)" % (result.testsRun, suite.countTestCases()))
    for case, _ in result.failures + result.errors:
        print("FAIL: " + case.id().split(".")[-1])
        print("trace " * 4000)
    print("Ran %d of %d" % (result.testsRun, suite.countTestCases()))
    ''')

SOURCE = "def accept(x):\n    if x >= 10:\n        return False\n    return True\n"
BUGGY = "def accept(x):\n    if x > 10:\n        return False\n    return True\n"
LINT = "import sys, pathlib\nbad = [p for p in pathlib.Path('tests').glob('*.py') if 'LINT_BAD' in p.read_text()]\nprint('FAIL ' + ', '.join(map(str, bad)) if bad else 'PASS')\nsys.exit(1 if bad else 0)\n"
EXISTING_TEST = textwrap.dedent('''\
    import sys, unittest
    sys.path.insert(0, "src")
    from a import accept

    class T(unittest.TestCase):
        def test_accept_small(self):
            self.assertTrue(accept(1))
    ''')
PROVING_TEST = textwrap.dedent('''\
    import sys, unittest
    sys.path.insert(0, "src")
    from a import accept

    class G(unittest.TestCase):
        def test_guard_refuses(self):
            self.assertFalse(accept(10))
    ''')
WEAK_TEST = PROVING_TEST.replace("self.assertFalse(accept(10))", "self.assertTrue(accept(1))")

PROFILE = {
    "profile": "repo-x", "version": 1, "status": "draft",
    "stack": {"family": "other", "manifests": []}, "conventions": [],
    "proof_registry": {"type": "absent", "root": None, "note": None},
    "base": {"branch": "main"}, "living_docs": [],
    "checks": {**{r: {"command": None, "required": False}
                  for r in ("secrets", "static", "dependencies")},
               "lint": {"command": "python3 lint.py", "required": True,
                        "failure_pattern": r"(?m)^FAIL"},
               "suite": {"command": "python3 run_tests.py", "required": True,
                         "red_name_pattern": r"(?m)^FAIL: (\S+)",
                         "progress_pattern": r"(?m)^Ran (\d+) of (\d+)"}},
    "sensitive_data": {"fields": [], "forbidden_destinations": []},
    "size": {"ideal": 100, "acceptable": 300, "split": 1000, "file_ceiling": 1000},
    "anchors": {}, "evals": [],
    "delivery": {"branch_format": "{item}-{slug}", "commit_format": "{item} - {message}",
                 "worktree": False, "budget": {"max_files": 2, "max_lines": 60},
                 "source_roots": ["src"], "test_roots": ["tests"],
                 "mutation": {"command": None, "note": None}, "hotfix_base": "main",
                 "kinds": ["coverage-gap", "behaviour-change", "refactor"]},
}

MEASURE = {
    "premises": [{"text": "the guard exists", "state": "holds",
                  "evidence": "src/a.py:2", "central": True}],
    "files": ["tests/test_guard.py"],
    "mutations": [{"file": "src/a.py", "line": 2, "from": ">=", "to": ">",
                   "test": "test_guard_refuses"}],
}


def git(cwd, *args):
    subprocess.run(("git", *args), cwd=cwd, check=True, capture_output=True, text=True)


class FileStandsFor(unittest.TestCase):
    """A test file that cannot load is reported under the file's name, in each runner's
    own spelling; every spelling stands for the tests inside it."""

    FILES = ["apps/web/test/app.test.ts", "tests/test_guard.py"]

    def test_a_module_name_or_a_relative_path_stands_for_the_file(self):
        for name in ("test_guard", "tests.test_guard", "test/app.test.ts", "apps/web/test/app.test.ts"):
            self.assertTrue(deliver.file_stands_for(name, self.FILES), name)

    def test_another_file_or_a_test_inside_it_does_not(self):
        for name in ("test/other.test.ts", "pp.test.ts", "test_guard_refuses", "test/app.test.ts > mural > x"):
            self.assertFalse(deliver.file_stands_for(name, self.FILES), name)


class SameTest(unittest.TestCase):
    """The measure names a test from the repository root; the runner prints it from
    where it ran. The title must match whole; only the file's root may differ."""

    def test_a_path_root_does_not_hide_the_same_test(self):
        self.assertTrue(deliver.same_test("packages/kit/test/a.test.ts > g > t", "test/a.test.ts > g > t"))
        self.assertTrue(deliver.same_test("a.test.ts > g > t", "test/a.test.ts > g > t"))
        self.assertTrue(deliver.same_test("test_guard_refuses", "test_guard_refuses"))

    def test_another_title_or_another_file_is_another_test(self):
        self.assertFalse(deliver.same_test("packages/kit/test/a.test.ts > g > t", "test/a.test.ts > g > u"))
        self.assertFalse(deliver.same_test("packages/kit/test/a.test.ts > g > t", "test/b.test.ts > g > t"))
        self.assertFalse(deliver.same_test("packages/kit/test/a.test.ts > g > t", "pa.test.ts > g > t"))

    def test_a_file_path_names_the_test_a_runner_prints_by_its_class(self):
        # First real block (2026-11-17): the measure wrote `tests/Unit/GuardTest.x::refuses`,
        # the runner printed `Tests\Unit\GuardTest::refuses`, and a killed mutant read green.
        self.assertTrue(deliver.same_test("tests/Unit/GuardTest.x::refuses", "Tests\\Unit\\GuardTest::refuses"))
        self.assertTrue(deliver.same_test("tests/Unit/GuardTest.x::refuses",
                                          'Tests\\Unit\\GuardTest::refuses with data set "empty"'))
        self.assertTrue(deliver.same_test("tests/test_guard.py::test_refuses", "test_guard.py::test_refuses"))

    def test_another_method_or_another_class_is_still_another_test(self):
        self.assertFalse(deliver.same_test("tests/Unit/GuardTest.x::refuses", "Tests\\Unit\\GuardTest::refuses_twice"))
        self.assertFalse(deliver.same_test("tests/Unit/GuardTest.x::refuses", "Tests\\Unit\\OtherGuardTest::refuses"))
        self.assertFalse(deliver.same_test("tests/Unit/GuardTest.x::refuses", "Tests\\Unit\\GuardTestCase::refuses"))


class Fixture(unittest.TestCase):
    """The throwaway repository, its profile and the two commands, shared by the
    spine in the checkout and the spine in a worktree."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name).resolve()  # macOS: /var is /private/var
        self.repo = root / "repositories" / "repo-x"
        (self.repo / "src").mkdir(parents=True)
        (self.repo / "tests").mkdir()
        (self.repo / "src" / "a.py").write_text(SOURCE, encoding="utf-8")
        (self.repo / "tests" / "test_a.py").write_text(EXISTING_TEST, encoding="utf-8")
        (self.repo / "run_tests.py").write_text(RUNNER, encoding="utf-8")
        (self.repo / "lint.py").write_text(LINT, encoding="utf-8")
        (self.repo / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
        git(self.repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "base")
        git(self.repo, "config", "user.name", "t")
        git(self.repo, "config", "user.email", "t@t")
        (root / "profiles").mkdir()
        import yaml
        (root / "profiles" / "repo-x.yml").write_text(yaml.safe_dump(PROFILE), encoding="utf-8")
        (root / "prumo.yml").write_text(textwrap.dedent('''\
            prumo: 1
            language: en
            paths:
              repositories: ./repositories
              profiles: ./profiles
              reports: ./reports
              packages: ./packages
            tracker:
              type: businessmap
              url: "https://example.invalid/cards/{id}"
            forge:
              type: gitlab
            '''), encoding="utf-8")
        (root / "item.md").write_text("# prove the refusal above ten\n\n`accept` refuses 10 and nobody tests it.\n",
                                      encoding="utf-8")
        self.root = root
        self.env = dict(os.environ)
        os.environ["PRUMO_CONFIG"] = str(root / "prumo.yml")
        os.environ["CLAUDE_PROJECT_DIR"] = str(root)
        common.cfg.cache_clear()

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)
        common.cfg.cache_clear()
        self.tmp.cleanup()

    def prepare(self, kind=None, fix=None, package="pkg", shape="debt"):
        args = argparse.Namespace(repo="repo-x", item=None if fix else "ITEM-1",
                                  item_file=str(self.root / "item.md"), kind=kind,
                                  branch=None, package=str(self.root / package), fix=fix,
                                  shape=None if fix else shape, type=None)
        with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(deliver.prepare(args), 0)
        return self.root / package

    def conclude(self, package, test_text, measure_data=MEASURE, source=None, declared=None):
        # the writer writes where the branch was cut: the checkout, or its worktree
        tree = pathlib.Path(json.loads((package / "deliver-manifest.json")
                                       .read_text(encoding="utf-8"))["workdir"])
        (tree / "tests" / "test_guard.py").write_text(test_text, encoding="utf-8")
        if source is not None:
            (tree / "src" / "a.py").write_text(source, encoding="utf-8")
        measure, written = package / "m.json", package / "w.json"
        measure.write_text(json.dumps(measure_data), encoding="utf-8")
        written.write_text(json.dumps({"files": list(measure_data["files"]) if declared is None else declared,
                                       "skipped": ["the boundary at 9"]}), encoding="utf-8")
        args = argparse.Namespace(package=str(package), measure=str(measure),
                                  written=str(written), refutation=None)
        with contextlib.redirect_stdout(io.StringIO()):
            code = deliver.conclude(args)
        return code, json.loads((package / "delivery.json").read_text(encoding="utf-8"))

    def conclude_result(self, package, result):
        """The way the route concludes: one file, the workflow's whole return."""
        (package / "workflow-result.json").write_text(json.dumps(result), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            code = deliver.conclude(argparse.Namespace(package=str(package),
                                                       result=str(package / "workflow-result.json")))
        return code, json.loads((package / "delivery.json").read_text(encoding="utf-8"))

    def profile_with(self, **changes):
        """The profile, with `checks.suite` or `delivery` keys changed for one test."""
        import yaml
        data = json.loads(json.dumps(PROFILE))
        for key, value in changes.items():
            section, _, name = key.partition("__")
            target = (data["checks"][section] if section in ("suite", "lint") else data["delivery"])
            if value is None:
                target.pop(name, None)
            else:
                target[name] = value
        (self.root / "profiles" / "repo-x.yml").write_text(yaml.safe_dump(data), encoding="utf-8")

    def tree_of(self, package):
        return pathlib.Path(json.loads((package / "deliver-manifest.json")
                                       .read_text(encoding="utf-8"))["workdir"])



class Spine(Fixture):
    def test_prepare_cuts_the_branch_runs_no_suite_and_marks(self):
        """The base used to be measured here — a whole suite before a line was written.
        Now prepare cuts and marks; the base is measured by `conclude`, and only when
        the branch turns something red."""
        package = self.prepare()
        man = json.loads((package / "deliver-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(man["branch"]["name"], "ITEM-1-prove-the-refusal-above-ten")
        self.assertNotIn("baseline", man)
        self.assertEqual(list(package.glob("run-suite-*.txt")), [])
        head = subprocess.run(("git", "branch", "--show-current"), cwd=self.repo,
                              capture_output=True, text=True).stdout.strip()
        self.assertEqual(head, man["branch"]["name"])
        self.assertTrue(deliver.markers())
        mark = json.loads(deliver.markers()[0].read_text())
        self.assertEqual(mark["worktree"], str(self.repo))
        script = (package / "workflow-deliver.js").read_text(encoding="utf-8")
        self.assertIn(f'"package": "{package}"', script)
        self.assertIn('"stage": "deliver"', script)
        self.assertNotIn("readArgs(args)", script)
        args = json.loads((package / "workflow-args.json").read_text(encoding="utf-8"))
        self.assertEqual(args["small"], {"max_files": 3, "max_lines": 80})
        self.assertEqual(args["commands"]["lint"], "python3 lint.py")
        self.assertIsNone(args["commands"]["tests"], "no files_command declared: the writer runs no test")
        self.assertFalse(args["gate"])

    def test_the_arguments_carry_an_extract_of_the_profile_not_the_whole_of_it(self):
        """The whole profile was pasted into the workflow's arguments and repeated in every
        message of every agent. A delivery reads the stack, the base and how the suite and
        the lint are run and read; the review's anchors, evals and roles are not its
        business, and the package still holds the whole file."""
        import yaml
        package = self.prepare()
        args = json.loads((package / "workflow-args.json").read_text(encoding="utf-8"))
        extract = yaml.safe_load(args["inline"]["profile.yml"])
        self.assertEqual(sorted(extract), ["base", "checks", "profile", "stack"])
        self.assertEqual(sorted(extract["checks"]), ["lint", "suite"])
        self.assertEqual(extract["checks"]["suite"]["red_name_pattern"], r"(?m)^FAIL: (\S+)")
        self.assertIn(str(package / "profile.yml"), args["inline"]["profile.yml"])
        whole = yaml.safe_load((package / "profile.yml").read_text(encoding="utf-8"))
        self.assertIn("anchors", whole, "the package keeps the profile as it was read")
        self.assertEqual(args["delivery"], whole["delivery"], "the delivery block travels beside it, whole")

    def test_a_dirty_tree_is_a_stop(self):
        (self.repo / "src" / "a.py").write_text(SOURCE + "# pending\n", encoding="utf-8")
        with self.assertRaises(common.UsageError), contextlib.redirect_stdout(io.StringIO()):
            self.prepare()

    def test_a_second_prepare_never_discards_the_commits_a_branch_holds(self):
        package = self.prepare()
        code, rec = self.conclude(package, PROVING_TEST)
        self.assertEqual(code, 0, rec)
        name = json.loads((package / "deliver-manifest.json").read_text(encoding="utf-8"))["branch"]["name"]
        before = subprocess.run(("git", "rev-parse", name), cwd=self.repo,
                                capture_output=True, text=True).stdout.strip()
        git(self.repo, "checkout", "-q", "main")
        deliver.unmark()
        with self.assertRaises(common.UsageError) as cm, contextlib.redirect_stdout(io.StringIO()):
            self.prepare(package="pkg2")
        self.assertIn(name, str(cm.exception))
        after = subprocess.run(("git", "rev-parse", name), cwd=self.repo,
                               capture_output=True, text=True).stdout.strip()
        self.assertEqual(after, before)

    def test_a_generated_file_is_in_scope_and_outside_the_budget(self):
        import yaml
        path = self.root / "profiles" / "repo-x.yml"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["delivery"]["generated"] = ["*.lock"]
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        package = self.prepare()
        (self.repo / "deps.lock").write_text("pin\n" * 120, encoding="utf-8")
        measure = dict(MEASURE, files=["tests/test_guard.py", "deps.lock"])
        code, rec = self.conclude(package, PROVING_TEST, measure_data=measure)
        self.assertEqual(code, 0, rec)
        self.assertIn("deps.lock", rec["diff"]["files"])
        self.assertEqual(rec["diff"]["outside_scope"], [])
        self.assertTrue(rec["diff"]["within_budget"])

    def test_a_profile_with_no_budget_stops_no_delivery_for_its_size(self):
        """A budget is a repository's decision. Where nobody declared one the method
        defaults none: the plan says so, and a change of any size is judged by its proof."""
        self.profile_with(delivery__budget=None)
        package = self.prepare()
        man = json.loads((package / "deliver-manifest.json").read_text(encoding="utf-8"))
        self.assertIsNone(man["budget"])
        code, rec = self.conclude(package, PROVING_TEST + "# a line of proof\n" * 400)
        self.assertEqual((code, rec["state"]), (0, "delivered"), rec)
        self.assertTrue(rec["diff"]["within_budget"])
        self.assertIsNone(rec["plan"]["budget"])
        self.assertIn("budget none", (package / "plan.md").read_text(encoding="utf-8"))

    def test_a_delivery_over_its_budget_is_delivered_with_a_warning(self):
        """The budget is the size to aim for. Over it, everything still runs — the
        mutant, the suite, the commit — and the record and the report say so."""
        package = self.prepare()
        code, rec = self.conclude(package, PROVING_TEST + "# a line of proof\n" * 400)
        self.assertEqual((code, rec["state"]), (0, "delivered"), rec)
        self.assertFalse(rec["diff"]["within_budget"])
        self.assertEqual(rec["proof"]["mutations"][0]["result"], "red")
        self.assertTrue((package / "run-suite-branch.txt").exists())
        warning = t("deliver.warning.budget_exceeded", files=1, lines=rec["diff"]["added"],
                           max_files=2, max_lines=60)
        self.assertEqual(rec["warnings"], [warning])
        self.assertIn(warning, (package / "report.md").read_text(encoding="utf-8"))
        log = subprocess.run(("git", "log", "--format=%s", "-1"), cwd=self.tree_of(package),
                             capture_output=True, text=True).stdout
        self.assertTrue(log.startswith("ITEM-1 - "), log)

    def test_the_budget_in_the_record_is_the_profile_s_as_it_stands(self):
        package = self.prepare()
        self.profile_with(delivery__budget={"max_files": 2, "max_lines": 600})
        code, rec = self.conclude(package, PROVING_TEST)
        self.assertEqual(rec["plan"]["budget"], {"max_files": 2, "max_lines": 600})
        self.assertEqual(rec["warnings"], [])

    # ---- see also: the shape tests above

    def test_a_proving_test_is_delivered_committed_and_handed_to_review(self):
        package = self.prepare()
        code, rec = self.conclude(package, PROVING_TEST)
        self.assertEqual(code, 0, rec)
        self.assertEqual(rec["state"], "delivered")
        self.assertEqual(rec["proof"]["mutations"][0]["result"], "red")
        self.assertTrue(rec["proof"]["mutations"][0]["reverted"])
        self.assertEqual(rec["baseline"]["new_reds"], [])
        self.assertEqual((rec["baseline"]["executed"], rec["baseline"]["predicted"]), (2, 2))
        self.assertEqual(rec["skipped"], ["the boundary at 9"])
        self.assertEqual(rec["next"], "/prumo:task-review --repo repo-x --branch "
                                      "ITEM-1-prove-the-refusal-above-ten --item ITEM-1")
        # the source is exactly what the base had: the mutation left no trace
        self.assertEqual((self.repo / "src" / "a.py").read_text(encoding="utf-8"), SOURCE)
        log = subprocess.run(("git", "log", "--format=%s", "main..HEAD"), cwd=self.repo,
                             capture_output=True, text=True).stdout.strip().splitlines()
        self.assertEqual(log, ["ITEM-1 - prove the refusal above ten"])
        self.assertFalse(deliver.markers())
        self.assertTrue((self.root / "reports" / "repo-x" / "ITEM-1-deliver").is_dir())

    def test_the_record_names_every_run_the_script_made_beside_what_the_writer_declared(self):
        """What the writer declared travels beside what the script ran. A reviewer once
        read the two side by side as a contradiction and blocked a sound delivery, so
        the record names each run as a file, and says in words which of the two decides.
        The branch came out green, so no base was measured."""
        package = self.prepare()
        code, rec = self.conclude(package, PROVING_TEST)
        self.assertEqual(code, 0, rec)
        self.assertEqual(rec["skipped"], ["the boundary at 9"])
        self.assertEqual(rec["proof"]["mutations"][0]["run"], "run-suite-mutation-1.txt")
        self.assertEqual(rec["proof"]["mutations"][0]["reds"], ["test_guard_refuses"])
        self.assertEqual(rec["lint"]["run"], "run-lint.txt")
        self.assertEqual(rec["measured"]["suite"], "run-suite-branch.txt")
        self.assertIsNone(rec["measured"]["base"])
        self.assertEqual((rec["baseline"]["base"], rec["baseline"]["scope"]), ("not_needed", "whole"))
        self.assertFalse((package / "run-suite-base.txt").exists())
        self.assertEqual(rec["size"]["size"], "small")
        self.assertEqual(rec["measured"]["lint"], "run-lint.txt")
        self.assertEqual(rec["measured"]["mutations"], ["run-suite-mutation-1.txt"])
        self.assertIn("measured", rec["measured"]["note"])
        for name in ("run-suite-mutation-1.txt", "run-lint.txt", "run-suite-branch.txt"):
            self.assertTrue((package / name).is_file(), name)
        report = (package / "report.md").read_text(encoding="utf-8")
        self.assertIn("run-suite-mutation-1.txt", report)
        self.assertIn(rec["measured"]["note"], report)
        self.assertNotIn("suite finished", rec["lint"]["reason"])

    def test_a_test_that_does_not_prove_the_guard_is_blocked_and_nothing_is_committed(self):
        package = self.prepare()
        code, rec = self.conclude(package, WEAK_TEST)
        self.assertEqual(code, 1)
        self.assertEqual(rec["state"], "blocked")
        self.assertEqual(rec["proof"]["mutations"][0]["result"], "green")
        self.assertEqual(rec["owner"], "author")
        log = subprocess.run(("git", "log", "--format=%s", "main..HEAD"), cwd=self.repo,
                             capture_output=True, text=True).stdout.strip()
        self.assertEqual(log, "")
        self.assertTrue((self.repo / "tests" / "test_guard.py").exists())
        self.assertFalse(deliver.markers())

    def test_a_red_lint_blocks_the_delivery(self):
        package = self.prepare()
        code, rec = self.conclude(package, PROVING_TEST + "# LINT_BAD\n")
        self.assertEqual(rec["state"], "blocked")
        self.assertEqual(rec["lint"]["state"], "red")
        self.assertEqual(rec["proof"]["mutations"][0]["result"], "red", "the proof still ran")

    def test_a_mutant_that_also_kills_the_passage_test_is_too_wide(self):
        """The item says the passage test must stay green under the mutant. A mutant
        that turns the guard into `if True` refuses everything: red where it should,
        and red where it must not."""
        package = self.prepare()
        wide = dict(MEASURE, mutations=[{"file": "src/a.py", "line": 2, "from": "x >= 10",
                                         "to": "True", "test": "test_guard_refuses",
                                         "stays_green": ["test_accept_small"]}])
        code, rec = self.conclude(package, PROVING_TEST, measure_data=wide)
        self.assertEqual(rec["state"], "blocked")
        m = rec["proof"]["mutations"][0]
        # refusing everything keeps the refusal test green and turns the passage red
        self.assertEqual((m["result"], m["stays_green_result"]), ("green", "red"))
        self.assertIn("test_accept_small", rec["reason"])

    def test_a_behaviour_change_is_proven_red_on_the_base_and_green_on_the_branch(self):
        """The base refuses only above ten; the item wants ten refused too. The test is
        written for the wanted behaviour, goes red against the base's file, green against
        the writer's, and the source the base had is put back in between — exactly."""
        (self.repo / "src" / "a.py").write_text(BUGGY, encoding="utf-8")
        git(self.repo, "add", "-A"); git(self.repo, "commit", "-q", "-m", "buggy base")
        package = self.prepare(kind="behaviour-change")
        measure = {"premises": [{"text": "ten is accepted today", "state": "holds",
                                 "evidence": "src/a.py:2", "central": True}],
                   "files": ["src/a.py", "tests/test_guard.py"], "mutations": [],
                   "proving_tests": ["test_guard_refuses"]}
        code, rec = self.conclude(package, PROVING_TEST, measure_data=measure, source=SOURCE)
        self.assertEqual(code, 0, rec)
        self.assertEqual(rec["proof"]["red_on_base"]["result"], "red")
        self.assertEqual(rec["proof"]["green_on_branch"]["result"], "green")
        self.assertEqual((self.repo / "src" / "a.py").read_text(encoding="utf-8"), SOURCE)
        self.assertEqual(rec["diff"]["outside_scope"], [])

    def test_a_second_attempt_that_declares_one_file_is_recorded_with_every_file_it_left(self):
        """A rewrite on the same tree declared only the file it touched in that pass
        (2026-11-12, three tasks of the first story): the record holds what the tree
        holds inside the measured files, not what the writer remembered."""
        (self.repo / "src" / "a.py").write_text(BUGGY, encoding="utf-8")
        git(self.repo, "add", "-A"); git(self.repo, "commit", "-q", "-m", "buggy base")
        package = self.prepare(kind="behaviour-change")
        measure = {"premises": [], "files": ["src/a.py", "tests/test_guard.py"], "mutations": [],
                   "proving_tests": ["test_guard_refuses"]}
        code, rec = self.conclude(package, PROVING_TEST, measure_data=measure, source=SOURCE,
                                  declared=["tests/test_guard.py"])
        self.assertEqual(code, 0, rec)
        written = json.loads((package / "w.json").read_text(encoding="utf-8"))
        self.assertEqual(written["files"], ["tests/test_guard.py"], "the writer's own file stays as it was")
        kept = json.loads((package / "written.json").read_text(encoding="utf-8"))
        self.assertEqual(kept["files"], ["tests/test_guard.py", "src/a.py"])
        self.assertEqual(rec["proof"]["red_on_base"]["result"], "red")

    def test_a_behaviour_change_drops_the_mutants_its_measure_named_and_says_so(self):
        """A fix round's measure (2026-11-12) named mutants on the pre-fix lines the fix
        itself rewrote. A behaviour change is proven red on the base, green after."""
        (self.repo / "src" / "a.py").write_text(BUGGY, encoding="utf-8")
        git(self.repo, "add", "-A"); git(self.repo, "commit", "-q", "-m", "buggy base")
        package = self.prepare(kind="behaviour-change")
        measure = {"premises": [], "files": ["src/a.py", "tests/test_guard.py"],
                   "mutations": [{"file": "src/a.py", "line": 2, "from": "x > 10", "to": "x > 11",
                                  "test": "test_guard_refuses"}],
                   "proving_tests": ["test_guard_refuses"]}
        (package / "m.in").write_text(json.dumps(measure), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            deliver.plan(argparse.Namespace(package=str(package), measure=str(package / "m.in"), design=None))
        kept = json.loads((package / "measure.json").read_text(encoding="utf-8"))
        self.assertEqual(kept["mutations"], [])
        self.assertIn("src/a.py:2", (package / "plan.md").read_text(encoding="utf-8"))
        code, rec = self.conclude(package, PROVING_TEST, measure_data=measure, source=SOURCE)
        self.assertEqual((code, rec["proof"]["mutations"]), (0, []), rec)

    def test_a_behaviour_change_whose_test_is_green_on_the_base_is_blocked(self):
        package = self.prepare(kind="behaviour-change")
        measure = {"premises": [], "files": ["src/a.py", "tests/test_guard.py"], "mutations": [],
                   "proving_tests": ["test_accept_small"]}
        code, rec = self.conclude(package, PROVING_TEST, measure_data=measure, source=SOURCE + "\n")
        self.assertEqual(rec["state"], "blocked")
        self.assertEqual(rec["proof"]["red_on_base"]["result"], "green")

    def test_a_fix_continues_the_reviewed_branch_and_takes_its_head_as_the_base(self):
        """A review opened an `author_fix` route on the delivered branch. The fix is a
        delivery whose item is the finding, whose branch is the reviewed one, and whose
        base is that branch's head — never a new branch cut from the base."""
        package = self.prepare()
        code, rec = self.conclude(package, PROVING_TEST)
        self.assertEqual(rec["state"], "delivered")
        branch = rec["branch"]["name"]
        head = subprocess.run(("git", "rev-parse", "HEAD"), cwd=self.repo,
                              capture_output=True, text=True).stdout.strip()
        review = self.root / "review"; review.mkdir()
        (review / "manifest.json").write_text(json.dumps({"item": {"id": "ITEM-1"}, "origin": branch,
                                                          "merge_base": "base-of-the-item"}))
        (review / "verdict.json").write_text(json.dumps({"verdict": "INTERVENTION_REQUIRED", "routes": [
            {"type": "author_fix", "items": ["COR-1"], "owner": "author", "closes_when": "push"}]}))
        (review / "findings.json").write_text(json.dumps([{"id": "COR-1", "claim": "nine is not refused",
            "evidence": [{"file": "src/a.py", "line": 2}], "consequence": "x", "form": None,
            "beyond_item": True}]))
        fix_pkg = self.prepare(fix=str(review), package="pkg-fix")
        man = json.loads((fix_pkg / "deliver-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(man["base"], {"name": branch, "sha": head})
        self.assertEqual(man["branch"]["name"], branch)
        self.assertEqual(man["item"]["kind"], "behaviour-change")
        self.assertIn("nine is not refused", (fix_pkg / "item.md").read_text(encoding="utf-8"))
        # a finding on a consumer the item does not name tells the writer how it closes
        from i18n import t
        self.assertIn(t("deliver.cli.fix_beyond_item"), (fix_pkg / "item.md").read_text(encoding="utf-8"))
        # the sceptic reads a round that answers a review whatever its size; a fresh item not
        fix_args = json.loads((fix_pkg / "workflow-args.json").read_text(encoding="utf-8"))
        self.assertTrue(fix_args["answers_review"])
        self.assertEqual(fix_args["item_base"], "base-of-the-item")
        first = json.loads((package / "workflow-args.json").read_text(encoding="utf-8"))
        self.assertFalse(first["answers_review"])
        self.assertIsNone(first["item_base"])
        current = subprocess.run(("git", "branch", "--show-current"), cwd=self.repo,
                                 capture_output=True, text=True).stdout.strip()
        self.assertEqual(current, branch)

    def test_a_fix_of_proof_findings_is_prepared_as_a_coverage_gap(self):
        package = self.prepare()
        code, rec = self.conclude(package, PROVING_TEST)
        branch = rec["branch"]["name"]
        review = self.root / "review-proof"; review.mkdir()
        (review / "manifest.json").write_text(json.dumps({"item": {"id": "ITEM-1"}, "origin": branch,
                                                          "merge_base": "x"}))
        (review / "verdict.json").write_text(json.dumps({"routes": [
            {"type": "author_fix", "items": ["COR-1"]}]}))
        (review / "findings.json").write_text(json.dumps([{"id": "COR-1", "claim": "the test seeds matching ids",
            "evidence": [{"file": "tests/test_a.py", "line": 1}], "consequence": "x", "form": None,
            "consequence_kind": "proof"}]))
        fix_pkg = self.prepare(fix=str(review), package="pkg-proof")
        man = json.loads((fix_pkg / "deliver-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual((man["shape"], man["item"]["kind"]), ("debt", "coverage-gap"))

    def test_a_widened_item_continues_its_delivered_branch_from_its_head(self):
        """The person widened an item after its branch was delivered. `--continue` writes
        the new ask on that branch, with its head as the base — never a branch recut from
        the base, which would drop what was already delivered."""
        package = self.prepare()
        code, rec = self.conclude(package, PROVING_TEST)
        branch = rec["branch"]["name"]
        head = subprocess.run(("git", "rev-parse", "HEAD"), cwd=self.repo,
                              capture_output=True, text=True).stdout.strip()
        args = argparse.Namespace(repo="repo-x", item="ITEM-1", item_file=str(self.root / "item.md"),
                                  kind="behaviour-change", branch=branch, package=str(self.root / "pkg-more"),
                                  fix=None, shape="bug", type=None, continue_branch=True)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(deliver.prepare(args), 0)
        man = json.loads((self.root / "pkg-more" / "deliver-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(man["base"], {"name": branch, "sha": head})
        self.assertEqual(man["branch"], {"name": branch, "sha": head})

    def test_continue_without_a_branch_is_refused(self):
        args = argparse.Namespace(repo="repo-x", item="ITEM-1", item_file=str(self.root / "item.md"),
                                  kind=None, branch=None, package=str(self.root / "pkg-x"),
                                  fix=None, shape="bug", type=None, continue_branch=True)
        with self.assertRaises(deliver.UsageError):
            deliver.prepare(args)

    def answering(self, branch, package="pkg-answer", **kw):
        args = argparse.Namespace(repo="repo-x", item="ITEM-1", item_file=str(self.root / "item.md"),
                                  kind="behaviour-change", branch=branch, package=str(self.root / package),
                                  fix=None, shape="bug", type=None, continue_branch=False,
                                  answers_review=True, **kw)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(deliver.prepare(args), 0)
        return self.root / package

    def test_an_answer_to_an_outside_review_is_written_on_the_reviewed_branch_and_read_by_a_sceptic(self):
        """A review made outside this harness has no package for `--fix` to take. Its
        answer is written on the branch that review read, from its head, and a sceptic
        reads the proof whatever the size — as for a fix of this harness's own review."""
        package = self.prepare()
        code, rec = self.conclude(package, PROVING_TEST)
        branch = rec["branch"]["name"]
        head = subprocess.run(("git", "rev-parse", "HEAD"), cwd=self.repo,
                              capture_output=True, text=True).stdout.strip()
        answer = self.answering(branch)
        man = json.loads((answer / "deliver-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(man["base"], {"name": branch, "sha": head})
        self.assertEqual(man["branch"], {"name": branch, "sha": head})
        handed = json.loads((answer / "workflow-args.json").read_text(encoding="utf-8"))
        self.assertTrue(handed["answers_review"])
        self.assertTrue(handed["outside_review"])
        # every earlier round of the branch is read from the base it was cut from
        resolved = json.loads((answer / "manifest.json").read_text(encoding="utf-8"))["base"]["sha"]
        self.assertEqual(handed["item_base"], resolved)
        self.assertNotEqual(handed["item_base"], head)
        first = json.loads((package / "workflow-args.json").read_text(encoding="utf-8"))
        self.assertFalse(first["outside_review"])

    def test_an_answer_to_an_outside_review_without_a_branch_is_refused(self):
        args = argparse.Namespace(repo="repo-x", item="ITEM-1", item_file=str(self.root / "item.md"),
                                  kind=None, branch=None, package=str(self.root / "pkg-y"),
                                  fix=None, shape="bug", type=None, continue_branch=False,
                                  answers_review=True)
        from i18n import t
        with self.assertRaises(deliver.UsageError) as refused:
            deliver.prepare(args)
        self.assertEqual(str(refused.exception), t("deliver.cli.answers_review_needs_branch"))

    def test_the_writer_is_handed_what_the_reviews_learned(self):
        """The reviewers have read the repository's knowledge since 2026-11-19; the
        writer was judged against it and never shown it."""
        import knowledge
        with mock.patch.object(knowledge, "reading_for_reviewers", return_value="- [convention] x\n"):
            package = self.prepare(package="pkg-learned")
        handed = json.loads((package / "workflow-args.json").read_text(encoding="utf-8"))
        self.assertEqual(handed["inline"]["knowledge.md"], "- [convention] x\n")

    def test_a_repository_nobody_reviewed_twice_hands_the_writer_no_knowledge(self):
        import knowledge
        with mock.patch.object(knowledge, "reading_for_reviewers", return_value=None):
            package = self.prepare(package="pkg-unlearned")
        handed = json.loads((package / "workflow-args.json").read_text(encoding="utf-8"))
        self.assertNotIn("knowledge.md", handed["inline"])

    def test_a_hotfix_waits_for_a_person_and_runs_nothing_until_then(self):
        """The shape asks a gate. Without the approval file the suite and the mutation
        do not run and the record says who is owed; with it, the delivery goes through,
        on the base the profile names for a hotfix, with half the budget."""
        import contextlib, io
        (self.repo / "src" / "a.py").write_text(BUGGY, encoding="utf-8")
        git(self.repo, "add", "-A"); git(self.repo, "commit", "-q", "-m", "buggy base")
        package = self.prepare(kind="behaviour-change", shape="hotfix")
        man = json.loads((package / "deliver-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual((man["shape"], man["gate"], man["base"]["name"]), ("hotfix", True, "main"))
        self.assertEqual(man["budget"], {"max_files": 1, "max_lines": 30})
        measure = {"premises": [], "files": ["src/a.py", "tests/test_guard.py"], "mutations": [],
                   "proving_tests": ["test_guard_refuses"]}
        (package / "m.json").write_text(json.dumps(measure), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            deliver.plan(argparse.Namespace(package=str(package), measure=str(package / "m.json")))
        self.assertIn("hotfix", (package / "plan.md").read_text(encoding="utf-8"))
        first = (package / "workflow-measure.js").read_text(encoding="utf-8")
        write = (package / "workflow-write.js").read_text(encoding="utf-8")
        self.assertIn('"stage": "write"', write)
        self.assertIn('"proving_tests": ["test_guard_refuses"]', write, "the next stage reads the measurement")
        self.assertIn('"proving_tests": ["test_guard_refuses"]', first, "a script already written follows the arguments")
        code, rec = self.conclude(package, PROVING_TEST, measure_data=measure, source=SOURCE)
        self.assertEqual((rec["state"], rec["owner"]), ("blocked", "person"))
        self.assertIsNone(rec["proof"]["red_on_base"], "nothing ran behind a shut gate")
        self.assertFalse((package / "run-suite-branch.txt").exists())
        with contextlib.redirect_stdout(io.StringIO()):
            deliver.approve(argparse.Namespace(package=str(package), by="someone"))
        code, rec = self.conclude(package, PROVING_TEST, measure_data=measure, source=SOURCE)
        self.assertEqual(rec["plan"]["approved_by"], "someone")
        # two files against a budget of one — the shape's half, not the profile's whole:
        # said in a warning, and the delivery is judged by its proof
        self.assertEqual(rec["state"], "delivered", rec["reason"])
        self.assertEqual(rec["plan"]["budget"], {"max_files": 1, "max_lines": 30})
        self.assertFalse(rec["diff"]["within_budget"])
        self.assertEqual(len(rec["warnings"]), 1)

    def test_a_refactor_is_proven_by_the_guards_that_stay_green(self):
        """The shape is `refactor`: gated, twice the budget, the kind `refactor`. The
        source is reshaped without changing what `test_accept_small` asserts; that test
        is the guard, and it stays green."""
        import contextlib, io
        package = self.prepare(kind="refactor", shape="refactor")
        measure = {"premises": [], "files": ["src/a.py"], "mutations": [],
                   "guarding_tests": ["test_accept_small"]}
        (package / "m.json").write_text(json.dumps(measure), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            deliver.plan(argparse.Namespace(package=str(package), measure=str(package / "m.json")))
            deliver.approve(argparse.Namespace(package=str(package), by="someone"))
        reshaped = "LIMIT = 10\n\n\ndef accept(x):\n    return x < LIMIT\n"
        (self.repo / "src" / "a.py").write_text(reshaped, encoding="utf-8")
        measure_path, written = package / "m.json", package / "w.json"
        written.write_text(json.dumps({"files": ["src/a.py"], "skipped": []}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            code = deliver.conclude(argparse.Namespace(package=str(package), measure=str(measure_path),
                                                       written=str(written), refutation=None))
        rec = json.loads((package / "delivery.json").read_text(encoding="utf-8"))
        self.assertEqual(code, 0, rec)
        self.assertEqual(rec["proof"]["guarding"], {"tests": ["test_accept_small"], "result": "green"})
        self.assertEqual(rec["plan"]["budget"], {"max_files": 4, "max_lines": 120})

    def test_a_refactor_with_nothing_standing_guard_runs_nothing_and_stops_for_a_person(self):
        import contextlib, io
        package = self.prepare(kind="refactor", shape="refactor")
        measure = {"premises": [], "files": ["src/a.py"], "mutations": [], "guarding_tests": []}
        (package / "m.json").write_text(json.dumps(measure), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            deliver.plan(argparse.Namespace(package=str(package), measure=str(package / "m.json")))
            deliver.approve(argparse.Namespace(package=str(package), by="someone"))
        (self.repo / "src" / "a.py").write_text(SOURCE + "\n", encoding="utf-8")
        written = package / "w.json"; written.write_text(json.dumps({"files": ["src/a.py"], "skipped": []}))
        with contextlib.redirect_stdout(io.StringIO()):
            deliver.conclude(argparse.Namespace(package=str(package), measure=str(package / "m.json"),
                                                written=str(written), refutation=None))
        rec = json.loads((package / "delivery.json").read_text(encoding="utf-8"))
        self.assertEqual((rec["state"], rec["owner"]), ("blocked", "person"))
        self.assertFalse((package / "run-suite-branch.txt").exists())

    def test_an_epic_is_designed_and_never_cut(self):
        """No branch, no suite, no marker: an epic becomes stories in a plan, and the
        plan is where it ends."""
        import contextlib, io
        package = self.prepare(shape="epic")
        man = json.loads((package / "deliver-manifest.json").read_text(encoding="utf-8"))
        self.assertFalse(man["deliverable"])
        self.assertFalse(deliver.markers())
        head = subprocess.run(("git", "branch", "--show-current"), cwd=self.repo,
                              capture_output=True, text=True).stdout.strip()
        self.assertEqual(head, "main", "no branch was cut for an epic")
        design = {"summary": "two stories", "tasks": [], "checked": [],
                  "stories": [{"title": "refuse ten", "criteria": ["ten is refused"], "out_of_scope": "nine"},
                              {"title": "refuse nine", "criteria": ["nine is refused"], "out_of_scope": "eight"}]}
        (package / "design.json.in").write_text(json.dumps(design), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            deliver.plan(argparse.Namespace(package=str(package), measure=None, design=str(package / "design.json.in")))
        text = (package / "plan.md").read_text(encoding="utf-8")
        self.assertIn("story  refuse ten", text); self.assertIn("not: eight", text)
        self.assertTrue(json.loads((package / "plan.json").read_text())["gate"])

    def test_the_plan_prints_apart_what_the_design_decided_and_the_item_does_not_state(self):
        """Three deliveries of 2026-12 were written faithfully to a design that
        contradicted the item; the first to see it was a reviewer, with the proposal open."""
        import contextlib, io
        package = self.prepare(shape="epic")
        design = {"summary": "one story", "tasks": [], "checked": [],
                  "stories": [{"title": "refuse ten", "criteria": ["ten is refused"], "out_of_scope": "nine"}],
                  "beyond_item": [{"task": "T1", "criterion": "eleven passes with a warning",
                                   "why": "the item is silent above ten"}]}
        (package / "design.json.in").write_text(json.dumps(design), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            deliver.plan(argparse.Namespace(package=str(package), measure=None, design=str(package / "design.json.in")))
        text = (package / "plan.md").read_text(encoding="utf-8")
        self.assertIn(deliver.t("deliver.report.beyond_item"), text)
        self.assertIn("T1  eleven passes with a warning — the item is silent above ten", text)
        man = json.loads((package / "deliver-manifest.json").read_text(encoding="utf-8"))
        self.assertNotIn(deliver.t("deliver.report.beyond_item"),
                         deliver.render_design(man, {**design, "beyond_item": []}))

    def story(self):
        (self.repo / "src" / "a.py").write_text(BUGGY, encoding="utf-8")
        git(self.repo, "add", "-A"); git(self.repo, "commit", "-q", "-m", "buggy base")
        story = self.prepare(kind="behaviour-change", shape="story")
        design = {"summary": "a limit, then the guard uses it", "stories": [], "checked": [],
                  "tasks": [{"id": "T1", "title": "a limit module", "criteria": ["limit() is 10"],
                             "files": ["src/b.py", "tests/test_b.py"], "proving_tests": ["test_limit_is_ten"],
                             "depends_on": []},
                            {"id": "T2", "title": "the guard refuses the limit", "criteria": ["ten is refused"],
                             "files": ["src/a.py", "tests/test_guard.py"], "proving_tests": ["test_guard_refuses"],
                             "depends_on": ["T1"]}]}
        (story / "design.in").write_text(json.dumps({"stage": "design", "design": design}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            deliver.plan(argparse.Namespace(package=str(story), measure=None, design=str(story / "design.in")))
            deliver.approve(argparse.Namespace(package=str(story), by="someone"))
        return story

    TASKS = {
        "T1": {"src/b.py": "def limit():\n    return 10\n",
               "tests/test_b.py": "import sys, unittest\nsys.path.insert(0, 'src')\nfrom b import limit\n\nclass B(unittest.TestCase):\n    def test_limit_is_ten(self):\n        self.assertEqual(limit(), 10)\n"},
        "T2": {"src/a.py": "from b import limit\n\n\ndef accept(x):\n    if x >= limit():\n        return False\n    return True\n",
               "tests/test_guard.py": PROVING_TEST},
    }

    def write_task(self, task_id):
        """What the writer of one task does: writes its files and commits them."""
        for path, text in self.TASKS[task_id].items():
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / path).write_text(text, encoding="utf-8")
        git(self.repo, "add", "--", *self.TASKS[task_id])
        git(self.repo, "commit", "-q", "-m", f"ITEM-1 - {task_id}")
        return {"id": task_id, "written": {"files": list(self.TASKS[task_id]), "skipped": [], "reused": [],
                                           "tests_run": {"command": None, "red_first": True, "green": True},
                                           "blocked": None, "commit_message": task_id, "commit": "abc"}}

    def test_a_story_is_written_task_by_task_and_checked_once(self):
        """Two tasks, each written and committed by its writer on the story's branch;
        nothing is measured, proven or reported per task. One conclude over the whole
        branch: the scope, the budget, the red on the base, the suite — once."""
        story = self.story()
        man = json.loads((story / "deliver-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(man["budget"], {"max_files": 6, "max_lines": 180})
        args = json.loads((story / "workflow-args.json").read_text(encoding="utf-8"))
        self.assertEqual([x["id"] for x in args["design"]["tasks"]], ["T1", "T2"],
                         "the tasks stage reads the design from workflow-args.json")
        self.assertFalse((story / "tasks").exists(), "a task has no package of its own")
        code, rec = self.conclude_result(story, {"stage": "tasks", "tasks": [self.write_task("T1"), self.write_task("T2")]})
        self.assertEqual((code, rec["state"], rec["tasks"]), (0, "delivered", {"T1": "delivered", "T2": "delivered"}), rec)
        self.assertEqual(rec["size"]["size"], "large")
        self.assertEqual(sorted(rec["diff"]["files"]), ["src/a.py", "src/b.py", "tests/test_b.py", "tests/test_guard.py"])
        log = subprocess.run(("git", "log", "--format=%s", "main..HEAD"), cwd=self.repo,
                             capture_output=True, text=True).stdout.strip().splitlines()
        self.assertEqual(log, ["ITEM-1 - T2", "ITEM-1 - T1"], "one commit per task, and none added by the check")
        self.assertEqual(rec["baseline"]["scope"], "whole")
        self.assertEqual(rec["baseline"]["new_reds"], [])
        self.assertEqual(rec["measured"]["suite"], "run-suite-branch.txt")
        self.assertEqual(len(list(story.glob("run-suite-branch*.txt"))), 1, "the suite ran once for the whole story")
        self.assertEqual(rec["proof"]["red_on_base"]["result"], "red")
        self.assertEqual(rec["proof"]["green_on_branch"]["result"], "green")
        self.assertEqual(subprocess.run(("git", "status", "--porcelain"), cwd=self.repo, capture_output=True,
                                        text=True).stdout.strip(), "", "the red on the base left the tree as it was")
        jsonschema.validate(rec, json.loads((PRUMO_ROOT / "schemas" / "delivery.schema.json").read_text(encoding="utf-8")))

    def test_a_story_whose_task_stopped_is_blocked_and_resumes_from_it(self):
        story = self.story()
        stopped = {"id": "T2", "written": {"files": [], "skipped": [], "reused": [], "blocked": "src/a.py:2 is not as the design assumed",
                                           "tests_run": {"command": None, "red_first": None, "green": None}}}
        code, rec = self.conclude_result(story, {"stage": "tasks", "tasks": [self.write_task("T1"), stopped]})
        self.assertEqual((code, rec["state"], rec["owner"]), (1, "blocked", "person"))
        self.assertIn("T2: src/a.py:2", rec["reason"])
        self.assertEqual(rec["tasks"], {"T1": "delivered", "T2": "blocked"})
        self.assertEqual(list(story.glob("run-suite-*.txt")), [], "nothing is run over a story that did not finish")
        # the next call of the tasks stage returns only what it wrote; the earlier task is kept
        code, rec = self.conclude_result(story, {"stage": "tasks", "tasks": [self.write_task("T2")]})
        self.assertEqual((code, rec["state"], rec["tasks"]), (0, "delivered", {"T1": "delivered", "T2": "delivered"}), rec)

    def test_a_story_over_its_budget_is_delivered_with_a_warning(self):
        story = self.story()
        self.profile_with(delivery__budget={"max_files": 1, "max_lines": 1})
        result = {"stage": "tasks", "tasks": [self.write_task("T1"), self.write_task("T2")]}
        code, over = self.conclude_result(story, result)
        self.assertEqual((code, over["state"]), (0, "delivered"), over["reason"])
        self.assertFalse(over["diff"]["within_budget"])
        self.assertEqual(len(over["warnings"]), 1)

    def test_a_kind_the_shape_does_not_allow_is_refused(self):
        with self.assertRaises(common.UsageError):
            self.prepare(kind="coverage-gap", shape="bug")

    def test_a_delivery_is_never_cut_on_a_protected_branch(self):
        args = argparse.Namespace(repo="repo-x", item="ITEM-1", item_file=str(self.root / "item.md"),
                                  kind=None, branch="main", package=str(self.root / "pkg"),
                                  fix=None, shape="debt", type=None)
        with self.assertRaises(common.UsageError) as cm, contextlib.redirect_stdout(io.StringIO()):
            deliver.prepare(args)
        self.assertIn("main", str(cm.exception))
        head = subprocess.run(("git", "log", "--format=%s", "-1"), cwd=self.repo,
                              capture_output=True, text=True).stdout.strip()
        self.assertEqual(head, "base")

    def test_a_file_outside_the_named_ones_is_declared_and_stops_nothing(self):
        package = self.prepare()
        (self.repo / "src" / "a.py").write_text(SOURCE + "\n", encoding="utf-8")
        code, rec = self.conclude(package, PROVING_TEST)
        self.assertEqual((code, rec["state"]), (0, "delivered"), rec["reason"])
        self.assertEqual(rec["diff"]["outside_scope"], ["src/a.py"])
        self.assertEqual(rec["warnings"], [t("deliver.warning.outside_scope", paths="src/a.py")])
        self.assertEqual(rec["proof"]["mutations"][0]["result"], "red")
        self.assertTrue(rec["proof"]["mutations"][0]["reverted"])

    def test_a_mutant_in_a_file_the_delivery_changed_leaves_that_change_standing(self):
        package = self.prepare()
        changed = SOURCE + "\n# the delivery's own line\n"
        (self.repo / "src" / "a.py").write_text(changed, encoding="utf-8")
        code, rec = self.conclude(package, PROVING_TEST)
        self.assertEqual(rec["state"], "delivered", rec["reason"])
        committed = subprocess.run(("git", "show", "HEAD:src/a.py"), cwd=self.tree_of(package),
                                   capture_output=True, text=True).stdout
        self.assertEqual(committed, changed)

    def test_a_named_document_under_doc_roots_is_inside_the_scope(self):
        """Measured on 2026-11-12: a README the change made stale could not travel with
        it, and the review asked for it four rounds running."""
        roots = ["src", "tests", "README.md", "docs/"]
        self.assertEqual(deliver.scope_guard(["README.md", "docs/a.md", "src/x.py"],
                                             ["README.md", "docs/a.md", "src/x.py"], roots), [])
        self.assertEqual(deliver.scope_guard(["README.md"], [], roots), ["README.md"],
                         "a document the measurement did not name stays outside")
        self.assertEqual(deliver.scope_guard(["NOTES.md"], ["NOTES.md"], roots), ["NOTES.md"])

class InAWorktree(Fixture):
    """The same spine, with the profile asking for a worktree: the person's checkout
    never changes branch, the suite runs over the worktree through `{workdir}`, what
    git does not hold arrives by `worktree_setup`, and `release` takes the worktree
    away and leaves the branch. The runner sits outside git — the way a dependency
    tree does — so a suite that passes in the worktree proves the setup ran there."""

    SETUP = ["cp -r {repo}/runner {worktree}/runner"]

    def setUp(self):
        super().setUp()
        (self.repo / "runner").mkdir()
        (self.repo / "run_tests.py").rename(self.repo / "runner" / "run_tests.py")
        (self.repo / ".gitignore").write_text("__pycache__/\nrunner/\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "the runner lives outside git")
        self.profile(self.SETUP)

    def profile(self, setup, path_map=None):
        import yaml
        data = json.loads(json.dumps(PROFILE))
        data["checks"]["suite"]["command"] = "python3 {workdir}/runner/run_tests.py"
        data["delivery"].pop("worktree")      # the default: every item in its own worktree
        data["delivery"].update({"worktree_setup": setup,
                                 "path_map": path_map or {"host": str(self.repo),
                                                          "container": str(self.repo)}})
        (self.root / "profiles" / "repo-x.yml").write_text(yaml.safe_dump(data), encoding="utf-8")

    def branch_of(self, cwd):
        return subprocess.run(("git", "branch", "--show-current"), cwd=cwd,
                              capture_output=True, text=True).stdout.strip()

    def test_prepare_cuts_the_branch_in_its_own_worktree_and_marks(self):
        package = self.prepare()
        man = json.loads((package / "deliver-manifest.json").read_text(encoding="utf-8"))
        workdir = self.repo / ".worktrees" / man["branch"]["name"]
        self.assertEqual((man["in_worktree"], man["workdir"]), (True, str(workdir)))
        self.assertEqual(self.branch_of(self.repo), "main")
        self.assertEqual(self.branch_of(workdir), man["branch"]["name"])
        self.assertTrue((workdir / "runner" / "run_tests.py").exists())
        self.assertEqual(json.loads(deliver.markers()[0].read_text())["worktree"], str(workdir))
        self.assertIn(".worktrees/", (self.repo / ".git" / "info" / "exclude").read_text())

    def test_a_dirty_tree_is_a_stop(self):
        # a worktree is cut beside the checkout: pending work there is nobody's business
        (self.repo / "src" / "a.py").write_text(SOURCE + "# pending\n", encoding="utf-8")
        package = self.prepare()
        self.assertTrue(pathlib.Path(json.loads((package / "deliver-manifest.json")
                                               .read_text(encoding="utf-8"))["workdir"]).is_dir())

    def test_a_proving_test_is_delivered_committed_and_handed_to_review(self):
        package = self.prepare()
        code, rec = self.conclude(package, PROVING_TEST)
        self.assertEqual((code, rec["state"]), (0, "delivered"), rec)
        self.assertEqual(rec["proof"]["mutations"][0]["result"], "red")
        self.assertEqual((rec["baseline"]["executed"], rec["baseline"]["predicted"]), (2, 2))
        branch = rec["branch"]["name"]
        log = subprocess.run(("git", "log", "--format=%s", f"main..{branch}"), cwd=self.repo,
                             capture_output=True, text=True).stdout.strip().splitlines()
        self.assertEqual(log, ["ITEM-1 - prove the refusal above ten"])
        # the checkout: still on main, still clean, never saw the test file
        self.assertEqual(self.branch_of(self.repo), "main")
        self.assertEqual(subprocess.run(("git", "status", "--porcelain"), cwd=self.repo,
                                        capture_output=True, text=True).stdout, "")
        self.assertFalse((self.repo / "tests" / "test_guard.py").exists())
        self.assertFalse(deliver.markers())

    def test_release_refuses_a_worktree_that_holds_work_in_no_commit(self):
        """A round held before its commit was released on the guard's own suggestion and
        the whole correction went with the worktree (2026-12-19)."""
        package = self.prepare()
        workdir = pathlib.Path(json.loads((package / "deliver-manifest.json")
                                          .read_text(encoding="utf-8"))["workdir"])
        (workdir / "tests" / "test_guard.py").write_text(PROVING_TEST, encoding="utf-8")
        (workdir / "src" / "a.py").write_text(SOURCE + "# the fix\n", encoding="utf-8")
        with self.assertRaises(common.UsageError) as stop:
            deliver.release_worktree(package)
        self.assertEqual(str(stop.exception), t(
            "deliver.cli.release_dirty", path=workdir, n=2, files="src/a.py tests/test_guard.py",
            package=package))
        self.assertTrue((workdir / "tests" / "test_guard.py").exists(), "the work is still there")
        with contextlib.redirect_stdout(io.StringIO()):
            deliver.release_worktree(package, force=True)
        self.assertFalse(workdir.exists(), "discarding is said out loud")

    def test_a_held_delivery_is_not_told_to_release_its_worktree(self):
        package = self.prepare()
        out = io.StringIO()
        tree = pathlib.Path(json.loads((package / "deliver-manifest.json").read_text(encoding="utf-8"))["workdir"])
        (tree / "tests" / "test_guard.py").write_text(WEAK_TEST, encoding="utf-8")
        measure, written = package / "m.json", package / "w.json"
        measure.write_text(json.dumps(MEASURE), encoding="utf-8")
        written.write_text(json.dumps({"files": MEASURE["files"], "skipped": []}), encoding="utf-8")
        with contextlib.redirect_stdout(out):
            code = deliver.conclude(argparse.Namespace(package=str(package), measure=str(measure),
                                                       written=str(written), refutation=None))
        self.assertEqual(code, 1)
        self.assertNotIn(t("deliver.cli.release_hint", path=package), out.getvalue())
        self.assertIn(t("deliver.cli.release_not_yet", path=tree, n=1), out.getvalue())

    def test_release_removes_the_worktree_and_keeps_the_branch(self):
        package = self.prepare()
        workdir = pathlib.Path(json.loads((package / "deliver-manifest.json")
                                          .read_text(encoding="utf-8"))["workdir"])
        with contextlib.redirect_stdout(io.StringIO()):
            deliver.release_worktree(package)
        self.assertFalse(workdir.exists())
        listed = subprocess.run(("git", "worktree", "list"), cwd=self.repo,
                                capture_output=True, text=True).stdout
        self.assertNotIn(".worktrees", listed)
        branches = subprocess.run(("git", "branch", "--list", "ITEM-1-*"), cwd=self.repo,
                                  capture_output=True, text=True).stdout
        self.assertIn("ITEM-1-prove-the-refusal-above-ten", branches)

    def test_a_setup_that_fails_takes_the_worktree_and_the_branch_down(self):
        self.profile(["cp -r {repo}/runner {worktree}/runner", "false"])
        with self.assertRaises(common.UsageError) as cm, contextlib.redirect_stdout(io.StringIO()):
            self.prepare()
        self.assertIn("worktree_setup", str(cm.exception))
        self.assertFalse((self.repo / ".worktrees").exists() and any((self.repo / ".worktrees").iterdir()))
        branches = subprocess.run(("git", "branch", "--list", "ITEM-1-*"), cwd=self.repo,
                                  capture_output=True, text=True).stdout
        self.assertEqual(branches.strip(), "")

    def test_a_composed_setup_never_runs(self):
        self.profile(["cp -r {repo}/runner {worktree}/runner && rm -rf {repo}"])
        with self.assertRaises(common.UsageError) as cm, contextlib.redirect_stdout(io.StringIO()):
            self.prepare()
        self.assertIn("worktree_setup", str(cm.exception))
        self.assertTrue((self.repo / "src" / "a.py").exists())

    def test_an_existing_branch_is_never_reset_under_a_worktree(self):
        git(self.repo, "branch", "ITEM-1-prove-the-refusal-above-ten", "main")
        with self.assertRaises(common.UsageError) as cm, contextlib.redirect_stdout(io.StringIO()):
            self.prepare()
        self.assertIn("ITEM-1-prove-the-refusal-above-ten", str(cm.exception))

    def test_the_workdir_is_translated_through_the_path_map(self):
        import evidence
        profile = {"delivery": {"path_map": {"host": str(self.repo), "container": "/var/www/html"}}}
        self.assertEqual(evidence.mapped_workdir(profile, self.repo), "/var/www/html")
        self.assertEqual(evidence.mapped_workdir(profile, self.repo / ".worktrees" / "b"),
                         "/var/www/html/.worktrees/b")
        self.assertEqual(evidence.resolve("docker exec -w {workdir} c runner", profile,
                                          self.repo / ".worktrees" / "b"),
                         "docker exec -w /var/www/html/.worktrees/b c runner")
        self.assertEqual(evidence.mapped_workdir({"delivery": {}}, self.repo / "x"),
                         str(self.repo / "x"))
        with self.assertRaises(common.UsageError):
            evidence.mapped_workdir(profile, self.root)

    def test_a_test_that_does_not_prove_the_guard_is_blocked_and_nothing_is_committed(self):
        package = self.prepare()
        code, rec = self.conclude(package, WEAK_TEST)
        self.assertEqual((code, rec["state"]), (1, "blocked"))
        branch = rec["branch"]["name"]
        log = subprocess.run(("git", "log", "--format=%s", f"main..{branch}"), cwd=self.repo,
                             capture_output=True, text=True).stdout.strip()
        self.assertEqual(log, "")
        self.assertEqual(self.branch_of(self.repo), "main")


class TheItemSaysItsIdOnce(unittest.TestCase):
    """An item titled `# ITEM-7 — Title` named its branch `ITEM-7-item-7-…` and its commit
    `ITEM-7 - ITEM-7 — Title`: the id the format adds is not read from the title again."""

    BLOCK = {"branch_format": "{item}-{slug}"}

    def test_the_title_loses_its_leading_id(self):
        self.assertEqual(deliver.item_title("# ITEM-7 — Hide the split\n", "ITEM-7"), "Hide the split")
        self.assertEqual(deliver.item_title("# ITEM-7: Hide the split\n", "ITEM-7"), "Hide the split")
        self.assertEqual(deliver.item_title("# Hide ITEM-7 split\n", "ITEM-7"), "Hide ITEM-7 split")

    def test_the_branch_names_the_id_once(self):
        self.assertEqual(deliver.branch_name(self.BLOCK, "ITEM-7", "# ITEM-7 — Hide the split\n", None),
                         "ITEM-7-hide-the-split")


RUN_FILES = textwrap.dedent('''\
    import sys, unittest, importlib.util
    suite = unittest.TestSuite()
    for path in sys.argv[1:]:
        spec = importlib.util.spec_from_file_location(path.replace("/", "_")[:-3], path)
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(module))
    result = unittest.TextTestRunner(stream=open("/dev/null", "w")).run(suite)
    for case, _ in result.failures + result.errors:
        print("FAIL: " + case.id().split(".")[-1])
    print("Ran %d of %d" % (result.testsRun, suite.countTestCases()))
    ''')


BEHAVIOUR = {"premises": [], "files": ["src/a.py", "tests/test_guard.py"], "mutations": [],
             "proving_tests": ["test_guard_refuses"]}


class TheSizeDecidesWhatRuns(Fixture):
    """What the first front-end delivery paid for a change of two files: a whole suite on
    the base before a line was written, one more to read a single red, one more on the
    branch. The size of what landed now decides: the test files the change touched, or
    the whole suite — once."""

    def setUp(self):
        super().setUp()
        (self.repo / "run_files.py").write_text(RUN_FILES, encoding="utf-8")
        (self.repo / "src" / "a.py").write_text(BUGGY, encoding="utf-8")
        git(self.repo, "add", "-A"); git(self.repo, "commit", "-q", "-m", "buggy base")
        self.profile_with(suite__files_command="python3 run_files.py {tests}")

    def test_a_small_delivery_runs_only_the_test_files_it_touched(self):
        package = self.prepare(kind="behaviour-change")
        args = json.loads((package / "workflow-args.json").read_text(encoding="utf-8"))
        self.assertEqual(args["commands"]["tests"], "python3 run_files.py {tests}",
                         "the writer is handed the command that runs named test files")
        code, rec = self.conclude(package, PROVING_TEST, measure_data=BEHAVIOUR, source=SOURCE)
        self.assertEqual((rec["state"], rec["size"]["size"], rec["baseline"]["scope"]),
                         ("delivered", "small", "focused"), rec)
        self.assertEqual(rec["proof"]["red_on_base"]["result"], "red")
        self.assertIn("Ran 1 of 1", (package / "run-suite-base-with-test.txt").read_text(encoding="utf-8"))
        self.assertIn("Ran 1 of 1", (package / "run-suite-branch-focused.txt").read_text(encoding="utf-8"))
        self.assertFalse((package / "run-suite-branch.txt").exists(), "the whole suite never ran")
        self.assertEqual(rec["measured"]["suite"], "run-suite-branch-focused.txt")

    def test_the_related_test_files_the_measure_named_run_with_them(self):
        package = self.prepare(kind="behaviour-change")
        measure = dict(BEHAVIOUR, related_tests=["tests/test_a.py", "tests/gone.py"])
        code, rec = self.conclude(package, PROVING_TEST, measure_data=measure, source=SOURCE)
        self.assertEqual(rec["state"], "delivered", rec)
        self.assertIn("Ran 2 of 2", (package / "run-suite-branch-focused.txt").read_text(encoding="utf-8"))

    def test_the_plan_names_what_already_stands_with_its_address(self):
        package = self.prepare(kind="behaviour-change")
        man = json.loads((package / "deliver-manifest.json").read_text(encoding="utf-8"))
        heading = deliver.t("deliver.report.existing")
        measure = dict(BEHAVIOUR, existing=[
            {"kind": "definition", "what": "active line", "where": "src/a.py:12"},
            {"kind": "switch", "what": "release flag", "where": None}])
        plan = deliver.render_plan(man, measure)
        self.assertIn(heading, plan)
        self.assertIn("definition: active line — src/a.py:12", plan)
        self.assertIn(f"switch: release flag — {deliver.t('deliver.report.existing_none')}", plan)
        self.assertNotIn(heading, deliver.render_plan(man, BEHAVIOUR))

    def test_past_the_small_limit_the_whole_suite_runs_once(self):
        self.profile_with(suite__files_command="python3 run_files.py {tests}", delivery__small={"max_files": 1})
        package = self.prepare(kind="behaviour-change")
        code, rec = self.conclude(package, PROVING_TEST, measure_data=BEHAVIOUR, source=SOURCE)
        self.assertEqual((rec["state"], rec["size"]["size"], rec["baseline"]["scope"]),
                         ("delivered", "standard", "whole"), rec)
        self.assertIn("Ran 2 of 2", (package / "run-suite-branch.txt").read_text(encoding="utf-8"))

    def test_a_standard_delivery_no_sceptic_read_says_so_in_its_report(self):
        """The first real delivery on 3.0 was sized small by its one file, landed past the
        small limit and was delivered as a standard item no sceptic had read — and its
        report read like a small one's. The gap is said; a small delivery owes no line."""
        self.profile_with(suite__files_command="python3 run_files.py {tests}", delivery__small={"max_files": 1})
        package = self.prepare(kind="behaviour-change")
        code, rec = self.conclude(package, PROVING_TEST, measure_data=BEHAVIOUR, source=SOURCE)
        self.assertEqual((rec["state"], rec["size"]["size"], rec["proof"]["refutation"]),
                         ("delivered", "standard", None), rec)
        self.assertTrue(deliver.sceptic_owed(rec))
        self.assertIn(deliver.t("deliver.report.sceptic_not_read", reason=rec["size"]["reason"]),
                      (package / "report.md").read_text(encoding="utf-8"))

    def test_a_small_delivery_owes_no_sceptic(self):
        package = self.prepare(kind="behaviour-change")
        code, rec = self.conclude(package, PROVING_TEST, measure_data=BEHAVIOUR, source=SOURCE)
        self.assertEqual((rec["state"], rec["size"]["size"]), ("delivered", "small"), rec)
        self.assertFalse(deliver.sceptic_owed(rec))
        self.assertNotIn(deliver.t("deliver.report.sceptic"), (package / "report.md").read_text(encoding="utf-8"))
        self.assertIn("Ran 1 of 1", (package / "run-suite-base-with-test.txt").read_text(encoding="utf-8"),
                      "the red on the base still runs only the changed test files")

    def test_a_wide_path_is_never_small(self):
        self.profile_with(suite__files_command="python3 run_files.py {tests}", delivery__wide_paths=["src/a.py"])
        package = self.prepare(kind="behaviour-change")
        code, rec = self.conclude(package, PROVING_TEST, measure_data=BEHAVIOUR, source=SOURCE)
        self.assertEqual((rec["size"]["size"], rec["baseline"]["scope"]), ("standard", "whole"))
        self.assertIn("src/a.py", rec["size"]["reason"])

    def test_a_test_green_without_the_change_is_blocked(self):
        package = self.prepare(kind="behaviour-change")
        code, rec = self.conclude(package, WEAK_TEST, measure_data=BEHAVIOUR, source=SOURCE)
        self.assertEqual((rec["state"], rec["proof"]["red_on_base"]["result"]), ("blocked", "green"))

    def test_a_red_on_the_base_under_another_name_is_partial_and_passes(self):
        """The measurement names a test the way a person would; the runner prints it its
        own way. Something went red on the base: the proof stands, and the report says
        which name was not read."""
        package = self.prepare(kind="behaviour-change")
        measure = dict(BEHAVIOUR, proving_tests=["the guard refuses ten"])
        code, rec = self.conclude(package, PROVING_TEST, measure_data=measure, source=SOURCE)
        red = rec["proof"]["red_on_base"]
        self.assertEqual((rec["state"], red["result"], red["missing"]), ("delivered", "partial", ["the guard refuses ten"]), rec)
        self.assertIn("not read among the reds", (package / "report.md").read_text(encoding="utf-8"))

    def test_a_fixture_beside_the_tests_is_not_handed_to_the_runner(self):
        self.profile_with(suite__files_command="python3 run_files.py {tests}", suite__test_files=["tests/test_*.py"],
                          delivery__budget={"max_files": 3, "max_lines": 60})
        package = self.prepare(kind="behaviour-change")
        (self.tree_of(package) / "tests" / "helper.py").write_text("raise SystemExit('a helper is not a test')\n", encoding="utf-8")
        measure = dict(BEHAVIOUR, files=BEHAVIOUR["files"] + ["tests/helper.py"])
        code, rec = self.conclude(package, PROVING_TEST, measure_data=measure, source=SOURCE)
        self.assertEqual(rec["state"], "delivered", rec)

    def test_the_writer_s_commit_message_is_the_subject(self):
        package = self.prepare(kind="behaviour-change")
        tree = self.tree_of(package)
        (tree / "tests" / "test_guard.py").write_text(PROVING_TEST, encoding="utf-8")
        (tree / "src" / "a.py").write_text(SOURCE, encoding="utf-8")
        code, rec = self.conclude_result(package, {"stage": "deliver", "size": "small", "measure": BEHAVIOUR, "refutation": None,
                                                   "written": {"files": BEHAVIOUR["files"], "skipped": [], "reused": [], "blocked": None,
                                                               "tests_run": {"command": "x", "red_first": True, "green": True},
                                                               "commit_message": "refusing ten at the guard"}})
        self.assertEqual(rec["state"], "delivered", rec)
        subject = subprocess.run(("git", "log", "-1", "--format=%s"), cwd=tree,
                                 capture_output=True, text=True).stdout.strip()
        self.assertEqual(subject, "ITEM-1 - refusing ten at the guard")
        self.assertEqual(rec["branch"]["sha"], subprocess.run(("git", "rev-parse", "HEAD"), cwd=tree,
                                                              capture_output=True, text=True).stdout.strip())

    def written(self, files, message):
        return {"files": files, "skipped": [], "reused": [], "blocked": None,
                "tests_run": {"command": "x", "red_first": True, "green": True},
                "commit_message": message}

    def test_a_second_write_of_tests_does_not_rename_the_commit_that_carries_production(self):
        """A first write left uncommitted by a block, then a second one of tests only:
        the one commit holds both, and its subject is the write that changed production."""
        package = self.prepare(kind="behaviour-change")
        tree = self.tree_of(package)
        (tree / "tests" / "test_guard.py").write_text(PROVING_TEST, encoding="utf-8")
        (tree / "src" / "a.py").write_text(SOURCE, encoding="utf-8")
        code, rec = self.conclude_result(package, {
            "stage": "deliver", "size": "small", "measure": BEHAVIOUR,
            "refutation": {"verdict": "does_not_prove", "reason": "asserts the wrong side"},
            "written": self.written(BEHAVIOUR["files"], "refusing ten at the guard")})
        self.assertEqual((code, rec["state"], rec["owner"]), (1, "blocked", "author"), rec)
        again = (package / "workflow-write.js").read_text(encoding="utf-8")
        self.assertIn('"stage": "write"', again)
        self.assertIn('"previous": {"reason"', again)
        (tree / "tests" / "test_guard.py").write_text(PROVING_TEST + "# a second pass\n", encoding="utf-8")
        code, rec = self.conclude_result(package, {
            "stage": "write", "size": "small", "measure": BEHAVIOUR,
            "refutation": {"verdict": "proves", "reason": "the refusal is asserted"},
            "written": self.written(["tests/test_guard.py"], "proving the refusal a second time")})
        self.assertEqual(rec["state"], "delivered", rec)
        log = subprocess.run(("git", "log", "--format=%s", "main..HEAD"), cwd=tree,
                             capture_output=True, text=True).stdout.splitlines()
        self.assertEqual(log, ["ITEM-1 - refusing ten at the guard"])

    def test_the_commit_subject_is_the_write_that_changed_the_production_committed(self):
        block = {"source_roots": ["src"], "test_roots": ["tests"]}
        writes = [{"files": ["tests/test_a.py"], "commit_message": "tests first"},
                  {"files": ["src/a.py", "tests/test_a.py"], "commit_message": "the change"},
                  {"files": ["tests/test_a.py"], "commit_message": "tests again"}]
        self.assertEqual(deliver.commit_subject(writes, ["src/a.py", "tests/test_a.py"], block), "the change")
        self.assertEqual(deliver.commit_subject(writes, ["tests/test_a.py"], block), "tests first",
                         "no production in the commit: the first write names it")
        self.assertIsNone(deliver.commit_subject([], ["src/a.py"], block))

    def test_a_write_concluded_twice_is_remembered_once_and_one_with_no_message_never(self):
        package = self.root / "writes"
        package.mkdir()
        same = {"files": ["src/a.py"], "commit_message": " the change "}
        deliver.remember_write(package, same)
        deliver.remember_write(package, same)
        writes = deliver.remember_write(package, {"files": ["tests/test_a.py"]})
        self.assertEqual(writes, [{"files": ["src/a.py"], "commit_message": "the change"}])

    def test_a_writer_that_stopped_blocks_for_a_person_and_nothing_runs(self):
        package = self.prepare(kind="behaviour-change")
        code, rec = self.conclude_result(package, {"stage": "deliver", "size": "small", "measure": BEHAVIOUR, "refutation": None,
                                                   "written": {"files": [], "skipped": [], "reused": [],
                                                               "blocked": "src/a.py:2 already refuses ten",
                                                               "tests_run": {"command": None, "red_first": None, "green": None}}})
        self.assertEqual((code, rec["state"], rec["owner"]), (1, "blocked", "person"))
        self.assertIn("already refuses ten", rec["reason"])
        self.assertEqual(list(package.glob("run-suite-*.txt")), [])


class TheBaseIsMeasuredOnlyWhenTheBranchIsRed(Fixture):
    """A green branch owes no baseline. A red one is compared by name against the base,
    measured then — over the base's version of every changed file — or reused from a
    package that measured the same tree with the same command."""

    OLD_RED = "import unittest\n\nclass Old(unittest.TestCase):\n    def test_was_always_red(self):\n        self.fail('inherited')\n"

    def inherit_a_red(self):
        (self.repo / "tests" / "test_old.py").write_text(self.OLD_RED, encoding="utf-8")
        git(self.repo, "add", "-A"); git(self.repo, "commit", "-q", "-m", "an inherited red")

    def test_a_green_branch_measures_no_base(self):
        package = self.prepare()
        code, rec = self.conclude(package, PROVING_TEST)
        self.assertEqual((rec["state"], rec["baseline"]["base"], rec["baseline"]["base_reds"]),
                         ("delivered", "not_needed", []))
        self.assertFalse((package / "run-suite-base.txt").exists())

    def test_a_red_the_base_already_had_is_measured_then_and_is_not_new(self):
        self.inherit_a_red()
        package = self.prepare()
        code, rec = self.conclude(package, PROVING_TEST)
        self.assertEqual(rec["state"], "delivered", rec)
        b = rec["baseline"]
        self.assertEqual((b["base"], b["base_reds"], b["new_reds"]), ("measured", ["test_was_always_red"], []))
        self.assertEqual(rec["measured"]["base"], "run-suite-base.txt")
        self.assertIn("Ran 2 of 2", (package / "run-suite-base.txt").read_text(encoding="utf-8"),
                      "the base ran without the test the delivery wrote")
        self.assertTrue((self.tree_of(package) / "tests" / "test_guard.py").exists(), "and the delivery's file is back")

    def test_a_base_already_measured_is_reused(self):
        self.inherit_a_red()
        (self.root / "packages").mkdir(exist_ok=True)
        first = self.prepare(package="packages/repo-x-first")
        self.conclude(first, PROVING_TEST)
        git(self.repo, "checkout", "-q", "main")
        second = self.root / "packages" / "repo-x-second"
        with contextlib.redirect_stdout(io.StringIO()):
            deliver.prepare(argparse.Namespace(repo="repo-x", item="ITEM-2", item_file=str(self.root / "item.md"),
                                               kind=None, branch="ITEM-2-another", package=str(second),
                                               fix=None, shape="debt", type=None))
        out = io.StringIO()
        (self.repo / "tests" / "test_guard.py").write_text(PROVING_TEST, encoding="utf-8")
        (second / "m.json").write_text(json.dumps(MEASURE), encoding="utf-8")
        with contextlib.redirect_stdout(out):
            deliver.conclude(argparse.Namespace(package=str(second), measure=str(second / "m.json")))
        rec = json.loads((second / "delivery.json").read_text(encoding="utf-8"))
        self.assertEqual((rec["state"], rec["baseline"]["base"], rec["baseline"]["new_reds"]),
                         ("delivered", "reused", []), rec)
        self.assertIn(str(first / "run-suite-base.txt"), out.getvalue())

    def test_a_package_concluded_again_reuses_the_base_it_measured(self):
        """One package, one base. The first real delivery on 3.0 was concluded twice —
        blocked, then delivered — and the base's whole suite ran both times."""
        self.inherit_a_red()
        package = self.prepare()
        code, rec = self.conclude(package, PROVING_TEST)
        self.assertEqual(rec["baseline"]["base"], "measured")
        base = package / "run-suite-base.txt"
        base.write_text(base.read_text(encoding="utf-8") + "the first conclude's own run\n", encoding="utf-8")
        code, rec = self.conclude(package, PROVING_TEST)
        b = rec["baseline"]
        self.assertEqual((rec["state"], b["base"], b["base_reds"], b["new_reds"]),
                         ("delivered", "reused", ["test_was_always_red"], []), rec)
        self.assertIn("the first conclude's own run", base.read_text(encoding="utf-8"), "it was not run again")

    def test_a_base_run_that_did_not_finish_or_was_taken_by_another_command_is_measured_again(self):
        self.inherit_a_red()
        package = self.prepare()
        self.conclude(package, PROVING_TEST)
        base = package / "run-suite-base.txt"
        base.write_text("FAIL: test_was_always_red\nRan 1 of 2\n", encoding="utf-8")
        code, rec = self.conclude(package, PROVING_TEST)
        self.assertEqual(rec["baseline"]["base"], "measured", "a run cut short is not a measurement")
        self.assertIn("Ran 2 of 2", base.read_text(encoding="utf-8"))
        base.write_text(base.read_text(encoding="utf-8") + "the first conclude's own run\n", encoding="utf-8")
        self.profile_with(suite__command="python3 ./run_tests.py")
        code, rec = self.conclude(package, PROVING_TEST)
        self.assertEqual(rec["baseline"]["base"], "measured", "another command is another measurement")
        self.assertNotIn("the first conclude's own run", base.read_text(encoding="utf-8"))

    def test_a_new_red_blocks_and_leaves_the_next_write_what_it_needs(self):
        package = self.prepare(kind="behaviour-change")
        broken = "def accept(x):\n    return False\n"
        code, rec = self.conclude(package, PROVING_TEST, measure_data=BEHAVIOUR, source=broken)
        self.assertEqual((code, rec["state"], rec["owner"]), (1, "blocked", "author"))
        self.assertEqual(rec["baseline"]["new_reds"], ["test_accept_small"])
        args = json.loads((package / "workflow-args.json").read_text(encoding="utf-8"))
        self.assertIn("test_accept_small", args["previous"]["reason"])
        self.assertIn("FAIL: test_accept_small", args["previous"]["output"])
        self.assertEqual(args["measure"]["files"], BEHAVIOUR["files"], "the write stage is pasted, not composed")


class TheEvidenceComesLast(Fixture):
    """Evidence illustrates a delivery that is done. It is produced once, after the
    item is delivered, and what it holds changes nothing."""

    def test_an_undelivered_package_has_no_evidence(self):
        package = self.prepare()
        with self.assertRaises(common.UsageError), contextlib.redirect_stdout(io.StringIO()):
            deliver.evidence(argparse.Namespace(package=str(package), collected=None))

    def test_without_a_declared_way_of_showing_the_tests_are_the_evidence(self):
        package = self.prepare()
        self.conclude(package, PROVING_TEST)
        before = (package / "delivery.json").read_text(encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(deliver.evidence(argparse.Namespace(package=str(package), collected=None)), 0)
        text = (package / "evidence.md").read_text(encoding="utf-8")
        self.assertIn("ITEM-1 - ", text)                       # the commit
        self.assertIn("tests/test_guard.py", text)
        self.assertIn("test_guard_refuses red", text)          # the mutant it killed
        self.assertIn("the tests above are the evidence", text)
        self.assertEqual((package / "delivery.json").read_text(encoding="utf-8"), before)
        self.assertTrue(list((self.root / "reports" / "repo-x" / "ITEM-1-deliver").glob("evidence-*.md")))

    def test_what_the_collector_showed_and_could_not_show_are_both_written(self):
        package = self.prepare()
        self.conclude(package, PROVING_TEST)
        collected = package / "evidence-result.json"
        collected.write_text(json.dumps({"stage": "evidence", "evidence": {
            "captures": [{"criterion": "ten is refused", "observed": "the screen shows the refusal", "artifact": "shots/ten.png"}],
            "not_collected": [{"criterion": "nine passes", "reason": "the environment did not come up"}],
            "environment": {"raised": ["up"], "taken_down": True}}}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(deliver.evidence(argparse.Namespace(package=str(package), collected=str(collected))), 0)
        text = (package / "evidence.md").read_text(encoding="utf-8")
        self.assertIn("✔ ten is refused — the screen shows the refusal · shots/ten.png", text)
        self.assertIn("? nine passes — the environment did not come up", text)
        self.assertEqual(json.loads((package / "delivery.json").read_text(encoding="utf-8"))["state"], "delivered")


class AStageReturnReadsFromAnyFileAtHand(unittest.TestCase):
    """`plan` was handed the harness's task output and rendered an empty plan in silence."""

    MEASURE = {"premises": [], "files": ["src/a.py"], "mutations": [], "checked": []}

    def write(self, data):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump(data, f); f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_bare_workflow_and_harness_envelope_give_the_same_return(self):
        workflow = {"stage": "measure", "measure": self.MEASURE, "written": None, "refutation": None}
        for data in (self.MEASURE, workflow, {"summary": "s", "logs": [], "result": workflow}):
            self.assertEqual(deliver.stage_return(self.write(data), "measure"), self.MEASURE)

    def test_a_return_a_stage_may_leave_empty_reads_as_none(self):
        """A small item has no sceptic: `refutation` is null in its return, and that is
        not a wrong file."""
        path = self.write({"stage": "deliver", "measure": {"files": []}, "written": {"files": []}, "refutation": None})
        self.assertIsNone(deliver.stage_return(path, "refutation", optional=True))

    def test_a_stage_without_the_key_asked_is_refused(self):
        workflow = {"stage": "measure", "measure": self.MEASURE, "written": None, "refutation": None}
        with self.assertRaises(deliver.UsageError):
            deliver.stage_return(self.write(workflow), "written")


if __name__ == "__main__":
    unittest.main()


class TestTheAgentsReadTheResolvedBudget(unittest.TestCase):
    """2026-11-18: a story's design read the raw `budget` of the delivery block (7 files,
    the budget of ONE item) and told the person approving it that 8 files were above the
    ceiling, waiver expired. The story's budget was 21. The agents now get the block with
    the budget the spine will hold the diff to, and are told never to restate one."""

    BLOCK = {"budget": {"max_files": 7, "max_lines": 375}, "commit_format": "{item} - {message}"}

    def test_the_block_carries_the_shape_budget(self):
        import deliver
        from shape import budget_for
        for shape in ("bug", "story"):
            view = deliver.block_as_the_agents_read_it(self.BLOCK, shape)
            self.assertEqual(view["budget"], budget_for(self.BLOCK, shape), shape)
            self.assertEqual(view["commit_format"], "{item} - {message}")

    def test_the_profile_block_is_not_changed(self):
        import deliver
        deliver.block_as_the_agents_read_it(self.BLOCK, "story")
        self.assertEqual(self.BLOCK["budget"], {"max_files": 7, "max_lines": 375})

    def test_no_budget_declared_stays_none(self):
        import deliver
        self.assertIsNone(deliver.block_as_the_agents_read_it({}, "story")["budget"])

    def test_the_workflow_tells_the_agents_not_to_restate_numbers(self):
        source = (pathlib.Path(__file__).resolve().parent.parent.parent
                  / "workflows" / "deliver.js").read_text(encoding="utf-8")
        self.assertIn("its budget already resolved for this shape", source)
        self.assertIn("Never state a budget, a ceiling", source)


class TestTheScepticReadsAProofThatIsTheSubject(unittest.TestCase):
    """2026-11-18: a small round answering three review findings came back delivered with
    no sceptic, and a mutation by hand at its third guard stayed green. A small item still
    buys no sceptic — unless it answers a review, or its kind is a coverage gap."""

    def setUp(self):
        self.source = (pathlib.Path(__file__).resolve().parent.parent.parent
                       / "workflows" / "deliver.js").read_text(encoding="utf-8")

    def test_the_exception_is_the_review_and_the_coverage_gap(self):
        self.assertIn("const proofIsTheSubject = Boolean(input.answers_review) || "
                      "item.kind === 'coverage-gap'", self.source)
        self.assertIn("(size !== 'small' || proofIsTheSubject)", self.source)

    def test_both_write_paths_ask_the_same_rule(self):
        self.assertIn("const sceptical = (size, written)", self.source)
        self.assertEqual(self.source.count("sceptical("), 2)   # the deliver and the write stage
        self.assertNotIn("=== 'small' || written.blocked ? null", self.source)


class TestAnAnswerToAnOutsideReviewLooksBesideTheAddressItWasGiven(unittest.TestCase):
    """One week of 2026-12: a third of what an outside review raised sat on the answers
    to its own earlier rounds — a fix at the address it named and not at the sibling, a
    refusal with no way out, a point set aside for later turned into the next blocker."""

    def setUp(self):
        self.source = (pathlib.Path(__file__).resolve().parent.parent.parent
                       / "workflows" / "deliver.js").read_text(encoding="utf-8")

    def test_the_writer_is_told_the_three_duties_only_on_such_a_round(self):
        self.assertEqual(self.source.count("input.outside_review"), 2)   # the writer and the sceptic
        for duty in ("search for its siblings", "gets a test of its own",
                     "NOT written in this round unless the item says so"):
            self.assertIn(duty, self.source)

    def test_the_sceptic_looks_for_the_sibling_the_fix_did_not_reach(self):
        self.assertIn("search for the same defect at the sibling callers", self.source)

    def test_the_writer_reads_the_knowledge_when_there_is_any(self):
        self.assertIn("inlined['knowledge.md']", self.source)


THREADS = [
    {"id": "T1", "where": "src/a.py:2", "author": "reviewer", "severity": "blocking",
     "text": "ten must be refused: the comparison is strict"},
    {"id": "T2", "where": "src/a.py:1", "author": "reviewer", "deferred": True,
     "text": "accept() could take the limit as an argument — this can wait"},
    {"id": "T3", "where": None, "author": "reviewer", "text": "should eleven be refused as well?"},
    {"id": "T4", "where": "tests/test_a.py:7", "author": "reviewer", "text": "nothing tests the small case"},
]
ANSWERS = [
    {"id": "T1", "outcome": "fixed", "what": "the guard compares with >=", "address": "src/a.py:2",
     "test": "test_guard_refuses", "no_test_because": None,
     "siblings": ["no other comparison with the limit in src/"], "follow_up": None, "question": None,
     "reply": "The guard now refuses ten; test_guard_refuses pins it."},
    {"id": "T2", "outcome": "deferred", "what": "set aside by the review", "address": None,
     "follow_up": {"what": "take the limit as an argument", "where": "src/a.py:1"},
     "reply": "Left out of this round, as you said."},
    {"id": "T3", "outcome": "needs_person", "what": "the item is silent above ten",
     "question": "refuse eleven too, or only ten?", "reply": "Asked the item's owner: refuse eleven too, or only ten?"},
    {"id": "T4", "outcome": "refuted", "what": "test_accept_small asserts accept(1)", "address": "tests/test_a.py:7",
     "reply": "tests/test_a.py:7 already asserts the small case."},
]
READ = {"threads": [{"id": "T1", "verdict": "answered", "reason": "ten no longer passes", "where": "src/a.py:2"},
                    {"id": "T4", "verdict": "answered", "reason": "the assertion is there", "where": "tests/test_a.py:7"}],
        "regressions": [], "follow_ups": [{"what": "no test at eleven", "where": None}]}
ROUND = {"files": ["src/a.py", "tests/test_guard.py"], "skipped": [], "reused": [], "blocked": None,
         "tests_run": {"command": "python3 run_files.py tests/test_guard.py", "red_first": True, "green": True},
         "commit_message": "refuse ten at the guard, as the review asked", "commit": None, "lines_changed": 9}
NOTHING = {"files": [], "skipped": [], "reused": [], "blocked": None, "commit_message": "", "commit": None,
           "tests_run": {"command": None, "red_first": None, "green": None}, "lines_changed": 0}


def answered(**changes):
    """ANSWERS with one thread's answer changed — `T1=dict(test=None)` — or dropped (`T2=None`)."""
    return [dict(a, **(changes.get(a["id"]) or {})) for a in ANSWERS
            if not (a["id"] in changes and changes[a["id"]] is None)]


def round_result(threads=ANSWERS, reading=READ, written=ROUND):
    measure = {"premises": [], "files": written["files"], "mutations": [], "checked": [],
               "proving_tests": [a["test"] for a in threads if a["outcome"] == "fixed" and a.get("test")],
               "related_tests": ["tests/test_a.py"]}
    return {"stage": "resolve", "measure": measure, "written": written, "refutation": None,
            "resolution": {"threads": threads, "follow_ups": [{"what": "the limit is a literal", "where": "src/a.py:2"}]},
            "reading": reading}


LINT_FILES = "import sys, pathlib\nprint('checked ' + ' '.join(sys.argv[1:]))\nbad = [f for f in sys.argv[1:] if 'FORMAT_BAD' in pathlib.Path(f).read_text()]\nprint('FAIL ' + ', '.join(bad) if bad else 'PASS')\nsys.exit(1 if bad else 0)\n"
# The same threads as the forge hands them: each with its own reference, and the
# reviewer's summary among them — which the round does not answer.
FORGE_THREADS = ([dict(x, ref=f"disc-{x['id']}", kind="thread", deferred=bool(x.get("deferred")))
                  for x in THREADS[:2]]
                 + [{"id": "S1", "kind": "summary", "ref": "disc-S1", "where": None, "author": "reviewer",
                     "severity": None, "deferred": False, "text": "## Review\n\n1. ten must be refused"}]
                 + [dict(x, ref=f"disc-{x['id']}", kind="thread", deferred=False) for x in THREADS[2:]])
SIBLING = dict(id="T2", outcome="fixed", what="the limit is compared the same way", address="src/a.py:2",
               test="test_guard_refuses", no_test_because=None, siblings=[], follow_up=None,
               sibling_of="T1", reply="It was the same comparison; it went in with the first.")
READ_SIBLING = dict(READ, threads=READ["threads"] + [
    {"id": "T2", "verdict": "answered", "reason": "the same comparison", "where": "src/a.py:2", "sibling": "holds"}])


class FakeForge:
    """A forge that answers from memory and remembers what it was asked: no test of this
    suite makes a call over a network."""

    def __init__(self, threads=None, fail_on=None):
        self.threads, self.fail_on, self.calls = threads if threads is not None else FORGE_THREADS, fail_on, []

    def _act(self, *call):
        if self.fail_on and call[:len(self.fail_on)] == self.fail_on:
            import forge
            raise forge.ForgeError("the forge refused (HTTP 403)")
        self.calls.append(call)

    def list_open_threads(self, proposal):
        self._act("read", str(proposal))
        return json.loads(json.dumps(self.threads))

    def reply(self, proposal, ref, body):
        self._act("reply", ref, body)

    def resolve_thread(self, proposal, ref):
        self._act("close", ref)

    def rerequest_review(self, proposal):
        self._act("rerequest", str(proposal))
        return [{"reviewer": "the-reviewer", "state": "UNREVIEWED", "asked": True}]

    def proposal_state(self, proposal):
        self._act("state", str(proposal))
        return {"head": "0" * 40, "merge_status": "mergeable", "pipeline": "running",
                "reviewers": [{"reviewer": "the-reviewer", "state": "UNREVIEWED"}],
                "open_threads": [{"ref": "disc-T3", "where": None, "author": "reviewer",
                                  "says": "should eleven be refused as well?"},
                                 {"ref": "disc-new", "where": "src/a.py:9", "author": "reviewer",
                                  "says": "one more thing"}]}


class RoundOfAnswers(Fixture):
    """The branch a review read, its threads, and the way a round over them is prepared."""

    BRANCH = "reviewed"

    def setUp(self):
        super().setUp()
        (self.repo / "run_files.py").write_text(RUN_FILES, encoding="utf-8")
        (self.repo / "src" / "a.py").write_text(BUGGY, encoding="utf-8")
        git(self.repo, "add", "-A"); git(self.repo, "commit", "-q", "-m", "the delivery the review read")
        git(self.repo, "branch", self.BRANCH)
        self.profile_with(suite__files_command="python3 run_files.py {tests}")
        (self.root / "threads.json").write_text(json.dumps(THREADS), encoding="utf-8")

    def args(self, **over):
        base = dict(repo="repo-x", item="ITEM-1", item_file=str(self.root / "item.md"), kind=None,
                    branch=self.BRANCH, package=str(self.root / "pkg"), fix=None, shape=None, type=None,
                    threads=str(self.root / "threads.json"))
        return argparse.Namespace(**{**base, **over})

    def round(self, **over):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(deliver.prepare(self.args(**over)), 0)
        return self.root / "pkg"

    def fix(self, package):
        tree = self.tree_of(package)
        (tree / "tests" / "test_guard.py").write_text(PROVING_TEST, encoding="utf-8")
        (tree / "src" / "a.py").write_text(SOURCE, encoding="utf-8")

    def head(self, package):
        return subprocess.run(("git", "rev-parse", "HEAD"), cwd=self.tree_of(package),
                              capture_output=True, text=True).stdout.strip()

    def from_the_proposal(self, fake=None, **over):
        """A round prepared from the proposal itself, through a forge that is not there."""
        import forge
        fake = fake or FakeForge()
        with unittest.mock.patch.object(forge, "client_for", return_value=fake):
            package = self.round(threads=None, proposal="7", **over)
        return package, fake

    def installation(self, **forge_keys):
        """The installation's `prumo.yml`, with more said under `forge`."""
        import yaml
        path = self.root / "prumo.yml"
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["forge"].update(forge_keys)
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        common.cfg.cache_clear()


class ARoundOfAnswersGivesEveryThreadOneAnswer(RoundOfAnswers):
    """One week of 2026-12: the answers to an outside review were written by hand, at the
    address each thread named, and pushed unread; a third of what that review raised next
    was born in them. A round of answers takes the open threads, gives each ONE answer
    from a closed set, is read once by someone who did not write it, and stops once: for
    the person who pushes and replies."""

    # --- the door

    def test_prepare_hands_one_stage_on_the_reviewed_branch_with_no_plan_and_no_gate(self):
        out = io.StringIO()
        reviewed = subprocess.run(("git", "rev-parse", self.BRANCH), cwd=self.repo,
                                  capture_output=True, text=True).stdout.strip()
        with contextlib.redirect_stdout(out):
            self.assertEqual(deliver.prepare(self.args()), 0)
        package = self.root / "pkg"
        man = json.loads((package / "deliver-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual((man["shape"], man["gate"], man["resolves"], man["branch"]["name"], man["base"]["sha"]),
                         ("bug", False, 4, self.BRANCH, reviewed))
        self.assertIn(f"Workflow({{scriptPath: '{package}/workflow-resolve.js'}})", out.getvalue())
        self.assertNotIn("deliver.py plan", out.getvalue(), "nothing waits for a person before the answers")
        script = (package / "workflow-resolve.js").read_text(encoding="utf-8")
        self.assertIn('"stage": "resolve"', script)
        self.assertIn("ten must be refused", script, "the threads travel inside the script")
        handed = json.loads((package / "workflow-args.json").read_text(encoding="utf-8"))
        self.assertTrue(handed["answers_review"] and handed["outside_review"])
        self.assertEqual(json.loads((package / "threads.json").read_text(encoding="utf-8")), THREADS)

    def test_a_round_of_answers_takes_no_shape_whatever_the_item_was(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(deliver.prepare(self.args(shape="story")), 0)
        man = json.loads((self.root / "pkg" / "deliver-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual((man["shape"], man["gate"]), ("bug", False))
        self.assertIn(t("deliver.cli.threads_shape_ignored"), out.getvalue())

    def test_threads_with_no_branch_or_beside_a_fix_are_refused(self):
        for over, reason in ((dict(branch=None), t("deliver.cli.answers_review_needs_branch")),
                             (dict(fix=str(self.root)), t("deliver.cli.threads_or_fix"))):
            with self.assertRaises(common.UsageError) as stop:
                with contextlib.redirect_stdout(io.StringIO()):
                    deliver.prepare(self.args(**over))
            self.assertEqual(str(stop.exception), reason)

    def test_a_file_that_is_not_a_list_of_threads_is_refused_before_anything_is_cut(self):
        for bad in ("not json", "[]", json.dumps([{"id": "T1"}]),
                    json.dumps([{"id": "T1", "text": "a"}, {"id": "T1", "text": "b"}])):
            (self.root / "threads.json").write_text(bad, encoding="utf-8")
            with self.assertRaises(common.UsageError, msg=bad):
                with contextlib.redirect_stdout(io.StringIO()):
                    deliver.prepare(self.args())
        self.assertFalse(deliver.markers(), "no marker was left behind")

    # --- a round that stands

    def test_it_stands_on_the_tests_it_touched_with_every_thread_answered_in_the_review_s_order(self):
        package = self.round()
        self.fix(package)
        before = self.head(package)
        code, rec = self.conclude_result(package, round_result(threads=list(reversed(ANSWERS))))
        self.assertEqual((code, rec["state"], rec["baseline"]["scope"]), (0, "delivered", "focused"), rec)
        self.assertEqual([(x["id"], x["outcome"]) for x in rec["resolution"]["threads"]],
                         [("T1", "fixed"), ("T2", "deferred"), ("T3", "needs_person"), ("T4", "refuted")])
        fixed = rec["resolution"]["threads"][0]
        self.assertEqual((rec["proof"]["red_on_base"]["result"], fixed["red_on_base"]), ("red", True))
        self.assertEqual(fixed["reading"]["verdict"], "answered")
        self.assertIsNone(rec["resolution"]["threads"][1]["reading"], "a deferred thread claims nothing of the code")
        self.assertEqual([f["by"] for f in rec["resolution"]["follow_ups"]], ["resolver", "reader"])
        self.assertFalse((package / "run-suite-branch.txt").exists(), "the whole suite is the pipeline's")
        self.assertIn(t("deliver.warning.whole_suite_is_the_pipeline_s"), rec["warnings"])
        self.assertEqual(rec["next"], t("deliver.resolution.next", branch=self.BRANCH))
        self.assertNotEqual(self.head(package), before)
        log = subprocess.run(("git", "log", "-1", "--format=%s"), cwd=self.tree_of(package),
                             capture_output=True, text=True).stdout.strip()
        self.assertEqual(log, "ITEM-1 - refuse ten at the guard, as the review asked")

    def test_past_the_small_limit_it_is_still_checked_by_the_tests_it_touched(self):
        """The proposal is open: its pipeline runs the whole suite on the push this ends at."""
        self.profile_with(suite__files_command="python3 run_files.py {tests}", delivery__small={"max_files": 1})
        package = self.round()
        self.fix(package)
        code, rec = self.conclude_result(package, round_result())
        self.assertEqual((rec["state"], rec["size"]["size"], rec["baseline"]["scope"]),
                         ("delivered", "standard", "focused"), rec)
        self.assertFalse((package / "run-suite-branch.txt").exists())

    def test_the_replies_are_written_and_not_posted_with_the_commit_only_where_a_commit_answers(self):
        package = self.round()
        self.fix(package)
        self.conclude_result(package, round_result())
        replies = {r["thread"]: r for r in json.loads((package / "replies.json").read_text(encoding="utf-8"))}
        self.assertEqual(list(replies), ["T1", "T2", "T3", "T4"])
        self.assertEqual(replies["T1"]["commit"], self.head(package))
        self.assertEqual([(r["commit"], r["close"]) for k, r in replies.items() if k != "T1"], [(None, False)] * 3)
        self.assertTrue(replies["T1"]["close"])
        self.assertEqual(replies["T2"]["follow_up"], {"what": "take the limit as an argument", "where": "src/a.py:1"})
        self.assertEqual(replies["T3"]["question"], "refuse eleven too, or only ten?")
        self.assertEqual(replies["T4"]["reply"], "tests/test_a.py:7 already asserts the small case.")

    def test_the_report_is_one_line_per_thread_with_what_is_the_person_s_first(self):
        package = self.round()
        self.fix(package)
        self.conclude_result(package, round_result())
        report = (package / "report.md").read_text(encoding="utf-8")
        top = report.split(t("deliver.report.proof"), 1)[0]
        self.assertIn(f"{t('deliver.report.threads'):9}4 · 1 {t('deliver.outcome.fixed')} · 1 {t('deliver.outcome.refuted')}"
                      f" · 1 {t('deliver.outcome.deferred')} · 1 {t('deliver.outcome.needs_person')}", top)
        self.assertLess(top.index(t("deliver.report.threads_yours")), top.index("T1  "))
        self.assertIn("  T3  refuse eleven too, or only ten?", top)
        for line in (f"✔ T1  {t('deliver.outcome.fixed')} · src/a.py:2",
                     f"    {t('deliver.report.thread_proof')}: test_guard_refuses · {t('deliver.report.red_on_base_yes')}",
                     f"    {t('deliver.report.thread_siblings')}: no other comparison with the limit in src/",
                     f"    {t('deliver.report.thread_reply')}: The guard now refuses ten; test_guard_refuses pins it.",
                     f"? T2  {t('deliver.outcome.deferred')} · src/a.py:1",
                     f"    {t('deliver.report.thread_follow_up')}: take the limit as an argument — src/a.py:1",
                     f"✔ T4  {t('deliver.outcome.refuted')} · tests/test_a.py:7"):
            self.assertIn(line, top)
        self.assertNotIn(t("deliver.report.premises"), report, "a round of answers has threads, not premises")
        self.assertIn(t("deliver.report.follow_ups_resolution"), report)
        self.assertIn("  no test at eleven (reader)", report)

    def test_a_fix_that_proves_nothing_says_why_and_is_read_red_by_nobody(self):
        """A rename, a dead line: there is no behaviour to turn red."""
        package = self.round()
        (self.tree_of(package) / "src" / "a.py").write_text(BUGGY.replace("x", "value"), encoding="utf-8")
        renamed = answered(T1=dict(test=None, no_test_because="a rename: no behaviour changes"))
        written = dict(ROUND, files=["src/a.py"])
        code, rec = self.conclude_result(package, round_result(threads=renamed, written=written))
        self.assertEqual((code, rec["state"], rec["proof"]["red_on_base"]), (0, "delivered", None), rec)
        self.assertIn(t("deliver.report.no_test", reason="a rename: no behaviour changes"),
                      (package / "report.md").read_text(encoding="utf-8"))

    def test_a_round_that_writes_nothing_stands_on_its_reading_alone(self):
        nothing = answered(T1=dict(outcome="refuted", what="ten is refused upstream", address="src/a.py:2",
                                   test=None, siblings=[]))
        package = self.round()
        before = self.head(package)
        code, rec = self.conclude_result(package, round_result(threads=nothing, written=NOTHING))
        self.assertEqual((code, rec["state"], rec["diff"]["files"]), (0, "delivered", []), rec)
        self.assertEqual(self.head(package), before, "nothing to commit")
        self.assertFalse(list(package.glob("run-suite-*.txt")), "no suite over no change")
        replies = json.loads((package / "replies.json").read_text(encoding="utf-8"))
        self.assertEqual({r["commit"] for r in replies}, {None})

    # --- what holds a round

    def held(self, result, write=True):
        package = self.round()
        if write:
            self.fix(package)
        before = self.head(package)
        out = io.StringIO()
        (package / "workflow-result.json").write_text(json.dumps(result), encoding="utf-8")
        with contextlib.redirect_stdout(out):
            code = deliver.conclude(argparse.Namespace(package=str(package),
                                                       result=str(package / "workflow-result.json")))
        rec = json.loads((package / "delivery.json").read_text(encoding="utf-8"))
        self.assertEqual((code, rec["state"], rec["owner"]), (1, "blocked", "author"), rec)
        self.assertEqual(self.head(package), before, "a held round is not committed")
        self.assertFalse((package / "replies.json").exists(), "no reply is handed for a round that did not stand")
        self.assertIn(f"Workflow({{scriptPath: '{package}/workflow-resolve.js'}})", out.getvalue())
        return package, rec

    def test_a_thread_left_out_holds_the_round_before_any_suite_runs(self):
        package, rec = self.held(round_result(threads=answered(T2=None)))
        self.assertEqual(rec["reason"], t("deliver.blocked.resolution_unanswered", threads="T2"))
        self.assertIsNone(rec["resolution"]["threads"][1]["outcome"])
        self.assertIn(f"✘ T2  {t('deliver.outcome.none')}", (package / "report.md").read_text(encoding="utf-8"))

    def test_a_fix_with_neither_test_nor_reason_and_a_refutation_with_no_address_hold_it(self):
        _, rec = self.held(round_result(threads=answered(T1=dict(test=None))))
        self.assertEqual(rec["reason"], t("deliver.blocked.resolution_fix_unproven", threads="T1"))
        self.tearDown(); self.setUp()
        _, rec = self.held(round_result(threads=answered(T4=dict(address=None))))
        self.assertEqual(rec["reason"], t("deliver.blocked.resolution_refuted_no_address", threads="T4"))

    def test_a_defect_the_reader_showed_surviving_holds_it_and_the_next_attempt_starts_from_there(self):
        reading = dict(READ, threads=[
            {"id": "T1", "verdict": "not_answered", "reason": "a second entry accepts ten", "where": "src/b.py:7"},
            READ["threads"][1]])
        package, rec = self.held(round_result(reading=reading))
        self.assertEqual(rec["reason"], t("deliver.blocked.resolution_not_answered", threads="T1 (src/b.py:7)"))
        self.assertIn("a second entry accepts ten", (package / "report.md").read_text(encoding="utf-8"))
        script = (package / "workflow-resolve.js").read_text(encoding="utf-8")
        self.assertIn("T1 (src/b.py:7)", script, "the reason travels into the second attempt")

    def test_a_refutation_the_reader_showed_wrong_holds_it_though_nothing_was_written(self):
        nothing = answered(T1=dict(outcome="deferred", test=None, address=None, siblings=[]))
        reading = dict(READ, threads=[{"id": "T4", "verdict": "not_answered",
                                       "reason": "the test asserts one, the thread speaks of zero",
                                       "where": "tests/test_a.py:7"}])
        _, rec = self.held(round_result(threads=nothing, reading=reading, written=NOTHING), write=False)
        self.assertEqual(rec["reason"], t("deliver.blocked.resolution_not_answered", threads="T4 (tests/test_a.py:7)"))

    def test_something_that_worked_and_broke_holds_it(self):
        reading = dict(READ, regressions=[{"what": "the report still calls accept(10)", "where": "src/r.py:3"}])
        _, rec = self.held(round_result(reading=reading))
        self.assertEqual(rec["reason"], t("deliver.blocked.resolution_regresses",
                                          where="the report still calls accept(10) (src/r.py:3)"))

    def test_answers_nobody_read_do_not_stand(self):
        _, rec = self.held(round_result(reading=None))
        self.assertEqual(rec["reason"], t("deliver.blocked.resolution_not_read"))
        self.assertFalse(rec["resolution"]["read"])

    def test_a_doubt_of_the_reader_is_shown_and_holds_nothing(self):
        reading = dict(READ, threads=[
            {"id": "T1", "verdict": "uncertain", "reason": "could not follow the second entry", "where": None},
            READ["threads"][1]])
        package = self.round()
        self.fix(package)
        code, rec = self.conclude_result(package, round_result(reading=reading))
        self.assertEqual((code, rec["state"]), (0, "delivered"), rec)
        self.assertIn("uncertain — could not follow the second entry", (package / "report.md").read_text(encoding="utf-8"))

    def test_a_test_named_for_a_fix_that_is_not_red_on_the_round_s_base_holds_it(self):
        package = self.round()
        tree = self.tree_of(package)
        (tree / "tests" / "test_guard.py").write_text(WEAK_TEST, encoding="utf-8")
        (tree / "src" / "a.py").write_text(SOURCE, encoding="utf-8")
        code, rec = self.conclude_result(package, round_result())
        self.assertEqual((code, rec["state"]), (1, "blocked"), rec)
        self.assertEqual(rec["proof"]["red_on_base"]["result"], "green")
        self.assertFalse(rec["resolution"]["threads"][0]["red_on_base"])

    # --- read from the proposal

    def test_prepared_from_the_proposal_it_reads_the_threads_itself_and_leaves_the_summary_out(self):
        package, fake = self.from_the_proposal()
        self.assertEqual(fake.calls, [("read", "7")])
        man = json.loads((package / "deliver-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual((man["resolves"], man["proposal"]), (4, "7"), "the summary is not a thread to answer")
        kept = json.loads((package / "threads.json").read_text(encoding="utf-8"))
        self.assertEqual([x["id"] for x in kept], ["T1", "T2", "S1", "T3", "T4"])
        handed = json.loads((package / "workflow-args.json").read_text(encoding="utf-8"))["inline"]
        agents_read = json.loads(handed["threads.json"])
        self.assertEqual([x["id"] for x in agents_read], ["T1", "T2", "T3", "T4"])
        self.assertFalse(any("ref" in x for x in agents_read), "the forge's reference is the publication's")
        self.assertEqual(handed["review-summary.md"], "## Review\n\n1. ten must be refused")

    def test_a_round_over_it_is_judged_on_the_threads_it_answers_and_not_on_the_summary(self):
        package, _ = self.from_the_proposal()
        self.fix(package)
        code, rec = self.conclude_result(package, round_result())
        self.assertEqual((code, rec["state"]), (0, "delivered"), rec)
        self.assertEqual([x["id"] for x in rec["resolution"]["threads"]], ["T1", "T2", "T3", "T4"])

    def test_a_forge_that_refuses_is_an_impediment_and_never_a_proposal_with_no_threads(self):
        import forge
        with unittest.mock.patch.object(forge, "client_for", side_effect=forge.ForgeError("HTTP 403: scope")):
            with self.assertRaises(common.UsageError) as stop, contextlib.redirect_stdout(io.StringIO()):
                deliver.prepare(self.args(threads=None, proposal="7"))
        self.assertIn("HTTP 403", str(stop.exception))
        self.assertFalse(deliver.markers())

    def test_a_proposal_with_nothing_open_or_only_a_summary_has_no_round(self):
        import forge
        for threads, reason in (([], t("deliver.cli.proposal_no_threads", proposal="MR !7")),
                                ([FORGE_THREADS[2]], None)):
            with unittest.mock.patch.object(forge, "client_for", return_value=FakeForge(threads)):
                with self.assertRaises(common.UsageError) as stop, contextlib.redirect_stdout(io.StringIO()):
                    deliver.prepare(self.args(threads=None, proposal="7"))
            if reason:
                self.assertEqual(str(stop.exception), reason)

    def test_the_threads_come_by_one_door_a_file_or_the_proposal(self):
        with self.assertRaises(common.UsageError) as stop, contextlib.redirect_stdout(io.StringIO()):
            deliver.prepare(self.args(proposal="7"))
        self.assertEqual(str(stop.exception), t("deliver.cli.threads_or_proposal"))

    # --- what the review set aside

    def test_a_thread_set_aside_is_written_when_it_is_the_sibling_of_one_the_round_fixes(self):
        """The reviewer filed two points for later that were the blocker's own defect, on
        its own path (2026-12-19). Leaving them for an item closes the address and keeps
        the sibling."""
        package = self.round()
        self.fix(package)
        code, rec = self.conclude_result(package, round_result(threads=answered(T2=SIBLING), reading=READ_SIBLING))
        self.assertEqual((code, rec["state"]), (0, "delivered"), rec)
        second = rec["resolution"]["threads"][1]
        self.assertEqual((second["outcome"], second["deferred_by_review"], second["sibling_of"],
                          second["reading"]["sibling"]), ("fixed", True, "T1", "holds"))
        replies = {r["thread"]: r for r in json.loads((package / "replies.json").read_text(encoding="utf-8"))}
        self.assertEqual((replies["T2"]["sibling_of"], replies["T1"]["sibling_of"]), ("T1", None))
        self.assertIn(t("deliver.report.thread_sibling_of", thread="T1") + " · holds",
                      (package / "report.md").read_text(encoding="utf-8"))

    def test_written_with_no_fixed_sibling_named_it_holds_the_round(self):
        for told in (dict(SIBLING, sibling_of=None),          # nobody named
                     dict(SIBLING, sibling_of="T4"),          # T4 was refuted, not fixed
                     dict(SIBLING, sibling_of="T2"),          # itself: set aside too
                     dict(SIBLING, address=None)):            # named, and no place where the two meet
            _, rec = self.held(round_result(threads=answered(T2=told), reading=READ_SIBLING))
            self.assertEqual(rec["reason"], t("deliver.blocked.resolution_deferred_written", threads="T2"), told)
            self.tearDown(); self.setUp()

    def test_a_link_the_reader_showed_false_holds_the_round_and_a_doubt_does_not(self):
        apart = dict(READ_SIBLING, threads=READ["threads"] + [
            {"id": "T2", "verdict": "answered", "reason": "another cause, nearby", "where": "src/a.py:1",
             "sibling": "does_not_hold"}])
        _, rec = self.held(round_result(threads=answered(T2=SIBLING), reading=apart))
        self.assertEqual(rec["reason"], t("deliver.blocked.resolution_not_a_sibling", threads="T2 ≠ T1"))
        self.tearDown(); self.setUp()
        unsure = json.loads(json.dumps(apart)); unsure["threads"][-1]["sibling"] = "uncertain"
        package = self.round()
        self.fix(package)
        code, rec = self.conclude_result(package, round_result(threads=answered(T2=SIBLING), reading=unsure))
        self.assertEqual((code, rec["state"]), (0, "delivered"), rec)

    def test_a_sibling_named_for_a_thread_nobody_set_aside_is_not_kept(self):
        package = self.round()
        self.fix(package)
        _, rec = self.conclude_result(package, round_result(threads=answered(T1=dict(sibling_of="T4"))))
        self.assertIsNone(rec["resolution"]["threads"][0]["sibling_of"])
        self.assertFalse(rec["resolution"]["threads"][0]["deferred_by_review"])

    # --- the lint over what the round touched

    def linted(self, files_command):
        (self.repo / "lint_files.py").write_text(LINT_FILES, encoding="utf-8")
        git(self.repo, "add", "-A"); git(self.repo, "commit", "-q", "-m", "a lint over named files")
        git(self.repo, "branch", "-f", self.BRANCH)
        self.profile_with(suite__files_command="python3 run_files.py {tests}", lint__files_command=files_command)

    def test_what_the_lint_accuses_in_a_touched_file_holds_the_round(self):
        """A writer ran the formatter on a host without the binary and threw the output
        away (2026-12-19); nothing here looked, and five files went out of format."""
        self.linted("python3 lint_files.py {files}")
        package = self.round()
        self.fix(package)
        tree = self.tree_of(package)
        (tree / "src" / "a.py").write_text(SOURCE + "# FORMAT_BAD\n", encoding="utf-8")
        (package / "workflow-result.json").write_text(json.dumps(round_result()), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            code = deliver.conclude(argparse.Namespace(package=str(package),
                                                       result=str(package / "workflow-result.json")))
        rec = json.loads((package / "delivery.json").read_text(encoding="utf-8"))
        self.assertEqual((code, rec["state"], rec["lint"]["state"], rec["lint"]["run"]),
                         (1, "blocked", "red", "run-lint-files.txt"), rec)
        ran = (package / "run-lint-files.txt").read_text(encoding="utf-8")
        self.assertIn("checked src/a.py tests/test_guard.py", ran, "the touched files, and only them")

    def test_clean_touched_files_do_not_hold_it_and_the_whole_tree_s_dirt_is_not_this_round_s(self):
        self.linted("python3 lint_files.py {files}")
        (self.repo / "src" / "old.py").write_text("# FORMAT_BAD, inherited\n", encoding="utf-8")
        git(self.repo, "add", "-A"); git(self.repo, "commit", "-q", "-m", "inherited"); git(self.repo, "branch", "-f", self.BRANCH)
        package = self.round()
        self.fix(package)
        code, rec = self.conclude_result(package, round_result())
        self.assertEqual((code, rec["state"], rec["lint"]["state"]), (0, "delivered", "green"), rec)

    def test_a_declared_lint_that_cannot_run_is_said_at_the_top_and_never_read_as_green(self):
        self.linted("no-such-formatter-anywhere {files}")
        package = self.round()
        self.fix(package)
        code, rec = self.conclude_result(package, round_result())
        self.assertEqual((code, rec["state"]), (0, "delivered"), rec)
        said = [w for w in rec["warnings"] if w.startswith(t("deliver.warning.lint_files_not_run", reason=""))]
        self.assertEqual(len(said), 1, rec["warnings"])
        self.assertNotIn("unread", rec["lint"])

    def test_an_answer_in_prose_is_checked_by_the_tests_it_touched_too(self):
        """`--answers-review` fell in the standard size and set off the whole suite of a
        front end — past forty minutes (2026-12-19)."""
        self.profile_with(suite__files_command="python3 run_files.py {tests}", delivery__small={"max_files": 1})
        package = self.round(threads=None, answers_review=True, shape="bug", kind="behaviour-change")
        self.fix(package)
        result = {"stage": "write", "written": ROUND, "refutation": {"verdict": "proves", "reason": "r"},
                  "measure": {"premises": [], "files": ROUND["files"], "mutations": [], "checked": [],
                              "proving_tests": ["test_guard_refuses"], "related_tests": ["tests/test_a.py"]}}
        _, rec = self.conclude_result(package, result)
        self.assertEqual((rec["size"]["size"], rec["baseline"]["scope"]), ("standard", "focused"), rec)
        self.assertFalse((package / "run-suite-branch.txt").exists())
        self.assertIn(t("deliver.warning.whole_suite_is_the_pipeline_s"), rec["warnings"])

    def test_concluded_again_without_the_workflow_s_file_it_still_knows_every_answer(self):
        package = self.round()
        self.fix(package)
        self.conclude_result(package, round_result())
        with contextlib.redirect_stdout(io.StringIO()):
            deliver.conclude(argparse.Namespace(package=str(package), result=None))
        rec = json.loads((package / "delivery.json").read_text(encoding="utf-8"))
        self.assertEqual((rec["state"], [x["outcome"] for x in rec["resolution"]["threads"]]),
                         ("delivered", ["fixed", "deferred", "needs_person", "refuted"]))

    def test_the_judge_is_a_function_of_the_record(self):
        package = self.round()
        self.fix(package)
        _, rec = self.conclude_result(package, round_result())
        profile = common.load_profile("repo-x")
        answers = {json.dumps(deliver.deliver_judge(rec, profile), sort_keys=True) for _ in range(20)}
        self.assertEqual(len(answers), 1)


class ARoundIsTakenBackToTheProposal(RoundOfAnswers):
    """The other end of a round: once it stands, the branch is pushed, each reply goes on
    its own thread, what the installation closes is closed, the reviewer's summary is
    closed, and the review is asked again — in that order, by one command, and only
    where the owner of the installation handed those acts over."""

    CLOSES = ["fixed", "refuted", "deferred"]

    def setUp(self):
        super().setUp()
        self.installation(delegated_answers=True, close_on=self.CLOSES)
        self.pushed = []

    def standing(self, threads=ANSWERS, reading=READ):
        package, _ = self.from_the_proposal()
        self.fix(package)
        code, rec = self.conclude_result(package, round_result(threads=threads, reading=reading))
        self.assertEqual((code, rec["state"]), (0, "delivered"), rec)
        return package

    def publish(self, package, fake=None, **over):
        import resolve
        fake = fake or FakeForge()
        args = argparse.Namespace(**{**dict(package=str(package), dry_run=False, proposal=None, follow_up=None),
                                     **over})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = resolve.publish(args, client=fake, push=lambda tree, branch: self.pushed.append(branch))
        return code, fake, out.getvalue()

    def acts(self, fake):
        return [(c[0], c[1]) for c in fake.calls]

    def test_it_pushes_replies_closes_closes_the_summary_asks_again_and_reads_back_in_that_order(self):
        package = self.standing()
        code, fake, out = self.publish(package, follow_up=["T2=https://tracker.invalid/items/9"])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.pushed, [self.BRANCH])
        self.assertEqual(self.acts(fake), [
            ("reply", "disc-T1"), ("close", "disc-T1"),
            ("reply", "disc-T2"), ("close", "disc-T2"),
            ("reply", "disc-T3"),                                   # a person's: never closed
            ("reply", "disc-T4"), ("close", "disc-T4"),
            ("close", "disc-S1"),                                   # the summary, with no reply
            ("rerequest", "7"), ("state", "7")])
        bodies = {c[1]: c[2] for c in fake.calls if c[0] == "reply"}
        head = self.head(package)
        self.assertEqual(bodies["disc-T1"], "The guard now refuses ten; test_guard_refuses pins it.\n\n"
                         + t("resolve.reply.commit", sha=head[:10]))
        self.assertEqual(bodies["disc-T2"], "Left out of this round, as you said.\n\n"
                         + t("resolve.reply.follow_up", link="https://tracker.invalid/items/9"))
        self.assertNotIn(head[:10], bodies["disc-T4"], "a refutation cites no commit")

    def test_what_is_read_back_says_what_stays_open_and_why(self):
        package = self.standing()
        _, _, out = self.publish(package, follow_up=["T2=https://tracker.invalid/items/9"])
        for line in (t("resolve.stays_open", thread="T3", why=t("resolve.open.needs_person")),
                     t("resolve.state.merge", status="mergeable", pipeline="running"),
                     t("resolve.state.reviewer", reviewer="the-reviewer", state="UNREVIEWED"),
                     t("resolve.state.open", n=2), "T3: " + t("resolve.open.needs_person"),
                     t("resolve.open.not_of_this_round")):
            self.assertIn(line, out)

    def test_a_deferred_thread_is_answered_and_left_open_until_its_item_has_a_link(self):
        package = self.standing()
        code, fake, out = self.publish(package)
        self.assertEqual(code, 0, out)
        self.assertIn(("reply", "disc-T2"), self.acts(fake))
        self.assertNotIn(("close", "disc-T2"), self.acts(fake))
        self.assertIn(t("resolve.stays_open", thread="T2", why=t("resolve.open.no_follow_up", thread="T2")), out)
        # the item is opened, and the same command goes on: it closes, and replies to nobody twice
        code, again, _ = self.publish(package, follow_up=["T2=https://tracker.invalid/items/9"])
        self.assertEqual(self.acts(again), [("close", "disc-T2"), ("state", "7")])
        self.assertEqual(self.pushed, [self.BRANCH], "pushed once")

    def test_an_installation_that_closes_only_what_a_commit_answers_leaves_the_rest_to_the_reviewer(self):
        self.installation(close_on=["fixed"])
        package = self.standing()
        _, fake, out = self.publish(package)
        self.assertEqual([c for c in self.acts(fake) if c[0] == "close"], [("close", "disc-T1"), ("close", "disc-S1")])
        self.assertIn(t("resolve.stays_open", thread="T4",
                        why=t("resolve.open.not_closed_here", outcome="refuted")), out)

    def test_a_point_set_aside_and_written_says_so_in_its_reply(self):
        package = self.standing(threads=answered(T2=SIBLING), reading=READ_SIBLING)
        _, fake, _ = self.publish(package)
        body = next(c[2] for c in fake.calls if c[:2] == ("reply", "disc-T2"))
        self.assertIn(t("resolve.reply.set_aside_written", where="src/a.py:2"), body)
        self.assertIn(t("resolve.reply.commit", sha=self.head(package)[:10]), body)
        self.assertIn(("close", "disc-T2"), self.acts(fake), "fixed, so it closes without an item")

    def test_it_stops_at_the_first_error_says_what_was_done_and_goes_on_from_there(self):
        package = self.standing()
        code, fake, out = self.publish(package, FakeForge(fail_on=("reply", "disc-T3")),
                                       follow_up=["T2=https://tracker.invalid/items/9"])
        self.assertEqual(code, 1)
        self.assertEqual(self.acts(fake), [("reply", "disc-T1"), ("close", "disc-T1"),
                                           ("reply", "disc-T2"), ("close", "disc-T2")])
        self.assertIn(t("resolve.stopped", reason="the forge refused (HTTP 403)"), out)
        self.assertIn(t("resolve.stopped_done", n=5), out, "the push and four acts")
        self.assertNotIn(t("resolve.state.title"), out)
        code, again, _ = self.publish(package)
        self.assertEqual(code, 0)
        self.assertEqual(self.acts(again), [("reply", "disc-T3"), ("reply", "disc-T4"), ("close", "disc-T4"),
                                            ("close", "disc-S1"), ("rerequest", "7"), ("state", "7")])
        self.assertEqual(self.pushed, [self.BRANCH])

    def test_the_dry_run_prints_every_act_with_its_text_and_calls_nothing(self):
        self.installation(delegated_answers=False)        # reading what would be done asks no leave
        package = self.standing()
        code, fake, out = self.publish(package, dry_run=True)
        self.assertEqual((code, fake.calls, self.pushed), (0, [], []))
        for line in (t("resolve.dry.push", branch=self.BRANCH, sha=self.head(package)[:10]),
                     t("resolve.dry.reply", thread="T1", outcome="fixed") + " · " + t("resolve.dry.close"),
                     "│ The guard now refuses ten; test_guard_refuses pins it.",
                     t("resolve.dry.close_summary", summary="S1"), t("resolve.dry.rerequest"),
                     t("resolve.dry.nothing_done")):
            self.assertIn(line, out)
        self.assertFalse((package / "published.json").exists())

    def refused(self, package, reason, **over):
        import resolve
        args = argparse.Namespace(**{**dict(package=str(package), dry_run=False, proposal=None, follow_up=None),
                                     **over})
        fake = FakeForge()
        with self.assertRaises(common.UsageError) as stop, contextlib.redirect_stdout(io.StringIO()):
            resolve.publish(args, client=fake, push=lambda tree, branch: self.pushed.append(branch))
        self.assertEqual(str(stop.exception), reason)
        self.assertEqual((fake.calls, self.pushed), ([], []), "refused before the first act")

    def test_without_the_owner_s_leave_nothing_is_published(self):
        self.installation(delegated_answers=False)
        package = self.standing()
        self.refused(package, t("resolve.not_delegated", package=package))

    def test_a_round_that_did_not_stand_publishes_nothing_not_even_a_dry_run(self):
        package, _ = self.from_the_proposal()
        self.fix(package)
        self.conclude_result(package, round_result(threads=answered(T2=None)))
        for dry in (False, True):
            self.refused(package, t("resolve.not_standing", state="blocked"), dry_run=dry)

    def test_work_outside_a_commit_or_a_branch_that_moved_is_not_published(self):
        package = self.standing()
        tree = self.tree_of(package)
        (tree / "src" / "a.py").write_text(SOURCE + "# after the judgement\n", encoding="utf-8")
        self.refused(package, t("resolve.tree_dirty", path=tree, n=1, files="src/a.py"))
        judged = self.head(package)
        git(tree, "commit", "-q", "-am", "a commit nobody judged")
        self.refused(package, t("resolve.head_moved", branch=self.BRANCH, judged=judged[:10],
                                found=self.head(package)[:10]))

    def test_while_a_review_runs_nothing_is_published(self):
        import review
        package = self.standing()
        review.marker().parent.mkdir(parents=True, exist_ok=True)
        review.marker().write_text("{}", encoding="utf-8")
        self.refused(package, t("resolve.run_in_progress", marker=review.marker()))

    def test_threads_written_by_hand_have_nothing_to_post_on(self):
        package = self.round()                     # from the file of the fixture: no forge reference
        self.fix(package)
        self.conclude_result(package, round_result())
        self.refused(package, t("resolve.no_proposal"))
        self.refused(package, t("resolve.no_reference", threads="T1, T2, T3, T4"), proposal="7")

    def test_a_follow_up_for_a_thread_the_round_does_not_have_is_refused(self):
        package = self.standing()
        self.refused(package, t("resolve.follow_up_unknown", pair="T9=https://x.invalid"),
                     follow_up=["T9=https://x.invalid"])

    def test_a_round_that_wrote_nothing_pushes_nothing_and_still_answers(self):
        nothing = answered(T1=dict(outcome="refuted", what="ten is refused upstream", address="src/a.py:2",
                                   test=None, siblings=[]))
        package, _ = self.from_the_proposal()
        code, rec = self.conclude_result(package, round_result(threads=nothing, written=NOTHING))
        self.assertEqual(rec["state"], "delivered", rec)
        code, fake, out = self.publish(package)
        self.assertEqual((code, self.pushed), (0, []), out)
        self.assertIn(("reply", "disc-T1"), self.acts(fake))

    def test_the_threads_are_read_to_a_file_a_round_takes_with_the_list_shown(self):
        import resolve
        out = io.StringIO()
        target = self.root / "read.json"
        args = argparse.Namespace(repo="repo-x", proposal="7", out=str(target))
        with contextlib.redirect_stdout(out):
            self.assertEqual(resolve.threads(args, client=FakeForge()), 0)
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), FORGE_THREADS)
        said = out.getvalue()
        self.assertIn(t("resolve.threads.read", n=4, proposal="MR !7", summaries=1), said)
        self.assertIn(f"  T2   src/a.py:1  [{t('resolve.threads.set_aside')}]", said)
        self.assertIn(f"[{t('resolve.threads.summary')}]", said)
        # and the file is one `prepare --threads` takes, with the references kept for the publication
        package = self.round(threads=str(target))
        self.fix(package)
        self.conclude_result(package, round_result())
        code, fake, _ = self.publish(package, proposal="7")
        self.assertEqual((code, self.acts(fake)[0]), (0, ("reply", "disc-T1")))

    def test_a_proposal_with_nothing_open_writes_no_file(self):
        import resolve
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = resolve.threads(argparse.Namespace(repo="repo-x", proposal="7", out=str(self.root / "none.json")),
                                   client=FakeForge([]))
        self.assertEqual((code, (self.root / "none.json").exists()), (0, False))
        self.assertIn(t("resolve.threads.none", proposal="MR !7"), out.getvalue())

    def test_the_push_is_a_push_of_the_judged_commit_to_the_branch_s_own_name(self):
        import resolve
        remote = self.root / "remote.git"
        git(self.root, "init", "-q", "--bare", str(remote))
        git(self.repo, "remote", "add", "origin", str(remote))
        package = self.standing()
        args = argparse.Namespace(package=str(package), dry_run=False, proposal=None, follow_up=None)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(resolve.publish(args, client=FakeForge()), 0)
        there = subprocess.run(("git", "rev-parse", f"refs/heads/{self.BRANCH}"), cwd=remote,
                               capture_output=True, text=True).stdout.strip()
        self.assertEqual(there, self.head(package))


class FakeProject(FakeForge):
    """One repository's project on a forge that is not there: its open proposals, the
    ones a link may name, and the threads of each."""

    def __init__(self, project, opened=(), others=(), threads=None, refuses=False):
        super().__init__()
        self.project, self.opened, self.others = project, list(opened), list(others)
        self.by_proposal, self.refuses = threads or {}, refuses

    def open_proposals(self):
        if self.refuses:
            import forge
            raise forge.ForgeError("the forge refused to list the open proposals (HTTP 403)")
        self._act("list")
        return [dict(p, state="open") for p in self.opened]

    def proposal(self, number):
        self._act("proposal", str(number))
        return next(dict(p) for p in self.opened + self.others if p["number"] == str(number))

    def number_of(self, link):
        prefix = f"https://forge.invalid/{self.project}/-/mr/"
        return link[len(prefix):] if link.startswith(prefix) else None

    def list_open_threads(self, proposal):
        self._act("read", str(proposal))
        return json.loads(json.dumps(self.by_proposal.get(str(proposal), [])))


def proposed(number, branch, title="a title", target="main", **kw):
    return {"number": str(number), "branch": branch, "title": title, "target": target, "draft": False,
            "url": f"https://forge.invalid/x/-/mr/{number}", "state": "open", **kw}


class TheProposalsOfAnItem(RoundOfAnswers):
    """An item often has more than one proposal — a back-end and the front that consumes
    it — and the person asking has the item, not the numbers. The listing goes from the
    item to every proposal with a review waiting, one round each."""

    def setUp(self):
        super().setUp()
        self.back = FakeProject("group/back", opened=[proposed(7, "ITEM-1-refuse-ten"), proposed(8, "other-work")],
                                threads={"7": FORGE_THREADS})
        self.front = FakeProject("group/front", opened=[proposed(31, "front", "fix: [ITEM-1] show the refusal",
                                                                 target="homolog", draft=True)])
        self.projects = {"repo-x": self.back, "repo-y": self.front}

    def listing(self, **over):
        import resolve
        args = argparse.Namespace(**{**dict(item="ITEM-1", repo=["repo-x", "repo-y"], link=None, item_file=None,
                                            out=None), **over})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = resolve.proposals(args, client_of=lambda repo: self.projects[repo])
        return code, out.getvalue()

    def test_every_open_proposal_that_carries_the_id_is_listed_with_what_waits_and_its_round(self):
        code, out = self.listing(item_file="/items/ITEM-1.md")
        self.assertEqual(code, 0)
        self.assertIn(t("resolve.proposals.title", item="ITEM-1", n=2, repos=2, waiting=1), out)
        self.assertIn("  repo-x  MR !7  ITEM-1-refuse-ten → main  — "
                      + t("resolve.proposals.waiting", n=4, set_aside=1, summaries=1), out)
        self.assertIn("      deliver.py prepare --repo repo-x --item ITEM-1 --item-file /items/ITEM-1.md "
                      "--branch ITEM-1-refuse-ten --proposal 7", out)
        self.assertIn(f"  repo-y  MR !31  front → homolog  [{t('resolve.proposals.draft')}]  — "
                      + t("resolve.proposals.nothing_open"), out)
        self.assertEqual(out.count("deliver.py prepare"), 1, "a proposal with nothing waiting has no round")
        self.assertNotIn("other-work", out, "another item's proposal")
        listed = common.dir_packages() / "proposals-of-ITEM-1.json"
        self.assertIn(t("resolve.proposals.then", n=1, path=listed), out)
        kept = json.loads(listed.read_text(encoding="utf-8"))
        self.assertEqual([(p["repo"], p["number"], p["by"], p["threads"]) for p in kept["proposals"]],
                         [("repo-x", "7", "id", 4), ("repo-y", "31", "id", 0)])

    def test_it_reads_and_only_reads(self):
        self.listing()
        self.assertEqual({c[0] for c in self.back.calls + self.front.calls}, {"list", "read"})

    def test_without_the_item_s_file_the_line_says_where_it_goes(self):
        self.assertIn("--item-file <ITEM.md> ", self.listing()[1])

    def test_a_proposal_the_item_links_to_is_the_item_s_whatever_its_branch_says(self):
        self.back.by_proposal["8"] = FORGE_THREADS[:1]
        _, out = self.listing(link=["https://forge.invalid/group/back/-/mr/8"])
        self.assertIn("  repo-x  MR !8  other-work → main  — "
                      + t("resolve.proposals.waiting", n=1, set_aside=0, summaries=0), out)
        self.assertIn(t("resolve.proposals.by_link_only", item="ITEM-1"), out)
        self.assertEqual(out.count("deliver.py prepare"), 2)
        # and the two sources disagreeing is said on the other side too: found by the id, linked by nobody
        self.assertEqual(out.count(t("resolve.proposals.not_linked")), 2)

    def test_a_proposal_found_both_ways_is_said_once_and_plainly(self):
        _, out = self.listing(link=["https://forge.invalid/group/back/-/mr/7", "https://forge.invalid/group/front/-/mr/31"])
        self.assertNotIn(t("resolve.proposals.not_linked"), out)
        self.assertNotIn(t("resolve.proposals.by_link_only", item="ITEM-1"), out)
        self.assertEqual(out.count("MR !7"), 1)

    def test_a_linked_proposal_that_is_not_open_is_said_and_left_out(self):
        self.back.others = [proposed(5, "ITEM-1-first-try", state="merged")]
        _, out = self.listing(link=["https://forge.invalid/group/back/-/mr/5"])
        self.assertIn("MR !5  ITEM-1-first-try → main  — " + t("resolve.proposals.not_open", state="merged"), out)
        self.assertNotIn("--proposal 5", out)
        self.assertNotIn(("read", "5"), self.back.calls, "its threads are nobody's to answer")

    def test_a_link_of_no_repository_read_is_said(self):
        _, out = self.listing(link=["https://elsewhere.invalid/a/b/-/mr/1"])
        self.assertIn(t("resolve.proposals.unplaced", link="https://elsewhere.invalid/a/b/-/mr/1"), out)

    def test_a_repository_the_forge_refused_is_not_read_and_never_counted_as_empty(self):
        self.front.refuses = True
        code, out = self.listing()
        self.assertEqual(code, 0)
        self.assertIn(t("resolve.proposals.unread", repo="repo-y",
                        reason="the forge refused to list the open proposals (HTTP 403)"), out)
        self.assertIn(t("resolve.proposals.title", item="ITEM-1", n=1, repos=1, waiting=1), out)

    def test_with_no_repository_read_there_is_no_listing_at_all(self):
        import forge
        self.back.refuses = self.front.refuses = True
        with self.assertRaises(forge.ForgeError) as stop:
            self.listing()
        self.assertIn("repo-x — the forge refused", str(stop.exception))

    def test_an_item_with_no_open_proposal_says_so_and_how_to_name_one(self):
        code, out = self.listing(item="ITEM-404")
        self.assertEqual(code, 0)
        self.assertIn(t("resolve.proposals.none", item="ITEM-404"), out)
        self.assertNotIn("deliver.py prepare", out)

    def test_unnamed_it_looks_in_every_repository_with_a_profile_and_a_checkout(self):
        import resolve
        (common.dir_profiles() / "ghost.yml").write_text("repo: ghost\n", encoding="utf-8")   # a profile, no checkout
        self.assertEqual(resolve.repositories_read(), ["repo-x"])
        code, out = self.listing(repo=None)
        self.assertIn(t("resolve.proposals.title", item="ITEM-1", n=1, repos=1, waiting=1), out)
        self.assertEqual(self.front.calls, [])

    def test_with_no_token_it_stops_before_asking_anything(self):
        import forge, resolve
        args = argparse.Namespace(item="ITEM-1", repo=["repo-x"], link=None, item_file=None, out=None)
        with unittest.mock.patch.dict(os.environ, {}, clear=False), self.assertRaises(forge.ForgeError) as stop:
            for name in ("GITLAB_TOKEN", "GLAB_TOKEN"):
                os.environ.pop(name, None)
            resolve.proposals(args)
        self.assertIn("forge.token_file", str(stop.exception))


TAUGHT = dict(kind="unhandled_state", scope="repository",
              rule="When a limit is compared, write the test at the limit itself before the code.")


class ARoundTeachesWhoeverWritesNext(RoundOfAnswers):
    """A reviewer naming a defect in delivered code, fixed with a test, is the strongest
    thing the method learns about its own writing. Each fixed thread leaves one lesson;
    a round that stands counts it; every writer after that reads it."""

    def ledger(self, name="repo-x"):
        path = common.dir_knowledge() / f"{name}.lessons.json"
        return json.loads(path.read_text(encoding="utf-8"))["lessons"] if path.exists() else None

    def concluded(self, threads, reading=READ, item="ITEM-1"):
        package = self.round(item=item, package=str(self.root / f"pkg-{item}"))
        self.fix(package)
        (package / "workflow-result.json").write_text(json.dumps(round_result(threads=threads, reading=reading)),
                                                      encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = deliver.conclude(argparse.Namespace(package=str(package), result=str(package / "workflow-result.json")))
        return package, code, json.loads((package / "delivery.json").read_text(encoding="utf-8")), out.getvalue()

    def round(self, **over):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(deliver.prepare(self.args(**over)), 0)
        return pathlib.Path(over.get("package") or self.root / "pkg")

    def test_a_round_that_stands_counts_the_lesson_of_each_fix_and_says_where(self):
        package, code, rec, out = self.concluded(answered(T1=dict(lesson=TAUGHT)))
        self.assertEqual((code, rec["state"]), (0, "delivered"), out)
        self.assertEqual(rec["resolution"]["threads"][0]["lesson"], dict(TAUGHT, again=None))
        (entry,) = self.ledger()
        self.assertEqual((entry["id"], entry["rule"], entry["kind"], entry["seen"]),
                         ("L1", TAUGHT["rule"], "unhandled_state", 1))
        path = common.dir_knowledge() / "repo-x.lessons.json"
        self.assertIn(t("deliver.cli.lessons_kept", new=1, again=0, path=path), out)
        self.assertEqual(json.loads((package / "lessons.json").read_text(encoding="utf-8"))["lessons"],
                         [{"id": "L1", "thread": "T1", "new": True}])

    def test_the_report_shows_what_the_writers_will_be_handed(self):
        _, _, _, out = self.concluded(answered(T1=dict(lesson=TAUGHT)))
        self.assertIn(t("deliver.report.lessons") + "\n  T1  [unhandled_state · repository] " + TAUGHT["rule"], out)
        self.assertNotIn(t("deliver.report.lessons_missing", n=1), out)

    def test_a_lesson_names_no_item_and_no_proposal_in_the_ledger(self):
        said = dict(TAUGHT, rule="As ITEM-7 showed, write the test at the limit itself.")
        self.concluded(answered(T1=dict(lesson=said)), item="ITEM-7")
        self.assertEqual(self.ledger()[0]["rule"], "As <item> showed, write the test at the limit itself.")

    def test_a_round_that_is_held_teaches_nothing_yet(self):
        _, code, rec, out = self.concluded(answered(T1=dict(lesson=TAUGHT), T2=None))
        self.assertEqual((code, rec["state"], self.ledger()), (1, "blocked", None))
        self.assertNotIn("lessons.json", out)

    def test_a_fix_that_left_no_lesson_holds_nothing_and_is_counted_in_the_report(self):
        _, code, rec, out = self.concluded(ANSWERS)
        self.assertEqual((code, rec["state"], self.ledger()), (0, "delivered", None))
        self.assertIsNone(rec["resolution"]["threads"][0]["lesson"])
        self.assertIn(t("deliver.report.lessons_missing", n=1), out)
        self.assertNotIn(t("deliver.report.lessons"), out.replace(t("deliver.report.lessons_missing", n=1), ""))

    def test_only_a_fix_teaches_and_a_shape_that_is_not_a_lesson_is_dropped(self):
        _, _, rec, _ = self.concluded(answered(T1=dict(lesson={"rule": " ", "again": None}),
                                               T4=dict(lesson=TAUGHT)))
        self.assertEqual([x["lesson"] for x in rec["resolution"]["threads"]], [None, None, None, None])
        self.assertIsNone(self.ledger())

    def test_the_next_writer_in_the_repository_is_handed_it_and_names_it_when_it_meets_it_again(self):
        self.concluded(answered(T1=dict(lesson=TAUGHT)))
        package = self.round(item="ITEM-2", package=str(self.root / "pkg-ITEM-2"))
        handed = json.loads((package / "workflow-args.json").read_text(encoding="utf-8"))["inline"]
        self.assertEqual(handed["writing-lessons.md"],
                         f"- [L1 · unhandled_state · {t('lessons.once')}] {TAUGHT['rule']}\n")
        self.fix(package)
        (package / "workflow-result.json").write_text(json.dumps(round_result(
            threads=answered(T1=dict(lesson={"again": "L1"})))), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            deliver.conclude(argparse.Namespace(package=str(package), result=str(package / "workflow-result.json")))
        self.assertIn("  T1  " + t("deliver.report.lesson_again", id="L1"), out.getvalue())
        (entry,) = self.ledger()
        self.assertEqual((entry["seen"], len(entry["deliveries"])), (2, 2), "on a second delivery: a pattern")
        third = self.round(item="ITEM-3", package=str(self.root / "pkg-ITEM-3"))
        self.assertIn(t("lessons.deliveries", n=2), json.loads(
            (third / "workflow-args.json").read_text(encoding="utf-8"))["inline"]["writing-lessons.md"])

    def test_with_no_lesson_on_file_the_writer_is_handed_none(self):
        package = self.round()
        self.assertNotIn("writing-lessons.md",
                         json.loads((package / "workflow-args.json").read_text(encoding="utf-8"))["inline"])

    def test_a_ledger_that_cannot_be_written_never_costs_the_round_its_record(self):
        with unittest.mock.patch.object(deliver, "keep_lessons", side_effect=OSError("read-only")):
            _, code, rec, out = self.concluded(answered(T1=dict(lesson=TAUGHT)))
        self.assertEqual((code, rec["state"]), (0, "delivered"))
        self.assertIn(t("review.knowledge_failed", error="read-only"), out)


class TestTheRoundOfAnswersTravelsWithThePlugin(unittest.TestCase):
    """The stage, its two agents and its door are files of the method: a round that named
    an agent the plugin does not carry would die at its first call."""

    def setUp(self):
        self.root = pathlib.Path(__file__).resolve().parent.parent.parent
        self.workflow = (self.root / "workflows" / "deliver.js").read_text(encoding="utf-8")

    def test_the_stage_runs_one_resolver_and_one_reader_and_returns_what_conclude_reads(self):
        for part in ("if (stage === 'resolve')", "run('review-resolver'", "run('resolution-reader'",
                     "return { stage, measure, written, refutation: null, resolution, reading }"):
            self.assertIn(part, self.workflow)

    def test_the_reader_is_told_which_answer_each_thread_got_and_nothing_of_why(self):
        self.assertIn("claimed.map((x) => `- ${x.id}: ${x.outcome}`", self.workflow)
        reader = self.workflow.split("async function rereadThreads", 1)[1].split("if (stage === 'resolve')", 1)[0]
        for leaked in ("x.what", "x.reply", "x.address", "x.siblings"):
            self.assertNotIn(leaked, reader)

    def test_the_door_by_the_item_exists_and_changes_nothing_of_a_round(self):
        skill = (self.root / "skills" / "resolve-by-card" / "SKILL.md").read_text(encoding="utf-8")
        for part in ("name: resolve-by-card",
                     "resolve.py proposals --item C --item-file ITEM.md",
                     "deliver.py prepare --repo R --item C --item-file ITEM.md --branch B --proposal N",
                     "Workflow({scriptPath: '<package>/workflow-resolve.js'})",
                     "resolve.py publish --package P --dry-run",
                     "One round per proposal**", "one at a time",
                     "The method calls no tracker", "NOT READ:",
                     "**even with it, only with the person's word in this conversation**",
                     "The person's word is per proposal",
                     "lessons.py list", "lessons.py retire", "a check, never a gate"):
            self.assertIn(part, skill)

    def test_whoever_writes_is_told_to_read_the_lessons_and_whoever_fixes_to_leave_one(self):
        resolver = (self.root / "agents" / "review-resolver.md").read_text(encoding="utf-8")
        for part in ("## The lesson of each fix", "**every thread you answer `fixed` leaves one `lesson`**",
                     '{"again": "L3"}', "`sibling_unreached`", "`unhandled_state`", "`method`",
                     "write the true one, never the safe one", '"lesson": {"again":'):
            self.assertIn(part, resolver)
        import lessons
        for kind in lessons.KINDS:
            self.assertIn(f"`{kind}`", resolver, "the agent and the script name the same kinds")
            self.assertIn(f"'{kind}'", self.workflow)
        for agent in ("change-writer", "incident-fixer"):
            text = (self.root / "agents" / f"{agent}.md").read_text(encoding="utf-8")
            self.assertIn("## What reviewers found here before", text)
            self.assertIn("`writing-lessons.md`", text)
        self.assertIn("inlined['writing-lessons.md']", self.workflow)
        self.assertIn("never a reason to widen it", self.workflow)
        for agent in ("change-writer", "incident-fixer", "review-resolver"):
            self.assertIn(f"run('{agent}', [\n    ...common,\n    taught,", self.workflow)
        self.assertEqual(self.workflow.count("    taught,"), 3, "whoever writes, and nobody who judges")

    def test_the_two_agents_and_the_door_exist_and_name_the_same_closed_set(self):
        resolver = (self.root / "agents" / "review-resolver.md").read_text(encoding="utf-8")
        reader = (self.root / "agents" / "resolution-reader.md").read_text(encoding="utf-8")
        skill = (self.root / "skills" / "resolve" / "SKILL.md").read_text(encoding="utf-8")
        for outcome in deliver.OUTCOMES:
            self.assertIn(f"`{outcome}`", resolver)
            self.assertIn(f"`{outcome}`", skill)
            self.assertIn(f"'{outcome}'", self.workflow)
        self.assertIn("name: review-resolver", resolver)
        self.assertIn("tools: Read, Grep, Glob\n", reader, "who reads the answers cannot rewrite them")
        self.assertIn("--proposal N", skill)
        self.assertIn("--threads FILE", skill)
        self.assertIn("resolve.py publish --package P --dry-run", skill)

    def test_the_resolver_may_not_commit_push_or_post(self):
        resolver = (self.root / "agents" / "review-resolver.md").read_text(encoding="utf-8")
        for never in ("`git push`", "`git commit`", "anything that posts to a forge or a tracker"):
            self.assertIn(never, resolver)
        self.assertIn("Post nothing and push nothing", self.workflow)

    def test_the_skill_says_whose_word_publishes_with_these_letters(self):
        skill = (self.root / "skills" / "resolve" / "SKILL.md").read_text(encoding="utf-8")
        for said in ("**with the person's word in this conversation**",
                     "only with the person's word in this conversation",
                     "`forge.delegated_answers: true`", "publish without the person's word — delegated or not"):
            self.assertIn(said, skill)

    def test_the_resolver_and_the_reader_know_the_one_ground_for_writing_what_was_set_aside(self):
        resolver = (self.root / "agents" / "review-resolver.md").read_text(encoding="utf-8")
        reader = (self.root / "agents" / "resolution-reader.md").read_text(encoding="utf-8")
        self.assertIn("`sibling_of` names that thread", resolver)
        self.assertIn("same kind of defect, on the same path of code", resolver)
        self.assertIn("`does_not_hold`", reader)
        self.assertIn("sibling_of: { type: ['string', 'null'] }", self.workflow)
        self.assertIn("sibling: { enum: ['holds', 'does_not_hold', 'uncertain', null] }", self.workflow)


class TestTheMeasureLooksOneSearchBeyondTheFilesTheItemNames(unittest.TestCase):
    """2026-12, an outside review of five deliveries: a second writer the new lock never
    reached, a caller that submitted past the guarded button, a sibling entry whose
    refusals the new one skipped — each one search away from the item's own files."""

    KINDS = ("writer", "caller", "guard")

    def setUp(self):
        root = pathlib.Path(__file__).resolve().parent.parent.parent
        self.workflow = (root / "workflows" / "deliver.js").read_text(encoding="utf-8")
        self.agents = {name: (root / "agents" / f"{name}.md").read_text(encoding="utf-8")
                       for name in ("premise-surveyor", "change-writer", "task-planner")}

    def test_the_surveyor_may_return_and_is_asked_for_writers_callers_and_guards(self):
        self.assertIn("['definition', 'switch', 'reader', 'writer', 'caller', 'guard']", self.workflow)
        self.assertIn("every OTHER `writer`", self.workflow)
        for kind in self.KINDS:
            self.assertIn(f"- `{kind}` —", self.agents["premise-surveyor"])

    def test_the_writer_answers_each_of_them_in_the_code_or_says_why_not(self):
        for kind in self.KINDS:
            self.assertIn(f"`{kind}`", self.agents["change-writer"])
        for edge in ("A new way in refuses what the old way refuses", "A lock holds only who takes it",
                     "An answer can arrive late", "Absent is not zero", "A fix goes to the siblings"):
            self.assertIn(edge, self.agents["change-writer"])

    def test_the_planner_names_what_it_decided_beyond_the_item_and_the_schema_takes_it(self):
        import jsonschema
        self.assertIn("beyond_item: {", self.workflow)
        self.assertIn('"beyond_item": [', self.agents["task-planner"])
        schema = json.loads((pathlib.Path(__file__).resolve().parent.parent.parent
                             / "schemas" / "design.schema.json").read_text(encoding="utf-8"))
        design = {"summary": "s", "tasks": [], "stories": [], "checked": [],
                  "beyond_item": [{"task": "T1", "criterion": "c", "why": "w"}]}
        jsonschema.validate(design, schema)
        jsonschema.validate({k: v for k, v in design.items() if k != "beyond_item"}, schema)
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate({**design, "beyond_item": [{"task": "T1"}]}, schema)


class TestARoundThatClosesACauseTrimsTheEarlierOnes(unittest.TestCase):
    """2026-11-18: the round that closed the cause left four earlier rounds of patches
    behind, unreached, until a person asked for the delivery to be trimmed."""

    def test_the_writer_reads_every_round_from_the_item_base(self):
        source = (pathlib.Path(__file__).resolve().parent.parent.parent
                  / "workflows" / "deliver.js").read_text(encoding="utf-8")
        self.assertIn("input.answers_review && input.item_base", source)
        self.assertIn("git diff ${input.item_base}...HEAD", source)
        self.assertIn("remove what your fix leaves with no caller and no criterion", source)


class DecisionsOnRelatedItemsTravel(Fixture):
    """2026-11-18: the design of a story put back to a person a question a sibling's
    comment had answered the day before. What was decided around the item now travels to
    every agent of the delivery, with the rule that an answered question is not asked."""

    def prepare_with(self, related):
        args = argparse.Namespace(repo="repo-x", item="ITEM-1", item_file=str(self.root / "item.md"),
                                  kind=None, branch=None, package=str(self.root / "pkg"), fix=None,
                                  shape="debt", type=None, related_file=related)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(deliver.prepare(args), 0)
        return json.loads((self.root / "pkg" / "workflow-args.json").read_text(encoding="utf-8"))

    def test_the_related_decisions_are_inline_and_kept_in_the_package(self):
        related = self.root / "related.md"
        related.write_text("ITEM-0 comment 9: shippingItemsAmount is the sum per plan\n", encoding="utf-8")
        args = self.prepare_with(str(related))
        self.assertIn("sum per plan", args["inline"]["related.md"])
        self.assertTrue((self.root / "pkg" / "related.md").exists())

    def test_without_them_nothing_is_inline(self):
        self.assertNotIn("related.md", self.prepare_with(None)["inline"])

    def test_an_empty_or_missing_file_is_refused(self):
        (self.root / "empty.md").write_text("  \n", encoding="utf-8")
        for path in (str(self.root / "empty.md"), str(self.root / "nowhere.md")):
            with self.assertRaises(deliver.UsageError):
                self.prepare_with(path)

    def test_the_workflow_says_an_answered_question_is_not_asked(self):
        source = (pathlib.Path(__file__).resolve().parent.parent.parent
                  / "workflows" / "deliver.js").read_text(encoding="utf-8")
        self.assertIn("embed('related.md'", source)
        self.assertIn("never ask it again", source)


FIXED = {"files": ["src/a.py", "tests/test_guard.py"], "skipped": [], "reused": [], "blocked": None,
         "tests_run": {"command": "python3 run_files.py tests/test_guard.py", "red_first": True, "green": True},
         "commit_message": "refuse ten at the guard", "commit": None, "lines_changed": 9}
INCIDENT = {"symptom": "ten is accepted in production",
            "root_cause": {"what": "the guard compares with > where the rule is >=", "where": "src/a.py:2",
                           "introduced_by": None},
            "fix": "compare with >= at the guard", "verify": ["accept(10) answers False"],
            "follow_ups": [{"what": "the limit is a literal", "where": "src/a.py:2"}]}
RESOLVES = {"verdict": "resolves", "reason": "ten no longer passes the comparison", "cause_read": "src/a.py:2",
            "evidence": [], "follow_ups": [{"what": "no test at eleven", "where": None}]}


def incident_result(reading=RESOLVES, incident=INCIDENT, written=FIXED):
    measure = {"premises": [], "files": written["files"], "mutations": [], "checked": [],
               "proving_tests": ["test_guard_refuses"], "related_tests": ["tests/test_a.py"]}
    return {"stage": "incident", "measure": measure, "written": written, "refutation": None,
            "incident": incident, "reading": reading}


class AnIncidentGoesStraightToItsCause(Fixture):
    """Production is failing. The first incident delivered by the method went as a hotfix
    (2026-11-26) and waited at a plan, at a whole suite that did not load on the base and
    at three review rounds. An incident is diagnosed, fixed and read in one workflow
    call, checked by the tests it touched, and stops once: for the person who ships it."""

    def setUp(self):
        super().setUp()
        (self.repo / "run_files.py").write_text(RUN_FILES, encoding="utf-8")
        (self.repo / "src" / "a.py").write_text(BUGGY, encoding="utf-8")
        git(self.repo, "add", "-A"); git(self.repo, "commit", "-q", "-m", "buggy base")
        self.profile_with(suite__files_command="python3 run_files.py {tests}")

    def fix(self, package, test_text=PROVING_TEST, source=SOURCE):
        tree = self.tree_of(package)
        (tree / "tests" / "test_guard.py").write_text(test_text, encoding="utf-8")
        (tree / "src" / "a.py").write_text(source, encoding="utf-8")

    def test_prepare_cuts_it_where_production_runs_and_hands_one_stage_with_no_gate(self):
        out = io.StringIO()
        args = argparse.Namespace(repo="repo-x", item="ITEM-1", item_file=str(self.root / "item.md"),
                                  kind=None, branch=None, package=str(self.root / "pkg"), fix=None,
                                  shape="incident", type=None)
        with contextlib.redirect_stdout(out):
            self.assertEqual(deliver.prepare(args), 0)
        package = self.root / "pkg"
        man = json.loads((package / "deliver-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual((man["shape"], man["gate"], man["plan_depth"], man["base"]["name"], man["item"]["kind"]),
                         ("incident", False, "root-cause", "main", "behaviour-change"))
        self.assertIn(f"Workflow({{scriptPath: '{package}/workflow-incident.js'}})", out.getvalue())
        self.assertNotIn("deliver.py plan", out.getvalue(), "nothing waits for a person before the write")
        self.assertIn('"stage": "incident"', (package / "workflow-incident.js").read_text(encoding="utf-8"))
        self.assertFalse((package / "workflow-measure.js").exists())

    def test_a_profile_that_names_no_production_branch_is_a_stop(self):
        self.profile_with(delivery__hotfix_base=None)
        args = argparse.Namespace(repo="repo-x", item="ITEM-1", item_file=str(self.root / "item.md"),
                                  kind=None, branch=None, package=str(self.root / "pkg"), fix=None,
                                  shape="incident", type=None)
        with self.assertRaises(common.UsageError) as stop:
            with contextlib.redirect_stdout(io.StringIO()):
                deliver.prepare(args)
        self.assertEqual(str(stop.exception), t("deliver.cli.hotfix_base_missing", shape="incident"))

    def test_it_is_delivered_by_the_tests_it_touched_with_its_cause_on_top(self):
        package = self.prepare(shape="incident")
        self.fix(package)
        code, rec = self.conclude_result(package, incident_result())
        self.assertEqual((code, rec["state"], rec["baseline"]["scope"]), (0, "delivered", "focused"), rec)
        self.assertEqual(rec["proof"]["red_on_base"]["result"], "red", "the incident is reproduced on the base")
        self.assertEqual(rec["incident"]["root_cause"]["where"], "src/a.py:2")
        self.assertEqual([f["by"] for f in rec["incident"]["follow_ups"]], ["fixer", "reader"])
        self.assertFalse((package / "run-suite-branch.txt").exists(), "the whole suite never ran")
        self.assertIn("Ran 2 of 2", (package / "run-suite-branch-focused.txt").read_text(encoding="utf-8"),
                      "the changed test file and the related one the fixer named")
        self.assertIn(t("deliver.warning.whole_suite_not_run"), rec["warnings"])
        self.assertEqual(rec["plan"], {"shape": "incident", "depth": "root-cause", "gate": False,
                                       "approved_by": None, "budget": {"max_files": 1, "max_lines": 30}})
        log = subprocess.run(("git", "log", "-1", "--format=%s"), cwd=self.tree_of(package),
                             capture_output=True, text=True).stdout.strip()
        self.assertEqual(log, "ITEM-1 - refuse ten at the guard")

    def test_the_report_opens_with_symptom_cause_fix_and_reading_and_ends_at_the_push(self):
        package = self.prepare(shape="incident")
        self.fix(package)
        self.conclude_result(package, incident_result())
        report = (package / "report.md").read_text(encoding="utf-8")
        top = report.split(t("deliver.report.proof"), 1)[0]
        for label in ("symptom", "cause", "fix", "reading"):
            self.assertIn(t(f"deliver.report.{label}"), top, label)
        self.assertIn("the guard compares with > where the rule is >= — src/a.py:2", top)
        self.assertIn("resolves — ten no longer passes the comparison", top)
        self.assertNotIn(t("deliver.report.premises"), report, "an incident has a cause, not premises")
        self.assertNotIn(t("deliver.report.sceptic"), report, "the reader stands where the sceptic would")
        self.assertIn("  accept(10) answers False", report)
        self.assertIn("  the limit is a literal — src/a.py:2 (fixer)", report)
        self.assertIn("  no test at eleven (reader)", report)
        self.assertIn("ITEM-1-prove-the-refusal-above-ten", report.rsplit(t("deliver.report.next"), 1)[1])

    def test_a_large_fix_is_still_checked_by_its_tests_and_only_warned_about_its_size(self):
        self.profile_with(delivery__small={"max_files": 1, "max_lines": 1},
                          suite__files_command="python3 run_files.py {tests}")
        package = self.prepare(shape="incident")
        self.fix(package)
        code, rec = self.conclude_result(package, incident_result())
        self.assertEqual((rec["state"], rec["size"]["size"], rec["baseline"]["scope"]),
                         ("delivered", "standard", "focused"), rec)

    def test_a_symptom_that_survives_blocks_nothing_is_committed_and_the_fixer_is_handed_the_reason(self):
        package = self.prepare(shape="incident")
        self.fix(package)
        head = self.tree_of(package)
        before = subprocess.run(("git", "rev-parse", "HEAD"), cwd=head, capture_output=True, text=True).stdout
        reading = {"verdict": "does_not_resolve", "reason": "a second entry accepts ten", "cause_read": None,
                   "evidence": [{"file": "src/a.py", "line": 4, "excerpt": "return True"}], "follow_ups": []}
        code, rec = self.conclude_result(package, incident_result(reading=reading))
        self.assertEqual((code, rec["state"], rec["owner"]), (1, "blocked", "author"))
        self.assertIn("src/a.py:4", rec["reason"])
        after = subprocess.run(("git", "rev-parse", "HEAD"), cwd=head, capture_output=True, text=True).stdout
        self.assertEqual(before, after, "a blocked tree stays as it is")
        again = json.loads((package / "workflow-args.json").read_text(encoding="utf-8"))
        self.assertIn("a second entry accepts ten", again["previous"]["reason"])
        self.assertIn('"stage": "incident"', (package / "workflow-incident.js").read_text(encoding="utf-8"))
        self.assertIn("a second entry accepts ten", (package / "workflow-incident.js").read_text(encoding="utf-8"))

    def test_an_uncertain_reading_is_in_the_report_and_holds_nothing(self):
        package = self.prepare(shape="incident")
        self.fix(package)
        reading = {"verdict": "uncertain", "reason": "could not find who else calls accept", "cause_read": None,
                   "evidence": [], "follow_ups": []}
        code, rec = self.conclude_result(package, incident_result(reading=reading))
        self.assertEqual((code, rec["state"]), (0, "delivered"), rec)
        self.assertIn("? uncertain — could not find who else calls accept",
                      (package / "report.md").read_text(encoding="utf-8"))

    def test_a_fix_with_no_address_for_its_cause_is_blocked_for_a_person(self):
        package = self.prepare(shape="incident")
        self.fix(package)
        nowhere = dict(INCIDENT, root_cause={"what": "unknown", "where": None, "introduced_by": None})
        code, rec = self.conclude_result(package, incident_result(incident=nowhere))
        self.assertEqual((rec["state"], rec["owner"], rec["reason"]),
                         ("blocked", "person", t("deliver.blocked.incident_no_root_cause")))

    def test_a_fixer_that_stopped_hands_its_diagnosis_and_nothing_runs(self):
        package = self.prepare(shape="incident")
        stopped = dict(FIXED, files=[], blocked="the limit comes from a setting outside this repository",
                       tests_run={"command": None, "red_first": None, "green": None})
        outside = dict(INCIDENT, root_cause={"what": "the setting is wrong", "where": None, "introduced_by": None})
        code, rec = self.conclude_result(package, incident_result(reading=None, incident=outside, written=stopped))
        self.assertEqual((code, rec["state"], rec["owner"]), (1, "blocked", "person"))
        self.assertIn("outside this repository", rec["reason"])
        self.assertEqual(list(package.glob("run-suite-*.txt")), [])
        self.assertIn("the setting is wrong", (package / "report.md").read_text(encoding="utf-8"),
                      "a diagnosis with no fix is still what the person reads")

    def test_a_test_that_passes_without_the_fix_reproduces_nothing_and_blocks(self):
        package = self.prepare(shape="incident")
        self.fix(package, test_text=WEAK_TEST)
        code, rec = self.conclude_result(package, incident_result())
        self.assertEqual(rec["state"], "blocked")
        self.assertIn("test_guard_refuses", rec["reason"])

    def test_concluded_again_without_the_workflow_s_file_it_still_knows_the_incident(self):
        package = self.prepare(shape="incident")
        self.fix(package)
        self.conclude_result(package, incident_result())
        with contextlib.redirect_stdout(io.StringIO()):
            deliver.conclude(argparse.Namespace(package=str(package)))
        rec = json.loads((package / "delivery.json").read_text(encoding="utf-8"))
        self.assertEqual((rec["state"], rec["incident"]["root_cause"]["where"]), ("delivered", "src/a.py:2"))

    def test_the_run_is_recorded_with_its_shape(self):
        package = self.prepare(shape="incident")
        self.fix(package)
        self.conclude_result(package, incident_result())
        runs = (self.root / "reports" / "runs.jsonl")
        if runs.exists():       # written only when the harness left transcripts to measure
            self.assertEqual(json.loads(runs.read_text(encoding="utf-8").splitlines()[-1])["shape"], "incident")

