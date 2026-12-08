#!/usr/bin/env python3
"""F2 — materialises the package on disk. Agents read references, never pasted content.

Writes `bundle/` with the full diff, the per-reviewer slices, the file list and
`mudanca.json`, which is what triage reads. Nothing here interprets code.

Usage:
    package.py --pacote DIR
"""
from __future__ import annotations

import argparse
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import casa_algum, dir_repositories, load_profile, write_json, read_json
from i18n import t

# Slices: each reviewer reads only its own, so that the whole diff is not paid for in
# every context.
SLICES = {
    "code-and-tests": lambda a: not a.endswith((".md", ".json", ".lock", ".yml", ".yaml")),
    # Secrets and operational configuration live in `.yml`, `.json` and `.env` — slicing
    # those out would blind exactly A9 and the operability question. This slice cuts only
    # what no reviewer judges: prose and lockfiles.
    "code-and-config": lambda a: not a.endswith((".md", ".lock")),
    "contract": lambda a: bool(re.search(
        r"(^|/)(routes?|api|migrations?|schema|resources|events?|contracts?)(/|$)|"
        r"\.(sql|proto|graphql|openapi\.ya?ml)$|(^|/)\.env", a, re.I)),
    "tests": lambda a: bool(re.search(
        r"(^|/)(tests?|spec|__tests__|e2e)/|\.(test|spec)\.[tj]sx?$|Test\.php$", a)),
}


# The slices whose membership a path alone does not decide: they are cut with the
# profile in hand. Named here so that whoever checks "every slice a reviewer is pointed
# at is written" has one place to read.
PROFILE_SLICES = ("interface",)

# The class whose anchor says where this repository's interface is.
INTERFACE_CLASS = "B5"


def interface_files(files: list[str], profile: dict) -> list[str]:
    """The part of a change that is INTERFACE — what the usability reading is handed.

    Where the interface lives is a fact of the repository, and the profile already
    states it: the paths of the anchor of the class that asks whether a screen, a flow
    or interface text changed. Prose, lockfiles and proof stay out — a test of a screen
    is not what a person uses. When the anchor names no path, or no changed file sits
    under one (the class fired by a content pattern), the slice is the changed code
    itself: an empty slice would have the reviewer read nothing and report "no
    findings", which is the failure this harness exists not to have."""
    code = [a for a in files
            if not a.endswith((".md", ".lock")) and not SLICES["tests"](a)]
    anchor = (profile.get("anchors") or {}).get(INTERFACE_CLASS) or {}
    paths = anchor.get("paths") or []
    return [a for a in code if casa_algum(a, paths)] or code


def git(repo_dir: pathlib.Path, *args: str) -> str:
    return subprocess.run(("git", *args), cwd=repo_dir, capture_output=True,
                          text=True).stdout


def build(package: pathlib.Path) -> dict:
    manifest = read_json(package / "manifest.json")
    repo_dir = dir_repositories() / manifest["repo"]
    rev_range = f"{manifest['merge_base']}..{manifest['head_sha']}"
    # A later round reads what changed since the head the round before it reviewed, in the
    # files the delivery itself touches — a base pulled in between rounds brings files of
    # its own, and those are nobody's push.
    since = (manifest.get("round") or {}).get("since")
    scope: list[str] = []
    if since:
        own = [f for f in git(repo_dir, "diff", "--name-only", rev_range).splitlines() if f]
        rev_range = f"{since}..{manifest['head_sha']}"
        scope = ["--", *own] if own else ["--", ":(exclude)*"]

    diff = git(repo_dir, "diff", "--no-color", rev_range, *scope)
    (package / "diff.patch").write_text(diff, encoding="utf-8")

    status = {}
    for line in git(repo_dir, "diff", "--name-status", rev_range, *scope).splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            status[parts[-1]] = parts[0][:1]
    files = sorted(status)
    removed = [a for a, s in status.items() if s == "D"]

    # Per FILE, not only the total: the effort dimension separates production lines from
    # proof lines, and a single `lines_changed` cannot tell a 200-line test delivery from
    # a 200-line migration. Binary files report `-` and count zero — a figure would be
    # invented, and the file still shows up in `files`.
    lines_by_file: dict[str, int] = {}
    for l in git(repo_dir, "diff", "--numstat", rev_range, *scope).splitlines():
        parts = l.split("\t")
        if len(parts) < 3:
            continue
        added, deleted, path = parts[0], parts[1], "\t".join(parts[2:])
        if " => " in path:
            # A rename keeps the NEW name, the same one `--name-status` reports — two
            # spellings of one file would make its lines invisible to whoever looks it
            # up by the name in `files`.
            m = re.match(r"^(.*)\{(.*) => (.*)\}(.*)$", path)
            path = (m.group(1) + m.group(3) + m.group(4)).replace("//", "/") if m \
                else path.split(" => ")[-1]
        lines_by_file[path] = ((int(added) if added.isdigit() else 0)
                               + (int(deleted) if deleted.isdigit() else 0))
    lines = sum(lines_by_file.values())

    (package / "slices").mkdir(parents=True, exist_ok=True)
    (package / "slices" / "complete.patch").write_text(diff, encoding="utf-8")
    for name, belongs in SLICES.items():
        targets = [a for a in files if belongs(a)]
        body = git(repo_dir, "diff", "--no-color", rev_range, "--", *targets) if targets else ""
        (package / "slices" / f"{name}.patch").write_text(body, encoding="utf-8")
    profile = load_profile(manifest["repo"])
    targets = interface_files(files, profile)
    body = git(repo_dir, "diff", "--no-color", rev_range, "--", *targets) if targets else ""
    (package / "slices" / "interface.patch").write_text(body, encoding="utf-8")

    change = {
        "files": files,
        "removed": removed,
        "added": [a for a, s in status.items() if s == "A"],
        "lines_changed": lines,
        "lines_by_file": lines_by_file,
        # The diff is NOT embedded here. It used to be, and `change.json` weighed 77KB —
        # the whole patch, byte for byte, beside `diff.patch` holding the same thing. In
        # one measured review the reviewers read this file seven times between them,
        # paying for the patch twice each time. A JSON that carries a file sitting next
        # to it is a file read twice; `diff` is the path.
        "diff": "diff.patch",
        "slices": {n: str(package / "slices" / f"{n}.patch") for n in ("complete", *SLICES, *PROFILE_SLICES)},
        "over_ceiling": [],
    }

    ceiling = (profile.get("size") or {}).get("file_ceiling", 1000)
    for a in files:
        target = repo_dir / a
        if target.exists():
            try:
                n = sum(1 for _ in target.open(encoding="utf-8", errors="ignore"))
                if n > ceiling:
                    change["over_ceiling"].append({"file": a, "lines": n})
            except OSError:
                pass

    # `change` carries the patch IN MEMORY, because the triage reads it from here. What
    # reaches disk carries the PATH — this line used to strip `diff` and then put the
    # whole patch straight back, which is how the file came to weigh 77KB beside a
    # `diff.patch` holding the same bytes.
    (package / "diff.patch").write_text(diff, encoding="utf-8")
    write_json(package / "change.json", {**change, "diff": "diff.patch"})
    return change


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--package", "--pacote", dest="pacote", required=True)
    args = p.parse_args()
    m = build(pathlib.Path(args.pacote))
    print(t("package.summary", files=len(m["files"]), lines=m["lines_changed"],
            removed=len(m["removed"]), over_ceiling=len(m["over_ceiling"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
