#!/usr/bin/env python3
"""A round of answers, at its two ends: the threads read from the proposal, and the
answers taken back to it — and, one step before, which proposals an item has.

    resolve.py proposals --item C [--repo R ...] [--link URL ...] [--item-file FILE]
        finds the item's open proposals — the ones whose branch or title carries its id,
        in every repository of the installation that has a profile and a checkout (or in
        the ones named), plus the ones the item itself links to — and says, for each,
        how many threads wait for an answer and the `prepare` line of its round. One
        round per proposal. Reads only.

    resolve.py threads --repo R --proposal N [--out FILE]
        reads the proposal's open threads from the forge and writes them as the file
        `deliver.py prepare --threads` takes. Reads only. (`deliver.py prepare
        --proposal N` does the same inside the round.)

    resolve.py publish --package P [--dry-run] [--proposal N] [--follow-up T2=LINK ...]
        after a round that stands: pushes the branch, posts each reply on its thread,
        closes what the installation closes, closes the reviewer's summaries, asks for
        the review again, and reads the proposal back. In that order, stopping at the
        first error and saying what was already done; run again, it goes on from there.

What stays a person's. Pushing, replying and closing are a person's acts, and this
command refuses them unless the owner of the installation handed them over —
`forge.delegated_answers: true` in `prumo.yml`. Even then: never a round that did not
stand, never a protected branch, never while a review or the round itself runs, never an
approval, never a merge. `--dry-run` calls no forge and pushes nothing: it prints every
act with its text, for a person to do by hand or to read before saying yes.

In between sits the round — `deliver.py prepare … --threads|--proposal`, the workflow's
`resolve` stage, `deliver.py conclude` — which this file does not touch.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import (MissingConfiguration, InvalidConfiguration, UsageError, cfg, dir_packages,
                    dir_profiles, dir_repositories, hint_config, read_json, write_json)
from forge import ForgeError, answerable, client_for, of_item
from i18n import t

JOURNAL = "published.json"
ANSWERED = ("fixed", "refuted", "deferred")       # what gives the reviewer something to reread


# --- reading -----------------------------------------------------------------------------

def threads(args, client=None) -> int:
    client = client or client_for(cfg().forge, dir_repositories() / args.repo)
    found = client.list_open_threads(args.proposal)
    label = cfg().forge.label(args.proposal)
    if not found:
        print(t("resolve.threads.none", proposal=label))
        return 0
    out = pathlib.Path(args.out or dir_packages() / f"{args.repo}-threads-{args.proposal}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    write_json(out, found)
    print(t("resolve.threads.read", n=len(answerable(found)), proposal=label,
            summaries=len(found) - len(answerable(found))))
    for x in found:
        marks = " · ".join(m for m in (
            x.get("severity"), t("resolve.threads.set_aside") if x.get("deferred") else None,
            t("resolve.threads.from_summary", summary=x["from_summary"]) if x.get("from_summary") else None,
            t("resolve.threads.summary") if x.get("kind") == "summary" else None) if m)
        first = next((line.strip() for line in x["text"].splitlines() if line.strip()), "")
        print(f"  {x['id']:4} {x.get('where') or '—'}" + (f"  [{marks}]" if marks else ""))
        print(f"       {first[:110]}")
    print("\n" + t("resolve.threads.then", repo=args.repo, path=out))
    return 0


def repositories_read() -> list[str]:
    """Every repository the installation knows AND holds: a profile, and a checkout to
    read the project's address from."""
    return sorted(p.stem for p in dir_profiles().glob("*.yml")
                  if (dir_repositories() / p.stem / ".git").exists())


def proposals_of_item(item, repos: list[str], links: list[str], client_of) -> dict:
    """`{"proposals": [...], "unread": [{"repo", "reason"}], "unplaced": [link]}` — every
    proposal of the item, open or named by a link, each with where it was found (`by`:
    `id`, `link` or `both`) and, when open, how many threads wait. A repository the
    forge refused is said, never counted as having none."""
    found, unread, placed = [], [], set()
    for repo in repos:
        try:
            client = client_of(repo)
            mine = {p["number"]: {**p, "repo": repo, "by": "id"} for p in of_item(client.open_proposals(), item)}
            for link in links:
                number = client.number_of(link)
                if number is None:
                    continue
                placed.add(link)
                if number in mine:
                    mine[number]["by"] = "both"
                else:
                    mine[number] = {**client.proposal(number), "repo": repo, "by": "link"}
            for p in mine.values():
                if p.get("state", "open") == "open":
                    threads = client.list_open_threads(p["number"])
                    waiting = answerable(threads)
                    p.update(threads=len(waiting), set_aside=sum(1 for x in waiting if x.get("deferred")),
                             summaries=len(threads) - len(waiting))
                found.append(p)
        except ForgeError as e:
            unread.append({"repo": repo, "reason": str(e)})
    found.sort(key=lambda p: (repos.index(p["repo"]), int(p["number"]) if str(p["number"]).isdigit() else 0))
    return {"proposals": found, "unread": unread, "unplaced": [x for x in links if x not in placed]}


def proposals(args, client_of=None) -> int:
    forge = cfg().forge
    if client_of is None:
        if not forge.token():
            raise ForgeError(t("forge.no_token", tokens=", ".join(forge.tokens),
                               file=forge.token_file or "forge.token_file"))
        client_of = lambda repo: client_for(forge, dir_repositories() / repo)   # noqa: E731
    repos = list(dict.fromkeys(args.repo or repositories_read()))
    if not repos:
        raise UsageError(t("resolve.proposals.no_repository", profiles=dir_profiles()))
    links = list(dict.fromkeys(args.link or []))
    read = proposals_of_item(args.item, repos, links, client_of)
    if len(read["unread"]) == len(repos):
        raise ForgeError(t("resolve.proposals.nothing_read", reasons="; ".join(
            f"{u['repo']} — {u['reason']}" for u in read["unread"][:3])))
    out = pathlib.Path(args.out or dir_packages() / f"proposals-of-{args.item}.json")
    write_json(out, {"item": str(args.item), **read})

    opened = [p for p in read["proposals"] if p.get("state", "open") == "open"]
    waiting = [p for p in opened if p["threads"]]
    print(t("resolve.proposals.title", item=args.item, n=len(opened), repos=len(repos) - len(read["unread"]),
            waiting=len(waiting)))
    item_file = args.item_file or "<ITEM.md>"
    for p in read["proposals"]:
        label = forge.label(p["number"])
        head = (f"  {p['repo']}  {label}  {p['branch']} → {p['target']}"
                + (f"  [{t('resolve.proposals.draft')}]" if p.get("draft") else ""))
        if p.get("state", "open") != "open":
            print(head + "  — " + t("resolve.proposals.not_open", state=p["state"]))
            continue
        print(head + "  — " + (t("resolve.proposals.waiting", n=p["threads"], set_aside=p["set_aside"],
                                 summaries=p["summaries"]) if p["threads"]
                               else t("resolve.proposals.nothing_open")))
        if p["by"] == "link":
            print("      " + t("resolve.proposals.by_link_only", item=args.item))
        elif p["by"] == "id" and links:
            print("      " + t("resolve.proposals.not_linked"))
        if p["threads"]:
            print(f"      deliver.py prepare --repo {p['repo']} --item {args.item} --item-file {item_file} "
                  f"--branch {p['branch']} --proposal {p['number']}")
    for link in read["unplaced"]:
        print("  " + t("resolve.proposals.unplaced", link=link))
    for u in read["unread"]:
        print("  " + t("resolve.proposals.unread", repo=u["repo"], reason=u["reason"]))
    if not opened:
        print("\n" + t("resolve.proposals.none", item=args.item))
    elif waiting:
        print("\n" + t("resolve.proposals.then", n=len(waiting), path=out))
    return 0


# --- publishing --------------------------------------------------------------------------

def git(cwd: pathlib.Path, *args: str) -> tuple[int, str]:
    r = subprocess.run(("git", "-C", str(cwd), *args), capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def push_branch(tree: pathlib.Path, branch: str) -> None:
    code, out = git(tree, "push", "origin", f"refs/heads/{branch}:refs/heads/{branch}")
    if code != 0:
        raise ForgeError(t("resolve.push_failed", branch=branch, reason=out.splitlines()[-1] if out else code))


def compose(reply: dict, where_of: dict, link: str | None) -> str:
    """The reply as it is posted: the answer's own words; that the point had been set
    aside, when it had; the commit, where a commit answers; the follow-up item's link."""
    parts = [reply["reply"].strip()]
    if reply.get("sibling_of"):
        parts.append(t("resolve.reply.set_aside_written",
                       where=where_of.get(reply["sibling_of"]) or reply["sibling_of"]))
    if reply.get("commit"):
        parts.append(t("resolve.reply.commit", sha=reply["commit"][:10]))
    if reply["outcome"] == "deferred" and link:
        parts.append(t("resolve.reply.follow_up", link=link))
    return "\n\n".join(parts)


def running(package: pathlib.Path, branch: str) -> str | None:
    """A review, or a delivery over this branch, running now — or None."""
    import time
    import deliver
    import review
    marker = review.marker()
    if marker.exists() and time.time() - marker.stat().st_mtime < 4 * 3600:
        return str(marker)
    for m in deliver.markers():
        try:
            data = json.loads(m.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("package") == str(package) or data.get("branch") == branch:
            return str(m)
    return None


def plan_of(package: pathlib.Path, args) -> dict:
    """Everything `publish` will do, decided before the first act, from what the round
    left on disk and what the installation declared. Raises the reason when the round
    is not one that may be published."""
    man = read_json(package / "deliver-manifest.json")
    record = read_json(package / "delivery.json") if (package / "delivery.json").exists() else {}
    if not man.get("resolves") or record.get("state") != "delivered" \
            or not (package / "replies.json").exists():
        raise UsageError(t("resolve.not_standing", state=record.get("state") or "—"))
    proposal = getattr(args, "proposal", None) or man.get("proposal")
    if not proposal:
        raise UsageError(t("resolve.no_proposal"))
    forge = cfg().forge
    branch = man["branch"]["name"]
    if branch in forge.protected_branches:
        raise UsageError(t("deliver.cli.branch_protected", branch=branch))
    replies = read_json(package / "replies.json")
    silent = [r["thread"] for r in replies if not (r.get("reply") or "").strip()]
    if silent:
        raise UsageError(t("resolve.empty_reply", threads=", ".join(silent)))
    all_threads = read_json(package / "threads.json")
    by_id = {x["id"]: x for x in all_threads}
    unreferenced = [r["thread"] for r in replies if not by_id.get(r["thread"], {}).get("ref")]
    if unreferenced:
        raise UsageError(t("resolve.no_reference", threads=", ".join(unreferenced)))

    journal = read_json(package / JOURNAL) if (package / JOURNAL).exists() else {}
    links = dict(journal.get("follow_ups") or {})
    for pair in getattr(args, "follow_up", None) or []:
        thread, _, link = pair.partition("=")
        if thread not in by_id or not link.strip():
            raise UsageError(t("resolve.follow_up_unknown", pair=pair))
        links[thread] = link.strip()

    where_of = {x["id"]: x.get("where") for x in all_threads}
    acts, kept_open = [], []
    for r in replies:
        thread = by_id[r["thread"]]
        outcome, link = r["outcome"], links.get(r["thread"])
        closes = outcome in forge.close_on and outcome != "needs_person"
        why_open = None
        if outcome == "needs_person":
            why_open = t("resolve.open.needs_person")
        elif not closes:
            why_open = t("resolve.open.not_closed_here", outcome=outcome)
        elif outcome == "deferred" and not link:
            # Closing a deferral with nothing to follow it by is how a point is lost.
            closes, why_open = False, t("resolve.open.no_follow_up", thread=r["thread"])
        acts.append({"thread": r["thread"], "ref": thread["ref"], "outcome": outcome,
                     "body": compose(r, where_of, link), "close": closes,
                     "summary": thread.get("from_summary")})
        if why_open:
            kept_open.append({"thread": r["thread"], "why": why_open})
    summaries = []
    for s in (x for x in all_threads if x.get("kind") == "summary"):
        mine = [a for a in acts if a["summary"] == s["id"]]
        summaries.append({"id": s["id"], "ref": s["ref"], "close": all(a["close"] for a in mine)})
        if not all(a["close"] for a in mine):
            kept_open.append({"thread": s["id"], "why": t("resolve.open.summary_carries")})
    for a in acts:
        if a["summary"]:
            a["close"] = False            # answered on the summary, which closes once, at the end
    return {"proposal": str(proposal), "branch": branch, "repo": man["repo"],
            "workdir": man["workdir"], "head": record["branch"]["sha"],
            "wrote": record["branch"]["sha"] != man["branch"]["sha"],
            "acts": acts, "summaries": summaries, "kept_open": kept_open, "links": links,
            "rerequest": any(a["outcome"] in ANSWERED for a in acts), "journal": journal}


def tree_of(plan: dict) -> pathlib.Path:
    workdir = pathlib.Path(plan["workdir"])
    return workdir if workdir.exists() else dir_repositories() / plan["repo"]


def check_tree(plan: dict) -> None:
    """The branch is what `conclude` committed, and nothing sits outside a commit: what
    is pushed is what was judged."""
    import deliver
    tree = tree_of(plan)
    loose = deliver.uncommitted(pathlib.Path(plan["workdir"]))
    if loose:
        raise UsageError(t("resolve.tree_dirty", path=plan["workdir"], n=len(loose),
                           files=", ".join(loose[:8])))
    code, head = git(tree, "rev-parse", f"refs/heads/{plan['branch']}")
    if code != 0 or head != plan["head"]:
        raise UsageError(t("resolve.head_moved", branch=plan["branch"],
                           judged=plan["head"][:10], found=(head[:10] if code == 0 else "?")))


def show(plan: dict, label: str) -> None:
    print(t("resolve.dry.title", proposal=label))
    print("  1. " + (t("resolve.dry.push", branch=plan["branch"], sha=plan["head"][:10]) if plan["wrote"]
                     else t("resolve.dry.no_push")))
    for a in plan["acts"]:
        print("  2. " + t("resolve.dry.reply", thread=a["thread"], outcome=a["outcome"])
              + (" · " + t("resolve.dry.close") if a["close"] else ""))
        print("\n".join("       │ " + line for line in a["body"].splitlines()))
    for s in plan["summaries"]:
        print("  3. " + (t("resolve.dry.close_summary", summary=s["id"]) if s["close"]
                         else t("resolve.dry.keep_summary", summary=s["id"])))
    print("  4. " + (t("resolve.dry.rerequest") if plan["rerequest"] else t("resolve.dry.no_rerequest")))
    print("  5. " + t("resolve.dry.read_back"))
    for k in plan["kept_open"]:
        print("  " + t("resolve.stays_open", thread=k["thread"], why=k["why"]))
    print("\n" + t("resolve.dry.nothing_done"))


def report(state: dict, plan: dict) -> None:
    print("\n" + t("resolve.state.title"))
    print("  " + t("resolve.state.head", sha=(state.get("head") or "?")[:10],
                   same=t("resolve.state.same") if state.get("head") == plan["head"] or not plan["wrote"]
                   else t("resolve.state.other", sha=plan["head"][:10])))
    print("  " + t("resolve.state.merge", status=state.get("merge_status") or "?",
                   pipeline=state.get("pipeline") or "—"))
    for r in state.get("reviewers") or []:
        print("  " + t("resolve.state.reviewer", reviewer=r["reviewer"], state=r.get("state") or "?"))
    still = state.get("open_threads") or []
    print("  " + t("resolve.state.open", n=len(still)))
    why = {}
    for k in plan["kept_open"]:
        ref = next((a["ref"] for a in plan["acts"] if a["thread"] == k["thread"]), None) \
            or next((s["ref"] for s in plan["summaries"] if s["id"] == k["thread"]), None)
        why.setdefault(ref, f"{k['thread']}: {k['why']}")
    for x in still:
        print(f"    {x.get('where') or '—'}  {x.get('says') or ''}")
        print("      " + (why.get(x["ref"]) or t("resolve.open.not_of_this_round")))


def publish(args, client=None, push=push_branch) -> int:
    package = pathlib.Path(args.package)
    plan = plan_of(package, args)
    label = cfg().forge.label(plan["proposal"])
    check_tree(plan)
    if args.dry_run:
        show(plan, label)
        return 0
    if not cfg().forge.delegated_answers:
        raise UsageError(t("resolve.not_delegated", package=package))
    held = running(package, plan["branch"])
    if held:
        raise UsageError(t("resolve.run_in_progress", marker=held))

    journal = {"pushed": None, "replied": [], "closed": [], "summaries": [], "rerequested": False,
               **plan["journal"], "follow_ups": plan["links"]}
    done = []

    def did(line: str) -> None:
        done.append(line)
        write_json(package / JOURNAL, journal)
        print("✔ " + line)

    try:
        client = client or client_for(cfg().forge, dir_repositories() / plan["repo"])
        if plan["wrote"] and journal["pushed"] != plan["head"]:
            push(tree_of(plan), plan["branch"])
            journal["pushed"] = plan["head"]
            did(t("resolve.did.pushed", branch=plan["branch"], sha=plan["head"][:10]))
        for a in plan["acts"]:
            if a["thread"] not in journal["replied"]:
                client.reply(plan["proposal"], a["ref"], a["body"])
                journal["replied"].append(a["thread"])
                did(t("resolve.did.replied", thread=a["thread"], outcome=a["outcome"]))
            if a["close"] and a["thread"] not in journal["closed"]:
                client.resolve_thread(plan["proposal"], a["ref"])
                journal["closed"].append(a["thread"])
                did(t("resolve.did.closed", thread=a["thread"]))
        for s in plan["summaries"]:
            if s["close"] and s["id"] not in journal["summaries"]:
                client.resolve_thread(plan["proposal"], s["ref"])
                journal["summaries"].append(s["id"])
                did(t("resolve.did.closed_summary", summary=s["id"]))
        if plan["rerequest"] and not journal["rerequested"]:
            asked = client.rerequest_review(plan["proposal"])
            journal["rerequested"] = True
            names = ", ".join(r["reviewer"] for r in asked if r.get("asked"))
            did(t("resolve.did.rerequested", reviewers=names) if names else t("resolve.did.nobody_to_ask"))
        state = client.proposal_state(plan["proposal"])
    except ForgeError as e:
        write_json(package / JOURNAL, journal)
        print("\n" + t("resolve.stopped", reason=e))
        print(t("resolve.stopped_done", n=len(done)) if done else t("resolve.stopped_nothing"))
        print(t("resolve.stopped_again", package=package))
        return 1
    for k in plan["kept_open"]:
        print("  " + t("resolve.stays_open", thread=k["thread"], why=k["why"]))
    report(state, plan)
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    f = sub.add_parser("proposals", help=t("resolve.help.proposals"))
    f.add_argument("--item", required=True)
    f.add_argument("--repo", action="append", help=t("resolve.help.proposals_repo"))
    f.add_argument("--link", action="append", help=t("resolve.help.proposals_link"))
    f.add_argument("--item-file", dest="item_file")
    f.add_argument("--out")
    r = sub.add_parser("threads", help=t("resolve.help.threads"))
    r.add_argument("--repo", required=True)
    r.add_argument("--proposal", required=True)
    r.add_argument("--out")
    w = sub.add_parser("publish", help=t("resolve.help.publish"))
    w.add_argument("--package", required=True)
    w.add_argument("--proposal", help=t("resolve.help.proposal"))
    w.add_argument("--follow-up", dest="follow_up", action="append", metavar="T2=LINK",
                   help=t("resolve.help.follow_up"))
    w.add_argument("--dry-run", dest="dry_run", action="store_true", help=t("resolve.help.dry_run"))
    args = p.parse_args()
    hint_config(getattr(args, "package", None))
    try:
        return {"threads": threads, "proposals": proposals, "publish": publish}[args.command](args)
    except (MissingConfiguration, InvalidConfiguration) as e:
        print(t("config.impediment", reason=e))
        return 2
    except (UsageError, ForgeError) as e:
        print(t("review.stop", reason=e))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
