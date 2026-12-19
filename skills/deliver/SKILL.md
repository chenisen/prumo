---
name: deliver
description: Delivers ONE item as the smallest change that pays for it — cuts the item its own worktree, has an agent with a shell write the change and run the tests it touches until they are green, checks what landed once (by its size: the test files it touched, or the whole suite), commits with a pathspec, and hands the branch to task-review. Evidence is collected once, after the item is done. Never approves its own work, never pushes, never merges, never moves the item. Use when the request names an item and asks to deliver, fix, implement or pay it. Not for reviewing (that is task-review).
---

# Deliver

One item, one worktree, one branch. Then `task-review`. **Who writes does not approve.**

The question this capability answers:

> **What is the smallest change that delivers this item, and what proves it?**

## The four things that keep it fast and honest

1. **The agents execute.** The writer has a shell: it edits the code itself, runs the
   tests it touches, reads what they print and fixes what it wrote, until it is green.
   No script is written to write code. The conductor runs three things per item — one
   prepare, one workflow call, one conclude — and composes nothing in between.
2. **Every item has its own worktree.** The person's checkout is never touched, and
   several items are delivered in one repository at once, each judged by its own marker.
3. **The size decides what is paid.** A small change is checked by the test files it
   touched and read by no sceptic; a larger one runs the whole suite — **once**. The
   base is never measured up front: only when the branch turns something red.
4. **Evidence comes last.** What the tests and the checks hold is the quality. Showing
   the change — an environment raised, a screen captured — happens once per item, after
   its last task is delivered, and decides nothing.

## Rules

Each rule has a test that fails when it is broken (`scripts/tests/test_deliver.py`,
`test_deliver_backbone.py`, `test_deliver_hook.py`, `test_run.py`).

| # | Rule | Held by |
|---|---|---|
| R1 | **One item per run.** An item asking two things stops and asks for the cut. | script |
| R2 | **Measure before touching.** Every premise of the item becomes `holds`, `fails` or `not_assessable`, with `file:line`. A story is measured by its design, which a person approves. | `premise-surveyor`, `task-planner` |
| R3 | **A failed premise records, it does not erase.** A central premise that fails is a stop, before anything is written; a writer that finds the code other than assumed returns `blocked`. | script + writer |
| R4 | **Red before green.** The writer sees its test red, then green. `conclude` reads it once more over the base's production files, the changed test files only: nothing red there is a test that passes without the change, and blocks. A coverage gap is proven by the mutant its test kills. | writer runs, script checks once |
| R5 | **Smallest diff that pays the item.** No drive-by refactor, rename or whole-file formatting. A file the measurement did not name, or outside the roots the kind writes, is declared in the report — a warning, never a stop. | writer + `scope_guard` over the diff |
| R6 | **The size decides the suite.** Small: the test files the change touched, plus the ones the measurement named beside them. Otherwise: the whole suite, once. A wide path is never small. | `shape.size_of` |
| R7 | **Baseline by name, and only when needed.** A green branch owes no baseline. A red one is compared by name against the base — measured then, or reused from a package that measured the same tree. A new red stops. | script |
| R8 | **Predicted versus executed.** A suite that did not finish is not green. | script |
| R9 | **One commit per step**, in the profile's `commit_format`. Never `git add -A`; always a pathspec. A story's writer commits its own task. | hook + script |
| R10 | **Budget, where the repository declares one.** `max_files` and `max_lines` from the profile, scaled by the shape, are the size the agents aim for. A delivery over it is declared in the record and the report — a warning, never a stop. The method defaults none. | script |
| R11 | **Stopping is a result.** `blocked`, with a reason and the next owner, weighs as much as `delivered`. | judge |
| R12 | **Evidence illustrates, once, at the end.** No environment for showing a change is raised while the work is open; nothing the evidence finds changes the state. | route + `evidence-collector` |

And the three rules every capability of the prumo holds: **the method knows no
repository** (suite, base, container, commit convention, budget, sizes — all from the
profile); **the method knows no provider** (`prumo.yml`); **what could not be measured
is declared**.

## What it never does

- push, merge, move the item, approve;
- land on a protected branch (`forge.protected_branches`): the delivery is cut *from* one, never *on* one;
- write inside the worktree before a gated plan was approved;
- run the whole suite more than once per item, or at all for a small one or an incident;
- raise an environment to *show* the change before the item is delivered;
- write a script that writes code;
- invent a premise, a kind or a profile block that is not there.

The hook holds the first three from outside while the delivery's marker exists — one per
delivery, in `.claude/.prumo-deliver-ativo.d/` — and only inside THAT delivery's worktree
(pushing its branch, from anywhere). The rules above hold them from inside. Both,
because the model can err and an item can carry text that tries.

## The shape and the size

The item's **shape** — `debt`, `bug`, `hotfix`, `incident`, `refactor`, `story`, `epic` — is the
tracker's type mapped in `prumo.yml` (`--type`), or `--shape`; never inferred from the
text. It decides whether a person approves a plan before a line is written, which kinds
may deliver it and how much diff it buys. `reference/shapes.md` is the table.

The **size** is what the change touches, computed — `small`, `standard`, `large` — from
the files and lines of the diff, the profile's `delivery.small` (3 files and 80 lines
when absent) and its `delivery.wide_paths`. It decides the sceptic and the suite:

| Size | When | Sceptic | What `conclude` runs |
|---|---|---|---|
| `small` | a shape with no gate, inside `delivery.small`, no wide path | no | the test files the change touched + `related_tests` |
| `standard` | everything else that is one item | once | the whole suite, once |
| `large` | a story | no — the review reads the branch | the whole suite, once, over all its tasks |

An `incident` is the exception to that table: whatever its size, it is checked by the
test files it touched and the ones the fixer named beside them, and its reader stands
where the sceptic would.

A profile with no `checks.suite.files_command` cannot run named test files: every
delivery there runs the whole suite, and the fix is one line in the profile.

## Inputs

A missing input is a stop that names everything missing at once:

| You do not know | Ask for |
|---|---|
| which repository | its name under `paths.repositories` |
| which item | the item URL or id, and the `--item-file` read from it |
| the shape | `--type <tracker type name>` mapped in `prumo.yml`, or `--shape` |
| the kind, when the item does not say | one of `reference/delivery-kinds.md`, or `unsupported` |
| the base, when the profile names none | the branch to measure against |

Not a stop, but read before `prepare` whenever the item has a parent, siblings or
predecessors: the comments on them that carry a decision — `#decision` markers and the
answers a person gave in prose — written to a file and passed as `--related-file`. A
question those decisions answer is answered; the design of a story once put back to a
person a question a sibling's comment had settled the day before.

A profile without a `delivery:` block is `not_assessable`, and the stop hands
`derive_profile.py <repo> --delivery` ready to paste. Never a default.

## Sequence

Scripts under `${CLAUDE_PLUGIN_ROOT}/scripts/`. Each step prints the next. A workflow
step is a script the package already holds — `<package>/workflow-<stage>.js`, the deliver
workflow with the package's arguments and the stage inside — run by its path, with no
`args`. Save each workflow return, whole, to the file the step names.

**An item with no gate** (`debt`, `bug`, a fix) — three steps:

```
deliver.py prepare --repo R --item C --item-file ITEM.md (--type T | --shape S) [--kind K] [--branch B] [--related-file RELATED.md]
    resolves the shape and the base, cuts the branch in its own worktree, marks. Runs no suite.
Workflow({scriptPath: 'P/workflow-deliver.js'})
    premise-surveyor measures → the size is read → change-writer writes and runs its tests
    → proof-skeptic, unless the item is small          → save the return to <package>/workflow-result.json
deliver.py conclude --package P --result P/workflow-result.json
    scope and budget over the diff, as warnings · the proof over
    the changed test files · the suite the size asks · lint · judge · one commit ·
    record and report · marker off
```

**An incident** — production is failing; three steps, and nobody is waited for before the fix:

```
deliver.py prepare --repo R --item C --item-file ITEM.md --shape incident
    cuts the branch from the profile's `hotfix_base`, in its own worktree. No plan, no gate.
Workflow({scriptPath: 'P/workflow-incident.js'})
    incident-fixer: symptom → root cause, with an address → the test that reproduces it, red
    → the smallest fix at the cause, green → incident-reader reads the change, once, blind
                                                        → save the return to <package>/workflow-result.json
deliver.py conclude --package P --result P/workflow-result.json
    the proof over the changed test files · the tests it touched and the ones beside them,
    never the whole suite · lint · judge · one commit · the report, cause on top
```

The item of an incident is the symptom: what production shows, where, since when, and
the change it began after when somebody knows. `conclude` ends at a person's push — the
report says so in its last line — and `task-review` reads the branch afterwards, never
before. What holds an incident, and what does not: `reference/shapes.md`.

**A shape a person approves** (`hotfix`, `refactor`) — the gate sits between two stages:

```
prepare → Workflow P/workflow-measure.js → deliver.py plan --package P --measure <its return>
→ /prumo:approve P, by a person → Workflow P/workflow-write.js → deliver.py conclude --package P --result <its return>
```

**A story** — designed, approved, written task by task in one call, checked once:

```
prepare --shape story → Workflow P/workflow-design.js → deliver.py plan --package P --design <its return>
→ /prumo:approve P → Workflow P/workflow-tasks.js → deliver.py conclude --package P --result <its return>
```

**After the item is delivered** — and, on the `run` route, after the review approved:

```
Workflow P/workflow-evidence.js   only when the profile declares `delivery.evidence`
deliver.py evidence --package P [--collected <its return>]
deliver.py release  --package P      the worktree goes, the branch stays
                                     refused while the worktree holds work in no commit — a held
                                     round's work is there; `--force` discards it, said out loud
```

`plan` and `conclude` write what the next stage needs into `workflow-args.json` — the
measurement, the design, the tasks already written, a blocked attempt's reason — and
write the next stage's script from it, printing its invocation.

**What the writer runs is the profile's.** `prepare` resolves `checks.suite.files_command`
and `checks.lint.command` for the worktree and hands them over; nothing else is run by
an agent, and the whole suite is the script's. A wrapper can swallow an exit code, so
every result is read from the output (`failure_pattern`, `red_name_pattern`). A check
runs for 900 s unless the profile declares its own `timeout_seconds`.

**Where it runs is a worktree**, `.worktrees/<branch>` inside the repository. `{workdir}`
in a check's command names that tree as the executor sees it, through
`delivery.path_map` when the suite runs in a container; what git does not hold arrives
by `worktree_setup`, one plain command per line, nothing chained. A profile whose suite
cannot reach a worktree says `worktree: false`, and each prepare says so.

## A blocked attempt, written again

A `blocked` delivery leaves the tree as it is, and `conclude` leaves in
`workflow-args.json` what a second write needs: the measurement and `previous` — the
judge's reason and what the run printed about each new red. `conclude` prints the
invocation of the second write — `workflow-write.js` (a story: `workflow-tasks.js`, which
skips the tasks already written); run it, save the return, and `conclude` again on the
same package. The commit keeps the message of the write that changed production, not
the last write's. With a writer that
runs its own tests this is rare: it is what is left when the whole suite finds a red the
touched tests could not.

What a second attempt wrote is what the tree holds: `conclude` keeps the writer's list
and adds every file the measurement named that differs from the base.

## The record

`delivery.json`, held to `schemas/delivery.schema.json`. `deliver_judge()` reads it and
answers `state`, `reason` and `owner`; same record, same answer:

- `unsupported` — the kind is not in the profile's `kinds`;
- `blocked` — a central premise fails; the plan's gate has no approval; the writer
  stopped; an incident whose fix names no address for its cause, was read by nobody, or
  was shown by its reader to leave the symptom standing or to break what worked; a story's task was not written; a new red by name; a red branch whose base
  could not be measured; a suite that did not finish; nothing red on the base under the
  new test; a mutation that survived, or was too wide; the sceptic's `does_not_prove`;
  a red lint;
- `delivered` — otherwise.

`warnings` holds what the diff says and stops nothing: files outside the scope, a size
over the declared budget.

The record says its `size`, the `scope` of the suite that ran (`focused` or `whole`),
how the base was read (`not_needed`, `measured`, `reused`), and names every run the
script made as a file beside the package. `skipped` is mandatory: what the writer did
not check is written, even when empty. A red on the base read under another name than
the measurement's is `partial`: the proof stands and the report says which name.

## A story, an epic

A `story` is cut before it is written: the `design` stage runs the `task-planner`, which
returns the tasks — each with its files, its falsifiable criteria, its proving tests and
what it builds on — and `deliver.py plan --design` renders them as the plan a person
approves. Then **one** workflow call, `workflow-tasks.js`, writes them in order: each task
has one writer, which reads the tasks before it, writes, sees its tests green and
**commits its own task** before the next begins. A writer that finds the code other
than the design assumed returns `blocked`, and the tasks after it wait.

Nothing is measured, proven or reported per task. One `conclude` checks the whole
branch — scope, budget, the red on the base, the whole suite, lint — and one review
reads it.

An `epic` is designed and never cut: no branch, no suite, no marker. Its plan holds the
stories it decomposes into, each an item for the tracker, and the plan is where it ends.

## A fix, a widened item

```
deliver.py prepare --repo R --fix <review package> [--findings ID,ID] [--branch B]
deliver.py prepare --repo R --item C --item-file ITEM.md --shape S --branch B --continue
deliver.py prepare --repo R --item C --item-file ITEM.md --branch B --proposal N   # or --threads FILE
deliver.py prepare --repo R --item C --item-file ANSWERS.md --shape S --branch B --answers-review
```

A fix delivers the `author_fix` and `confirm_finding` routes a review opened — asking for
the fix of an uncertain finding is the person's confirmation — written from the findings
behind them, on the review's own branch. With `--findings`, exactly the ids a person chose,
nits included, and no others. When every finding of the fix was read by the verifier as a
test that does not prove (`consequence_kind: proof`) and no shape or kind is given, the
round is `debt · coverage-gap`: it changes tests only, and a behaviour change would be
blocked for having nothing red on the base. A `--continue` that only adds tests says so
itself: `--shape debt --kind coverage-gap`, which `prepare` reminds when the kind is presumed. A widened item is a new ask on a branch that already
holds a delivery. In both the branch's head is the base, the shape has no gate, and the
sequence is the three steps above.

**An answer to a review made elsewhere** — a reviewer's threads on the proposal — is a
`resolve` round, never an edit of the branch by hand: `--proposal N` reads the open
threads from the forge (`--threads` takes them as a file), each gets one answer from a
closed set, one reader reads them, and `resolve.py publish` takes a round that stands
back to the proposal. It has a skill of its own, `skills/resolve/SKILL.md`, and that is
the door.

A review that came as prose — a person's notes, with no threads to name — is delivered
with `--answers-review` instead. The item file holds the points being answered, one per
line with its address, and which of them the reviewer set aside for later. It is a fix round on the reviewed branch
(`--branch` is required): the writer names the kind of each defect and searches for its
siblings, every new branch, state and refusal gets a test of its own, a point set aside
for later is NOT written, and the sceptic reads the result once — whatever the size —
looking for the sibling the fix did not reach. Measured over one week of such answers
written by hand: a third of what the next round of that review raised was born in them.

## The evidence

`deliver.py evidence` writes `evidence.md` beside the delivery's report: the commits,
the files, the proof, the suite that ran. When the profile declares `delivery.evidence`
— how a change is shown to a person in that repository, what raises the environment,
what takes it down — the `evidence` stage runs the `evidence-collector` first: it raises
the environment **once**, takes one capture per acceptance criterion, takes it down, and
its captures join the file. What it could not show is written with the reason. None of
it changes the delivery's state: it illustrates what was done.

## The report

Short. One fact per line, each with an address. `✔` holds, `✘` fails, `?` not measured.
Code, commands, paths and errors verbatim. Full sentences only for a warning or an
irreversible act. It ends with the next command:

```
/prumo:task-review --repo R --branch <branch> --item C
```

Never the review itself. Reviewing is another step and another decision.

An incident's report opens with four lines — symptom, cause with its address, fix, the
reader's answer — and closes with how to see the symptom gone in production, what was
seen and left for after the incident, and the push as the next step.

## Where the item comes from

An item of the tracker, or a route of origin `project` declared by an earlier
`task-review` and kept in `<knowledge>/<repo>.md`. In the second case the record says so.
