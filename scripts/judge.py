#!/usr/bin/env python3
"""The judge: a function over validated JSON. Same input, same verdict.

It reads no package, calls no model and knows no repository. Text planted in a proposal
or in an item does not move the result, because nothing here reads prose — only states,
severities and resolutions.

The verdict is two-valued, as it has always been. What changed is that INTERVENTION
REQUIRED comes out typed into routes, each with an owner and with the event that closes
it.

Usage:
    judge.py --package DIR [--output DIR]
"""
from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import (BLOCKING_SEVERITIES, WALKTHROUGH_ITEM, forge, read_json, screen_walk,
                    tracker, waiver_in_force, write_json)
from i18n import t

APPROVED = "APPROVED"
INTERVENTION = "INTERVENTION_REQUIRED"


def _words() -> dict:
    """Both forms of every vocabulary word, on every message. English wants the bare
    `MR`; a language with grammatical gender wants `a MR` — and only the catalogue knows
    which of the two its own sentence needs. Sending one form alone is how a report ends
    up saying "the a MR"."""
    return {"proposal": forge().proposal,
            "proposal_with_article": forge().with_article(),
            "item": tracker().item,
            "item_with_article": tracker().with_article()}


# Every route has an owner and a closing event. That is what turns a verdict into an
# actionable request instead of a label. Both texts are catalogue keys named after the
# route itself — `verdict.routes.<route>` and `verdict.closes.<route>`.
SUITE_ROUTE = {
    "red_attributable":     "author_fix",
    # A red the delivery did not cause is not the author's debt: it is the repository's,
    # and it enters the report through the summary, not through the verdict. Decided on
    # 2026-10-29, over a repository whose base carries credential reds: they travel with
    # the base branch and would make every APPROVED impossible there. Which repository
    # that is, the profile says — this file does not know, and must not.
    "red_not_attributable": None,
    # Nothing executed at all: no red is attributable because no test ran. A repository
    # where the suite cannot run proves nothing about any delivery, so this one holds the
    # proposal even though the delivery did not cause it. A suite that runs in parts —
    # one selection at a time, the default invocation aborting on stale configuration —
    # is NOT this: that is `red_not_attributable` plus a note. Decided on 2026-11-04.
    "broken":               "author_fix",
    "not_run":           "manual_check",
    "green":                   None,
}

# The suite states that hold a proposal. Everything else about the suite is an
# annotation: it is named in the report, with an owner when it has one, and the verdict
# goes on being decided by whether the item's ask was delivered.
SUITE_BLOCKING = {"red_attributable", "broken"}

# --- THE RULE -----------------------------------------------------------------------
#
#   APPROVED  ⟺  1. the code follows the project's standards and good practice
#                2. it does not break a business rule
#                3. it covers what the item asked for, with the necessary evidence
#                4. what only QA can verify is handed to QA, with a script
#                5. and the four above were actually MEASURED
#
# Any gate that fails is INTERVENTION REQUIRED.
#
# Gate 4 read "no manual verification is left to do" until 2026-11-19. Decided then: the
# review judges the item's scope and the code that delivers it; what only running the
# delivered system can show — a §B class, a criterion that needs an environment, a
# journey against a vendor — is the NEXT stage, QA, which comes after an APPROVED and
# before the proposal. Charging it here made a review with no finding about the code come
# out INTERVENTION on every delivery that touched an integration (measured on the fifth
# review of one item), and the verdict stopped saying whether the code was ready. What the
# review still owes QA is the script it will run; gate 4 closes when there is something
# for QA and the review handed it nothing. The fifth gate exists because "not
# assessed" is not "no risk": an APPROVED over ground nobody measured is the one output
# of this method that is worth less than no review at all.
#
# Each route belongs to exactly one gate. The route is still what makes the verdict
# actionable — who does what, and what closes it. The gate is what makes THE RULE
# legible. Each gate's condition is a catalogue key: `verdict.gates.<name>`.
GATES = {
    1: "standards",
    2: "business_rules",
    3: "item_covered",
    4: "qa_handed",
    5: "measured",
}

ROUTE_GATE = {
    "author_fix":         1,
    "confirm_finding":    1,
    "human_decision":     2,
    "manual_check":       4,
    "missing_profile":    5,
    "missing_capability": 5,
    "review_incomplete":  5,
    "screen_walkthrough": 5,
}

# --- WHOSE DEBT IT IS ----------------------------------------------------------------
#
# The review judges ONE question: is what the item asked for delivered in this proposal?
# Something pending that the delivery did not cause — a profile nobody confirmed, a
# class with no anchor, a tool this environment lacks — is the PROJECT's debt. It is
# declared, never deleted, but it closes no gate and becomes no INTERVENTION: otherwise a
# repository whose profile nobody finished would never approve any delivery at all, and
# the verdict would stop telling a good delivery from a bad one.
#
# It is the same principle that already governs `attributable` on a finding and
# `vermelha_nao_atribuivel` on the suite, now applied to the route. Decided 2026-11-03.
#
# What remains the DELIVERY's debt, and goes on blocking:
#   * an attributable, blocking, CONFIRMED finding          (gate 1)
#   * such a finding on a §A class — a person's decision    (gate 2)
#   * a criterion of the item unmet, or with no record      (gate 3)
#   * mandatory reading empty — with no item there is       (gate 5)
#     nothing to judge
ORIGIN_DELIVERY = "delivery"
ORIGIN_PROJECT = "project"
# What only QA can verify: declared beside the verdict, outside it, as the input of the
# stage that follows an APPROVED. Decided on 2026-11-19 (see gate 4 above).
ORIGIN_QA = "qa"
# A criterion whose `decided_by` says only running the delivered system decides it.
DECIDED_BY_QA = "qa"

ROUTE_ORIGIN = {
    "missing_profile":    ORIGIN_PROJECT,
    "missing_capability": ORIGIN_PROJECT,
}


def about_the_record(finding: dict, package_files: set[str] | None) -> bool:
    """A finding whose every evidence entry names a file of the REVIEW PACKAGE — the
    delivery's record, the digest, the item — is about the record, not the delivery:
    nothing in the repository holds what it claims. Measured on the fourth review of one
    delivery: a claim about the record's prose, pointed at the record file. It is
    declared, never silenced, and it never closes a gate. The rule is narrow on purpose:
    on the third review the same claim had been pointed at a repository file and raised
    `required`, and this rule would not have moved it — what settles THAT is the digest
    of the runs, which gives the reviewer the measured set instead of the prose. A finding
    with NO evidence file is not this either: an absence ("no test covers X") has nothing
    to point at and keeps its weight."""
    files = [e.get("file") for e in (finding.get("evidence") or []) if isinstance(e, dict) and e.get("file")]
    if not files or not package_files:
        return False
    return all(pathlib.PurePath(f).name in package_files for f in files)


# --- A SECOND READING OF SEVERITY -------------------------------------------------------
#
# The reviewer that raises a finding also picks its severity, and severity is what closes
# gate 1. Measured on real reviews (2026-11-04, 2026-11-05, 2026-11-12): the same delivery,
# reviewed twice, went INTERVENTION and then APPROVED on the strength of one word, and the
# same branch-name observation came back `fyi` on one run and `nit` on the next. The
# verifier already reruns every blocking finding in a clean context; since 2.11.0 it also
# says what KIND of consequence it read:
#   * `behaviour`   this code does the wrong thing on a real path
#   * `proof`       a test does not prove what it claims to
#   * `record`      the claim is about what a document says — the record, the item, the
#                   digest — not about what the code does
#   * `convention`  naming, style, documentation: nothing functional
# `required` means "a real defect with a demonstrable consequence in this code" (the
# five-axis scale). A consequence of record or convention is not that, whatever the label,
# so the judge charges the finding as a nit — and never rewrites the reviewer's severity:
# the second reading is declared beside it, with the label as written. The other
# direction, a nit that should have been required, still has no second reading: the
# verifier never sees what nobody sent it, and sending everything is the axis that grows.
#   * `proof_extra` a test could pin more — an argument, a constant, one more branch —
#                   but the criterion's behaviour already has a test that goes red
#                   without it
SEVERITY_READ_DOWN = ("record", "convention", "proof_extra")

# A class the scanner itself fired, as opposed to one a path pattern matched.
MEASURED_CAUSE = "check_red"


def basis(finding: dict) -> str | None:
    """Where a blocking finding's demand comes from: a criterion of the item, a rule the
    project wrote down (quoted, and found where the quote says), or a defect — the code
    doing the wrong thing on a real path, as the verifier read it. `None` is a demand
    nobody stated: it is shown, and it holds nothing. A finding from before the `rule`
    field existed is judged as it was then."""
    if "rule" not in finding:
        return "legacy"
    if finding.get("criterion"):
        return "criterion"
    rule = finding.get("rule") or {}
    if rule.get("file") and rule.get("quote") and rule.get("verified") is not False:
        return "rule"
    if finding.get("consequence_kind") == "behaviour":
        return "defect"
    return None


def read_down(finding: dict) -> bool:
    """True when a blocking label stands on a consequence the verifier read as record or
    convention. A refuted finding is gone already and is not read twice."""
    return (finding.get("severity") in BLOCKING_SEVERITIES
            and finding.get("consequence_kind") in SEVERITY_READ_DOWN
            and finding.get("status") != "refuted")


def judge_delivery(profile: dict, classes: list[dict], findings: list[dict],
                   criteria: list[dict], evidence: dict, scope: dict,
                   resolutions: list[dict], today: str | None = None,
                   package_files: set[str] | None = None,
                   qa_scripts: int | None = None,
                   walkthrough: dict | None = None) -> dict:
    """Verdict and routes. Deterministic: it reads no package, and depends on no clock
    beyond the `today` it is handed, which only serves to measure whether a waiver has
    expired. The catalogue and the installation's vocabulary are read for the WORDS of a
    route; they never move the decision."""
    routes: list[dict] = []

    resolved = {r["item"] for r in (resolutions or [])
                if r.get("type") != "waiver" or waiver_in_force(r.get("waiver"), today)}

    by_gate: dict[int, list[str]] = {n: [] for n in GATES}
    project_pending: list[str] = []
    qa_pending: list[str] = []

    def route(kind: str, items: list[str], detail: dict | None = None,
              gate: int | None = None, origin: str | None = None):
        """Accumulates into the route of that kind, never opens a second one. A person
        reads a single block.

        `gate` is which of the five conditions of THE RULE this item closes. Two routes
        serve more than one gate — `author_fix` takes both a finding (gate 1) and an
        unmet criterion (gate 3) — so the gate is declared by the caller, not deduced
        from the kind of route.

        `origin` says whose debt it is. `project` is declared and closes no gate; one
        kind of route serves every origin — `manual_check` takes an unrecorded criterion
        (delivery), a suite the profile cannot run (project) and a §B class (qa) — so the
        origin is also declared by the caller whenever it departs from the kind's default.
        """
        items = [i for i in items if i not in resolved]
        if not items:
            return
        origin = origin or ROUTE_ORIGIN.get(kind, ORIGIN_DELIVERY)
        if origin == ORIGIN_DELIVERY:
            by_gate[gate if gate is not None else ROUTE_GATE[kind]] += items
        elif origin == ORIGIN_QA:
            qa_pending.extend(items)
        else:
            project_pending.extend(items)
        existing = next((r for r in routes
                         if r["type"] == kind and r["origin"] == origin), None)
        if existing is None:
            existing = {"type": kind, "origin": origin, "items": [],
                        "owner": t(f"verdict.routes.{kind}", **_words()),
                        "closes_when": t(f"verdict.closes.{kind}", **_words()),
                        "details": []}
            routes.append(existing)
        existing["items"] = sorted(set(existing["items"]) | set(items))
        if detail and detail.get("detail"):
            existing["details"].append(detail["detail"])

    # --- the profile. Draft or absent does not stop the review; it stops APPROVING.
    if (profile.get("status") or "absent") != "confirmed":
        route("missing_profile", [profile.get("profile", t("verdict.unknown_repo"))],
              {"detail": t("verdict.detail_profile",
                           status=profile.get("status") or "absent", **_words())})

    live = lambda c: (not c.get("not_applicable")
                      and not waiver_in_force(c.get("waiver"), today))

    # A §A class the triage fired is a QUESTION for the reviewer of that ground, not a
    # verdict: a path pattern matching says the change touched the surface, never that it
    # went beyond what the item asked. It holds only when a tool measured it.
    route("human_decision",
          [c["id"] for c in classes
           if c["section"] == "A" and c["state"] == "fired" and live(c)
           and c.get("cause") == MEASURED_CAUSE])
    route("manual_check",
          [c["id"] for c in classes
           if c["section"] == "B" and c["state"] == "fired" and live(c)],
          origin=ORIGIN_QA)
    route("missing_capability",
          [c["id"] for c in classes if c["state"] == "not_assessable" and live(c)])

    # --- findings. A refuted one disappears; an uncertain one goes to a person, not to
    #     the author; and a finding the change did not cause is not the debt of whoever
    #     wrote this proposal.
    labelled = lambda f: (f.get("severity") in BLOCKING_SEVERITIES and not read_down(f)
                          and f.get("status") != "refuted")
    without_basis = [f["id"] for f in findings if labelled(f) and basis(f) is None]
    already_reviewed = [f["id"] for f in findings if labelled(f) and f.get("already_reviewed")]
    severe = lambda f: (labelled(f) and basis(f) is not None
                        and not f.get("already_reviewed"))
    on_record = [f["id"] for f in findings if severe(f) and about_the_record(f, package_files)]
    blocks = lambda f: severe(f) and f.get("attributable", True) and f["id"] not in on_record
    # Only what was read twice and stood holds a proposal. A doubt is a question for a
    # person, shown beside the verdict; it never closes a gate.
    confirmed = lambda f: blocks(f) and f.get("status") == "confirmed"
    uncertain = [f["id"] for f in findings if blocks(f) and f.get("status") == "uncertain"]
    section_a = lambda f: str(f.get("class") or "").startswith("A")
    # A finding about an acceptance criterion of the item is charged where the item is
    # charged — gate 3 — not at "standards and good practice".
    about_criterion = lambda f: bool(f.get("criterion"))
    route("human_decision",
          [f["id"] for f in findings if confirmed(f) and section_a(f)
           and f.get("class") not in resolved])
    route("author_fix",
          [f["id"] for f in findings if confirmed(f) and not section_a(f)
           and not about_criterion(f)])
    route("author_fix",
          [f["id"] for f in findings if confirmed(f) and not section_a(f)
           and about_criterion(f)],
          {"detail": t("verdict.detail_finding_on_criterion", **_words())}, gate=3)
    # A finding about a consumer the item does not name says HOW it closes: that consumer
    # back to the base. Eleven reviews of one item (2026-11-18) adapted a shared route to
    # each finding in turn, and each adaptation opened the next.
    beyond = sorted(f["id"] for f in findings if confirmed(f) and f.get("beyond_item")
                    and f["id"] not in resolved)
    if beyond:
        for r in routes:
            if r["type"] == "author_fix" and set(beyond) & set(r["items"]):
                r["details"].append(t("verdict.detail_beyond_item",
                                      ids=", ".join(i for i in beyond if i in r["items"]), **_words()))
    non_attributable = [f["id"] for f in findings
                        if severe(f) and not f.get("attributable", True)]

    # --- criteria of the item
    route("author_fix", [c["id"] for c in criteria if c.get("state") == "not_met"],
          {"detail": t("verdict.detail_criterion_unmet", **_words())}, gate=3)
    # A criterion the SUITE decides is decided by the suite's state, never by the
    # absence of a human record: charging it again at gate 3 would make every repository
    # with a red base, or with no runner in this environment, unapprovable — which is the
    # double charge the suite rule already refuses. It is the criterion's own `decided_by`
    # that says so, because only whoever read the item knows what the criterion asks of.
    suite_blocks = evidence.get("suite") in SUITE_BLOCKING
    unrecorded = [c for c in criteria
                  if c.get("state") == "not_verifiable" and not c.get("record")
                  and not (c.get("decided_by") == "suite" and not suite_blocks)]
    # A criterion only the running system decides is QA's, not a hole in this review: the
    # reviewer that read it says so with `decided_by: qa`. Every other unrecorded
    # criterion is still the item not shown covered.
    route("manual_check",
          [c["id"] for c in unrecorded if c.get("decided_by") != DECIDED_BY_QA],
          {"detail": t("verdict.detail_criterion_unrecorded", **_words())}, gate=3)
    route("manual_check",
          [c["id"] for c in unrecorded if c.get("decided_by") == DECIDED_BY_QA],
          {"detail": t("verdict.detail_criterion_for_qa", **_words())}, origin=ORIGIN_QA)

    # --- what the delivery proves about itself
    #
    # Delivered behaviour that no test covers holds the proposal: the proof is part of
    # what the item asked for, not a favour. The one exception is an item whose whole
    # subject IS the proof — a coverage or technical-debt item, which delivers tests over
    # code that was already there and would otherwise be charged for the absence it was
    # opened to fix. Whoever read the item says which case it is. Decided on 2026-11-04.
    if evidence.get("delivery_untested") and not evidence.get("item_is_coverage_debt"):
        route("author_fix", ["delivery_untested"],
              {"detail": t("verdict.detail_delivery_untested", **_words())}, gate=3)

    # --- mechanical evidence
    destination = SUITE_ROUTE.get(evidence.get("suite"))
    if destination:
        # A suite red BY FAULT of the delivery is the delivery's debt. A suite this
        # environment did not know how to run is the project's: the delivery did not
        # cause the missing tool. The criterion of the item that depends on it is still
        # charged at gate 3 — what disappears is the double charge, not the charge.
        suite_origin = ORIGIN_DELIVERY if suite_blocks else ORIGIN_PROJECT
        route(destination, ["suite"],
              {"detail": t("verdict.detail_suite", value=evidence["suite"], **_words())},
              gate=3 if suite_blocks else None, origin=suite_origin)
    # Being BEHIND the base and CONFLICTING with it are different facts, and only the
    # second one holds the proposal. A branch a few commits behind that merges cleanly was
    # measured against code identical to what it will meet; one that conflicts was not, and
    # nobody can say what the review proved. Decided on 2026-11-04: staleness is an
    # annotation in the summary, a conflict is gate 1.
    if evidence.get("conflicts") is True:
        route("author_fix", ["conflict"],
              {"detail": t("verdict.detail_conflict",
                           files=", ".join(evidence.get("conflicted_files") or []) or "—",
                           **_words())}, gate=1)
    if evidence.get("mandatory_reading_empty"):
        route("manual_check", ["mandatory_reading"],
              {"detail": t("verdict.detail_mandatory_reading", **_words())}, gate=5)

    # A reviewer the triage ACTIVATED and that never answered leaves a slice nobody
    # read. Whose debt is it? Not the delivery's — the author did not break the agent —
    # and not the repository's. It is the REVIEW's own, and it closes gate 5 anyway,
    # for the same reason empty mandatory reading does: whose fault it was does not
    # change that there is nothing to judge with. "Approve on its own when it could not
    # assess" is the one thing this method never does, and until 2026-11-04 it did
    # exactly that whenever an agent ran out of turns — silently, because a reviewer
    # that returns nothing is indistinguishable from a reviewer that found nothing.
    if evidence.get("reviewers_without_return"):
        route("review_incomplete",
              sorted(evidence.get("slices_unread") or ["review"]),
              {"detail": t("verdict.detail_review_incomplete",
                           n=evidence["reviewers_without_return"], **_words())}, gate=5)

    route("author_fix", list(scope.get("out_of_scope_touched") or []),
          {"detail": t("verdict.detail_out_of_scope", **_words())}, gate=3)

    # What the review owes QA. `None` is a caller that does not know (a replay of an old
    # package): it charges nothing rather than invent an absence.
    if qa_pending and qa_scripts == 0:
        route("review_incomplete", ["qa_script"],
              {"detail": t("verdict.detail_qa_without_script",
                           items=", ".join(sorted(set(qa_pending))), **_words())}, gate=4)

    # A delivery that changed a screen is approved by somebody who has seen that screen.
    # The usability reader writes the walk; a person takes it, on the running interface,
    # and says so — or waives it for this delivery, with a reason. Until one of the two
    # is on record the approval waits: an APPROVED signed by whoever never opened what
    # changed carries a name and no knowledge. Decided on 2026-12-08. It is charged at
    # gate 5 because it is the part of the measuring only a person on the screen does.
    # `None` is a caller that does not know (an old package): it charges nothing.
    walk = walkthrough or {}
    if walk.get("steps") and walk.get("asked") and not walk.get("record"):
        route("screen_walkthrough", [WALKTHROUGH_ITEM],
              {"detail": t("verdict.detail_screen_walkthrough", n=len(walk["steps"]),
                           **_words())}, gate=5)

    gates = [{"number": n, "name": GATES[n],
              "condition": t(f"verdict.gates.{GATES[n]}", **_words()),
              "passed": not by_gate[n], "items": sorted(set(by_gate[n]))}
             for n in sorted(GATES)]

    # Only the DELIVERY's debt decides the verdict. The project's is declared and goes to
    # whoever maintains the repository, without holding a proposal that delivered what
    # the item asked for.
    delivery_routes = [r for r in routes if r["origin"] == ORIGIN_DELIVERY]

    return {
        "verdict": INTERVENTION if delivery_routes else APPROVED,
        # THE RULE, legible before any route: five gates, and all of them must pass.
        "gates": gates,
        "routes": routes,
        "summary": {
            "repo_baseline": (
                evidence.get("suite_reason") or "")
                if evidence.get("suite") == "red_not_attributable" else None,
            # Measured and declared, charged to nobody: the branch is behind, and the
            # merge either resolves, does not, or could not be measured here.
            "stale_base": (
                t("verdict.stale_base",
                  n=evidence.get("commits_behind_base") or 0,
                  merge=(t("verdict.stale_conflicts") if evidence.get("conflicts") is True
                         else t("verdict.stale_clean") if evidence.get("conflicts") is False
                         else t("verdict.stale_unmeasured",
                                reason=evidence.get("conflicts_reason") or "")))
                if evidence.get("behind_base") else None),
            "classes_fired": [c["id"] for c in classes if c["state"] == "fired"],
            # A class the triage's anchors did not see, that a standing finding names:
            # declared beside the class, so the report never says "nothing matched" on
            # one line and "class A8" three sections later. The finding's gate is the
            # finding's; a reviewer's label does not fire a class the anchors did not.
            "classes_named_by_findings": {
                c["id"]: sorted(f["id"] for f in findings
                                if f.get("class") == c["id"] and f.get("status") != "refuted")
                for c in classes if c["state"] == "did_not_fire"
                and any(f.get("class") == c["id"] and f.get("status") != "refuted" for f in findings)},
            "classes_did_not_fire": [c["id"] for c in classes if c["state"] == "did_not_fire"],
            "classes_not_assessable": [c["id"] for c in classes if c["state"] == "not_assessable"],
            # What THIS review assessed, over 18. The preflight prints a different figure
            # under the same word — how many classes the PROFILE anchors — and the two
            # were read as a contradiction (16/18 against 18/18 on one delivery). This
            # one is named `assessed`; the profile's is `anchors`, and the report prints
            # both with their names.
            "profile_coverage": f"{len([c for c in classes if c['state'] != 'not_assessable'])}/18",
            "classes_assessed": f"{len([c for c in classes if c['state'] != 'not_assessable'])}/18",
            "blocking_findings": len([f for f in findings if confirmed(f)]),
            # Shown, never charged: a doubt the verifier could not settle, a demand
            # nobody stated, and a finding on code an earlier round already read.
            "findings_uncertain": uncertain,
            "findings_without_basis": without_basis,
            "findings_already_reviewed": already_reviewed,
            "findings_about_the_record": on_record,
            "findings_severity_read_down": [
                {"id": f["id"], "severity": f["severity"], "consequence_kind": f["consequence_kind"]}
                for f in findings if read_down(f)],
            "refuted_findings": len([f for f in findings if f.get("status") == "refuted"]),
            "non_attributable_findings": non_attributable,
            # Declared, never deleted: what this environment could not measure is still
            # said, it just is not charged to whoever wrote the delivery.
            "project_pending": sorted(set(project_pending)),
            # Outside the verdict too, but not debt: the input of QA, the stage after an
            # APPROVED, with the manual script the review wrote for each.
            "qa_pending": sorted(set(qa_pending)),
        },
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--package", required=True)
    p.add_argument("--output")
    args = p.parse_args()

    package = pathlib.Path(args.package)
    output = pathlib.Path(args.output or package)
    optional = lambda name, empty: (read_json(package / name)
                                    if (package / name).exists() else empty)

    from common import load_profile
    verdict = judge_delivery(
        profile=load_profile(read_json(package / "manifest.json")["repo"]),
        classes=read_json(package / "classes.json"),
        findings=optional("findings.json", []),
        criteria=optional("criteria.json", []),
        evidence=optional("evidence.json", {}),
        scope=optional("scope.json", {}),
        resolutions=optional("resolutions.json", []),
        package_files={p.name for p in package.rglob("*") if p.is_file()},
        qa_scripts=len(optional("scripts_manual.json", [])),
        walkthrough=screen_walk(package),
    )
    write_json(output / "verdict.json", verdict)
    print(verdict["verdict"])
    for r in verdict["routes"]:
        if r["origin"] != ORIGIN_DELIVERY:
            continue
        print(f"  {r['type']:20} {', '.join(r['items'])}  → {r['owner']}")
    for origin, heading in ((ORIGIN_PROJECT, "verdict.project_pending"),
                            (ORIGIN_QA, "verdict.qa_pending")):
        aside = [r for r in verdict["routes"] if r["origin"] == origin]
        if aside:
            print("  " + t(heading, **_words()))
            for r in aside:
                print(f"  {r['type']:20} {', '.join(r['items'])}  → {r['owner']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
