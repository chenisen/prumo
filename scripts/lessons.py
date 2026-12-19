#!/usr/bin/env python3
"""What reviews of delivered code taught whoever WRITES — accrued, kept outside the
repository, and handed back to the writers before the next change.

`knowledge.py` is what the reviews noticed about a repository. This is the other loop: a
reviewer — a person, another tool — read code this harness wrote and named a defect in
it, and a round of answers fixed that defect with a test. That is the strongest signal
the method ever gets about its own writing: not an opinion, a confirmed defect, with the
address where it was and the test that now pins it. Until now it was spent on one
proposal. A round of 2026-12 answered the same kind of defect on four proposals in a
week, each time as if for the first time.

So each thread a round answers `fixed` leaves ONE lesson: what would have kept the writer
from writing that defect, as an instruction to a writer who has not seen the code. The
resolver writes it — it just found the defect and its siblings — or names the lesson
already on file that says it (`again`). This module counts.

Two scopes, said by whoever wrote the lesson:

- `repository` — a fact of this repository (how its states, its contracts, its tests are
  written). Kept in `<knowledge>/<repo>.lessons.json`.
- `method` — how any change should be written, whatever the repository. Kept in
  `<knowledge>/_method.lessons.json` and read by the writers of EVERY repository. These
  are the candidates to become text in a writer agent: `lessons.py list` prints them,
  and once an agent or a profile says it, `lessons.py retire` takes the lesson out of
  the reading.

**Nothing here closes a gate.** A lesson reaches a writer as a check on its own change,
never as a requirement of the item, and never as a reason to widen it. A round that
leaves no lesson is not held.

**It carries no sha, no proposal number and no item id**, like the knowledge file and
for the same reason: it is read by every later delivery. Which deliveries a lesson was
seen on is kept as a count over opaque digests — enough to tell "twice on one item"
from "on two items", which is the difference between an incident and a pattern.

Usage:
    lessons.py list [--repo R] [--all]
    lessons.py retire --repo R|--method --id L3 --reason "the writer agent says it since …"
"""
from __future__ import annotations

import argparse
import hashlib
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import dir_knowledge, read_json, today, write_json
from i18n import t

# What kind of defect the review found, in the words of the method — closed, so two
# rounds that met the same thing file it under the same word.
KINDS = ("sibling_unreached",   # fixed at one address, the same defect lived at another
         "unhandled_state",     # an input or a state the code never met: empty, absent, error, repeated
         "contract",            # what a caller or a consumer was promised and did not get
         "proof",               # a test that is missing, or that does not go red without the behaviour
         "convention",          # the project's own way — naming, structure, format — not followed
         "scope",               # more, or less, than the item asked
         "duplication",         # logic written twice, or left behind dead
         "wording",             # a text a person reads, or a document that tells the previous story
         "other")
SCOPES = ("repository", "method")
METHOD = "_method"              # the ledger of what holds in any repository
PREFIX = {"repository": "L", "method": "M"}

# Seen on this many DELIVERIES, a lesson is a pattern and is read first.
RECURRING = 2
# What a writer is handed, at most. Recurring lessons first, then the latest.
WRITER_BYTES = 4_000

# A commit, abbreviated or whole: hexadecimal with a digit AND a letter in it — a plain
# number is somebody's count and a plain word is a word.
RE_SHA = re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b")
_NUMBER = r"(?<![\w.])%s(?!\.?\d)(?!\w)"


def sanitise(text: str, identifiers) -> str:
    """The sentence with every identifier of one delivery redacted: a sha is never true
    next month, and an item or a proposal named here is foreign to every later reader."""
    text = RE_SHA.sub("<sha>", text)
    for value, marker in identifiers:
        if value:
            text = re.sub(_NUMBER % re.escape(str(value)), marker, text)
    return re.sub(r"\s+", " ", text).strip()


def _key(rule: str) -> str:
    """Stable across case, punctuation and line breaks: the same instruction typed again
    is the same lesson."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", rule.lower())).strip()[:160]


def digest(repo: str, item) -> str:
    """One delivery, as the ledger counts it — opaque, so the file names nobody's item."""
    return hashlib.sha256(f"{repo}:{item}".encode("utf-8")).hexdigest()[:10]


def path_of(scope_or_repo: str, root: pathlib.Path | None = None) -> pathlib.Path:
    return (root or dir_knowledge()) / f"{scope_or_repo}.lessons.json"


def load(name: str, root: pathlib.Path | None = None) -> dict:
    p = path_of(name, root)
    return read_json(p) if p.exists() else {"of": name, "lessons": []}


def _standing(ledger: dict) -> list[dict]:
    return [x for x in ledger.get("lessons") or [] if x.get("state") != "retired"]


def of_round(threads: list[dict]) -> list[dict]:
    """The lessons a round of answers left: one per thread answered `fixed` that carries
    one. `[{"thread", "again"|None, "kind", "scope", "rule"}]`."""
    out = []
    for x in threads or []:
        lesson = x.get("lesson")
        if x.get("outcome") != "fixed" or not isinstance(lesson, dict):
            continue
        again = str(lesson.get("again") or "").strip() or None
        rule = str(lesson.get("rule") or "").strip()
        if not again and not rule:
            continue
        out.append({"thread": x["id"], "again": again, "rule": rule,
                    "kind": lesson.get("kind") if lesson.get("kind") in KINDS else "other",
                    "scope": lesson.get("scope") if lesson.get("scope") in SCOPES else "repository"})
    return out


def record(repo: str, item, found: list[dict], identifiers=(), root: pathlib.Path | None = None) -> dict:
    """Counts what a round left into the ledgers. Idempotent per delivery and thread: a
    round concluded twice teaches nothing twice. Returns `{"new", "again", "lessons":
    [{"id", "thread", "new"}], "paths"}`."""
    ledgers = {"repository": load(repo, root), "method": load(METHOD, root)}
    by_id = {x["id"]: (scope, x) for scope, ledger in ledgers.items() for x in ledger["lessons"]}
    delivery = digest(repo, item)
    out = {"new": 0, "again": 0, "lessons": [], "paths": []}
    touched = set()
    for f in found:
        mark = f"{delivery}:{f['thread']}"
        scope, entry = by_id.get(f["again"] or "", (None, None))
        if entry is None and f["rule"]:
            rule = sanitise(f["rule"], identifiers)
            scope = f["scope"]
            entry = next((x for x in ledgers[scope]["lessons"] if _key(x["rule"]) == _key(rule)), None)
            if entry is None:
                number = 1 + max([int(x["id"][1:]) for x in ledgers[scope]["lessons"]] or [0])
                entry = {"id": f"{PREFIX[scope]}{number}", "kind": f["kind"], "rule": rule, "seen": 0,
                         "deliveries": [], "marks": [], "first": today(), "last": today(),
                         "state": "standing", "retired": None}
                ledgers[scope]["lessons"].append(entry)
                by_id[entry["id"]] = (scope, entry)
        if entry is None:
            continue                                  # `again` naming nothing on file, and no rule
        if mark in entry["marks"]:
            continue
        new = entry["seen"] == 0
        entry["marks"].append(mark)
        entry["seen"] += 1
        entry["last"] = today()
        if delivery not in entry["deliveries"]:
            entry["deliveries"].append(delivery)
        # Seen again is standing again: retired meant "an agent says it now", and the
        # defect came back all the same.
        if entry.get("state") == "retired":
            entry["state"], entry["came_back"] = "standing", today()
        out["new" if new else "again"] += 1
        out["lessons"].append({"id": entry["id"], "thread": f["thread"], "new": new})
        touched.add(scope)
    for scope in sorted(touched):
        name = repo if scope == "repository" else METHOD
        out["paths"].append(str(write_json(path_of(name, root), ledgers[scope])))
    return out


def _ordered(entries: list[dict]) -> list[dict]:
    """Seen on the most deliveries first; among equals, the latest."""
    return sorted(entries, key=lambda x: (len(x["deliveries"]), x["last"]), reverse=True)


def line(entry: dict) -> str:
    n = len(entry["deliveries"])
    return (f"- [{entry['id']} · {entry['kind']} · "
            f"{t('lessons.deliveries', n=n) if n >= RECURRING else t('lessons.once')}] {entry['rule']}")


def reading_for_writers(repo: str, root: pathlib.Path | None = None, cap: int = WRITER_BYTES) -> str:
    """What a writer is handed before it writes in `repo`: the standing lessons of the
    repository and of the method, the recurring ones first, cut at `cap` bytes — by
    whole lines, and saying how many were left out. Empty when there is none."""
    entries = _ordered(_standing(load(repo, root)) + _standing(load(METHOD, root)))
    if not entries:
        return ""
    lines, used, left = [], 0, 0
    for e in entries:
        text = line(e)
        if used + len(text.encode("utf-8")) + 1 > cap and lines:
            left += 1
            continue
        lines.append(text)
        used += len(text.encode("utf-8")) + 1
    if left:
        lines.append(t("lessons.left_out", n=left))
    return "\n".join(lines) + "\n"


def retire(name: str, lesson_id: str, reason: str, root: pathlib.Path | None = None) -> dict:
    ledger = load(name, root)
    entry = next((x for x in ledger["lessons"] if x["id"] == lesson_id), None)
    if entry is None:
        raise KeyError(lesson_id)
    entry["state"], entry["retired"] = "retired", {"on": today(), "reason": reason}
    write_json(path_of(name, root), ledger)
    return entry


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    ls = sub.add_parser("list")
    ls.add_argument("--repo")
    ls.add_argument("--all", action="store_true", help=t("lessons.help.all"))
    r = sub.add_parser("retire")
    which = r.add_mutually_exclusive_group(required=True)
    which.add_argument("--repo")
    which.add_argument("--method", action="store_true")
    r.add_argument("--id", required=True)
    r.add_argument("--reason", required=True)
    args = p.parse_args()
    if args.command == "retire":
        name = METHOD if args.method else args.repo
        try:
            entry = retire(name, args.id, args.reason)
        except KeyError:
            print(t("lessons.unknown", id=args.id, path=path_of(name)))
            return 1
        print(t("lessons.retired", id=entry["id"], rule=entry["rule"]))
        return 0
    names = ([args.repo] if args.repo else
             sorted(f.name[:-len(".lessons.json")] for f in dir_knowledge().glob("*.lessons.json")
                    if f.name != f"{METHOD}.lessons.json")) + [METHOD]
    shown = 0
    for name in names:
        ledger = load(name)
        entries = _ordered(ledger["lessons"] if args.all else _standing(ledger))
        if not entries:
            continue
        print(f"\n{t('lessons.of_method') if name == METHOD else name}  ·  {path_of(name)}")
        for e in entries:
            shown += 1
            print("  " + line(e)[2:] + (f"  ({t('lessons.is_retired', reason=e['retired']['reason'])})"
                                         if e.get("state") == "retired" else ""))
    if not shown:
        print(t("lessons.none"))
        return 0
    print("\n" + t("lessons.candidates", n=RECURRING))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
