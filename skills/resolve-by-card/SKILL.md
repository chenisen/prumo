---
name: resolve-by-card
description: Answers every open review thread of ONE tracker item — a card, a ticket, an issue — whatever number of proposals it has. Starts from the item's id or link, finds its open merge requests or pull requests across the repositories (by the id in the branch or the title, and by the links the item itself carries), and conducts one `resolve` round per proposal that has threads waiting — each thread one answer from a closed set, each round read by someone who did not write it. Every fix leaves a lesson for whoever writes code next. Publishing each round stays the person's. Use when the request names a card, a ticket or an item and asks to resolve, answer, fix or address its review comments, change requests or threads — especially when the item has more than one proposal, or the person did not say which. With one proposal already named by its number, use `resolve`.
argument-hint: "<item id or link> [--repo <repo>]"
---

# Resolve, by the item

One item, every proposal it has, one round each.

The question this capability answers:

> **Which proposals of this item have a review waiting — and what does each open thread get?**

## Why it exists

`resolve` takes a repository, a branch and a proposal number. A person rarely has those
in hand: they have the item. And an item often has **more than one proposal** — a
back-end and the front that consumes it, a service and its client — reviewed at
different times, by different people. Asked to "answer the review of the card", the
conductor used to guess one, or to ask. Finding them is a listing a script does better.

This skill adds exactly two things to `resolve` and changes nothing of it: **the way
in** — from the item to its proposals — and **the order** of the rounds. A round is
still the one `skills/resolve/SKILL.md` describes; read that file for the closed set of
answers, for what holds a round and for what publishing does.

## Sequence

Scripts under `${CLAUDE_PLUGIN_ROOT}/scripts/`.

**1 — Read the item.** With the harness's own way to the tracker — a connector, an
export — exactly as for any delivery: the whole description, the acceptance criteria,
the comments. Write it to a file (`ITEM.md`); every round of this item takes the same
one. While reading, **collect every link to a proposal the item carries** — a field, a
comment, the description. They are the item's own word on what belongs to it.

The method calls no tracker: the item always arrives as a file somebody read.

**2 — Find its proposals.**

```
resolve.py proposals --item C --item-file ITEM.md [--link <each link the item carries>] [--repo R]
```

It reads, and only reads. In every repository of the installation that has a profile
and a checkout (or in the ones named with `--repo`):

- an **open** proposal whose **branch or title** carries the item's id, as a whole
  token, is the item's. Never the description: an item quoted in another proposal's
  text is not that proposal's item;
- a proposal the item **links to** is the item's too, whatever its branch says. One
  that is merged or closed is said and left out;
- for each open one: how many threads wait for an answer, how many of those the
  reviewer set aside, how many summaries — and the `deliver.py prepare` line of its round.

Read what it prints before going on. Three lines of it are for a person, and you say
them rather than decide them:

- **`NOT READ: <repo> — <reason>`** — the forge refused that repository. It is not "no
  proposal there". Say it; go on with the rest only if the person's request does not
  depend on it.
- a proposal that **carries the id and is not among the item's links** — or the other
  way round, **named by the link and carrying no id**. The two sources disagree: show
  both lines and ask which proposals the round covers. One question, once.
- a link that is **a proposal of no repository read here** — another forge, a
  repository with no profile. Say it.

With nothing to ask, go on. No proposal with a thread waiting: say so, and stop.

**3 — One round per proposal**, in the order printed, **one at a time**. For each, run
the line the listing printed and conduct the round exactly as `resolve` does:

```
deliver.py prepare --repo R --item C --item-file ITEM.md --branch B --proposal N
Workflow({scriptPath: '<package>/workflow-resolve.js'})
deliver.py conclude --package P --result <the workflow's return>
```

One round does not wait for another to be published: each has its own worktree, its own
commit, its own report. But **what one round learns of the item, the next one reads**:

- a thread on one proposal whose fix **changes what another proposal of the same item
  consumes** — a field of a response, a route, a shared type — is not fixed alone. It is
  `needs_person`, with both proposals named in the question, unless the other
  proposal's round carries the matching change;
- a round that was **held** does not stop the others. Run it again when the others are
  done, with the reason it printed.

**4 — One summary, for the item.** After the last round, in the installation's language
and before any publishing:

- one line per proposal: its threads by answer — fixed, refuted, deferred, a person's —
  and whether the round stands;
- **what is a person's**, first and together: every `needs_person` question, across the
  proposals, each with its two sides;
- every `deferred` thread that still needs its follow-up item opened;
- **what the rounds taught** (below).

**5 — Publish, with the person's word, one proposal at a time.**

```
resolve.py publish --package P --dry-run
resolve.py publish --package P [--follow-up T2=<link>]
```

Show the dry run of **each** round. The person's word is per proposal unless they say,
in so many words, that it covers every one listed. Everything `resolve` says about
publishing holds here unchanged: refused without `forge.delegated_answers: true`, and
**even with it, only with the person's word in this conversation**; never a round that
did not stand; never an approval, never a merge.

When every round is published, run step 2 again: it is the item read back — what is
still open on each proposal, and why.

## What the rounds teach

Every thread a round answers `fixed` leaves a **lesson**: what would have kept the
writer from writing that defect, as one instruction to a writer who never saw the code.
A reviewer naming a defect in code this harness delivered, fixed with a test, is the
strongest thing the method learns about its own writing — and it used to be spent on
one proposal.

- A round that **stands** counts its lessons into the ledgers (`conclude` prints where):
  one per repository, and one for what holds in any repository (`method`). A lesson that
  an earlier round already left is counted again, not written twice.
- From then on, **every writer reads them** — `change-writer`, `incident-fixer` and the
  next `review-resolver` receive the standing lessons of the repository and of the
  method with their request, the ones seen on more than one delivery first.
- They are **a check, never a gate**: no round is held for a lesson, and no delivery is
  widened for one.
- `lessons.py list` prints them. A lesson **seen on two deliveries or more** is a
  pattern: say so in the summary of step 4, as a candidate to become text in a writer
  agent or in the repository's profile. Once it is written there, `lessons.py retire`
  takes it out of the reading — and a retired lesson that a review meets again stands
  again, by itself.

In the summary, list the lessons the rounds left — the report of each round has them —
and name the ones that were `again`: those are the defects this harness keeps writing.

## What this never does

- **Guess a proposal.** The listing decides; a disagreement between the id and the
  item's links is a question to the person.
- **Read the tracker.** The item arrives as a file, and so do its links.
- **Answer two proposals in one round**, or carry a fix of one proposal into another's
  branch.
- **Publish without the person's word** — delegated or not.
- **Move the item**, approve or merge.

## Voice

Answer in the installation's language. The listing, the summary and the lessons are read
by a person deciding what to publish: say which proposals, how many threads, what is
theirs — before anything else.
