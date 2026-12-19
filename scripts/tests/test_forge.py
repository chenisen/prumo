"""The forge, read and written — with no forge there. The rules of reading are pure and
are tested over discussions written here; the adapter is tested over a transport that
answers from a table, so what is pinned is each call it makes and what it does with each
answer. No test of this suite opens a connection."""
import json
import os
import pathlib
import subprocess
import tempfile
import unittest

import forge
import forge_adapters
import providers
from i18n import t

MARKS = (("blocking", ("[blocker]",)), ("important", ("[important]",)))
PHRASES = ("goes to a debt item", "For later")
REVIEWER = "the-reviewer"


def note(body, where=None, author=REVIEWER, resolved=False, resolvable=True, system=False):
    return {"author": author, "body": body, "where": where, "system": system,
            "resolvable": resolvable, "resolved": resolved}


def discussion(ref, *notes):
    return {"ref": ref, "notes": list(notes)}


INLINE = discussion("d1", note("🔴 **[blocker] Confirm the generation after losing the answer**\n\nToday…",
                               "src/hooks/useTaxes.ts:79"))
LATER = discussion("d2", note("🟡 **[important] Reread the steps of the sale**\n\nThis point goes to a debt item.",
                              "src/hooks/useTaxes.ts:128"),
                   note("done in abc", author="the-author"))
SUMMARY = discussion("d3", note(
    "## Review of the item\n\n**Blockers**\n\n"
    "1. The answer of the generation can be lost. [hook](https://forge.invalid/g/p/-/blob/abc123/src/hooks/useTaxes.ts#L79).\n\n"
    "### For later\n\n"
    "- Reread the steps used to lock the fields. [`useTaxes.ts:93`](https://forge.invalid/g/p/-/blob/abc123/src/hooks/useTaxes.ts#L93-104).\n"
    "- Keep the HTTP status as an unknown result. [`client.ts:40`](https://forge.invalid/g/p/-/blob/abc123/src/api/client.ts#L40).\n"))


def linked(text):
    return forge_adapters.ADAPTERS["gitlab"]("h", "g/p", "tok").linked(text)


def read(*discussions):
    return forge.threads_of(list(discussions), MARKS, PHRASES, linked)


class TestWhichDiscussionIsAnOpenThread(unittest.TestCase):
    def test_open_is_resolvable_and_not_resolved_and_a_system_note_is_nobody_s(self):
        out = read(
            INLINE,
            discussion("closed", note("fixed already", "a.py:1", resolved=True)),
            discussion("loose", note("thanks!", resolvable=False)),
            discussion("system", note("changed the title", system=True)),
            discussion("system-first", note("added 1 commit", system=True), note("why this line?", "b.py:3")))
        self.assertEqual([(x["id"], x["ref"]) for x in out], [("T1", "d1"), ("T2", "system-first")])

    def test_the_text_is_the_reviewer_s_verbatim_with_what_was_answered_below(self):
        (thread,) = read(LATER)
        self.assertTrue(thread["text"].startswith("🟡 **[important] Reread the steps of the sale**\n\nThis point"))
        self.assertTrue(thread["text"].endswith("\n\n— the-author:\ndone in abc"))
        self.assertEqual((thread["where"], thread["author"], thread["kind"]),
                         ("src/hooks/useTaxes.ts:128", REVIEWER, "thread"))

    def test_the_severity_is_the_reviewer_s_mark_by_the_installation_s_map_or_nothing(self):
        out = read(INLINE, LATER, discussion("d9", note("a question about [important] things further down\n", "a.py:1")),
                   discussion("d8", note("plain words, no mark", "a.py:2")))
        self.assertEqual([x["severity"] for x in out], ["blocking", "important", "important", None])
        self.assertEqual(forge.severity_of("🔴 [bloqueante] x", MARKS), None, "another team's mark is not guessed")
        self.assertEqual(forge.severity_of("🔴 [bloqueante] x", (("blocking", ("[bloqueante]",)),)), "blocking")

    def test_set_aside_is_the_reviewer_s_own_word_in_one_of_the_declared_ways(self):
        out = read(INLINE, LATER,
                   discussion("d7", note("this must change", "a.py:1"),
                              note("could this go to a debt item?", author="the-author")))
        self.assertEqual([x["deferred"] for x in out], [False, True, False],
                         "the author asking for it is not the reviewer granting it")
        self.assertFalse(forge.threads_of([LATER], MARKS, ())[0]["deferred"], "no phrase declared, nothing set aside")


class TestTheReviewerSSummary(unittest.TestCase):
    def test_a_note_with_no_address_that_says_its_inline_threads_again_is_a_summary(self):
        out = read(INLINE, LATER, SUMMARY)
        summary = next(x for x in out if x["kind"] == "summary")
        self.assertEqual((summary["id"], summary["ref"], summary["where"]), ("S1", "d3", None))
        self.assertEqual([x["id"] for x in forge.answerable(out)], ["T1", "T2", "T3"])

    def test_a_point_made_only_in_the_summary_becomes_a_thread_answered_on_it(self):
        out = read(INLINE, LATER, SUMMARY)
        only = out[-1]
        self.assertEqual((only["id"], only["ref"], only["from_summary"], only["where"]),
                         ("T3", "d3", "S1", "src/api/client.ts:40"))
        self.assertEqual(only["text"], "For later\n\nKeep the HTTP status as an unknown result. "
                         "[`client.ts:40`](https://forge.invalid/g/p/-/blob/abc123/src/api/client.ts#L40).")
        self.assertTrue(only["deferred"], "the heading it sits under is the reviewer's word")

    def test_an_item_an_inline_thread_carries_is_not_made_a_thread_twice(self):
        """Beside the lines it cites, or — the lines apart — saying the same words: the
        second item cites 93-104 and its inline thread sits at 128."""
        out = read(INLINE, LATER, SUMMARY)
        self.assertEqual(len([x for x in out if x.get("from_summary")]), 1)

    def test_closed_inline_threads_still_tell_a_summary_from_a_comment(self):
        closed = json.loads(json.dumps([INLINE, LATER]))
        for d in closed:
            d["notes"][0]["resolved"] = True
        out = read(*closed, SUMMARY)
        self.assertEqual([x["kind"] for x in out], ["summary", "thread"])

    def test_a_general_comment_that_recaps_nothing_is_a_thread_like_any_other(self):
        """Closing a reviewer's real request unanswered, for having no address, would be
        the worst reading of all."""
        general = discussion("d4", note("Please also:\n\n- add a changelog entry\n- rename the flag"))
        other = discussion("d5", note("## My notes\n\n- see [`other.ts:3`](https://forge.invalid/g/p/-/blob/a/src/other.ts#L3)"))
        out = read(INLINE, general, other)
        self.assertEqual([(x["id"], x["kind"], x["where"]) for x in out],
                         [("T1", "thread", "src/hooks/useTaxes.ts:79"), ("T2", "thread", None), ("T3", "thread", None)])

    def test_another_reviewer_s_inline_threads_do_not_make_a_summary(self):
        mine = json.loads(json.dumps(SUMMARY))
        mine["notes"][0]["author"] = "someone-else"
        self.assertEqual([x["kind"] for x in read(INLINE, mine)], ["thread", "thread"])


class Transport:
    """Answers from a table keyed by `(method, path suffix)` and remembers every call."""

    def __init__(self, table):
        self.table, self.calls = table, []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, json.loads(body) if body else None, dict(headers)))
        for (m, part), answer in self.table.items():
            if m == method and part in url:
                status, data, *rest = answer(len([c for c in self.calls if c[0] == m and part in c[1]])) \
                    if callable(answer) else answer
                return status, json.dumps(data).encode(), (rest[0] if rest else {})
        return 404, b'{"message": "404 Not found"}', {}


def raw(id_, body, position=None, **kw):
    return {"id": id_, "notes": [{"author": {"username": REVIEWER}, "body": body, "system": False,
                                  "resolvable": True, "resolved": False, "position": position, **kw}]}


def adapter(table, token="s3cr3t-token-value"):
    transport = Transport(table)
    return forge_adapters.ADAPTERS["gitlab"]("forge.invalid", "group/sub/project", token, marks=MARKS,
                                             phrases=PHRASES, transport=transport), transport


class TestTheAdapterReads(unittest.TestCase):
    def test_it_reads_every_page_from_the_proposal_s_own_route_with_the_token_in_one_header(self):
        pages = {1: (200, [raw("a", "one", {"new_path": "x.py", "new_line": 4})], {"X-Next-Page": "2"}),
                 2: (200, [raw("b", "two", {"old_path": "gone.py", "old_line": 9, "new_line": None})], {"x-next-page": ""})}
        client, transport = adapter({("GET", "/discussions"): lambda n: pages[n]})
        out = client.list_open_threads(7)
        self.assertEqual([(x["ref"], x["where"]) for x in out], [("a", "x.py:4"), ("b", "gone.py:9")])
        self.assertEqual([c[1] for c in transport.calls], [
            "https://forge.invalid/api/v4/projects/group%2Fsub%2Fproject/merge_requests/7/discussions?per_page=100&page=1",
            "https://forge.invalid/api/v4/projects/group%2Fsub%2Fproject/merge_requests/7/discussions?per_page=100&page=2"])
        self.assertEqual(transport.calls[0][3]["PRIVATE-TOKEN"], "s3cr3t-token-value")

    def test_a_refusal_is_an_impediment_that_says_so_and_never_an_empty_proposal(self):
        """A JSON error read without its status looks like a proposal with no threads."""
        for status in (401, 403):
            client, _ = adapter({("GET", "/discussions"): (status, {"message": "insufficient_scope s3cr3t-token-value"})})
            with self.assertRaises(forge.ForgeError) as stop:
                client.list_open_threads(7)
            said = str(stop.exception)
            self.assertEqual(said, t("forge.denied", status=status, what=t("forge.act.read_threads"),
                                     detail="insufficient_scope …"))
            self.assertNotIn("s3cr3t", said, "the token is in no message")

    def test_an_answer_that_is_not_a_list_of_discussions_is_a_failure_too(self):
        for answer in ((200, {"message": "something else"}), (500, {"error": "boom"})):
            client, _ = adapter({("GET", "/discussions"): answer})
            with self.assertRaises(forge.ForgeError):
                client.list_open_threads(7)

    def test_a_link_to_a_line_is_read_as_a_path_and_its_lines(self):
        client, _ = adapter({})
        self.assertEqual(client.linked(
            "see [x](https://forge.invalid/g/p/-/blob/abc/src/app/%28auth%29/%5Bid%5D/a.ts#L79) and "
            "[y](https://forge.invalid/g/p/-/blob/abc/b.ts#L5-9)"),
            [("src/app/(auth)/[id]/a.ts", 79, 79), ("b.ts", 5, 9)])


def merge_request(iid, branch, title, **kw):
    return {"iid": iid, "source_branch": branch, "title": title, "target_branch": "main", "state": "opened",
            "draft": False, "web_url": f"https://forge.invalid/group/sub/project/-/merge_requests/{iid}", **kw}


class TestTheProposalsOfAnItem(unittest.TestCase):
    def test_an_item_is_named_by_its_id_as_a_whole_token(self):
        for text in ("55107-taxes-at-the-contract", "fix: [55107] taxes", "feature/55107", "Draft: 55107 - taxes",
                     "abc-12_55107"):
            self.assertTrue(forge.names_item(text, "55107"), text)
        for text in ("155107-other", "551070-other", "a55107b", "", None):
            self.assertFalse(forge.names_item(text, "55107"), text)
        self.assertTrue(forge.names_item("feat/proj-42-login", "PROJ-42"), "a key with letters, whatever its case")
        self.assertFalse(forge.names_item("feat/proj-421-login", "PROJ-42"))
        self.assertFalse(forge.names_item("anything", ""), "no id names nothing")

    def test_the_branch_or_the_title_say_it_and_nothing_else_does(self):
        open_ones = [{"number": "1", "branch": "55107-a", "title": "x"}, {"number": "2", "branch": "y", "title": "[55107] b"},
                     {"number": "3", "branch": "z", "title": "w", "description": "see item 55107"}]
        self.assertEqual([p["number"] for p in forge.of_item(open_ones, 55107)], ["1", "2"])

    def test_the_open_proposals_are_listed_page_by_page_in_the_method_s_words(self):
        pages = {1: (200, [merge_request(7, "55107-a", "one")], {"X-Next-Page": "2"}),
                 2: (200, [merge_request(9, "b", "Draft: two", draft=True, target_branch="homolog")], {})}
        client, transport = adapter({("GET", "/merge_requests?state=opened"): lambda n: pages[n]})
        self.assertEqual(client.open_proposals(), [
            {"number": "7", "title": "one", "branch": "55107-a", "target": "main", "draft": False, "state": "open",
             "url": "https://forge.invalid/group/sub/project/-/merge_requests/7"},
            {"number": "9", "title": "Draft: two", "branch": "b", "target": "homolog", "draft": True, "state": "open",
             "url": "https://forge.invalid/group/sub/project/-/merge_requests/9"}])
        self.assertEqual([c[1] for c in transport.calls], [
            "https://forge.invalid/api/v4/projects/group%2Fsub%2Fproject/merge_requests?state=opened&per_page=100&page=1",
            "https://forge.invalid/api/v4/projects/group%2Fsub%2Fproject/merge_requests?state=opened&per_page=100&page=2"])

    def test_a_refused_listing_is_an_impediment_and_never_no_proposals(self):
        for answer in ((403, {"message": "403 Forbidden"}), (200, {"message": "not a list"})):
            client, _ = adapter({("GET", "/merge_requests?state=opened"): answer})
            with self.assertRaises(forge.ForgeError) as stop:
                client.open_proposals()
            self.assertIn(t("forge.act.list_proposals"), str(stop.exception))

    def test_one_proposal_is_read_with_its_state_open_or_not(self):
        for state, said in (("opened", "open"), ("merged", "merged"), ("closed", "closed")):
            client, _ = adapter({("GET", "/merge_requests/7"): (200, merge_request(7, "b", "t", state=state))})
            self.assertEqual(client.proposal(7)["state"], said)

    def test_a_link_is_a_proposal_s_number_only_when_it_is_of_this_project(self):
        client, _ = adapter({})
        ours = "https://forge.invalid/group/sub/project/-/merge_requests/3255"
        for link in (ours, ours + "/diffs", ours + "#note_1", ours.replace("group", "GROUP") + "?tab=x", " " + ours):
            self.assertEqual(client.number_of(link), "3255", link)
        for link in ("https://forge.invalid/group/other/-/merge_requests/3255",
                     "https://elsewhere.invalid/group/sub/project/-/merge_requests/3255",
                     "https://forge.invalid/group/sub/project/-/issues/3255", "3255", "", None):
            self.assertIsNone(client.number_of(link), link)


class TestTheAdapterWrites(unittest.TestCase):
    def test_a_reply_goes_on_the_thread_and_never_beside_it(self):
        client, transport = adapter({("POST", "/discussions/abc/notes"): (201, {"id": 1})})
        client.reply(7, "abc", "the answer")
        method, url, body, _ = transport.calls[0]
        self.assertEqual((method, body), ("POST", {"body": "the answer"}))
        self.assertTrue(url.endswith("/merge_requests/7/discussions/abc/notes"))

    def test_closing_is_one_call_on_the_thread(self):
        client, transport = adapter({("PUT", "/discussions/abc"): (200, {"id": "abc"})})
        client.resolve_thread(7, "abc")
        self.assertTrue(transport.calls[0][1].endswith("/merge_requests/7/discussions/abc?resolved=true"))

    def test_a_write_the_forge_refused_is_said_with_the_act_it_was(self):
        client, _ = adapter({("POST", "/notes"): (403, {"message": "403 Forbidden"})})
        with self.assertRaises(forge.ForgeError) as stop:
            client.reply(7, "abc", "x")
        self.assertIn(t("forge.act.reply"), str(stop.exception))

    def reviewers(self, *states):
        return {"data": {"project": {"mergeRequest": {"reviewers": {"nodes": [
            {"id": f"gid://x/User/{i}", "username": f"r{i}", "mergeRequestInteraction": {"reviewState": s}}
            for i, s in enumerate(states)]}}}}}

    def test_the_review_is_asked_again_only_of_who_had_reviewed_and_checked_in_the_answer(self):
        def graphql(n):
            if n == 1:
                return 200, self.reviewers("REQUESTED_CHANGES", "UNREVIEWED", "REVIEWED")
            who = "gid://x/User/0" if n == 2 else "gid://x/User/2"
            return 200, {"data": {"mergeRequestReviewerRereview": {"errors": [], "mergeRequest": {"reviewers": {
                "nodes": [{"id": who, "username": "r", "mergeRequestInteraction": {"reviewState": "UNREVIEWED"}}]}}}}}
        client, transport = adapter({("POST", "/api/graphql"): graphql})
        out = client.rerequest_review(7)
        self.assertEqual([(r["reviewer"], r["asked"]) for r in out], [("r0", True), ("r1", False), ("r2", True)])
        asked = [c[2]["query"] for c in transport.calls[1:]]
        self.assertEqual(len(asked), 2)
        for query, user in zip(asked, ("gid://x/User/0", "gid://x/User/2")):
            self.assertIn('mergeRequestReviewerRereview(input: {projectPath: "group/sub/project", iid: "7", '
                          f'userId: "{user}"}})', query)

    def test_a_request_the_forge_did_not_take_is_an_error_not_a_done(self):
        def graphql(n):
            if n == 1:
                return 200, self.reviewers("REVIEWED")
            return 200, {"data": {"mergeRequestReviewerRereview": {"errors": [], "mergeRequest": {"reviewers": {
                "nodes": [{"id": "gid://x/User/0", "username": "r0",
                           "mergeRequestInteraction": {"reviewState": "REVIEWED"}}]}}}}}
        client, _ = adapter({("POST", "/api/graphql"): graphql})
        with self.assertRaises(forge.ForgeError) as stop:
            client.rerequest_review(7)
        self.assertEqual(str(stop.exception), t("forge.rerequest_not_taken", reviewer="r0", state="REVIEWED"))

    def test_the_proposal_read_back_says_head_merge_pipeline_reviewers_and_what_is_open(self):
        client, _ = adapter({
            ("GET", "/discussions"): (200, [raw("a", "still open\nmore", {"new_path": "x.py", "new_line": 4})]),
            ("GET", "/merge_requests/7"): (200, {"sha": "f" * 40, "detailed_merge_status": "mergeable",
                                                 "head_pipeline": {"status": "running"}}),
            ("POST", "/api/graphql"): (200, self.reviewers("UNREVIEWED"))})
        self.assertEqual(client.proposal_state(7), {
            "head": "f" * 40, "merge_status": "mergeable", "pipeline": "running",
            "reviewers": [{"reviewer": "r0", "state": "UNREVIEWED"}],
            "open_threads": [{"ref": "a", "where": "x.py:4", "author": REVIEWER, "says": "still open"}]})


class TestWhichClient(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.env = dict(os.environ)
        for name in ("GITLAB_TOKEN", "GLAB_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"):
            os.environ.pop(name, None)
        subprocess.run(("git", "init", "-q", str(self.root / "repo")), check=True)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)
        self.tmp.cleanup()

    def origin(self, url):
        subprocess.run(("git", "-C", str(self.root / "repo"), "remote", "remove", "origin"), capture_output=True)
        subprocess.run(("git", "-C", str(self.root / "repo"), "remote", "add", "origin", url), check=True)

    def config(self, **keys):
        return providers.config_for_tests(forge={"type": "gitlab", **keys}).forge

    def test_the_host_and_the_project_are_read_from_the_checkout_s_origin(self):
        for url in ("ssh://git@forge.invalid:2244/group/project.git", "git@forge.invalid:group/project.git",
                    "https://forge.invalid/group/project.git", "https://user@forge.invalid/group/project"):
            self.origin(url)
            self.assertEqual(forge.project_of(self.root / "repo"), ("forge.invalid", "group/project"), url)

    def test_the_token_comes_from_the_file_the_installation_declared_and_the_environment_wins(self):
        (self.root / "token").write_text("from-the-file\n", encoding="utf-8")
        cfg = self.config(token_file=str(self.root / "token"))
        self.assertEqual(cfg.token(), "from-the-file")
        os.environ["GITLAB_TOKEN"] = "from-the-environment"
        self.assertEqual(cfg.token(), "from-the-environment")

    def test_with_no_token_anywhere_there_is_no_client_and_the_reason_names_where_to_put_one(self):
        self.origin("git@forge.invalid:group/project.git")
        with self.assertRaises(forge.ForgeError) as stop:
            forge.client_for(self.config(), self.root / "repo")
        self.assertIn("forge.token_file", str(stop.exception))

    def test_a_provider_with_no_adapter_says_so_in_a_sentence(self):
        os.environ["GITHUB_TOKEN"] = "x"
        cfg = providers.config_for_tests(forge={"type": "github"}).forge
        with self.assertRaises(forge.ForgeError) as stop:
            forge.client_for(cfg, self.root / "repo")
        self.assertEqual(str(stop.exception), t("forge.not_implemented", type="github", known="gitlab"))

    def test_the_client_carries_the_installation_s_marks_and_phrases(self):
        self.origin("git@forge.invalid:group/project.git")
        os.environ["GITLAB_TOKEN"] = "x"
        client = forge.client_for(self.config(deferral_phrases=["For later"],
                                              severity_marks={"blocking": ["[blocker]"]}), self.root / "repo")
        self.assertEqual((client.phrases, client.marks, client.project),
                         (("For later",), (("blocking", ("[blocker]",)),), "group/project"))


class TestWhatAnInstallationDeclaresOfItsForge(unittest.TestCase):
    def forge(self, **keys):
        return providers.config_for_tests(forge={"type": "gitlab", **keys}).forge

    def test_by_default_nothing_is_delegated_only_a_fix_closes_and_no_phrase_is_known(self):
        f = self.forge()
        self.assertEqual((f.delegated_answers, f.close_on, f.deferral_phrases, f.token_file),
                         (False, ("fixed",), (), None))
        self.assertEqual(dict(f.severity_marks)["blocking"], ("blocking", "blocker"))

    def test_a_thread_that_waits_for_a_person_can_never_be_declared_closable(self):
        with self.assertRaises(providers.InvalidConfiguration) as stop:
            self.forge(close_on=["fixed", "needs_person"])
        self.assertIn("needs_person", str(stop.exception))
        self.assertEqual(self.forge(close_on=["fixed", "refuted", "deferred"]).close_on,
                         ("fixed", "refuted", "deferred"))

    def test_the_delegation_is_true_or_false_and_nothing_else(self):
        self.assertTrue(self.forge(delegated_answers=True).delegated_answers)
        with self.assertRaises(providers.InvalidConfiguration):
            self.forge(delegated_answers="yes")

    def test_the_token_file_is_a_path_and_a_token_written_there_is_refused(self):
        with self.assertRaises(providers.InvalidConfiguration) as stop:
            self.forge(token_file="glpat-" + "a" * 20)
        self.assertNotIn("a" * 20, str(stop.exception))
        self.assertEqual(self.forge(token_file="/keys/forge.txt").token_file, pathlib.Path("/keys/forge.txt"))


if __name__ == "__main__":
    unittest.main()
