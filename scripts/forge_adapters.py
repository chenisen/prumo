#!/usr/bin/env python3
"""The adapters: one class per provider, behind the interface `forge.Client`.

This file is to a provider what a preset is in `providers.py`: the one place where its
name, its routes and its vocabulary may be written. Everything else in the method asks
`forge.client_for` and knows only the five acts of the interface.

A provider without an adapter is not a failure of this file: `client_for` says so in a
sentence, and the conductor reads the threads into a file by hand.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request

from forge import Client, ForgeError, _first_line
from i18n import t


def _http(method: str, url: str, headers: dict, body: bytes | None):
    request = urllib.request.Request(url, method=method, data=body, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:    # TLS verified: never otherwise
            return answer.status, answer.read(), dict(answer.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers or {})
    except (urllib.error.URLError, OSError) as e:
        raise ForgeError(t("forge.unreachable", reason=getattr(e, "reason", e)))


class Gitlab(Client):
    """The provider `gitlab`, over its REST API and — for the one act REST does not
    have, asking for the review again — its GraphQL endpoint."""

    LINE_LINK = re.compile(r"/-/blob/[^/\s)]+/([^\s)#]+)#L(\d+)(?:-L?(\d+))?")

    def __init__(self, host: str, project: str, token: str, marks=(), phrases=(), transport=_http):
        self.host, self.project, self._token = host, project, token
        self.marks, self.phrases, self._transport = marks, phrases, transport

    # -- transport

    def _call(self, method: str, url: str, body: dict | None = None, what: str = ""):
        status, raw, headers = self._transport(
            method, url, {"PRIVATE-TOKEN": self._token, "Content-Type": "application/json"},
            json.dumps(body).encode("utf-8") if body is not None else None)
        if status in (401, 403):
            # Said as an impediment, with what was being attempted: an error body read
            # as data is a proposal with no threads.
            raise ForgeError(t("forge.denied", status=status, what=what or method,
                               detail=self._detail(raw)))
        if not 200 <= status < 300:
            raise ForgeError(t("forge.failed", status=status, what=what or method,
                               detail=self._detail(raw)))
        try:
            return json.loads(raw.decode("utf-8") or "null"), headers
        except ValueError:
            raise ForgeError(t("forge.failed", status=status, what=what or method, detail="not JSON"))

    def _detail(self, raw: bytes) -> str:
        text = raw.decode("utf-8", "replace")
        try:
            data = json.loads(text)
            text = str(data.get("message") or data.get("error_description") or data.get("error") or text)
        except (ValueError, AttributeError):
            pass
        return text.replace(self._token, "…")[:200]

    def _proposal(self, proposal) -> str:
        return (f"https://{self.host}/api/v4/projects/"
                f"{urllib.parse.quote(self.project, safe='')}/merge_requests/{proposal}")

    def _graphql(self, query: str, what: str) -> dict:
        data, _ = self._call("POST", f"https://{self.host}/api/graphql", {"query": query}, what)
        if data.get("errors"):
            raise ForgeError(t("forge.failed", status=200, what=what,
                               detail="; ".join(str(e.get("message")) for e in data["errors"])[:200]))
        return data.get("data") or {}

    # -- reading

    def linked(self, text: str) -> list[tuple[str, int, int]]:
        return [(urllib.parse.unquote(path), int(first), int(last or first))
                for path, first, last in self.LINE_LINK.findall(text)]

    def _pages(self, url: str, what: str) -> list:
        """Every page of a listing. An answer that is not a list is a failure said as
        one: read as data, it is an empty listing."""
        out, page = [], "1"
        while page:
            data, headers = self._call("GET", f"{url}{'&' if '?' in url else '?'}per_page=100&page={page}",
                                       what=what)
            if not isinstance(data, list):
                raise ForgeError(t("forge.failed", status=200, what=what, detail="not a list"))
            out += data
            page = next((v for k, v in headers.items() if k.lower() == "x-next-page"), "")
        return out

    def discussions(self, proposal) -> list[dict]:
        return [{"ref": str(d["id"]), "notes": [{
            "author": (n.get("author") or {}).get("username") or "?",
            "body": n.get("body") or "", "system": bool(n.get("system")),
            "resolvable": bool(n.get("resolvable")), "resolved": bool(n.get("resolved")),
            "where": self._where(n.get("position"))} for n in d.get("notes") or []]}
            for d in self._pages(f"{self._proposal(proposal)}/discussions", t("forge.act.read_threads"))]

    STATES = {"opened": "open", "locked": "open", "merged": "merged", "closed": "closed"}

    def _entry(self, m: dict) -> dict:
        return {"number": str(m.get("iid")), "title": m.get("title") or "",
                "branch": m.get("source_branch") or "", "target": m.get("target_branch") or "",
                "draft": bool(m.get("draft") or m.get("work_in_progress")), "url": m.get("web_url") or "",
                "state": self.STATES.get(m.get("state"), m.get("state") or "?")}

    def open_proposals(self) -> list[dict]:
        base = self._proposal("").rstrip("/")
        return [self._entry(m) for m in self._pages(f"{base}?state=opened", t("forge.act.list_proposals"))]

    def proposal(self, number) -> dict:
        data, _ = self._call("GET", self._proposal(number), what=t("forge.act.read_proposal"))
        return self._entry(data or {})

    def number_of(self, link: str) -> str | None:
        m = re.match(r"^https?://([^/]+)/(.+?)/-/merge_requests/(\d+)(?:[/?#].*)?$", (link or "").strip())
        if not m or m.group(1).lower() != self.host.lower() or m.group(2).lower() != self.project.lower():
            return None
        return m.group(3)

    @staticmethod
    def _where(position: dict | None) -> str | None:
        position = position or {}
        if position.get("new_line"):
            return f"{position.get('new_path')}:{position['new_line']}"
        if position.get("old_line"):
            return f"{position.get('old_path')}:{position['old_line']}"
        return position.get("new_path") or position.get("old_path") or None

    # -- writing

    def reply(self, proposal, ref: str, body: str) -> None:
        # On the thread, never beside it: a loose note opens a thread of its own.
        self._call("POST", f"{self._proposal(proposal)}/discussions/{ref}/notes", {"body": body},
                   what=t("forge.act.reply"))

    def resolve_thread(self, proposal, ref: str) -> None:
        self._call("PUT", f"{self._proposal(proposal)}/discussions/{ref}?resolved=true",
                   what=t("forge.act.close"))

    def _reviewers(self, proposal) -> list[dict]:
        data = self._graphql(
            '{ project(fullPath: %s) { mergeRequest(iid: %s) { reviewers { nodes { id username '
            'mergeRequestInteraction { reviewState } } } } } }'
            % (json.dumps(self.project), json.dumps(str(proposal))), t("forge.act.read_proposal"))
        nodes = ((((data.get("project") or {}).get("mergeRequest") or {}).get("reviewers") or {})
                 .get("nodes") or [])
        return [{"id": n.get("id"), "reviewer": n.get("username"),
                 "state": (n.get("mergeRequestInteraction") or {}).get("reviewState")} for n in nodes]

    def rerequest_review(self, proposal) -> list[dict]:
        out = []
        for r in self._reviewers(proposal):
            if r["state"] in (None, "UNREVIEWED"):
                out.append({"reviewer": r["reviewer"], "state": r["state"], "asked": False})
                continue
            data = self._graphql(
                'mutation { mergeRequestReviewerRereview(input: {projectPath: %s, iid: %s, userId: %s}) '
                '{ errors mergeRequest { reviewers { nodes { id username mergeRequestInteraction '
                '{ reviewState } } } } } }'
                % (json.dumps(self.project), json.dumps(str(proposal)), json.dumps(r["id"])),
                t("forge.act.rerequest"))
            answer = data.get("mergeRequestReviewerRereview") or {}
            if answer.get("errors"):
                raise ForgeError(t("forge.failed", status=200, what=t("forge.act.rerequest"),
                                   detail="; ".join(map(str, answer["errors"]))[:200]))
            after = next((n for n in (((answer.get("mergeRequest") or {}).get("reviewers") or {})
                                      .get("nodes") or []) if n.get("id") == r["id"]), {})
            state = (after.get("mergeRequestInteraction") or {}).get("reviewState")
            if state != "UNREVIEWED":
                raise ForgeError(t("forge.rerequest_not_taken", reviewer=r["reviewer"], state=state))
            out.append({"reviewer": r["reviewer"], "state": state, "asked": True})
        return out

    def proposal_state(self, proposal) -> dict:
        data, _ = self._call("GET", self._proposal(proposal), what=t("forge.act.read_proposal"))
        still = [{"ref": x["ref"], "where": x.get("where"), "author": x.get("author"),
                  "says": _first_line(x["text"])[:120]}
                 for x in self.list_open_threads(proposal)]
        return {"head": data.get("sha"), "merge_status": data.get("detailed_merge_status"),
                "pipeline": (data.get("head_pipeline") or {}).get("status"),
                "reviewers": [{"reviewer": r["reviewer"], "state": r["state"]}
                              for r in self._reviewers(proposal)],
                "open_threads": still}


# provider type (as `forge.type` spells it) -> adapter
ADAPTERS = {"gitlab": Gitlab}
