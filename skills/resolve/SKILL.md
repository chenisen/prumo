---
name: resolve
description: Answers the open threads of a review made outside this harness — a reviewer's comments on the proposal — in ONE round, on the branch that review read, from the proposal to the proposal. Reads the open threads from the forge, gives every thread exactly one answer from a closed set (fixed with its test, refuted with an address, deferred, or a person's), has one reader who did not write the answers read them, and then — with the person's word — pushes, posts each reply on its thread, closes what the installation closes and asks for the review again. Never approves, never merges, never publishes a round that did not stand. Use when the request asks to resolve, answer, fix or address the comments, threads or change requests of a merge request or pull request, or to re-request its review. Not for the findings of this harness's own review (that is `deliver --fix`), and not for reviewing (that is task-review).
argument-hint: "--repo <repo> --item <id> --branch <branch> --proposal <number>"
---

# Resolve

One review, one round, one line per thread — read from the proposal, and taken back to it.

The question this capability answers:

> **What does each open thread of this review get — and is that answer true of the code?**

## Why it exists

Measured over one week (2026-12), on some hundred and fifty points an outside review
raised across eleven proposals: **a third of what its later rounds raised was born in
the answers to its earlier ones.** Those answers were written by hand, at the address
each thread named, and pushed with nobody reading them: a fix that missed the sibling
beside it, a new branch with no test, a point the reviewer had set aside written anyway.

And once a round had a door (4.5.0), its two ends were still by hand: the conductor read
each thread out of the forge into a file, and afterwards pushed, posted every reply,
closed every thread and asked for the review again, one HTTP call at a time. That was
where the first rounds lost their time and made their mistakes. Both ends are commands now.

## The closed set

Every thread gets **one** answer. There is no fifth.

| Answer | When | What it must carry | Code changes |
|---|---|---|---|
| `fixed` | the thread is right and the item covers it | the address; the test that goes red without the fix, or why it has none; the siblings searched | yes |
| `refuted` | the thread does not hold | the `file:line` that shows it | no |
| `deferred` | the reviewer set it aside, or it is real and beyond the item | what the follow-up item would do | no |
| `needs_person` | only a person settles it — a business rule, a criterion the item states the other way | the question, with its two sides | no |

**The item is the reference.** A thread that contradicts a criterion of the item is
never fixed on the reviewer's word alone: it is `needs_person`.

**What the review set aside is written on one ground only.** A thread the reviewer
marked for later may be `fixed` when it is the same kind of defect, on the same path of
code, as a thread of this round the reviewer did *not* set aside and the round fixes —
`sibling_of` names it. Leaving it would close the address and keep the sibling. The
reader checks that link on its own; a link that does not hold stops the round, and the
posted reply says the point had been set aside and why it went in.

## Sequence

Scripts under `${CLAUDE_PLUGIN_ROOT}/scripts/`. Four commands, and each prints the next.

**1 — Prepare, from the proposal.** Read the item first (`--item-file`), as for any
delivery: it is what decides between `fixed` and `needs_person`.

```
deliver.py prepare --repo R --item C --item-file ITEM.md --branch B --proposal N
```

It reads the proposal's **open** threads from the forge — nothing is typed by hand:

- open is a thread that can be closed and is not; a system note is nobody's comment;
- the text is the reviewer's, verbatim, with whatever was answered below it;
- the severity is read from the reviewer's own mark, and `deferred` from the reviewer's
  own words that the point can wait — both by what the installation declared its
  reviewers write (`forge.severity_marks`, `forge.deferral_phrases`), never guessed;
- the reviewer's **summary** — a note with no address that says again what its inline
  threads say — is not a thread: it is not answered, and it is closed at the end. A
  point made *only* in a summary becomes a thread of the round, answered on the summary.

The branch is the one the review read; its head is the round's base. No shape is asked:
a round of answers has no plan and no gate.

*To read the list before starting a round* — or to remove a thread taken from a summary
that repeats an inline one — `resolve.py threads --repo R --proposal N` writes the same
threads to a file, and `prepare` takes it with `--threads FILE` in place of `--proposal`.
Where the forge has no adapter, that file is written by hand
(`schemas/threads.schema.json`) and the publication is by hand too.

**2 — The workflow**, by the path `prepare` printed: `<package>/workflow-resolve.js`.
One `review-resolver` with a shell answers every thread; one `resolution-reader` that
never saw its reasoning reads the fixes and the refutations. Save the return, whole.

**3 — Conclude.**

```
deliver.py conclude --package P --result <the file the return was saved to>
```

It runs the test files the round touched and the ones named beside them — never the
whole suite, which is the proposal's pipeline's — and the profile's lint over the files
the round touched; reads each fix's test red on the round's base; judges; commits a
round that stands (one commit, the profile's format); writes `replies.json`.

**4 — Publish.** Show the person the top of the report and the dry run:

```
resolve.py publish --package P --dry-run
```

It prints every act, in order, with the text of every reply, and calls no forge. Then,
**with the person's word in this conversation** — the request "fix it, resolve the
threads and re-request the review" is that word; a round nobody asked to publish is not:

```
resolve.py publish --package P [--follow-up T2=<link of the item opened for it>]
```

In order, stopping at the first error and saying what was already done — run again, it
goes on from where it stopped and posts nothing twice:

1. **push** of the branch — refused when the tree holds anything outside a commit, or
   when the branch is not at the commit `conclude` judged;
2. **each reply**, on its own thread, with the commit where a commit answers; then the
   thread is **closed** when the installation closes that answer (`forge.close_on`).
   `needs_person` is never closed. `deferred` is closed only with the link of its
   follow-up item in the reply (`--follow-up`): open the item first;
3. the reviewer's **summaries**, closed with no reply;
4. the **review asked again** of every reviewer who had already reviewed;
5. the proposal **read back**: the threads still open and why, the merge state, the
   pipeline of the new head, the reviewers and their state.

## What holds a round

Like an incident, a short list, each with an address:

- a thread with **no answer**; a fix with neither test nor reason; a refutation with no
  address;
- a thread the review **set aside, written** without the fixed sibling it is named for —
  or with one the reader showed is not its sibling;
- answers **nobody read**;
- the reader showed a defect **survives its answer** — at the address, or at a sibling
  the fix did not reach;
- the reader showed the round **breaks what worked**;
- a test named for a fix that is **not red** on the round's base; a new red; the **lint
  red** on a file the round touched.

A held round prints the workflow to run again, with the reason inside — and its work is
in no commit yet: **never `deliver.py release` it** (the command refuses, and says how to
keep the work). A doubt of the reader is shown and holds nothing. What both agents saw
and no thread asked is listed under "after this round": an item of its own.

## What the round teaches

Each thread answered `fixed` leaves a **lesson** — what would have kept the writer from
writing that defect, as one instruction. The report lists them; a round that stands
counts them into the ledgers every writer reads before the next change (`conclude`
prints where; `lessons.py list` prints them all). A check, never a gate: a fix that left
no lesson holds nothing, and the report says how many did.

When the request names an **item** and not a proposal — or the item has more than one —
the door is `skills/resolve-by-card/SKILL.md`: it finds the proposals and conducts one
of these rounds for each.

## Who authorises what

| Act | By default | With `forge.delegated_answers: true` in `prumo.yml` |
|---|---|---|
| reading the threads, the dry run | the conductor | the conductor |
| push, replies, closing threads, asking for the review again | **a person's**: `publish` refuses, the hook blocks it; the conductor shows the dry run and the person does them | the conductor runs `publish` — **only with the person's word in this conversation** |
| opening the follow-up item of a `deferred` thread | a person's word, like any item | the same |
| the question of a `needs_person` thread | the person's | the person's |
| approving, merging, moving the item | never | never |

The delegation is an installation's, written by its owner. It never covers a round that
did not stand, a protected branch, or a moment when a review or the round itself runs —
and the hook holds each of those whatever the conductor believes.

## What it never does

- approve, merge, move the item;
- publish a round that did not stand, or any part of one;
- publish without the person's word — delegated or not;
- push, reply or close by hand, thread by thread, around `publish`;
- close a `needs_person` thread, or a `deferred` one with no follow-up item;
- write a point the review set aside that is nobody's sibling, or anything no thread asks;
- change a criterion of the item on a reviewer's word;
- run the whole suite, or raise an environment;
- answer a thread with "done" — every `fixed` has an address and a proof.

## References

- `agents/review-resolver.md`, `agents/resolution-reader.md` — the two readings
- `scripts/forge.py` — the interface and the rules of reading; `scripts/forge_adapters.py` — the providers
- `schemas/threads.schema.json` — the threads, as a file
- `skills/deliver/SKILL.md` — the delivery this round is a stage of
