"""The reviewer that reads a change as the person who will use the interface.

It is one more leaf, and the spine around it has to hold four things: it runs when the
class that asks whether a screen changed fired, and only then; it is handed the interface
files and nothing else; its reading of the whole reaches the report and QA; and that
reading closes no gate — what holds the approval is a finding with a basis, like anyone
else's."""
import json
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import package
import review
import triage
from common import CLASSES, EXPERIENCE_REVIEWER, PRUMO_ROOT
from i18n import t
from render import build_report
from triage import activation_plan, change_shape, effort_level, size_band, triage_classes
from validate_profile import validate

try:
    from tests.test_validate_profile import minimal_profile
    from tests.test_workflow_rounds import WorkflowCase, answer, arguments, finding
except ImportError:
    from test_validate_profile import minimal_profile
    from test_workflow_rounds import WorkflowCase, answer, arguments, finding

CAP_ALL = {"checks": {r: {"available": True} for r in
                      ("secrets", "static", "lint", "dependencies", "suite")}}
SCREENS = {"B5": {"paths": ["ui/**"], "verification": "open the screen in dev"}}


def change(files, lines=20):
    return {"files": list(files), "diff": "", "removed": [], "lines_changed": lines}


def plan_for(files, profile):
    m = change(files)
    shape = change_shape(m)
    classes = triage_classes(profile, m, CAP_ALL, shape)
    size = size_band(profile, m)
    return activation_plan(profile, m, classes, size, effort_level(shape, size, classes, m))


def agents(plan):
    return [r["agent"] for r in plan["reviewers"]]


class TestWhoIsAskedToReadAsTheUser(unittest.TestCase):
    def test_a_change_to_a_screen_buys_the_usability_reader_over_the_interface_slice(self):
        plan = plan_for(["ui/order/form.html"], minimal_profile(anchors=SCREENS))
        chosen = [r for r in plan["reviewers"] if r["agent"] == EXPERIENCE_REVIEWER]
        self.assertEqual([r["slice"] for r in chosen], ["interface"])

    def test_a_change_that_touches_no_screen_does_not_pay_for_it(self):
        plan = plan_for(["app/service.py"], minimal_profile(anchors=SCREENS))
        self.assertNotIn(EXPERIENCE_REVIEWER, agents(plan))
        self.assertIn(EXPERIENCE_REVIEWER, [s["agent"] for s in plan["skipped"]])

    def test_a_delivery_that_only_tested_a_screen_changed_no_screen(self):
        plan = plan_for(["ui/tests/form.test.js"], minimal_profile(anchors=SCREENS))
        self.assertNotIn(EXPERIENCE_REVIEWER, agents(plan))

    def test_interface_text_kept_in_a_config_format_is_still_read(self):
        plan = plan_for(["ui/messages/en.json"], minimal_profile(anchors=SCREENS))
        self.assertIn(EXPERIENCE_REVIEWER, agents(plan))

    def test_a_repository_that_never_said_where_its_interface_is_gets_no_reader(self):
        """The class is then not assessable — declared as the repository's debt — and
        the reader is skipped with a reason, never run over a guess."""
        plan = plan_for(["ui/order/form.html"], minimal_profile())
        self.assertNotIn(EXPERIENCE_REVIEWER, agents(plan))
        self.assertTrue(CLASSES["B5"]["anchor_required"])

    def test_the_reader_is_an_agent_the_method_ships_and_the_agnosticism_check_reads(self):
        import agnosticism_check
        text = (PRUMO_ROOT / "agents" / f"{EXPERIENCE_REVIEWER}.md").read_text(encoding="utf-8")
        self.assertIn(f"name: {EXPERIENCE_REVIEWER}", text)
        self.assertIn("  - interface-usability", text)
        self.assertTrue((PRUMO_ROOT / "skills" / "interface-usability" / "SKILL.md").is_file())
        self.assertIn(EXPERIENCE_REVIEWER, agnosticism_check.AGENTS)

    def test_the_workflow_names_the_same_reader_the_spine_does(self):
        workflow = (PRUMO_ROOT / "workflows" / "task-review.js").read_text(encoding="utf-8")
        self.assertIn(f"const EXPERIENCE_REVIEWER = '{EXPERIENCE_REVIEWER}'", workflow)

    def test_every_reviewer_of_the_table_has_its_agent_file(self):
        for r in triage.REVIEWERS:
            self.assertTrue((PRUMO_ROOT / "agents" / f"{r['agent']}.md").is_file(), r["agent"])


class TestTheInterfaceSlice(unittest.TestCase):
    FILES = ["ui/order/form.html", "ui/order/form.test.js", "ui/README.md",
             "app/service.py", "package.lock"]

    def test_it_is_the_files_under_the_anchor_without_proof_or_prose(self):
        profile = minimal_profile(anchors=SCREENS)
        self.assertEqual(package.interface_files(self.FILES, profile), ["ui/order/form.html"])

    def test_with_no_file_under_the_anchor_it_is_the_changed_code_never_empty(self):
        """The class may have fired by a content pattern. An empty slice would have the
        reader read nothing and report nothing found."""
        profile = minimal_profile(anchors={"B5": {"paths": ["screens/**"]}})
        self.assertEqual(package.interface_files(self.FILES, profile),
                         ["ui/order/form.html", "app/service.py"])

    def test_an_anchor_that_names_no_path_hands_over_the_changed_code(self):
        profile = minimal_profile(anchors={"B5": {"patterns": ["<form"]}})
        self.assertEqual(package.interface_files(["ui/a.html", "ui/a.test.js"], profile),
                         ["ui/a.html"])

    def test_every_slice_a_reviewer_is_pointed_at_is_one_the_package_writes(self):
        written = {"complete", *package.SLICES, *package.PROFILE_SLICES}
        self.assertIn("interface", written)
        used = {r["slice"] for r in triage.REVIEWERS if "slice" in r}
        self.assertLessEqual(used, written)


class TestTheProfileSaysWhatTheProjectDecided(unittest.TestCase):
    def test_the_interface_section_is_optional(self):
        self.assertEqual(validate(minimal_profile())[0], [])

    def test_a_project_states_its_audience_its_components_and_its_level(self):
        errors, _ = validate(minimal_profile(interface={
            "audience": "store attendants, on a desktop, all day",
            "components": ["ui/components/**"], "guidelines": ["docs/interface.md"],
            "accessibility": "WCAG 2.2 AA"}))
        self.assertEqual(errors, [])

    def test_a_key_the_contract_does_not_know_is_refused(self):
        errors, _ = validate(minimal_profile(interface={"palette": "blue"}))
        self.assertTrue(errors)


class TestTheWorkflowAsksForTheReadingAndHandsItOn(WorkflowCase):
    EXPERIENCE = {"journey": "an attendant closing a sale", "reading": "the form answers; the error does not",
                  "strengths": ["keeps what was typed"],
                  "on_screen": ["contrast of the disabled button on the order screen"]}
    SCRIPTS = {"scripts_manual": [{"trigger": "B5"}]}

    def args(self):
        a = arguments(reviewers=("scope-coherence-reviewer", EXPERIENCE_REVIEWER))
        a["classes"] = [{"id": "B5", "section": "B", "state": "fired"}]
        return a

    def test_the_reading_comes_back_under_its_own_key_naming_who_read(self):
        result = self.run_workflow(self.args(), {
            EXPERIENCE_REVIEWER: {**answer(finding()), "experience": self.EXPERIENCE},
            "prumo:manual-verification-planner": self.SCRIPTS})
        self.assertEqual(result["experience"]["journey"], "an attendant closing a sale")
        self.assertEqual(result["experience"]["reviewer"], EXPERIENCE_REVIEWER)
        self.assertEqual(list(self.by_id(result)), ["UX-1"])

    def test_what_only_the_screen_settles_goes_into_the_manual_plan(self):
        self.run_workflow(self.args(), {
            EXPERIENCE_REVIEWER: {**answer(), "experience": self.EXPERIENCE},
            "prumo:manual-verification-planner": self.SCRIPTS})
        self.assertIn("contrast of the disabled button on the order screen",
                      self.prompts["prumo:manual-verification-planner"])

    def test_a_review_with_no_such_reader_returns_no_reading(self):
        result = self.run_workflow(arguments(), {})
        self.assertNotIn("experience", result)

    def test_a_reader_that_did_not_return_leaves_no_reading_and_is_named_silent(self):
        result = self.run_workflow(self.args(), {"prumo:manual-verification-planner": self.SCRIPTS})
        self.assertNotIn("experience", result)
        self.assertIn(EXPERIENCE_REVIEWER, result["coverage"]["slices_unread"])


class TestTheSpineKeepsTheReading(unittest.TestCase):
    def test_it_lands_in_the_package_stamped_with_the_round_that_read_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            pkg = pathlib.Path(tmp)
            (pkg / "manifest.json").write_text(json.dumps({"round": {"n": 2}}), encoding="utf-8")
            review.absorb_workflow_result(pkg, {"findings": [], "experience": {"journey": "j"}})
            kept = json.loads((pkg / review.EXPERIENCE_FILE).read_text(encoding="utf-8"))
        self.assertEqual(kept, {"journey": "j", "round": 2})

    def test_a_later_round_carries_it(self):
        import delta
        self.assertIn(review.EXPERIENCE_FILE, delta.CARRIED)


class TestTheReportGivesTheReadingItsPlace(unittest.TestCase):
    MANIFEST = {"repo": "repo-x", "origin": "refs/merge-requests/1/head",
                "merge_base": "8c75e543bed3549a", "head_sha": "12ebb32366c0b30b",
                "item": {"id": "12345"}, "base": {"ref": "origin/main",
                "sha": "8c75e543bed3549a", "source": "profile"}}
    PLAN = {"reviewers": [{"agent": EXPERIENCE_REVIEWER, "slice": "interface",
                           "model": "m", "max_turns": None}], "skipped": []}
    EXPERIENCE = {"journey": "an attendant closing a sale",
                  "reading": "the form answers; the error does not",
                  "strengths": ["keeps what was typed"],
                  "on_screen": ["contrast of the disabled button"], "round": 1}

    def setUp(self):
        self.dirs = []

    def tearDown(self):
        for d in self.dirs:
            shutil.rmtree(d, ignore_errors=True)

    def ux(self, id_, severity="nit", **kw):
        return {"id": id_, "reviewer": EXPERIENCE_REVIEWER, "severity": severity, "class": None,
                "claim": f"claim of {id_}", "evidence": [{"file": "ui/form.html", "line": 7}],
                "consequence": f"what the person meets in {id_}", "form": f"do this for {id_}",
                "diff_verifiable": True, "status": "unverified", "attributable": True, "rule": None}

    def report(self, held=(), **files):
        d = pathlib.Path(tempfile.mkdtemp())
        self.dirs.append(d)
        routes = [{"type": "author_fix", "origin": "delivery", "owner": "author", "items": list(held),
                   "closes_when": "fixed", "details": []}] if held else []
        base = dict(
            manifest=self.MANIFEST,
            verdict={"verdict": "INTERVENTION_REQUIRED" if held else "APPROVED", "routes": routes,
                     "gates": [{"number": 1, "name": "standards", "condition": "c",
                                "passed": not held, "items": list(held)}],
                     "summary": {"profile_coverage": "18/18", "classes_not_assessable": []}},
            classes=[], size={"lines": 40, "band": "ideal"},
            capabilities={"checks": {}, "proof_registry": {"type": "absent"},
                          "conventions": [], "warnings": []})
        base.update(files)
        for name, data in base.items():
            (d / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
        return build_report(d)

    def first_screen(self, report):
        return report.split("\n---\n")[0]

    def annex(self, report):
        return report.split("## 9e.")[1].split("## 10.")[0]

    def test_the_first_screen_says_how_the_delivery_reads_for_its_user(self):
        report = self.report(plan=self.PLAN, experience=self.EXPERIENCE, findings=[self.ux("UX-1")])
        first = self.first_screen(report)
        self.assertIn(f"## {t('report.h_experience')}", first)
        self.assertIn(t("report.experience_label_friction"), first)
        self.assertIn("the form answers; the error does not", first)

    def test_the_first_screen_shows_its_suggestions_once_each_with_what_to_do(self):
        """In a block of their own: listed with everybody else's they would take the
        eight places of the questions section, and be cut by it."""
        other = {**self.ux("COR-1"), "reviewer": "correctness-proof-reviewer"}
        many = [self.ux(f"UX-{n}") for n in range(1, 8)]
        first = self.first_screen(self.report(plan=self.PLAN, experience=self.EXPERIENCE,
                                              findings=[other, *many]))
        questions, block = first.split(f"## {t('report.h_experience')}")
        self.assertIn("claim of COR-1", questions)
        self.assertNotIn("claim of UX-1", questions)
        self.assertEqual(block.count("claim of UX-"), 5)
        self.assertIn("do this for UX-1", block)
        self.assertEqual(first.count("claim of UX-1 "), 1)

    def test_a_doubt_the_questions_section_already_asked_is_not_repeated_in_the_block(self):
        verdict_summary = {"profile_coverage": "18/18", "classes_not_assessable": [],
                           "findings_uncertain": ["UX-1"]}
        verdict = {"verdict": "APPROVED", "routes": [], "summary": verdict_summary,
                   "gates": [{"number": 1, "name": "standards", "condition": "c",
                              "passed": True, "items": []}]}
        first = self.first_screen(self.report(plan=self.PLAN, experience=self.EXPERIENCE,
                                              verdict=verdict, findings=[self.ux("UX-1")]))
        self.assertEqual(first.count("claim of UX-1"), 1)

    def test_with_no_interface_in_the_change_the_first_screen_has_no_such_heading(self):
        report = self.report(plan={"reviewers": [], "skipped": [
            {"agent": EXPERIENCE_REVIEWER, "reason": "triage did not trigger this ground"}]})
        self.assertNotIn(t("report.h_experience"), self.first_screen(report))
        self.assertIn("triage did not trigger this ground", self.annex(report))

    def test_the_label_follows_what_the_judge_held_never_the_reader_s_own_word(self):
        blocking = self.ux("UX-1", "required")
        held = self.report(held=["UX-1"], plan=self.PLAN, experience=self.EXPERIENCE,
                           findings=[blocking])
        self.assertIn(t("report.experience_label_holds"), self.first_screen(held))
        not_held = self.report(plan=self.PLAN, experience=self.EXPERIENCE, findings=[blocking])
        self.assertNotIn(t("report.experience_label_holds"), not_held)
        self.assertIn(t("report.experience_label_friction"), self.first_screen(not_held))

    def test_a_finding_raised_by_the_second_reading_says_what_it_was_filed_as(self):
        raised = {**self.ux("COR-1", "required"), "reviewer": "correctness-proof-reviewer",
                  "status": "confirmed", "consequence_kind": "behaviour", "filed_as": "fyi",
                  "defect_stated": True}
        report = self.report(held=["COR-1"], plan=self.PLAN, experience=self.EXPERIENCE,
                             findings=[raised, self.ux("UX-1")])
        self.assertEqual(report.count(t("report.severity_read_up", filed="fyi")), 1)

    def test_a_raised_finding_is_a_finding_the_schema_knows(self):
        import json, jsonschema
        schema = json.loads((pathlib.Path(__file__).resolve().parent.parent.parent
                             / "schemas" / "finding.schema.json").read_text(encoding="utf-8"))
        raised = {**self.ux("COR-1", "required"), "status": "confirmed",
                  "consequence_kind": "behaviour", "filed_as": "fyi", "defect_stated": True}
        jsonschema.validate(raised, schema)
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate({**raised, "filed_as": "required"}, schema)

    def test_a_reading_with_nothing_against_the_person_says_so(self):
        report = self.report(plan=self.PLAN, experience=self.EXPERIENCE, findings=[])
        self.assertIn(t("report.experience_label_clear"), self.first_screen(report))

    def test_every_suggestion_is_in_the_annex_with_what_to_do_however_many(self):
        """The first screen shows eight suggestions from every reviewer together; a
        reading meant to be suggestive is not cut there."""
        many = [self.ux(f"UX-{n}") for n in range(1, 13)]
        annex = self.annex(self.report(plan=self.PLAN, experience=self.EXPERIENCE, findings=many))
        for f in many:
            self.assertIn(f"claim of {f['id']}", annex)
            self.assertIn(f"do this for {f['id']}", annex)

    def test_a_refuted_suggestion_is_not_offered_again(self):
        gone = {**self.ux("UX-2"), "status": "refuted"}
        annex = self.annex(self.report(plan=self.PLAN, experience=self.EXPERIENCE,
                                       findings=[self.ux("UX-1"), gone]))
        self.assertIn("claim of UX-1", annex)
        self.assertNotIn("claim of UX-2", annex)

    def test_the_annex_carries_the_journey_the_strengths_and_what_goes_to_the_screen(self):
        annex = self.annex(self.report(plan=self.PLAN, experience=self.EXPERIENCE, findings=[]))
        for part in ("an attendant closing a sale", "keeps what was typed",
                     "contrast of the disabled button"):
            self.assertIn(part, annex)

    def test_a_reading_carried_from_an_earlier_round_says_which(self):
        manifest = {**self.MANIFEST, "round": {"n": 2, "mode": "delta", "since": "8c75e543bed3"}}
        annex = self.annex(self.report(manifest=manifest, experience=self.EXPERIENCE,
                                       plan={"reviewers": [], "skipped": []}))
        self.assertIn(t("report.experience_round", n=1), annex)

    def test_a_finding_another_reviewer_shared_with_the_reader_is_counted_once_here(self):
        shared = {**self.ux("COR-1"), "reviewer": "correctness-proof-reviewer",
                  "also_raised_by": [EXPERIENCE_REVIEWER]}
        annex = self.annex(self.report(plan=self.PLAN, experience=self.EXPERIENCE, findings=[shared]))
        self.assertEqual(annex.count("claim of COR-1"), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
