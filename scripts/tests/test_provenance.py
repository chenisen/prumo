"""A review relates only to its own item and its own proposal.

Found on 2026-11-04. The agents hold `Read`, `Grep` and `Glob` over the whole workspace,
and the reports root lives there: asked for a manual script per class, a planner anchored
on the report of a SIBLING review sitting in the same repository and wrote fifteen scripts
for the previous item's SHAs. Plausible line by line, and about the wrong delivery.

The first attempt was a sentence in the prompt asking the agent not to. This file exists
because that is not a guarantee — the same reason escaping is done in code.
"""
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from provenance import HANDED_TO_REVIEWERS, foreign_references, check

OWN = {
    "repo": "repo-x",
    "origin": "refs/merge-requests/821/head",
    "base": {"sha": "aaaa1111bbbb2222cccc3333dddd4444eeee5555"},
    "merge_base": "bbbb2222cccc3333dddd4444eeee5555ffff6666",
    "head_sha": "cccc3333dddd4444eeee5555ffff6666aaaa7777",
    "item": {"id": "12346"},
}

ITEM = ("# Item 12346\n\nSegundo de 2 cards; segue o padrão de testes definido no "
        "item 12345.\n")


def package(manifest=None, item=ITEM):
    d = pathlib.Path(tempfile.mkdtemp())
    (d / "manifest.json").write_text(json.dumps(manifest or OWN), encoding="utf-8")
    if item is not None:
        (d / "item.md").write_text(item, encoding="utf-8")
    return d


class TestItSpeaksOnlyAboutThisReview(unittest.TestCase):
    def test_its_own_shas_are_not_foreign(self):
        text = ("rodada contra o diff bbbb2222cccc..cccc3333dddd, base "
                "aaaa1111bbbb2222cccc3333dddd4444eeee5555")
        self.assertEqual([], foreign_references(text, package()))

    def test_a_sha_from_another_delivery_is_caught(self):
        """The real signal. In the contamination this was written for, the planner's
        scripts carried the neighbouring review's two SHAs and nothing else gave it
        away."""
        found = foreign_references("git diff aaaa1111bbbb..dead9999beef", package())
        self.assertEqual([{"kind": "sha", "value": "dead9999beef"}], found)

    def test_another_proposal_number_is_caught_in_this_forges_ref_shape(self):
        found = foreign_references("refs/merge-requests/820/head", package())
        self.assertIn({"kind": "proposal", "value": "820"}, found)

    def test_the_forges_ref_shape_comes_from_the_origin_not_from_a_guess(self):
        """Another forge publishes proposals under another ref path. The shape is read
        from the origin the resolver wrote, so the check follows whatever this
        installation declared instead of a path this method hard-codes."""
        other_shape = dict(OWN, origin="refs/some-other-shape/821/from")
        found = foreign_references("refs/some-other-shape/820/from",
                                   package(other_shape))
        self.assertIn({"kind": "proposal", "value": "820"}, found)

    def test_an_item_the_ITEM_ITSELF_names_is_not_foreign(self):
        """The asymmetry that keeps this from crying wolf: item 12346 really does say
        'segue o padrão do item 12345', and a finding may quote it."""
        found = foreign_references("segue o padrão de testes do item 12345", package())
        self.assertEqual([], found)

    def test_an_item_that_appears_from_nowhere_is_caught(self):
        found = foreign_references("revisão do item 70707", package())
        self.assertEqual([{"kind": "item", "value": "70707"}], found)

    def test_beside_a_short_id_a_line_a_count_and_an_amount_are_not_items(self):
        """Item 15: `conduct.ts:93`, 65 tests and R$ 20 are not items 93, 65 and 20."""
        short = package(dict(OWN, item={"id": "15"}), "# 15\n\nO condutor para.\n")
        self.assertEqual([], foreign_references(
            "src/conduct.ts:93 grava; linhas 76 e 79; 65 testes; limite de R$ 20; item 15", short))

    def test_beside_a_short_id_a_written_reference_is_still_caught(self):
        short = package(dict(OWN, item={"id": "15"}), "# 15\n\nO condutor para.\n")
        self.assertEqual([{"kind": "item", "value": "16"}],
                         foreign_references("o mesmo defeito do item 16", short))
        self.assertEqual([{"kind": "item", "value": "42"}],
                         foreign_references("ver #42 para o contexto", short))

    def test_a_sha_the_item_itself_names_is_not_foreign(self):
        """2026-11-17: an item comment named a commit of its own branch, the planner
        quoted it, and the conclude stopped as if it were another review's."""
        quoted = package(item=ITEM + "\nCorrigido em 7e5f20fd2 na branch.\n")
        self.assertEqual([], foreign_references("como diz o item, 7e5f20fd2 corrige", quoted))
        self.assertEqual([{"kind": "sha", "value": "9d76107c7"}],
                         foreign_references("o commit 9d76107c7 de outra revisão", quoted))

    def test_beside_a_long_id_a_round_quantity_is_not_an_item(self):
        """2026-11-06: a manual plan's ">10000 linhas" (100 pages of 100) stopped a
        conclude as 'another item'. Running the agent again would have written the same
        arithmetic, so the remedy cannot be the one for a contaminated run."""
        self.assertEqual([], foreign_references(
            "acima de 10000 linhas; teto de 20000 registros; >70707 ms; ~80808 bytes", package()))

    def test_beside_a_long_id_a_round_number_written_as_a_reference_is_still_an_item(self):
        self.assertEqual([{"kind": "item", "value": "50000"}],
                         foreign_references("o mesmo defeito do item 50000", package()))
        self.assertEqual([{"kind": "item", "value": "70707"}],
                         foreign_references("ver #70707", package()))

    def test_a_long_number_behind_a_colon_is_an_address(self):
        self.assertEqual([], foreign_references("gerado.sql:70707 muda o índice", package()))

    def test_a_plain_number_is_not_a_sha(self):
        """`188523` is a pipeline id and `42` a count. Hex with no letter is a number."""
        self.assertEqual([], foreign_references(
            "pipeline 188523, 67 testes, 135 asserções, 42/43 linhas", package()))

    def test_short_hex_is_not_a_sha(self):
        """Below eight characters it collides with ordinary hex in code."""
        self.assertEqual([], foreign_references("mask 0xff, colour #a1b2c3", package()))


class TestTheFileLevelCheck(unittest.TestCase):
    def test_a_clean_file_passes(self):
        d = package()
        f = d / "scripts_manual.json"
        f.write_text(json.dumps([{"goal": "diff bbbb2222cccc..cccc3333dddd"}]),
                     encoding="utf-8")
        self.assertEqual([], check(d, [f]))

    def test_a_contaminated_file_is_named_with_what_gave_it_away(self):
        d = package()
        f = d / "scripts_manual.json"
        f.write_text(json.dumps([{"goal": "diff aaaa1111bbbb..dead9999beef"}]),
                     encoding="utf-8")
        problems = check(d, [f])
        self.assertEqual(1, len(problems))
        self.assertIn("scripts_manual.json", problems[0])
        self.assertIn("dead9999beef", problems[0])

    def test_a_file_that_is_not_there_is_not_a_problem(self):
        d = package()
        self.assertEqual([], check(d, [d / "absent.json"]))


class TestWhatTheSpineHandedOverIsNotForeign(unittest.TestCase):
    """Replay of 2026-12-07: a reviewer's nit said "the pattern item 12300 took out of this
    path", the review's item never named 12300, and the conclude stopped. The id came from
    the repository's own profile — an anchor's note — which the workflow inlines whole into
    every reviewer's prompt. Running the reviewer again, the remedy the stop prints, hands
    it the same profile."""

    PROFILE = ("anchors:\n  A10:\n    cards:\n    - 12300\n    note: >-\n"
               "      Item 12300 (commit feed1234beef) took the read out of the loop.\n")
    QUOTE = "the pattern item 12300 (commit feed1234beef) took out of this path"

    def handed(self):
        d = package()
        (d / "profile.yml").write_text(self.PROFILE, encoding="utf-8")
        return d

    def test_a_reviewer_quoting_the_profile_speaks_about_this_review(self):
        found = foreign_references(self.QUOTE, self.handed(), handed=HANDED_TO_REVIEWERS)
        self.assertEqual([], found)

    def test_an_id_the_profile_never_names_is_still_caught(self):
        found = foreign_references("revisão do item 70707, diff dead9999beef",
                                   self.handed(), handed=HANDED_TO_REVIEWERS)
        self.assertEqual([{"kind": "sha", "value": "dead9999beef"},
                          {"kind": "item", "value": "70707"}], found)

    def test_who_was_not_handed_the_profile_may_not_quote_it(self):
        """The manual planner gets the anchors without their cards and is told an id in
        a note is history, never to be written in a script: for its file the stop is that
        instruction done in code."""
        found = foreign_references(self.QUOTE, self.handed())
        self.assertEqual([{"kind": "sha", "value": "feed1234beef"},
                          {"kind": "item", "value": "12300"}], found)

    def test_the_file_level_check_takes_what_was_handed(self):
        d = self.handed()
        f = d / "findings.json"
        f.write_text(json.dumps([{"claim": self.QUOTE}]), encoding="utf-8")
        self.assertEqual([], check(d, [f], handed=HANDED_TO_REVIEWERS))
        self.assertEqual(1, len(check(d, [f])))

    def test_the_conclude_reads_each_file_against_what_its_author_was_handed(self):
        import review
        d = self.handed()
        for name in ("findings.json", "conventions_observed.json", "scripts_manual.json"):
            (d / name).write_text(json.dumps([{"claim": self.QUOTE}]), encoding="utf-8")
        problems = review.outputs_about_another_review(d)
        self.assertEqual(1, len(problems))
        self.assertIn("scripts_manual.json", problems[0])

    def test_a_package_without_the_handed_files_keeps_the_old_rule(self):
        found = foreign_references("revisão do item 70707", package(),
                                   handed=HANDED_TO_REVIEWERS)
        self.assertEqual([{"kind": "item", "value": "70707"}], found)


if __name__ == "__main__":
    unittest.main()


class TestTheDeliverysOwnHexIsNotForeign(unittest.TestCase):
    """A finding quotes the diff as its evidence, and a diff legitimately carries hex
    that is nobody's commit — a fixture secret in a test, an example hash. Flagging it
    stopped a real conclude on 2026-11-05: the finding was about this very delivery,
    quoting the one text it is required to quote."""

    FIXTURE = "0123456789abcdef0123456789abcdef"

    def test_hex_quoted_from_the_diff_is_this_reviews_own_text(self):
        d = package()
        (d / "diff.patch").write_text(
            f"+    private const SECRET = '{self.FIXTURE}';\n", encoding="utf-8")
        refs = foreign_references(f"the test hardcodes `{self.FIXTURE}` as key material", d)
        self.assertEqual([], [r for r in refs if r["kind"] == "sha"])

    def test_a_sibling_sha_is_still_caught_even_with_a_diff_present(self):
        d = package()
        (d / "diff.patch").write_text("+ nothing hex here\n", encoding="utf-8")
        refs = foreign_references("verified at 99998888777766665555444433332222111100ff", d)
        self.assertEqual("sha", refs[0]["kind"])

    def test_a_package_with_no_diff_keeps_the_old_rule(self):
        refs = foreign_references(f"mentions {self.FIXTURE}", package())
        self.assertEqual("sha", refs[0]["kind"])
