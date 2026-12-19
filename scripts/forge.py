#!/usr/bin/env python3
"""The forge, called: the one module of the prumo that speaks to it.

Reviewing needs no call — the diff comes over git. Answering a review made on the forge
does: its threads have to be read, and once the answers stand, posted, closed and handed
back to the reviewer. Until 2026-12 the conductor did each of those by hand, one HTTP
call per thread, and that was where a round of answers lost its time and made its
mistakes: a JSON error read without its status looks like a proposal with no threads; a
reply posted beside a thread opens a new one.

Two layers, and the rest of the method knows only the first:

  * **the interface** — `Client`: `list_open_threads`, `reply`, `resolve_thread`,
    `rerequest_review`, `proposal_state`. Neutral of provider.
  * **the rules of reading** — `threads_of`: which discussion is an open thread, which is
    the reviewer's own summary, what was set aside, how severe. Pure, over discussions
    an adapter already normalised; what a team's reviewer writes — its marks, its ways
    of saying "later" — comes from `prumo.yml`, never from here.

The adapters live in `forge_adapters.py`, the one file where a provider is named. A
provider with no adapter answers with a plain sentence that it is not implemented, never
with an empty list.

The token is read by `Forge.token()` and travels in one header. It is never printed,
never written, and no error message carries it.
"""
from __future__ import annotations

import pathlib
import re
import subprocess

from i18n import t

# How far from the lines a summary's item cites an inline thread may sit and still be the
# same point: reviewers cite a range and comment on its last line, or the line above.
NEAR = 3
# How much of an inline thread's first line has to be said again by a summary's item for
# the two to be the same point, when the lines they cite are apart.
SAID_AGAIN = 0.5


class ForgeError(Exception):
    """The forge could not be asked, or refused. An impediment with its reason — never
    an empty answer."""


# --- the rules of reading ----------------------------------------------------------------

def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[^\W\d_]{4,}", text.casefold())}


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "")


def severity_of(text: str, marks) -> str | None:
    """The severity the reviewer wrote at the head of the thread, by the installation's
    marks. Nothing recognised is `None`, never a guess."""
    head = _first_line(text).casefold()[:120]
    for severity, spellings in marks:
        if any(s.casefold() in head for s in spellings):
            return severity
    return None


def set_aside(text: str, phrases) -> bool:
    """Whether the reviewer itself said this can wait, in one of the ways the
    installation declared its reviewers say it."""
    folded = text.casefold()
    return any(p.casefold() in folded for p in phrases)


LOOSE_ADDRESS = re.compile(r"`([^`\s]+?\.[A-Za-z0-9]+):(\d+)(?:-(\d+))?`")


def addresses_in(text: str, linked=lambda text: []) -> list[tuple[str, int, int]]:
    """Every `(path, first line, last line)` a piece of prose cites: the forge's own links
    to a line, as the adapter reads them, and the loose `file.ext:12` between backticks."""
    found = list(linked(text))
    for path, first, last in LOOSE_ADDRESS.findall(text):
        found.append((path, int(first), int(last or first)))
    return found


def list_items(text: str) -> list[dict]:
    """The items of every list in a note, each with the heading it sits under — a
    reviewer's summary names its points as list items, and files what can wait under a
    heading of its own."""
    items, heading, current = [], "", None
    for line in text.splitlines():
        stripped = line.strip()
        bold = re.fullmatch(r"\*\*(.+?)\*\*:?", stripped)
        if stripped.startswith("#") or bold:
            heading = bold.group(1) if bold else stripped.lstrip("#").strip()
            current = None
            continue
        start = re.match(r"^(?:[-*+]|\d+[.)])\s+(.*)$", stripped)
        if start:
            current = {"heading": heading, "text": start.group(1)}
            items.append(current)
        elif current is not None and stripped and line[:1] in (" ", "\t"):
            current["text"] += " " + stripped
        elif not stripped:
            continue
        else:
            current = None
    return items


def same_file(a: str, b: str) -> bool:
    a, b = a.strip("/"), b.strip("/")
    return a == b or a.endswith("/" + b) or b.endswith("/" + a)


def _covered(item: dict, cited: list[tuple[str, int, int]], inline: list[dict]) -> bool:
    """Whether an inline thread of the same reviewer already carries this item: on the
    same file, and either beside the lines the item cites or saying the same words."""
    said = _words(item["text"])
    for thread in inline:
        for path, first, last in cited:
            if not same_file(path, thread["path"]):
                continue
            if thread["line"] is not None and first - NEAR <= thread["line"] <= last + NEAR:
                return True
            head = thread["words"]
            if len(head & said) >= 2 and len(head & said) >= SAID_AGAIN * len(head):
                return True
    return False


def _split_where(where: str | None) -> tuple[str | None, int | None]:
    if not where:
        return None, None
    path, _, line = where.rpartition(":")
    return (path, int(line)) if path and line.isdigit() else (where, None)


def threads_of(discussions: list[dict], marks=(), phrases=(), linked=lambda text: []) -> list[dict]:
    """The open threads of a proposal, as a round of answers takes them.

    `discussions` is what an adapter read, normalised: `{"ref", "notes": [{"author",
    "body", "where", "system", "resolvable", "resolved"}]}`, in the forge's order.

      * open is `resolvable and not resolved`, read on the note that opened it; a system
        note is nobody's comment and is left out;
      * `text` is the reviewer's words verbatim, then whatever was answered below;
      * a note with no address that says again what the same reviewer's inline threads
        say is its **summary**: it is not answered, and it is closed after the others.
        An item of a summary that cites an address no inline thread carries is a point
        made only there, and becomes a thread of the round, answered on the summary;
      * `deferred` is the reviewer's own word that the point can wait.
    """
    spoken = []
    for d in discussions:
        notes = [n for n in d.get("notes") or [] if not n.get("system")]
        if notes:
            spoken.append((d, notes))
    inline: dict[str, list[dict]] = {}
    for d, notes in spoken:
        first = notes[0]
        path, line = _split_where(first.get("where"))
        if path:
            inline.setdefault(first["author"], []).append(
                {"path": path, "line": line, "words": _words(_first_line(first["body"]))})

    out, n_threads, n_summaries = [], 0, 0

    def thread(**fields):
        nonlocal n_threads
        n_threads += 1
        out.append({"id": f"T{n_threads}", "kind": "thread", **fields})

    for d, notes in spoken:
        first = notes[0]
        if not first.get("resolvable") or first.get("resolved"):
            continue
        text = first["body"] + "".join(f"\n\n— {n['author']}:\n{n['body']}" for n in notes[1:])
        own = "\n".join(n["body"] for n in notes if n["author"] == first["author"])
        if first.get("where"):
            thread(ref=d["ref"], where=first["where"], author=first["author"],
                   severity=severity_of(first["body"], marks),
                   deferred=set_aside(own, phrases), text=text)
            continue
        items = [(item, addresses_in(item["text"], linked)) for item in list_items(first["body"])]
        mine = inline.get(first["author"]) or []
        said_again = [item for item, cited in items if cited and _covered(item, cited, mine)]
        if not said_again:
            thread(ref=d["ref"], where=None, author=first["author"],
                   severity=severity_of(first["body"], marks),
                   deferred=set_aside(own, phrases), text=text)
            continue
        n_summaries += 1
        summary = f"S{n_summaries}"
        out.append({"id": summary, "kind": "summary", "ref": d["ref"], "where": None,
                    "author": first["author"], "severity": None, "deferred": False, "text": text})
        for item, cited in items:
            if not cited or _covered(item, cited, mine):
                continue
            path, line, _ = cited[0]
            body = (f"{item['heading']}\n\n" if item["heading"] else "") + item["text"]
            thread(ref=d["ref"], where=f"{path}:{line}", author=first["author"],
                   severity=severity_of(item["text"], marks),
                   deferred=set_aside(body, phrases), text=body, from_summary=summary)
    return out


def answerable(threads: list[dict]) -> list[dict]:
    """The threads a round answers: every one but the reviewer's summaries."""
    return [x for x in threads if x.get("kind") != "summary"]


# --- the interface -----------------------------------------------------------------------

def names_item(text: str | None, item) -> bool:
    """Whether a branch name or a title carries the item's id as a whole token: `55107`
    in `55107-taxes` and in `fix: [55107] …`, never in `155107` nor in `551070`."""
    item = str(item or "").strip()
    if not item or not text:
        return False
    return bool(re.search(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(item), text, re.IGNORECASE))


def of_item(proposals: list[dict], item) -> list[dict]:
    """The open proposals that say they belong to the item — in their branch or in their
    title, where a team writes it. Never in the description: an item quoted in another
    proposal's text is not that proposal's item."""
    return [p for p in proposals if names_item(p.get("branch"), item) or names_item(p.get("title"), item)]


class Client:
    """What the method asks of a forge. An adapter implements the acts below; over one
    proposal, `list_open_threads` is the same for all, because the rules of reading are
    the method's."""

    marks: tuple = ()
    phrases: tuple = ()

    def discussions(self, proposal) -> list[dict]:
        raise NotImplementedError

    def linked(self, text: str) -> list[tuple[str, int, int]]:
        return []

    def list_open_threads(self, proposal) -> list[dict]:
        return threads_of(self.discussions(proposal), self.marks, self.phrases, self.linked)

    def reply(self, proposal, ref: str, body: str) -> None:
        raise NotImplementedError

    def resolve_thread(self, proposal, ref: str) -> None:
        raise NotImplementedError

    def rerequest_review(self, proposal) -> list[dict]:
        """Ask again every reviewer who had already reviewed. Returns `[{"reviewer",
        "state"}]` as the forge reports them afterwards."""
        raise NotImplementedError

    def proposal_state(self, proposal) -> dict:
        """`{"head", "merge_status", "pipeline", "reviewers": [{"reviewer", "state"}],
        "open_threads": [{"ref", "where", "author", "says"}]}`."""
        raise NotImplementedError

    def open_proposals(self) -> list[dict]:
        """Every open proposal of the project: `[{"number", "title", "branch", "target",
        "draft", "url"}]`."""
        raise NotImplementedError

    def proposal(self, number) -> dict:
        """One proposal, open or not: the same entry plus `"state"` — `open`, `merged`
        or `closed`."""
        raise NotImplementedError

    def number_of(self, link: str) -> str | None:
        """The number of the proposal a link points at, when it is a proposal of THIS
        project; `None` when it is anything else."""
        return None


# --- which client ------------------------------------------------------------------------

REMOTE = (re.compile(r"^(?:ssh://)?(?:[^@/]+@)?(?P<host>[^:/]+)(?::\d+)?[:/](?P<project>.+?)(?:\.git)?/?$"),)


def project_of(repo_dir: pathlib.Path) -> tuple[str, str]:
    """`(host, project path)` read from the checkout's `origin` — measured, never assumed."""
    r = subprocess.run(("git", "-C", str(repo_dir), "remote", "get-url", "origin"),
                       capture_output=True, text=True)
    url = r.stdout.strip()
    url = re.sub(r"^https?://(?:[^@/]+@)?", "", url)
    for pattern in REMOTE:
        m = pattern.match(url)
        if m:
            return m.group("host"), m.group("project")
    raise ForgeError(t("forge.no_remote", repo=repo_dir))


def client_for(forge, repo_dir: pathlib.Path, transport=None) -> Client:
    """The client of the installation's forge for one repository, or the reason there is
    none. `forge` is the configuration's `Forge`."""
    from forge_adapters import ADAPTERS
    adapter = ADAPTERS.get(forge.type)
    if adapter is None:
        raise ForgeError(t("forge.not_implemented", type=forge.type,
                           known=", ".join(sorted(ADAPTERS))))
    token = forge.token()
    if not token:
        raise ForgeError(t("forge.no_token", tokens=", ".join(forge.tokens),
                           file=forge.token_file or "forge.token_file"))
    host, project = project_of(repo_dir)
    extra = {"transport": transport} if transport else {}
    return adapter(host, project, token, marks=forge.severity_marks,
                   phrases=forge.deferral_phrases, **extra)
