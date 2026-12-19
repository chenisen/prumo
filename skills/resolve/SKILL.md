---
name: resolve
description: Answers the open threads of a review made outside this harness — a reviewer's comments on the proposal — in ONE round, on the branch that review read. Every thread gets exactly one answer from a closed set (fixed with its test, refuted with an address, deferred, or a person's), one reader who did not write the answers reads them before anything is pushed, and the report is one line per thread with the reply ready to post. Never pushes, never posts a reply, never closes a thread, never merges on its own. Use when the request asks to resolve, answer, fix or address the comments, threads or change requests of a merge request or pull request. Not for the findings of this harness's own review (that is `deliver --fix`), and not for reviewing (that is task-review).
argument-hint: "--repo <repo> --item <id> --branch <branch> [the proposal's number or URL]"
---

# Resolve

One review, one round, one line per thread. Then it stops: **the push and the replies
are a person's.**

The question this capability answers:

> **What does each open thread of this review get — and is that answer true of the code?**

## Why it exists

Measured over one week (2026-12), on some hundred and fifty points an outside review
raised across eleven proposals: **a third of what its later rounds raised was born in
the answers to its earlier ones.** Those answers were written by hand, at the address
each thread named, and pushed with nobody reading them: a fix that missed the sibling
beside it, a new branch with no test, a point the reviewer had set aside written
anyway. This round is the door those answers did not have.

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

## Sequence

Scripts under `${CLAUDE_PLUGIN_ROOT}/scripts/`. Three commands, and each prints the next.

**0 — Read the threads.** This harness calls no forge: you read the proposal's **open**
threads with the tools this session has, and write them to a file, one entry each:

```json
[
  {"id": "T1", "where": "src/orders/guard.py:42", "author": "the reviewer",
   "severity": "blocking", "deferred": false,
   "text": "what the reviewer wrote, verbatim, with any reply that followed"}
]
```

- `id` is yours for the round (`T1`, `T2`, …); keep the forge's own thread id beside it,
  outside the file — you need it to post the reply.
- `text` is **verbatim**. A summary loses the sentence that said "this can wait".
- `deferred: true` when the reviewer itself set the point aside. It will not be written.
- Only threads still open. A thread already answered and closed is not in the round.
- Read the item too (`--item-file`), as for any delivery: it is what decides between
  `fixed` and `needs_person`.

**1 — Prepare.**

```
deliver.py prepare --repo R --item C --item-file ITEM.md --branch B --threads THREADS.json
```

The branch is the one the review read; its head is the round's base. No shape is asked:
a round of answers has no plan and no gate.

**2 — The workflow**, by the path `prepare` printed: `<package>/workflow-resolve.js`.
One `review-resolver` with a shell answers every thread; one `resolution-reader` that
never saw its reasoning reads the fixes and the refutations. Save the return, whole.

**3 — Conclude.**

```
deliver.py conclude --package P --result <the file the return was saved to>
```

It runs the test files the round touched and the ones named beside them — never the
whole suite, which is the proposal's pipeline's — reads each fix's test red on the
round's base, judges, commits a round that stands (one commit, the profile's format),
and writes `replies.json` beside the package.

## What holds a round

Like an incident, a short list, each with an address:

- a thread with **no answer**; a fix with neither test nor reason; a refutation with no
  address;
- answers **nobody read**;
- the reader showed a defect **survives its answer** — at the address, or at a sibling
  the fix did not reach;
- the reader showed the round **breaks what worked**;
- a test named for a fix that is **not red** on the round's base; a new red; a red lint.

A held round prints the workflow to run again, with the reason inside. A doubt of the
reader is shown and holds nothing. What both agents saw and no thread asked is listed
under "after this round": an item of its own, never a line of this one.

## Telling the person

Show the top of the report as it is: the count per answer, **what is theirs to decide
first**, then one line per thread with its reply. Then **stop**. With their word, and
only then, each of these is a separate act:

1. **push** the branch;
2. **post each reply** of `replies.json` on its thread — the text as written, plus the
   commit where `commit` is set; a reply the person edits is posted as edited;
3. **close** the threads whose `close` is true, when the forge leaves that to the
   author; a refuted, deferred or person's thread stays open for whoever opened it;
4. for each `deferred`: open the follow-up item, and put its link in the reply;
5. for each `needs_person`: put the question to whoever owns the item; nothing was
   written for it, and the next round answers it.

A reply is never posted for a round that did not stand.

## What it never does

- push, post, close a thread, approve, merge, move the item;
- write a point the review set aside, or anything no thread asks;
- change a criterion of the item on a reviewer's word;
- run the whole suite, or raise an environment;
- answer a thread with "done" — every `fixed` has an address and a proof.

## References

- `agents/review-resolver.md`, `agents/resolution-reader.md` — the two readings
- `schemas/threads.schema.json` — the file of step 0
- `skills/deliver/SKILL.md` — the delivery this round is a stage of
