#!/usr/bin/env python3
"""F9 — report and comments built from the judge's JSON. No model writes anything here.

Escaping `<` and `>` is done IN CODE, never by instructing a model. A marker that reaches
the HTML raw disappears from the comment and takes the formatting with it — it has
happened in production — and asking a model to be careful is not a guarantee.

Usage:
    render.py --pacote DIR [--saida DIR]
"""
from __future__ import annotations

import argparse
import html
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import (CLASSES, PRUMO_ROOT, BLOCKING_SEVERITIES, SEVERITY_ORDER, EXPERIENCE_REVIEWER, WALKTHROUGH_ITEM, screen_walk, dir_reports, load_profile, forge, tracker, report_dir_name, review_file_names,
                   today, read_json, slug, waiver_in_force)
from i18n import t
from judge import basis

VERSION = "2.0"
DIR_TEMPLATES = PRUMO_ROOT / "templates"

# The board accepts a subset of HTML. Anything not listed here is escaped.
ALLOWED_TAGS = ("p", "strong", "em", "code", "ul", "ol", "li", "span", "br", "a")

READABLE = {"APPROVED": "verdict.approved", "INTERVENTION_REQUIRED": "verdict.intervention"}

# Route type → catalogue key. The ids on the left are DATA, produced by the judge; only
# the label a person reads is translated.
ROUTE_READABLE = {
    "author_fix": "route_label.author_fix",
    "human_decision": "route_label.human_decision",
    "manual_check": "route_label.manual_check",
    "confirm_finding": "route_label.confirm_finding",
    "baseline": "route_label.baseline",
    "missing_profile": "route_label.missing_profile",
    "missing_capability": "route_label.missing_capability",
    "review_incomplete": "route_label.review_incomplete",
    "screen_walkthrough": "route_label.screen_walkthrough",
}


def class_question(class_id: str) -> str:
    """What a class ASKS, in the reader's language.

    It used to be an English literal in `common.py`, which meant a Portuguese report
    printed eighteen English questions — the same bug the catalogue exists to prevent.
    `CLASSES` keeps the structure (section, anchor, combination); the sentence a person
    reads lives in the catalogue."""
    return t(f"class_question.{class_id}")


# The template's own words — headings and labels — resolved from the catalogue, so a
# report reads in one language from its first line to its last.
REPORT_WORDS = ("h_title", "h_holds", "h_qa_short", "h_questions", "h_annex", "annex_note",
                "h_rule", "h_routes", "h_ledger1", "h_ledger2", "h_ledger3", "h_section_a",
                "h_section_b", "h_not_assessable", "h_findings", "h_observations",
                "h_project_pending", "h_qa_full", "h_experience", "h_capabilities",
                "h_reviewers", "h_verdict",
                "l_repository", "l_profile", "l_origin", "l_base", "l_commits", "l_size",
                "l_effort", "l_generated")

# Items a route or a gate can carry that are neither a class, a finding nor a criterion:
# mechanical facts the judge names in a single word. The keys on the left are DATA,
# written by the judge; only the sentence a person reads is translated.
MECHANICAL = {
    "suite": "item_meaning.suite",
    "delivery_untested": "item_meaning.delivery_untested",
    "conflict": "item_meaning.conflict",
    "mandatory_reading": "item_meaning.mandatory_reading",
    WALKTHROUGH_ITEM: "item_meaning.screen_walkthrough",
}

# A criterion's text and a finding's claim are written to be read on their own line, not
# inside a table cell. Past this many characters they are cut, because a cell that wraps
# six times hides the three other routes under it.
MEANING_CEILING = 90


def meanings_for(classes: list[dict], criteria: list[dict],
                 findings: list[dict]):
    """Resolves a route's or a gate's item to what it MEANS, in the reader's language.

    `A8`, `AC-3`, `SEC-01` are the harness talking to itself. The person reading the
    report has never seen the class catalogue, did not choose the criterion ids and
    cannot look either of them up from where they are standing — so an id on its own
    says only that something is owed, never what. This is the rule the item comment has
    followed since 2026-11-04 (`No class id travels alone`), applied to the REPORT,
    which is the artefact a reviewer actually opens.

    Returns `None` for an id nothing explains — an out-of-scope file path and a
    repository name already say what they are, and inventing a gloss for them would be
    worse than the bare string."""
    del classes  # the question comes from the catalogue, not from the triaged state
    by_criterion = {c["id"]: c.get("text") for c in criteria}
    by_finding = {f["id"]: f.get("claim") for f in findings}

    def meaning(item: str) -> str | None:
        if item in CLASSES:
            return class_question(item)
        if item in MECHANICAL:
            return t(MECHANICAL[item])
        text = by_criterion.get(item) or by_finding.get(item)
        if not text:
            return None
        text = " ".join(text.split())
        return text if len(text) <= MEANING_CEILING else text[:MEANING_CEILING - 1] + "…"

    return meaning


def named(items: list[str], meaning) -> str:
    """Every id with what it means beside it, and the bare id only when nothing explains
    it. The separator is `;` and not `,` because a question carries its own commas."""
    return "; ".join(
        f"`{i}` ({m})" if (m := meaning(i)) else f"`{i}`" for i in items)


def gate_of(verdict: dict, items: list[str]) -> str:
    """Which of the five conditions these items close, named and not just numbered.

    The judge records the gate per item, so the route does not have to carry it: a route
    serves more than one gate — `author_fix` takes a finding (gate 1) and an unmet
    criterion (gate 3) — and the number alone is one more code the reader never agreed
    to learn."""
    hit = [g for g in verdict.get("gates", [])
           if not g["passed"] and set(g["items"]) & set(items)]
    return ", ".join(f"**{g['number']}.** {t('gate_name.' + g['name'])}" for g in hit)


def vocabulary() -> dict:
    """Both forms of every vocabulary word, so each catalogue can take the one its
    language needs: English takes the bare noun, Portuguese the one carrying the article.
    A form a message does not use is harmless; a form it wants and never gets raises."""
    return {"item": tracker().item, "item_with_article": tracker().with_article(),
            "proposal": forge().proposal, "proposal_with_article": forge().with_article()}


def escape(text) -> str:
    """Every text coming from an item, a proposal, code or an agent passes through here
    before it becomes HTML."""
    return html.escape(str(text if text is not None else ""), quote=False)


def safe_html(fragment: str) -> str:
    """Escape everything, then give back only the tags in the subset the board reads."""
    escaped = escape(fragment)
    for tag in ALLOWED_TAGS:
        escaped = re.sub(rf"&lt;({tag})&gt;", r"<\1>", escaped)
        escaped = re.sub(rf"&lt;/({tag})&gt;", r"</\1>", escaped)
        escaped = re.sub(rf"&lt;({tag}) ([^&]*?)&gt;", r"<\1 \2>", escaped)
    return escaped


def routes_table(verdict: dict, origin: str = "delivery", meaning=None) -> str:
    """One row per route. `meaning` resolves each item to what it asks, so the cell
    reads as a sentence instead of as a code the reader has to decode elsewhere; the
    gate column says WHICH of the five conditions the row closed, by name."""
    meaning = meaning or (lambda _: None)
    rows = []
    target = [r for r in verdict["routes"] if r.get("origin", "delivery") == origin]
    for i, r in enumerate(target, 1):
        detail = " ".join(r.get("details") or []) or r["closes_when"]
        # A project pending item closes no gate — that is the whole point of its
        # origin — so that table has no gate column at all. An always-empty column
        # reads as "nobody looked", which is the opposite of what it would mean.
        gate = f" {gate_of(verdict, r['items'])} |" if origin == "delivery" else ""
        rows.append(f"| {i} | {t(ROUTE_READABLE[r['type']])} |{gate} {r['owner']} | "
                    f"{named(r['items'], meaning)} — {detail} |")
    # One dash per column but the last, which carries the sentence. The delivery table
    # has five columns, the project one four — a row that does not match its header
    # renders as a broken table, not as a missing cell.
    empty = "| — " * (4 if origin == "delivery" else 3)
    return "\n".join(rows) or f"{empty}| {t('report.no_open_routes')} |"


def routes_header(gate: bool = True) -> str:
    gate_col = f" {t('report.col_gate')} |" if gate else ""
    return (f"| # | {t('report.col_route')} |{gate_col} {t('report.col_owner')} | "
            f"{t('report.col_what')} |"
            "\n|---|---|" + ("---|" if gate else "") + "---|---|\n")


def aside_table(verdict: dict, origin: str, meaning=None) -> str:
    """A route outside the verdict, in a table of its own, so that nobody reads it as a
    pending item of THIS delivery — the same reason `attributable` exists on a finding.

    `project` is the repository's and the harness's debt, charged to whoever created it.
    `qa` is not debt at all: it is the input of the stage after an APPROVED — what only
    running the delivered system can show (decided on 2026-11-19)."""
    key = "project_pending" if origin == "project" else "qa_pending"
    if not any(r.get("origin") == origin for r in verdict["routes"]):
        return t(f"report.{key}_none")
    return (t(f"report.{key}_note", **vocabulary()) + "\n\n"
            + routes_header(gate=False)
            + routes_table(verdict, origin=origin, meaning=meaning))


def project_pending_table(verdict: dict, meaning=None) -> str:
    return aside_table(verdict, "project", meaning)


def qa_scripts(scripts: list[dict]) -> str:
    """The manual scripts the review wrote, in the report, because they are QA's input.
    Until 2026-11-19 they stayed in the package's `scripts_manual.json`, which nobody
    outside this machine can open — a stage whose input lives on someone else's disk has
    no input. Never in the item comment: a script is an instruction for later, and the
    comment is a record (see `build_item_comment`)."""
    if not scripts:
        return ""
    def field(label, value):
        if not value:
            return ""
        if isinstance(value, list):
            return f"- **{t(label)}:**\n" + "".join(f"  {n}. {v}\n" for n, v in enumerate(value, 1))
        return f"- **{t(label)}:** {value}\n"
    out = [f"### {t('report.qa_scripts_title')}"]
    for n, sc in enumerate(scripts, 1):
        out.append(f"#### {n}. {sc.get('goal') or sc.get('trigger') or '—'}\n\n"
                   + field("report.qa_script_trigger", sc.get("trigger"))
                   + field("report.qa_script_environment", sc.get("environment"))
                   + field("report.qa_script_data", sc.get("data"))
                   + field("report.qa_script_steps", sc.get("steps"))
                   + field("report.qa_script_expected", sc.get("expected_result"))
                   + field("report.qa_script_evidence", sc.get("evidence_to_collect"))
                   + field("report.qa_script_acceptance", sc.get("acceptance")))
    return "\n\n".join(out)


def class_list(classes: list[dict], section: str, state: str,
               named: dict[str, list[str]] | None = None) -> str:
    """`named` is the judge's `classes_named_by_findings`: a class the anchors did not
    see but a standing finding labels. Said on the class's own line, so the report
    never contradicts itself between section 6 and section 9."""
    target = [c for c in classes if c["section"] == section and c["state"] == state]
    if not target:
        return t("report.none")
    return "\n".join(
        f"- **{c['id']}** — {class_question(c['id'])}  \n  {c['reason']}"
        + (f" — {t('report.named_by_finding', ids=', '.join((named or {})[c['id']]))}"
           if (named or {}).get(c["id"]) else "")
        for c in target)


def build_report(package: pathlib.Path) -> str:
    man = read_json(package / "manifest.json")
    verd = read_json(package / "verdict.json")
    classes = read_json(package / "classes.json")
    cap = read_json(package / "capabilities.json")
    size = read_json(package / "size.json")
    profile = load_profile(man["repo"])
    optional = lambda n, v: read_json(package / n) if (package / n).exists() else v
    effort, plan = optional("effort.json", {}), optional("plan.json", {})
    criteria, findings = optional("criteria.json", []), optional("findings.json", [])
    observations = optional("observations.json", [])
    # A resolution removes a finding from the judge's routes; the report must say so
    # BESIDE the finding, or the reader meets a blocking severity under five green gates
    # and cannot tell a decision from negligence. Same filter the judge applies — a
    # waiver out of force resolves nothing — and the same file, never a second source.
    resolved = {r["item"]: r for r in optional("resolutions.json", [])
                if r.get("type") != "waiver" or waiver_in_force(r.get("waiver"))}
    # A route may point at a finding the `attributable` split moved out of `findings`,
    # so the resolver reads both files — an id whose text sits in the other list would
    # otherwise come out bare, which is the defect this resolver exists to remove.
    meaning = meanings_for(classes, criteria, findings + observations)
    criteria = closed_on_item(criteria, list(resolved.values()))
    summary = verd.get("summary") or {}
    round_ = man.get("round") or {"n": 1, "mode": "full"}
    by_finding = {f["id"]: f for f in findings}
    by_criterion = {c["id"]: c for c in criteria}
    held = [i for r in verd["routes"] if r.get("origin", "delivery") == "delivery"
            for i in r["items"]]

    def where(a):
        return "; ".join(f"`{e['file']}`:{e.get('line') or '?'}" for e in a["evidence"][:2])

    def basis_phrase(a):
        """Where the finding's demand comes from, in a sentence a person can check."""
        kind = basis(a)
        if kind == "criterion":
            text = " ".join(str((by_criterion.get(a["criterion"]) or {}).get("text") or a["criterion"]).split())
            return t("report.basis_criterion", text=escape(text[:160]), **vocabulary())
        if kind == "rule":
            return t("report.basis_rule", file=a["rule"]["file"], quote=escape(a["rule"]["quote"][:200]))
        return t("report.basis_" + kind) if kind in ("defect", "legacy") else ""

    def sec_holds():
        """The first screen: what holds the approval, each with its address, where the
        demand comes from and what to do — and nothing else."""
        lines = []
        closed = optional("closed_findings.json", [])
        if closed:
            lines.append(t("report.closed_this_round", n=len(closed),
                           claims="; ".join(escape(" ".join(c["claim"].split())[:120]) for c in closed)) + "\n")
        if not held:
            return "\n".join(lines + [t("report.nothing_holds")])
        details = {i: " ".join(r.get("details") or []) or r["closes_when"]
                   for r in verd["routes"] if r.get("origin", "delivery") == "delivery"
                   for i in r["items"]}
        for i in dict.fromkeys(held):
            if i in by_finding:
                a = by_finding[i]
                todo = (t("report.todo_fix", form=escape(a["form"])) if a.get("form")
                        else t("report.todo_decide") if str(a.get("class") or "").startswith("A")
                        else t("report.todo_none"))
                lines.append(t("report.holds_finding", claim=escape(" ".join(a["claim"].split())),
                               where=where(a), basis=basis_phrase(a), todo=todo, id=i))
            elif i in by_criterion:
                c = by_criterion[i]
                note = c.get("record") or c.get("note")
                lines.append(t("report.holds_criterion", state=t("report.state_" + c["state"]),
                               text=escape(c.get("text", i)),
                               record=f" — {escape(note)}" if note else ""))
            else:
                lines.append(t("report.holds_other", what=meaning(i) or f"`{i}`", detail=details[i]))
        return "\n".join(lines)

    def sec_qa_short():
        pending = summary.get("qa_pending") or []
        scripts = optional("scripts_manual.json", [])
        if not pending:
            return t("report.qa_short_none")
        lines = [t("report.qa_short", what=meaning(i) or f"`{i}`") for i in pending]
        if scripts:
            lines.append("\n" + t("report.qa_short_scripts", n=len(scripts)))
        return "\n".join(lines)

    QUESTIONS_SHOWN = 8

    def sec_questions():
        """What a person may want to act on and nothing obliges: the verifier's doubts
        first, then what was labelled blocking and is not charged, then the suggestions."""
        read_down = {x["id"]: x["consequence_kind"] for x in summary.get("findings_severity_read_down", [])}
        flat = lambda a: escape(" ".join(a["claim"].split())[:220])
        lines, shown = [], set()
        for key, ids in (("q_uncertain", summary.get("findings_uncertain") or []),
                         ("q_without_basis", summary.get("findings_without_basis") or []),
                         ("q_already_reviewed", summary.get("findings_already_reviewed") or []),
                         ("q_read_down", list(read_down))):
            for i in ids:
                a = by_finding.get(i)
                if not a or i in shown:
                    continue
                shown.add(i)
                lines.append(t("report." + key, claim=flat(a), where=where(a), id=i,
                               reason=escape(a.get("verifier_reason") or ""),
                               kind=t("report.consequence_kind_" + read_down[i]) if i in read_down else ""))
        # The usability reader's suggestions have a block of their own on this screen;
        # listed here too they would take the eight places from everybody else.
        theirs = {a["id"] for a in by_reader}
        rest = [a for a in findings if a["id"] not in shown and a["id"] not in held
                and a["id"] not in theirs and a.get("status") != "refuted"]
        rest.sort(key=lambda a: SEVERITY_ORDER.index(a["severity"]))
        room = max(0, QUESTIONS_SHOWN - len(lines))
        lines += [t("report.q_suggestion", claim=flat(a), where=where(a), id=a["id"]) for a in rest[:room]]
        if len(rest) > room:
            lines.append("\n" + t("report.q_more", n=len(rest) - room))
        return "\n".join(lines) or t("report.q_none")

    # --- The usability reading -----------------------------------------------------------
    # The reviewer returns prose and findings; the LABEL is derived here, from what the
    # judge held — a reading that called itself "blocked" over a finding the verifier
    # refuted would say one thing on the first screen and another in the verdict.
    experience = optional("experience.json", None)
    by_reader = [a for a in findings
                 if a.get("reviewer") == EXPERIENCE_REVIEWER
                 or EXPERIENCE_REVIEWER in (a.get("also_raised_by") or [])]
    experience_ran = bool(experience) or bool(by_reader) or any(
        r.get("agent") == EXPERIENCE_REVIEWER for r in plan.get("reviewers") or [])
    experience_holds = [a for a in by_reader if a["id"] in held]
    experience_rest = sorted(
        (a for a in by_reader if a["id"] not in held and a.get("status") != "refuted"),
        key=lambda a: SEVERITY_ORDER.index(a["severity"]))
    on_screen = [p for p in (experience or {}).get("on_screen") or [] if p]
    experience_label = t("report.experience_label_" + (
        "holds" if experience_holds else "friction" if experience_rest else "clear"))

    EXPERIENCE_SHOWN = 5

    # --- The walk of the screen ----------------------------------------------------------
    # The steps a person takes on the running interface to see what the delivery changed.
    # Its state is read where the judge reads it, so the two cannot disagree.
    walk = screen_walk(package)
    walk_state = ("none" if not walk["steps"]
                  else (walk["record"]["state"] if walk["record"]
                        else "pending" if walk["asked"] else "not_asked"))

    def walk_steps() -> list[str]:
        flat = lambda s: escape(" ".join(str(s or "").split()))
        return [t("report.walk_step", n=n, screen=flat(s.get("screen")), do=flat(s.get("do")),
                  look_at=flat(s.get("look_at")), expect=flat(s.get("expect")))
                for n, s in enumerate(walk["steps"], 1)]

    def walk_status() -> str:
        """One sentence saying where the walk stands, signed when a person settled it."""
        record = walk["record"] or {}
        text = escape(" ".join(str(record.get("note") or record.get("reason") or "").split()))
        return t("report.walk_" + walk_state, n=len(walk["steps"]),
                 who=escape(record.get("by") or "?"), date=record.get("date") or "?",
                 text=f" — {text}" if text else "")

    def walk_short() -> list[str]:
        """On the first screen the steps are printed only while the walk is owed: that is
        when a person needs them in front of them. Settled, it is one line."""
        if walk_state == "none":
            return []
        if walk_state != "pending":
            return [walk_status(), ""]
        return [f"**{walk_status()}**", "", *walk_steps(), "", t("report.walk_closes"), ""]

    def sec_experience_short():
        """The first screen says how the delivery reads for the person who will use it —
        only when somebody read it that way. With no interface in the change there is no
        heading at all: the first screen stays one screen."""
        if not experience_ran:
            return ""
        flat = lambda s: escape(" ".join(str(s or "").split()))
        # What the questions section already printed under a heading of its own — a doubt
        # of the verifier, a label read down — is not printed twice on one screen.
        asked = {i for key in ("findings_uncertain", "findings_without_basis",
                               "findings_already_reviewed") for i in summary.get(key) or []}
        asked |= {x["id"] for x in summary.get("findings_severity_read_down") or []}
        suggestions = [a for a in experience_rest if a["id"] not in asked]
        lines = [f"## {t('report.h_experience')}", "",
                 t("report.experience_short", label=experience_label,
                   reading=flat((experience or {}).get("reading"))
                   or t("report.experience_no_reading")), ""]
        lines += walk_short()
        cut = lambda s: s if len(s) <= 220 else s[:219].rstrip() + "…"
        lines += [t("report.experience_short_item", claim=cut(flat(a["claim"])), where=where(a),
                    todo=t("report.todo_fix", form=flat(a["form"])) if a.get("form") else "",
                    id=a["id"]) for a in suggestions[:EXPERIENCE_SHOWN]]
        if suggestions:
            lines.append("")
        lines += [t("report.experience_counts", holds=len(experience_holds),
                    suggestions=len(experience_rest), screen=len(on_screen)), ""]
        return "\n".join(lines)

    def sec_experience():
        """Everything the usability reader said, in one place and uncapped: the first
        screen shows eight suggestions from every reviewer together, and a reading meant
        to be suggestive would be cut to a line there."""
        if not experience_ran:
            why = next((s["reason"] for s in plan.get("skipped") or []
                        if s.get("agent") == EXPERIENCE_REVIEWER), "")
            return t("report.experience_not_read", reason=why or t("report.experience_no_plan"))
        e = experience or {}
        flat = lambda s: escape(" ".join(str(s or "").split()))
        parts = [f"**{experience_label}**", t("report.experience_rule")]
        if e.get("round") and e["round"] != (round_.get("n") or 1):
            parts.append(t("report.experience_round", n=e["round"]))
        if e.get("journey"):
            parts.append(t("report.experience_journey", journey=flat(e["journey"])))
        if e.get("reading"):
            parts.append(t("report.experience_reading", reading=flat(e["reading"])))
        if e.get("strengths"):
            parts.append(f"**{t('report.experience_strengths')}**\n\n"
                         + "\n".join(f"- {flat(s)}" for s in e["strengths"]))

        def line(a):
            todo = t("report.todo_fix", form=flat(a["form"])) if a.get("form") else ""
            return t("report.experience_item", claim=flat(a["claim"]), where=where(a),
                     consequence=flat(a.get("consequence")), todo=todo, id=a["id"],
                     severity=a["severity"])
        if experience_holds:
            parts.append(f"**{t('report.experience_holds')}**\n\n"
                         + "\n".join(line(a) for a in experience_holds))
        parts.append(f"**{t('report.experience_suggestions')}**\n\n"
                     + ("\n".join(line(a) for a in experience_rest)
                        or t("report.experience_no_findings")))
        if on_screen:
            parts.append(f"**{t('report.experience_on_screen')}**\n\n"
                         + "\n".join(f"- {flat(p)}" for p in on_screen))
        if walk_state != "none":
            parts.append(f"**{t('report.walk_title')}**\n\n{walk_status()}\n\n"
                         + "\n".join(walk_steps()))
        return "\n\n".join(parts)

    def round_line():
        return t("report.round_" + round_.get("mode", "full"), n=round_.get("n") or 1,
                 since=(round_.get("since") or "")[:12])

    def sec_criteria():
        if not criteria:
            return (t("report.criteria_none", **vocabulary()) + "\n\n"
                    + "> " + t("report.reading_empty_stop"))
        rows = [f"| {t('report.col_criterion')} | {t('report.col_state')} | "
                f"{t('report.col_record')} |", "|---|---|---|"]
        for c in criteria:
            record = c.get("record") or (
                f"— _{t('report.criterion_note')}: {escape(c['note'])}_" if c.get("note") else "—")
            rows.append(f"| {escape(c.get('text', c['id']))} | `{c['state']}` | {record} |")
        return "\n".join(rows)

    def sec_proof():
        r = cap["proof_registry"]
        if r["type"] == "absent":
            return t("report.no_proof_registry")
        state = (t("report.proof_resolves") + (f" ({r['reason']})" if r.get("reason") else "")
                 if r["resolve"]
                 else t("report.proof_does_not_resolve", reason=r.get("reason") or ""))
        return (t("report.proof_registry_line", type=r["type"], root=r["root"], state=state)
                + f"\n\n{r.get('note') or ''}")

    def sec_conventions():
        if not cap["conventions"]:
            return t("report.no_conventions")
        return "\n".join(
            f"- `{c['caminho']}` — "
            f"{t('report.convention_read') if c['resolve'] else t('report.does_not_resolve')}"
            for c in cap["conventions"])

    def sec_not_assessable():
        target = [c for c in classes if c["state"] == "not_assessable"]
        if not target:
            return t("report.all_assessed")
        body = [t("report.not_assessable_note") + "\n",
                f"| {t('report.col_class')} | {t('report.col_question')} | "
                f"{t('report.col_why_not_assessed')} |", "|---|---|---|"]
        for c in target:
            body.append(f"| **{c['id']}** | {class_question(c['id'])} | {c['reason']} |")
        body.append("\n" + t("report.two_exits", **vocabulary()))
        return "\n".join(body)

    def sec_findings():
        if not findings:
            return t("report.no_findings")
        parts = []
        rd = {x['id']: x['consequence_kind']
              for x in (verd.get('summary') or {}).get('findings_severity_read_down', [])}
        # A refuted finding is not erased — somebody raised it and somebody read it twice —
        # but it goes last, marked, so nobody works down the list into it.
        for a in sorted(findings, key=lambda x: (x.get("status") == "refuted",
                                                 SEVERITY_ORDER.index(x["severity"]))):
            ev = "; ".join(f"`{e['file']}`:{e.get('line') or '?'}" for e in a["evidence"])
            mark = "" if a.get("attributable", True) else "  " + t("report.finding_from_project")
            res = resolved.get(a["id"])
            if res:
                mark += "  " + t("report.finding_resolved_mark")
            if a.get("status") == "refuted":
                mark += "  " + t("report.finding_refuted_mark")
            if a.get("carried_from"):
                mark += "  " + t("report.finding_carried")
            if a["id"] in summary.get("findings_already_reviewed", []):
                mark += "  " + t("report.finding_already_reviewed")
            if a["id"] in summary.get("findings_without_basis", []):
                mark += "  " + t("report.finding_without_basis")
            parts.append(
                f"### {a['id']} — `{a['severity']}`{mark}\n\n"
                f"{escape(a['claim'])}\n\n"
                f"- {t('report.evidence')}: {ev}\n"
                f"- {t('report.consequence')}: {escape(a['consequence'])}\n"
                f"- {t('report.status')}: `{a['status']}`\n"
                + (f"- {t('report.finding_basis')}: {basis_phrase(a)}\n" if basis_phrase(a) else "")
                + (f"- {t('report.also_raised_by', who=', '.join(a['also_raised_by']))}\n"
                   if a.get("also_raised_by") else "")
                + (f"- {t('report.severity_read_up', filed=a['filed_as'])}\n"
                   if a.get("filed_as") else "")
                + (f"- {t('report.about_the_record')}\n"
                   if a['id'] in (verd.get('summary') or {}).get('findings_about_the_record', []) else "")
                + (f"- {t('report.severity_read_down', severity=a['severity'], kind=t('report.consequence_kind_' + rd[a['id']]))}\n"
                   if a['id'] in rd else "")
                + (f"- {t('report.finding_resolved', who=escape(res.get('decided_by') or res.get('waiver', {}).get('approver') or '?'), text=escape(res.get('text') or ''))}\n"
                   if res else "")
                + (f"- {t('report.suggested_form')}: {escape(a['form'])}\n" if a.get("form")
                   else f"- {t('report.form_not_proposed')}\n"))
        return "\n".join(parts)

    def sec_observations():
        """What the change did NOT cause. Outside the count, outside the verdict, and
        outside what the author is asked for — but not erased: somebody chose to look
        and saw it."""
        if not observations:
            return t("report.no_observations")
        body = [t("report.pre_existing_note", **vocabulary()) + "\n"]
        for a in observations:
            ev = "; ".join(f"`{e['file']}`:{e.get('line') or '?'}" for e in a["evidence"])
            body.append(f"- **{a['id']}** (`{a['severity']}`) — {escape(a['claim'])}\n"
                        f"  - {t('report.where')}: {ev}")
        return "\n".join(body)

    def sec_capabilities():
        rows = [f"| {t('report.col_role')} | {t('report.col_command')} | "
                f"{t('report.col_available')} | {t('report.col_note')} |", "|---|---|---|---|"]
        for role, c in cap["checks"].items():
            rows.append(f"| `{role}` | `{c['command'] or '—'}` | "
                        f"{t('report.available_yes') if c['available'] else '**' + t('report.available_no') + '**'}"
                        f" | {c['reason'] or ''} |")
        if cap.get("warnings"):
            rows.append("\n" + "\n".join(f"- {escape(a)}" for a in cap["warnings"]))
        return "\n".join(rows)

    def sec_gates():
        """The rule, before any route. Five lines; all of them have to pass."""
        rows = [f"| | {t('report.col_condition')} | {t('report.col_what_closed_it')} |",
                "|---|---|---|"]
        for gate in verd.get("gates", []):
            mark = "✅" if gate["passed"] else "❌"
            # The id of whatever closed the gate, WITH the question it asks. A bare
            # `A8` here is the one place a reader cannot skip, and it was the one place
            # that printed a code and nothing else.
            detail = "" if gate["passed"] else named(gate["items"], meaning)
            rows.append(f"| {mark} | **{gate['number']}.** {escape(gate['condition'])} "
                        f"| {detail} |")
        baseline = verd["summary"].get("repo_baseline")
        footer = "\n\n> " + t("report.rule_note")
        if baseline:
            footer += "\n>\n> " + t("report.baseline_note", baseline=escape(baseline))
        stale = verd["summary"].get("stale_base")
        if stale:
            footer += "\n>\n> " + escape(stale)
        return "\n".join(rows) + footer

    def effort_line():
        """The level WITH its reasons on the same row: `minimal` alone would be a code
        the reader never agreed to learn — the same rule every id in this report obeys."""
        if not effort:
            return t("report.effort_unmeasured")
        reasons = "; ".join(effort.get("reasons") or [])
        shape = (effort.get("shape") or {}).get("shape", "?")
        return f"`{effort.get('effort')}` · {shape} — {reasons}"

    def sec_reviewers():
        """Who the triage activated, over what, and who it skipped, WITH the reason.
        Gate 5 claims the review was measured; this section is where a reader checks what
        'measured' meant — a skipped reviewer declared here is a reduced reading, and a
        skipped reviewer absent from here would be a silent one."""
        if not plan:
            return t("report.effort_unmeasured")
        rows = [f"| {t('report.col_reviewer')} | {t('report.col_slice')} | "
                f"{t('report.col_model')} | {t('report.col_turns')} |", "|---|---|---|---|"]
        for r in plan.get("reviewers") or []:
            rows.append(f"| `{r['agent']}` | `{r['slice']}` | {r.get('model') or '—'} | "
                        f"{r.get('max_turns') or '—'} |")
        body = "\n".join(rows)
        skipped = plan.get("skipped") or []
        if skipped:
            body += ("\n\n" + t("report.skipped_note") + "\n\n"
                     + "\n".join(f"- `{s['agent']}` — {s['reason']}" for s in skipped))
        return body

    def sec_routes():
        if verd["verdict"] == "APPROVED":
            return (t("report.nothing_open") + "\n\n"
                    + "> " + t("report.approve_not_merge", **vocabulary()))
        return routes_header() + routes_table(verd, meaning=meaning)

    named_by_findings = verd["summary"].get("classes_named_by_findings") or {}
    template = (DIR_TEMPLATES / "report.md").read_text(encoding="utf-8")
    words = {k: t("report." + k, **vocabulary()) for k in REPORT_WORDS}
    return template.format(
        **words,
        repo=man["repo"], item_id=man["item"]["id"] or t("report.unresolved"),
        profile_line=t("report.profile_line", status=profile.get("status", "absent"),
                       version=profile.get("version", 0),
                       coverage=summary.get("classes_assessed", summary["profile_coverage"]),
                       anchors=(cap.get("profile") or {}).get("coverage", "?")),
        size_line=t("report.size_line", lines=size["lines"], band=size["band"]),
        round_line=round_line(), section_holds=sec_holds(),
        section_qa_short=sec_qa_short(), section_questions=sec_questions(),
        section_experience_short=sec_experience_short(), section_experience=sec_experience(),
        origin=man["origin"],
        base_ref=man["base"]["ref"], base_sha_short=man["base"]["sha"][:12],
        base_source=man["base"]["source"], sha_initial=man["merge_base"][:12],
        sha_final=man["head_sha"][:12],
        effort_line=effort_line(), date=today(), version=VERSION,
        # The tracker's vocabulary runs through the template: `card`, `issue`, `ticket`.
        # It lives here and not in the template because a report on disk has to say the
        # name THAT installation uses, and there is one template for all of them.
        item=tracker().item, item_with_article=tracker().with_article(),
        item_title=tracker().item.capitalize(),
        section_gates=sec_gates(), section_routes=sec_routes(),
        section_criteria=sec_criteria(), section_proof=sec_proof(),
        section_conventions=sec_conventions(),
        section_a=t("report.section_a_note") + "\n\n" + class_list(classes, "A", "fired")
                  + "\n\n" + t("report.did_not_fire")
                  + "\n\n" + class_list(classes, "A", "did_not_fire", named_by_findings),
        section_b=class_list(classes, "B", "fired") + "\n\n" + t("report.did_not_fire")
                  + "\n\n" + class_list(classes, "B", "did_not_fire", named_by_findings),
        section_not_assessable=sec_not_assessable(), section_findings=sec_findings(),
        section_observations=sec_observations(),
        section_capabilities=sec_capabilities(), section_reviewers=sec_reviewers(),
        verdict=t(READABLE[verd["verdict"]]),
        section_project_pending=project_pending_table(verd, meaning=meaning),
        section_qa="\n\n".join(x for x in (aside_table(verd, "qa", meaning=meaning),
                                              qa_scripts(optional("scripts_manual.json", [])))
                                 if x),
        verdict_detail=(t("report.verdict_clean") if verd["verdict"] == "APPROVED"
                        else t("report.verdict_routes",
                               n=len([r for r in verd["routes"]
                                      if r.get("origin", "delivery") == "delivery"]))))


# How the suite ended, in one line. The full reason lives in the report; the item comment
# states the STATE, because that is what decides, and the long sentence would drown the
# rest. The keys on the left are DATA, written by the evidence step.
def closed_on_item(criteria: list[dict], resolutions: list[dict]) -> list[dict]:
    """The criteria as the verdict reads them. A criterion the reviewers could not verify
    and a person then closed on the item (`#evidence AC-4 …`) no longer holds gate 3, so
    it is not `not_verifiable` either: the first approval reached that way printed the
    criterion as unverifiable, and counted it out of the met ones, under five green
    gates. The record it shows is what the person wrote, and it says where it came from."""
    by_item = {r["item"]: r for r in resolutions or []
               if r.get("type") != "waiver" or waiver_in_force(r.get("waiver"))}
    out = []
    for c in criteria:
        r = by_item.get(c.get("id"))
        if r and c.get("state") != "met":
            c = {**c, "state": "met",
                 "record": t("report.closed_on_item", kind=r["type"], text=r.get("text", ""))}
        out.append(c)
    return out


SUITE_READABLE = {
    "green": "suite.green",
    "red_not_attributable": "suite.red_baseline",
    "red_attributable": "suite.red_delivery",
    "not_run": "suite.not_run",
}


def origin_label(man: dict) -> str:
    """What was reviewed, as the item's reader names it: the proposal (`MR !436`) when the
    origin is one, the branch by its name when it is a branch. Digits pulled out of a
    branch name are not a proposal number — the first branch review whose name opened
    with the item's id printed `MR !<item id>`, a proposal that does not exist."""
    kind, origin = man.get("origin_kind"), man["origin"]
    if kind is None:
        # Manifests written before `origin_kind` existed: a proposal's ref is the only
        # origin that is a `refs/` path or a bare number.
        kind = ("proposal" if origin.startswith("refs/") or origin.isdigit()
                else "head" if origin == "HEAD" else "branch")
    if kind == "proposal":
        return forge().label(re.sub(r"\D", "", origin) or "?")
    if kind == "head":
        return t("comment.origin_head")
    return t("comment.origin_branch", branch=origin)


def build_item_comment(package: pathlib.Path) -> str:
    """The item comment is a RECORD of fixed shape, and it STANDS ON ITS OWN.

    It states what was measured and what holds the verdict up. No narrative, no
    suggestion, no pending item in prose. The shape is the same on every run, so that two
    reviews of the same repository can be compared by reading top to bottom.

    **It never points at a file.** Until 2026-11-04 the last line carried the report's
    path, and that path is meaningless to everybody except whoever ran the review: the
    reader of the item is on another machine, and a local path tells them a report exists
    without letting them read a line of it. So what decides now travels INSIDE the
    comment — the five gates, the acceptance criteria with their records, and the
    findings with their evidence.

    **It carries only what THIS delivery caused.** A finding the change did not cause
    (`attributable: false`) does not appear: the comment is the record of a verdict on a
    delivery, and the item it hangs on belongs to whoever wrote that delivery. Listing
    the repository's pre-existing defects beside theirs reads as a list of things they
    have to answer for, which is exactly what `attributable` exists to prevent. The
    observations are not erased — somebody chose to look and saw them — they live in the
    report, where the repository's owner reads them.

    What stays out for the same reason is what is an instruction for somebody to execute
    later — the manual scripts and this environment's capabilities. Those are work
    orders, not the record of a verdict.

    The project's pending items DO stay, and they are not findings: they are the declared
    limit of this review's own reach, with owners. They are what the `Measured` block's
    "nine not assessable" points at, and dropping them would leave that number unexplained
    on the very comment that states the verdict.
    """
    def optional(name, default):
        path = package / name
        return read_json(path) if path.exists() else default

    man, verd = read_json(package / "manifest.json"), optional("verdict.json", {})
    summary = verd.get("summary", {})
    evidence = optional("evidence.json", {})
    criteria = closed_on_item(optional("criteria.json", []), optional("resolutions.json", []))
    findings, size = optional("findings.json", []), optional("size.json", {})
    meaning = meanings_for(optional("classes.json", []), criteria,
                           findings + optional("observations.json", []))

    # Class ids whose question this comment has already spelled out. A second mention
    # prints the bare id: the reader met it a few lines above.
    explained: set[str] = set()

    measured = []
    suite = evidence.get("suite")
    if suite:
        readable = t(SUITE_READABLE[suite]) if suite in SUITE_READABLE else suite
        if suite == "not_run" and evidence.get("delivery_record_sha"):
            # "Not run in this round" read as if nobody ran it, on a delivery whose
            # record had measured the suite one commit earlier. Say whose run it is.
            readable = t("comment.suite_other_head", sha=evidence["delivery_record_sha"])
        measured.append(f"<li><strong>{t('comment.label_suite')}</strong> "
                        f"{escape(readable)}</li>")
    for role, c in (evidence.get("checks") or {}).items():
        state = t("comment.ran") if c.get("ran") else t("comment.not_ran")
        measured.append(f"<li><strong>{escape(role.capitalize())}:</strong> {state}</li>")
    if summary:
        unassessed = summary.get("classes_not_assessable") or []
        # `cobertura_de_perfil` arrives already formatted as "N/18" — the judge builds it.
        # The ids ALONE say nothing to the person reading the item: `A4, A7, A9` is the
        # harness talking to itself. Each one goes in with the question it asks, and is
        # recorded as explained so that a route below does not repeat it.
        unassessed_detail = "".join(
            f"<li>{escape(cid)} — {escape(class_question(cid))}</li>" for cid in unassessed)
        explained.update(c for c in unassessed if c in CLASSES)
        measured.append(
            f"<li><strong>{t('comment.label_risk_classes')}</strong> "
            + t("comment.classes_value",
                assessed=escape(str(summary.get("profile_coverage", "?"))),
                unassessed=len(unassessed))
            + (f"<ul>{unassessed_detail}</ul>" if unassessed else "") + "</li>")
    if criteria:
        met = sum(1 for c in criteria if c.get("state") == "met")
        measured.append(f"<li><strong>{t('comment.label_acceptance')}</strong> "
                        + t("comment.acceptance_value", met=met, total=len(criteria))
                        + "</li>")
    if size.get("lines") is not None:
        measured.append(f"<li><strong>{t('comment.label_size')}</strong> "
                        + t("comment.size_value", lines=size["lines"],
                            band=escape(str(size.get("band", "?")))) + "</li>")
    # The comment's count must agree with the verdict beside it: a finding a resolution
    # closed no longer holds the proposal in the judge, so it is not blocking here either.
    resolved_ids = {r["item"] for r in optional("resolutions.json", [])
                    if r.get("type") != "waiver" or waiver_in_force(r.get("waiver"))}
    blocking = [a["id"] for a in findings
                if a.get("severity") in BLOCKING_SEVERITIES
                and a.get("status") != "refuted" and a.get("attributable", True)
                and a["id"] not in resolved_ids]
    measured.append(
        f"<li><strong>{t('comment.label_findings')}</strong> "
        + (t("comment.findings_value", total=len(findings), blocking=len(blocking),
             ids=escape(', '.join(blocking))) if blocking
           else t("comment.findings_none_blocking", total=len(findings))) + "</li>")

    def section(label_key: str, items: list[str]) -> str:
        """A titled list, or nothing at all. An empty section is noise: a reader who sees
        a heading with no body cannot tell 'there was none' from 'it was not looked
        at'."""
        return (f"<p><strong>{t(label_key)}</strong></p><ul>" + "".join(items) + "</ul>"
                if items else "")

    def rule() -> str:
        """The five gates, verbatim from the judge. This is what decides, so it opens the
        comment — before the measurements that feed it."""
        lines = []
        for gate in verd.get("gates", []):
            mark = "✅" if gate["passed"] else "❌"
            # The same rule the routes below follow: an id goes in with what it asks,
            # unless `Measured` spelled it out a few lines above. This block used to be
            # the one place in the comment that still printed `A8` and nothing else —
            # and it is the line that states WHY the verdict is what it is.
            fresh = [i for i in gate["items"] if i in CLASSES and i not in explained]
            explained.update(fresh)
            detail = ("" if gate["passed"]
                      else " → " + "; ".join(
                          f"{escape(i)} ({escape(m)})"
                          if (m := meaning(i)) and (i in fresh or i not in CLASSES)
                          else escape(i) for i in gate["items"]))
            lines.append(f"<li>{mark} <strong>{gate['number']}.</strong> "
                         f"{escape(gate['condition'])}{detail}</li>")
        block = section("comment.the_rule", lines)
        # Measured facts that decide nothing but explain the verdict: the repository's
        # own red baseline, and a proposal sitting behind its base. Both sit next to the
        # rule because that is where a reader asks "and what about…".
        for note in (summary.get("repo_baseline") and
                     f"{t('comment.baseline_note')} {escape(summary['repo_baseline'])}",
                     summary.get("stale_base") and escape(summary["stale_base"])):
            if block and note:
                block += f"<p><em>{note}</em></p>"
        return block

    def route_items(origin: str) -> list[str]:
        """A route's items are class ids as often as not, and a bare `A4` is the harness
        talking to itself. A class gets its question here UNLESS `Measured` already
        explained it a few lines above — repeating nine long questions inside the same
        comment doubles its length and teaches the reader nothing twice."""
        def listed(items):
            fresh = [i for i in items if i in CLASSES and i not in explained]
            if not fresh:
                return escape(", ".join(items))
            explained.update(fresh)
            return "<ul>" + "".join(
                f"<li>{escape(i)}" + (f" — {escape(class_question(i))}" if i in CLASSES else "")
                + "</li>" for i in items) + "</ul>"

        out = []
        for r in verd.get("routes", []):
            if r.get("origin", "delivery") != origin:
                continue
            items = listed(r["items"])
            # A list closes with `</ul>`; a comma-separated run does not. The separator
            # before the detail has to know which one it just printed.
            detail = (" ".join(r.get("details") or []) or r["closes_when"]
                      if origin == "project" else "")
            joiner = "" if items.endswith("</ul>") else " — "
            out.append(f"<li><strong>{escape(t(ROUTE_READABLE[r['type']]))}, "
                       f"{escape(r['owner'])}:</strong> {items}"
                       + (f"{joiner}{escape(detail)}" if detail else "") + "</li>")
        return out

    def criteria_items() -> list[str]:
        """Every criterion with its state AND its record. The record is the whole point:
        `met` with no evidence behind it is an opinion."""
        return [f"<li><strong>{escape(c.get('text', c['id']))}</strong> — "
                f"<code>{escape(c['state'])}</code>"
                + (f"<br>{escape(c['record'])}" if c.get("record") else "") + "</li>"
                for c in criteria]

    body = f"<p><strong>{t('comment.measured')}</strong></p><ul>" + "".join(measured) + "</ul>"
    body = rule() + body
    body += section("comment.open_routes", route_items("delivery"))
    body += section("comment.section_criteria", criteria_items())
    body += section("comment.section_qa", route_items("qa"))
    body += section("comment.section_project_pending", route_items("project"))

    template = (DIR_TEMPLATES / "item-comment.html").read_text(encoding="utf-8")
    return template.format(

        title=tracker().heading_for(t("comment.title", verdict=t(READABLE[verd["verdict"]]))),
        proposal_label=escape(origin_label(man)),
        item=escape(tracker().item),
        sha_initial=escape(man["merge_base"][:12]), sha_final=escape(man["head_sha"][:12]),
        body=body,
        not_merge=escape(t("comment.not_merge", item=tracker().item,
                          item_with_article=tracker().with_article())))


def report_path(man: dict, package: pathlib.Path) -> str:
    item_id = man["item"]["id"] or "no-item"
    # Relative to the configured reports root, never a hard-coded prefix: `paths.reports`
    # is an installation fact, and printing a path that contradicts it sends the reader
    # looking in a directory that does not exist on their machine.
    return str((dir_reports() / man["repo"] /
                report_dir_name(item_id, man["origin"]) / review_file_names(package.name)[0]))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--package", "--pacote", dest="pacote", required=True)
    p.add_argument("--output", "--saida", dest="saida")
    args = p.parse_args()

    package = pathlib.Path(args.pacote)
    output = pathlib.Path(args.saida or package)
    output.mkdir(parents=True, exist_ok=True)
    (output / "report.md").write_text(build_report(package), encoding="utf-8")
    (output / "item-comment.html").write_text(build_item_comment(package), encoding="utf-8")
    man = read_json(package / "manifest.json")
    print(t("review.rendered", path=f"{output}/report.md"))
    print("        " + t("review.final_destination", path=report_path(man, package)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
