# prumo

[![tests](https://img.shields.io/badge/tests-486%20green-brightgreen)](#running-the-checks)
[![licence](https://img.shields.io/badge/licence-MIT-blue)](LICENSE)

Reviews a **whole delivery** as one package — the item that asked for it, the context it
was built in, and the code it produced — and closes with a two-valued verdict:
**APPROVED** or **INTERVENTION REQUIRED**. And, since 2.0, **delivers** one item as the
smallest change that pays for it — written and run by an agent in the item's own
worktree, checked once by its size — and hands the branch to that review.

There is one question only:

> **Is what the item asked for delivered in this change proposal?**

A plumb line measures against a reference. The item is the reference; the proposal is the
wall.

**Approving is the ceiling.** The prumo never merges, never moves an item between
columns, never writes into the repository under review, and never publishes without
explicit authorisation.

---

## Contents

- [The shape of it](#the-shape-of-it)
- [Repository structure](#repository-structure)
- [Setup](#setup)
  - [1. Install the plugin](#1-install-the-plugin-claude-code)
  - [2. Write the `prumo.yml`](#2-write-the-prumoyml)
  - [3. Derive a repository profile](#3-derive-a-repository-profile)
  - [4. Say who you are](#4-say-who-you-are)
  - [Setup on Codex](#setup-on-codex)
  - [Coming from a Portuguese install](#coming-from-a-portuguese-install)
- [Using it](#using-it)
- [The method, briefly](#the-method-briefly)
- [Capabilities](#capabilities)
- [What it never does](#what-it-never-does)
- [Running the checks](#running-the-checks)

---

## The shape of it

**Deterministic backbone, agentic leaves.** Code decides what is rule; the LLM decides
what is judgement.

| | |
|---|---|
| **Python scripts** | Resolve the base, assemble the package, triage the risk, judge; cut the worktree, check what landed once, hand over. No dependency beyond `yaml` and `jsonschema`. Both judges are pure functions: same input, same answer. |
| **20 agents** | One question each. Eleven read-only for the review — eight reviewers of one axis, one of them reading the change as the person who will use the interface, a criteria extractor, a manual-verification planner, and a **sceptical verifier** that tries to *refute* every finding without having seen the reasoning behind it. Five for the delivery — a surveyor that measures, a **writer with a shell** that edits the code and runs the tests it touches, a sceptic that never saw the writer, a planner that cuts a story into tasks, and a collector that shows a finished delivery. Two for an incident — a **fixer** that goes from the symptom to its root cause and fixes it there, and a reader that never saw the fixer. Two for a review made elsewhere — a **resolver** that gives every open thread one answer from a closed set, and a reader that never saw the resolver. |
| **A person on the screen** | A delivery that changed a screen is held, by default, until a person walks it along the steps the usability reader wrote — or waives it for that delivery, with a reason. Recorded with `review.py walkthrough`; the review is judged again, never run again. |
| **4 knowledge skills** | What the reviewers load to read a diff: five axes, OWASP/ASVS, personal data, interface usability. Neutral of language, framework and project. |
| **18 risk classes** | A guardrail has three states — `fired`, `did_not_fire`, `not_assessable`. |
| **2 message catalogues** | The same keys in each, compared one by one by a test. Everything a person reads, in the configured language. |

Three rules govern everything, and each has a test that fails when it is broken:

1. **The method knows no repository.** Every path, table, tool and convention comes from
   the profile at `<profiles>/<repo>.yml`.
2. **The method knows no provider.** GitLab, GitHub, Bitbucket, BusinessMap, Jira,
   Acelerato, and the language — all of it comes from `prumo.yml`.
3. **What could not be assessed is declared.** Silence does not count as absence of risk.

---

## Repository structure

```
prumo/
├── .claude-plugin/
│   ├── plugin.json              what the harness registers: skill, agents, hook
│   └── marketplace.json         the storefront `/plugin marketplace add` reads
│
├── scripts/                     THE BACKBONE — 23 modules, no model runs here
│   ├── providers.py             prumo.yml: paths, tracker, forge, language
│   ├── forge.py                 the forge, called: the interface and the rules of reading a proposal's threads
│   ├── forge_adapters.py        one class per provider behind that interface — the only file that names one
│   ├── resolve.py               a round of answers at its two ends: read the threads, publish the answers —
│   │                            and, one step before, which proposals an item has
│   ├── lessons.py               what reviews of delivered code taught whoever writes: counted, and handed back
│   ├── i18n.py                  message catalogues; a missing key raises
│   ├── common.py                the 18 classes, shared helpers
│   ├── preflight.py             F0 — what THIS environment can do
│   ├── resolver.py              F1 — base, SHAs, the item
│   ├── package.py               F2 — diff, slices, change.json
│   ├── triage.py                F3 — which classes fire, which reviewers run
│   ├── evidence.py              F6 — runs only the profile's allowlist, one round
│   ├── judge.py                 F7 — pure function: gates, routes, verdict
│   ├── render.py                F9 — report and comments
│   ├── review.py                the two entry points: `prepare` and `conclude`
│   ├── shape.py                 the seven shapes — plan depth, gate, kinds, budget — and the size of what was touched
│   ├── deliver.py               the delivery: cut the worktree, plan, check once by size, judge, hand over, evidence
│   ├── run.py                   the route: every next step read from disk, every stop classed
│   ├── branch_guard.py          the hook's judge: nothing lands directly on a protected branch
│   ├── delta.py, closure.py     the rounds of a review, and the item's resolutions
│   ├── basis.py                 where a finding's demand comes from, looked up in the files
│   ├── telemetry.py, metrics.py measured cost, never estimated
│   ├── derive_profile.py        bootstraps a profile for a new repository
│   ├── validate_profile.py      a profile against its contract
│   ├── migrate_config.py        rewrites a Portuguese prumo.yml or profile
│   ├── agnosticism_check.py     fails the method when it names a technology
│   ├── hygiene.py               fails a secret, or a rule that is not the prumo's own
│   ├── secrets_scan.py          what a change adds that looks like a secret — a tool for `checks.secrets`
│   ├── setup.py                 writes a prumo.yml: asks five things, measures the rest
│   └── tests/                   the suite: unittest, both discovery modes collect the same
│
├── agents/                      THE LEAVES — 20 prompts: 11 read-only for the review; a surveyor,
│                                a writer with a shell, a sceptic, a planner, an evidence collector;
│                                a fixer and a reader for an incident; a resolver and a
│                                reader for the threads of a review made elsewhere
├── skills/
│   ├── task-review/SKILL.md     what Claude Code loads as `/prumo:task-review`
│   ├── deliver/SKILL.md         the delivery's twelve rules and its sequence
│   ├── resolve/SKILL.md         the open threads of an outside review, one answer each
│   ├── resolve-by-card/SKILL.md the same, from the item: every proposal it has, one round each
│   ├── run/SKILL.md             the route, closed to the model
│   ├── approve/SKILL.md         a person's approval of a plan, closed to the model
│   ├── five-axis-review/        correctness, readability, architecture, security, performance
│   ├── owasp-asvs/              OWASP Top 10:2025 + API Top 10 against ASVS 5.0
│   ├── personal-data/           what is personal data and which destinations are barred
│   └── interface-usability/     the journey, the states of a screen, ten heuristics, forms, words, WCAG 2.2 in code
│
├── workflows/
│   ├── task-review.js           the reviewer fan-out, the verifier, the manual plan
│   └── deliver.js               measure, write and run in one call; a story's tasks; the evidence, last
├── hooks/
│   ├── review-guard.sh          blocks merge (unless delegated) and landing on a protected branch always; push/commit while a review runs;
│                                inside a running delivery's worktree: push, `add -A`, the base, a write before a gated plan was approved
│   └── hooks.json               registers the hook — you edit no settings.json
│
├── messages/{en,pt-BR}.yml      every user-facing string
├── schemas/                     finding, criterion, triaged-class, verdict,
│                                manual-script, the delivery record, the design, and the profile contract
├── templates/                   report and the three comments
├── reference/                   the 18 classes, the delivery kinds, the shapes, publication, playbooks, CI
└── prumo.yml.example            the installation contract, commented
```

**What is NOT here, by design:** the reports, the `runs.jsonl`, the repository profiles
and your `prumo.yml`. Those belong to an installation, live where `paths` points, and
never enter this repository.

---

## Setup

Four steps, and the second writes itself.

### 1. Install the plugin (Claude Code)

The twenty agents, the skills, the two workflows and the hook travel with the
plugin. You copy nothing into `.claude/agents/`, you edit no `settings.json`, you
register no hook by hand:

**One at a time** — the second is not an argument to the first:

```
/plugin marketplace add chenisen/prumo
```

```
/plugin install prumo@prumo
```

What that registers:

| What | How it shows up |
|---|---|
| the skills | `/prumo:task-review <item url>`, `/prumo:deliver`, `/prumo:resolve`, and `/prumo:run` / `/prumo:approve` (a person's, closed to the model) |
| the 20 agents | `prumo:scope-coherence-reviewer`, `prumo:change-writer`, `prumo:finding-verifier`, … |
| the knowledge skills | loaded by the reviewers, not invoked by hand |
| the two workflows | `prumo:task-review` and `prumo:deliver`, invoked by their skills |
| the `PreToolUse` hook | from `hooks/hooks.json` |

> **If you already had the prumo as a loose skill**, remove the old copies from
> `.claude/agents/`, `.claude/workflows/` and `.claude/hooks/` — otherwise both sets
> register at once, the old ones unprefixed and the plugin's as `prumo:<name>`, and you
> end up editing one while testing the other.

**Python 3.11+ and two packages** are the only runtime dependency:

```bash
pip install pyyaml jsonschema
```

Optional, measured by the preflight and never required: `git` (required in practice —
without a diff there is no review), `docker` (running a repo's suite in its container),
and your forge's CLI (`glab`, `gh`).

### 2. Write the `prumo.yml`

**Let the setup write it:**

```bash
python3 <prumo>/scripts/setup.py --at <your-workspace>
```

It asks what nothing can answer for you — the tracker and its link template, the
language, who signs, and **how the harness reaches your forge** — and **measures** the
rest: where your repositories are (by counting git checkouts), which forge they push to
(by reading their `origin`), whether git can actually fetch from it, and whether this
shell already holds a forge token or an authenticated CLI. It validates before writing,
never overwrites without `--force`, and `--dry-run` prints the file instead. At the end
it names what is left: which repositories have no profile yet, and what each connection
buys.

**The forge connection** is `mcp`, `token` or `none`, and **`none` is a valid answer**:
reviewing needs no API, because the diff is read over git through the ref the server
publishes. A connection buys the proposal's description without a file, its pipeline's
state, and publishing. Whichever you pick, the configuration holds **the NAME of an
environment variable, never a token** — `providers.py` refuses a value that looks like a
secret, and `scripts/hygiene.py` fails any secret, or any rule belonging to somebody's
installation, that reaches a commit in this repository.

**[`reference/forge-connection.md`](reference/forge-connection.md) has the steps**, per
provider: which connector, from where, and what it needs to be allowed to do. The one
invariant across all three routes is that **the text always arrives as a file** —
`--proposal-file`. A connection does not remove that argument; it removes the copying and
pasting that would otherwise produce it. A token sitting in your environment is not a
reading, and does not open the gate.

Answer it up front and it asks nothing:

```bash
python3 scripts/setup.py --tracker jira --forge github --language pt-BR --owner "A B"
```

The rest of this section is what that file means, for when you edit it by hand.

**Without this file the prumo refuses to run.** That is deliberate: it assumes neither
provider, nor path, nor language. A silent default would have you review a GitHub PR with
GitLab vocabulary, or publish HTML into a tracker that only renders Markdown — errors
that surface later, in text already published.

Put it at the root of the workspace you review, or point `PRUMO_CONFIG` at it:

```yaml
prumo: 1
language: en                              # en | pt-BR
owner: "Your Name"                        # who signs; the environment overrides it

paths:
  repositories: ./repositories            # where the repos to review live
  profiles:     ./profiles                # one .yml per repository
  reports:      ./reports                 # reports + runs.jsonl
  # knowledge:  ./knowledge               # optional — defaults to <reports>/_knowledge
  # packages:   ./packages                # optional — defaults to $TMPDIR/task-review

tracker:
  type: businessmap                       # businessmap | jira | acelerato | generic
  url: "https://YOUR-SPACE.example.com/cards/{id}"

forge:
  type: gitlab                            # gitlab | github | bitbucket
```

Declaring a `type` brings a whole preset; declare a single field only to override it.
Check what was understood — this is also the first thing to paste into a bug report:

```bash
python3 scripts/providers.py
```

```
configuration: /my-workspace/prumo.yml
  language    en
  forge       gitlab · MR !123 · refs/merge-requests/123/head
              connection: token · `GITLAB_TOKEN` set in this environment
  tracker     businessmap · item `card` · comment in html
  repositories /my-workspace/repositories
  profiles     /my-workspace/profiles
  reports      /my-workspace/reports
  knowledge    /my-workspace/reports/_knowledge
  packages     /tmp/task-review
```

**What each provider changes:**

| | GitLab | GitHub | Bitbucket |
|---|---|---|---|
| Proposal | `MR !820` | `PR #820` | `PR #820` |
| Diff ref | `refs/merge-requests/{n}/head` | `refs/pull/{n}/head` | `refs/pull-requests/{n}/from` |
| Tokens | `GITLAB_TOKEN`, `GLAB_TOKEN` | `GITHUB_TOKEN`, `GH_TOKEN` | `BITBUCKET_TOKEN` |
| CLI | `glab` | `gh` | — |

| | BusinessMap | Jira | Acelerato | generic |
|---|---|---|---|---|
| Item | `card` | `issue` | `ticket` | `item` |
| Comment | HTML | wiki markup | HTML | Markdown |

> **Bitbucket Cloud publishes no pull request ref.** The preset serves Server/Data
> Centre. On Cloud, review by branch (`--branch`); the description gate does not apply to
> a `branch` origin.

A provider outside the list: use the closest one and override the fields. No preset is
magic — each is five or six values.

**Two optional sections** finish the installation, and neither puts a company name inside
the prumo:

- **`agnosticism.forbidden`** — the names of *your* systems, tables and item-id shape,
  which `agnosticism_check.py` fails if they leak into the method. The universal patterns
  (stack tool, language, database) already belong to the prumo.
- **`detection.proof_registries`** — the marker of your specification framework, if you
  have one. The public ones (Spec Kit, `.claude/specs`) are already known; a declared one
  is tested before them.

`prumo.yml.example` carries all of it, commented.

### 3. Derive a repository profile

Each repository under review needs a profile. Without one the review still runs and says
so, but it sees less: half the classes come out `not_assessable` for want of an anchor.

```bash
python3 scripts/derive_profile.py my-service
```

It fills in what it can measure and lists what it could not. **Confirming is a person's
act**, once per repository: fill in the rest, set `status: confirmed`, and name who
confirmed it.

```bash
python3 scripts/validate_profile.py my-service   # against the contract
```

**A9 needs a secrets scanner.** Without `checks.secrets.command`, every review opens
`missing_capability` for it. Point the check at your own scanner, or at the one the prumo
carries. The review runs it over its own change, with `{base}` and `{head}` filled in.
A red fires A9 with the scanner's lines:

```yaml
checks:
  secrets:
    command: python3 <prumo>/scripts/secrets_scan.py --repo {workdir} --base {base} --head {head}
    required: true
```

**Scan the change, and make the output prove it.** A scanner over the whole tree charges
every delivery with the repository's old leaks; scan `{base}..{head}` (a git-history mode,
like the carried script's). And a wrapper — a container above all — may return 0 whatever
happened inside: declare `failure_pattern` (what a leak looks like in the output) and
`success_pattern` (what a completed scan looks like). Without a `success_pattern` match the
run is `not_run`, never green; with no pattern at all, `validate_profile.py` warns. Measured
on 2026-11-19: seventeen scans in a row were green while the container had failed to mount
the repository, or had found four leaks.

### 4. Say who you are

Someone has to sign the human acts a profile records — a waiver, a `not_applicable`.
Two places, and which one you use depends on how your `prumo.yml` is shared:

```yaml
owner: "Your Name"                    # in prumo.yml
```

```bash
export TASK_REVIEW_RESPONSAVEL="Your Name"    # in the environment — WINS over the file
```

The name must **never** go in the *profile*: a profile is versioned and shared between
everyone who reviews that repository, so a name there would sign everybody's reviews with
the first person who confirmed it. The profile writes the token `${RESPONSAVEL}` and the
name is resolved at run time.

`prumo.yml` is a different file with different sharing: it belongs to one installation
and is git-ignored, so a name is at home there. If your team *does* commit its
`prumo.yml`, the environment variable is the way out — the file carries the common
default, each person overrides it for their own run.

With neither, the name is **presumed, and declared as such**: whoever is logged into the
AI client (its own account file), and failing that the assistant itself. The run never
stops for want of a signature; preflight warns who was presumed and from where, and the
record carries it.

### Setup on Codex

Codex has no skills and no named subagents, so the prumo runs in two parts: the
**backbone** through the CLI, which is deterministic and needs no model at all, and the
**leaves** as prompts you hand to Codex. Put this in an `AGENTS.md` at your workspace
root:

```markdown
When the request names a delivery (item, proposal, branch or diff) and asks for a review:

1. Read the item from the tracker into /tmp/item.md. If the origin is a proposal, read
   its description into /tmp/proposal.md. An empty file does NOT count as read — if you
   cannot get them, STOP and ask for the connection.
2. python3 <prumo>/scripts/review.py prepare --repo R --proposal N --item C \
      --item-file /tmp/item.md --proposal-file /tmp/proposal.md
3. For each reviewer in the printed plan, open a clean context with the prompt from
   <prumo>/agents/<name>.md and the package paths. Collect findings as JSON per
   <prumo>/schemas/finding.schema.json.
4. For each blocking finding, run finding-verifier in a context that has NOT seen the
   reasoning behind it. That blindness is what makes the verification worth anything.
   It also returns `consequence_kind`: the judge charges a `required` whose consequence
   is of record or convention as a nit, beside the reviewer's label.
5. python3 <prumo>/scripts/review.py conclude --package P --findings A
6. Publishing is an external act and wants its own explicit yes. Never merge, never move
   the item.
```

Step 3 is what the workflow does by itself on Claude Code. The agent prompts and the
schemas are the same files either way.

To run the backbone alone — useful in CI — pass an empty findings list. You get the
report with triaged classes, criteria and gates, without the agentic findings, and the
report says so.

### Coming from a Portuguese install

The old keys (`caminhos`, `rastreador`, `deteccao`, `agnosticismo` and their fields) are
still accepted for one cycle, and every run names the ones it found. To rewrite a file —
comments and all, because in a `prumo.yml` the comments are half the documentation:

```bash
python3 scripts/migrate_config.py prumo.yml --write
python3 scripts/migrate_config.py profiles/*.yml --write
```

---

## Using it

```
/prumo:task-review https://your-tracker/item/50273
```

Or the backbone directly — two commands, because the workflow sits between them and a
script cannot invoke it:

```
review.py prepare --repo R [--proposal N | --branch B] --item C
                  --item-file ITEM.md [--proposal-file PROPOSAL.md]
Workflow({scriptPath: '<package>/workflow.js'})       # prepare writes this file, arguments inside, and prints the call
review.py conclude --package P --workflow-result W    # the object the workflow returned, saved as JSON — or the task's own output file
```

**The mandatory reading is a gate, and it comes before everything.** The review does not
start without the item, and — when the origin is a proposal — without its description. No
Python script reaches the tracker or the forge API: whoever conducts the review does, so
the reading is *declared by the person who did it*, by handing over the file. A file that
is absent, or present and empty, does not count as read — the difference between "there
are no criteria" and "I could not read them" is the whole point.

---

## The method, briefly

### The verdict

> **APPROVED ⟺**
> 1. the code follows the project's standards and good practice;
> 2. it breaks no business rule;
> 3. it covers what the item asked for, with the necessary evidence;
> 4. what only QA can verify is handed to QA, with a script;
> 5. and the four above were actually **measured**.

Any closed gate is INTERVENTION REQUIRED. The report opens with one screen — what holds
the approval, each with its address, where its demand comes from and what to do; what
goes to QA; the questions that hold nothing — and everything else is the annex.

### What a finding has to be before it holds anything

- **Confirmed.** A sceptic in a clean context reads every blocking finding again. A doubt
  it cannot settle is a question for a person, shown beside the verdict.
- **With a basis.** A criterion of the item, a rule the project wrote down — quoted, and
  looked up in the file by the harness — or a defect: the code doing the wrong thing on a
  real path. A demand nobody stated is a suggestion, whatever its label.
- **About the proof the item needs, not more.** A criterion is proven when a test fails if
  the behaviour it states is removed; the delivery's own sceptic and the review read by
  that one bar. A test that could pin more is a suggestion.
- **A class the triage fired is a question**, put to the reviewer of that ground. It holds
  only through a confirmed finding that carries it, or when a tool measured it.

### Rounds

The first review reads the whole delivery. The second reads only what the push changed
and re-checks what the first left open. From the third on no reviewer runs: the only
question is whether what is open was fixed. A finding raised on code a round already read
is shown and holds nothing. `prepare --full` reads everything again when a person asks.

**A push that wrote something new is read, whatever its number.** The third round
skipping the reviewers stands on the push being a fix. When it creates a production file,
or changes more production lines than the profile's `size.ideal`, it is new code nobody
read: that round is a delta, and says so. Tests, documents and configuration never count.

### A defect is read twice, whatever it was filed as

A reviewer says what it saw; how likely the path is, it does not settle alone. A finding
that names an input and the wrong result the code gives on it carries `defect_stated`,
and one filed below blocking goes to the sceptic too — five at most. Confirmed as
behaviour and as this change's own, it is charged as `required`, with `filed_as` keeping
the reviewer's label and the report saying so. Anything less leaves it as filed.

### One search beyond the diff

A change is read at its address and broken one search away from it. The measure names,
besides what already stands, every other **writer** of what the delivery validates and
writes, every **caller** of what it changes or guards, and each refusal of the sibling
entry (**guard**); the writer answers each in the code or says why not; the reviewers of
correctness, domain and scope, the delivery's sceptic and the incident reader each carry
the same search for their own question. A design names in `beyond_item` every criterion
it decided that the item does not state, and the plan prints those apart.

### An answer to a review made elsewhere: `resolve`

A reviewer outside this harness left threads on the proposal. `/prumo:resolve` answers
them in **one round**, on the branch that review read, and each thread gets exactly one
answer from a closed set:

| Answer | It carries | Code changes |
|---|---|---|
| `fixed` | the address, the test that goes red without the fix — or why it has none — and the siblings searched | yes |
| `refuted` | the `file:line` that shows the thread does not hold | no |
| `deferred` | what the follow-up item would do: the reviewer set it aside, or it is beyond the item | no |
| `needs_person` | the question: a business rule, or a criterion the item states the other way | no |

Four commands, from the proposal and back to it:

```
deliver.py prepare --repo R --item C --item-file ITEM.md --branch B --proposal N
Workflow({scriptPath: '<package>/workflow-resolve.js'})
deliver.py conclude --package P --result <the workflow's return>
resolve.py publish --package P [--dry-run] [--follow-up T2=<link>]
```

No plan and no gate: the reviewer already said where to look. A `review-resolver` with a
shell answers every thread; a `resolution-reader` that is told which answer each thread
got and nothing of why reads the fixes and the refutations. `conclude` runs the tests the
round touched — the whole suite is the proposal's pipeline's — and the judge holds the
round on a short list, each with an address: a thread with no answer, a fix with neither
test nor reason, a refutation with no address, answers nobody read, a defect the reader
showed surviving its answer (a sibling the fix did not reach is such a path), something
that worked and broke, a named test that is not red on the round's base.

The report is one line per thread — what is a person's first — and `replies.json` holds
each reply ready, with the commit only where a commit answers.

**The threads are read from the proposal** (`--proposal N`; `resolve.py threads` writes
the same reading to a file, for `--threads`). Open is a thread that can be closed and is
not. The reviewer's own **summary** — a note with no address that says again what its
inline threads say — is not a thread: it is not answered, and it is closed at the end; a
point made *only* there becomes a thread of the round. The severity and the reviewer's
"this can wait" are read by what the installation declared its reviewers write
(`forge.severity_marks`, `forge.deferral_phrases`), never guessed. A forge that refuses
is an impediment that says which act it refused — a JSON error read without its status
looks like a proposal with no threads.

**What the review set aside is written on one ground only**: it is the same kind of
defect, on the same path of code, as a thread the review did *not* set aside and the
round fixes (`sibling_of`). Leaving it for an item would close the address and keep the
sibling. The reader checks the link on its own; a link that does not hold stops the round.

**`resolve.py publish`** takes a round that stands back to the proposal, in order,
stopping at the first error and going on from there when run again: the push (refused
over uncommitted work, or a branch that is not at the judged commit); each reply on its
own thread, and the thread closed when the installation closes that answer
(`forge.close_on` — never `needs_person`, and `deferred` only with the link of its
follow-up item); the summaries closed; the review asked again of whoever had reviewed;
the proposal read back — what stays open and why, the merge state, the pipeline, the
reviewers. `--dry-run` prints every act with its text and calls nothing.

**Those acts are a person's.** `publish` refuses them and the hook blocks the command,
unless the owner of the installation handed them over — `forge.delegated_answers: true`.
Even then: never a round that did not stand, never a protected branch, never while a
review or the round runs, never an approval or a merge — and the conductor publishes only
with the person's word in the conversation. The one adapter so far is for the provider
`gitlab`; elsewhere the threads are a file written by hand
(`schemas/threads.schema.json`) and the publication is by hand too.

Three things a round of 2026-12-19 paid for, fixed with it: `deliver.py release` refuses
a worktree that holds work in no commit (`--force` discards it, said out loud), and
neither the report of a held round nor the guard's message names `release` over such a
tree; any answer to an outside review — threads or prose — is checked by the tests it
touched, never the whole suite; and a profile's `checks.lint.files_command` runs over the
files a delivery touched at `conclude`, where what it accuses holds the delivery.

`--answers-review` without `--threads` is the same round for a review that came as
prose: it goes through the measured delivery, read by the sceptic.

#### From the item: `resolve-by-card`

A person rarely has a repository, a branch and a proposal number in hand: they have the
item. And an item often has more than one proposal — a back-end and the front that
consumes it — reviewed at different times.

```
resolve.py proposals --item C --item-file ITEM.md [--link <a proposal the item links to>] [--repo R]
```

It reads, and only reads: in every repository with a profile and a checkout (or the ones
named), every **open** proposal whose **branch or title** carries the item's id as a
whole token — never its description — plus the proposals the item itself links to. For
each: how many threads wait, how many the reviewer set aside, and the `prepare` line of
its round. A repository the forge refused is `NOT READ`, never "none there"; a proposal
found by the id and not among the item's links — or the other way round — is said, and
the conductor asks once. Then **one round per proposal**, one at a time; a thread whose
fix changes what another proposal of the same item consumes is a person's. The method
calls no tracker: the item, and its links, arrive read by whoever conducts.

#### What a round teaches whoever writes

A reviewer naming a defect in code this harness delivered, fixed with a test, is the
strongest thing the method learns about its own writing — and it was spent on one
proposal. Now **each thread a round answers `fixed` leaves a lesson**: what would have
kept the writer from writing that defect, as one instruction to a writer who never saw
the code, with a `kind` from a closed list and a `scope` — `repository`, or `method`
when it holds anywhere. The resolver writes it, or names the lesson on file that already
says it.

- A round that **stands** counts its lessons into ledgers kept beside the knowledge
  files, outside the repository: one per repository, one for the method. No item, no
  proposal, no commit is kept — only how many deliveries a lesson was seen on.
- **Every writer reads them** from then on: `change-writer`, `incident-fixer` and the
  next `review-resolver` get the standing lessons of the repository and of the method
  with their request, what recurs first. Never a reader or a sceptic.
- **A check, never a gate**: no round is held for a lesson, no delivery widened for one.
- `lessons.py list` prints them. Seen on two deliveries, a lesson is a pattern — the
  candidate to become text in a writer agent or in the repository's profile; then
  `lessons.py retire` takes it out of the reading, and a review that meets it again
  puts it back.

### How this method changes

A stop is the most expensive thing the method has: it costs a round, and it reads as a
rule even when it was one incident. **An incident becomes a rule only when it shows up on
a second item**, and a new stop names the one it replaces. What is true of one delivery
goes into that delivery's report; what is true of one repository goes into its profile.

### Whose debt is it

**The review judges what the delivery DID.** Three applications of one principle:

- a **finding** on code the change did not touch carries `attributable: false`: it reaches
  the report, outside the count and outside the verdict;
- a **red suite** the delivery did not cause is the repository's baseline: it reaches the
  summary and does not hold the proposal;
- a **route** with `origin: project` — an unconfirmed profile, a class with no anchor, a
  missing tool — is declared with an owner, and stays outside the verdict.

What only the running system can show — a fired §B class, a criterion marked
`decided_by: qa` — is `origin: qa`: the input of QA, the stage after an APPROVED, with the
manual script in section 9d of the report. It closes no gate; gate 4 asks only that the
review handed QA its script.

Without this, a repository whose profile nobody finished would never approve any delivery,
and the verdict would stop discriminating good work from bad.

### Cost

Measured, never estimated. `telemetry.py` reads the workflow record and the per-agent
transcripts and sums what the API reported. **With no locatable transcript, `tokens`
comes out `null` with a reason** — a zero would make an expensive review look cheap.

Agents run outside the Workflow — another runner, another provider, a replay — write
`usage.jsonl` in the package, one line per agent call, and the telemetry reads it
instead. Money comes from `prices` in `prumo.yml`, by model, in USD per million tokens.
A model with no price, or a call that reported only a total, keeps the cost `null` with
the reason. `runs.jsonl` carries `cost_usd`, and `metrics.py` adds the total, the median
and the cost per changed line.

---

## Capabilities

Three, and each one answers a single question. A new capability is a new question, with
its own skill, its own record and its own tests — never a flag on an existing one.

| Capability | Question | Entry | Ends with |
|---|---|---|---|
| **task-review** | is what the item asked for delivered in this proposal? | `/prumo:task-review <item url>` | APPROVED or INTERVENTION REQUIRED |
| **deliver** | what is the smallest change that delivers this item, and what proves it? | `deliver.py prepare` → `Workflow deliver` (one call) → `deliver.py conclude` | `delivered`, `blocked` or `unsupported`, and the `task-review` invocation ready to paste |
| **run** | carry this item end to end, on my own words, and stop where only I decide | `/prumo:run --ask-file ASK.md …` — closed to the model | the review's verdict, or a stop with its class |

**The shape decides the depth.** An item is a `debt`, a `bug`, a `hotfix`, an `incident`,
a `refactor`, a `story` or an `epic` — the tracker's type, mapped in `prumo.yml`, never inferred —
and the shape decides how deep the plan goes before a line is written, whether a
person approves it first, which kinds may deliver it, how much diff it buys and how
hard the review reads it (`reference/shapes.md`). The plan is a file, rendered from
the measurement; the approval is a file, written by `/prumo:approve`, closed to the
model; the guard refuses every write while a required approval is missing.

**The agents execute.** The writer has a shell. It edits the code itself, writes the
test and sees it red, writes the code and sees it green, runs the lint — over the test
files it touches, with the commands the profile declares, in the item's own worktree.
An item nobody has to approve is measured and written in **one** workflow call, between
one `prepare` and one `conclude`. Until 3.0 the writer wrote blind and a script ran the
whole suite after it: six of the first story's thirteen tasks were written twice, and
the conductor filled the gaps with throwaway scripts.

**An incident goes straight to its cause.** Production is failing, and the shape
`incident` spends nothing before the fix exists: no survey, no plan, no approval. One
agent with a shell goes from the symptom to the line it is born at, writes the test that
reproduces it and the smallest change at the cause; one reader who never saw that agent
reads the change, once, in the same workflow call. `conclude` checks it by the tests it
touched — never the whole suite — and the report opens with symptom, cause, fix and
reading. Two answers hold it, each with an address: the symptom survives the fix, or
something that worked no longer does. Everything else either agent saw is a line under
*after the incident*. The delivery ends at a person's push; the review reads the branch
afterwards. The first incident the method delivered, as a hotfix, took two hours of
which the agents worked twenty-two minutes (`reference/shapes.md`).

**The size decides what is paid.** The shape says what was asked; the size — `small`,
`standard`, `large`, computed from the diff, the profile's `delivery.small` and its
`delivery.wide_paths` — says how much was touched. A small change is checked by the test
files it touched and read by no sceptic. Anything larger runs the whole suite, **once**.
The base is never measured up front: a green branch owes no baseline, and a red one is
compared by name against a base measured then, or reused from a package that measured
the same tree. Measured on the first front-end delivery: three whole suites of twenty
minutes, and a base timed out twice, for a change of two files and sixteen lines.

**A story is cut, written task by task in one call, and checked once; an epic is cut and
stops.** The `task-planner` returns the tasks — files, falsifiable criteria, proving
tests, what each builds on — and the person approves the plan. One workflow call then
writes them in order: each task has one writer, which reads the tasks before it, sees
its tests green and commits its own task. Nothing is measured, proven or reported per
task; one `conclude` checks the whole branch inside the shape's budget, and the branch
is reviewed once. An epic's plan holds the stories it decomposes into, for a person to
open; nothing is delivered from it.

**Evidence comes last, and decides nothing.** The tests the change wrote and the checks
`conclude` ran are what hold the quality. Showing the change to a person — an
environment raised, a screen captured, an exchange recorded — happens once per item,
after its last task is delivered and, on the `run` route, after the review approved:
the `evidence-collector` follows the profile's `delivery.evidence`, raises the
environment once, takes one capture per acceptance criterion and takes it down. What it
could not show is written with the reason. A profile that declares nothing raises
nothing: the tests are the evidence.

**A branch the prumo delivered carries its proof into its review.** The delivery's
record — mutations by hand with what went red and what stayed green, the suite by name
on that very head, lint, the diff — travels with `review.py prepare --delivery`; the
suite it measured stands as evidence, and the reviewers read each criterion of the item
against it, returning a record that states the fact. Measured on the second real run:
without it, five criteria the delivery had already proven came back as "verify by hand".

**Every item is delivered in a worktree of its own, never in the checkout.** That is the
default — a profile opts out only by saying `worktree: false`, in words — and the
branch is cut in `.worktrees/<branch>` inside the repository, and the person's checkout
keeps its branch and its pending work. Each delivery has its own marker
(`.claude/.prumo-deliver-ativo.d/<package>.json`), and the hook judges a write or a git
command by the delivery whose worktree it lands in: several agents deliver several items
in one repository at once, and outside every worktree — the checkout, the workspace, a
package — none of a delivery's rules applies. What git does not hold — a dependency
tree, a cache directory a framework wants writable — arrives by the profile's
`worktree_setup`, one plain command per line, run by the script and never composed. A
suite that runs somewhere else — a container, a runner — reaches the worktree through
`{workdir}` in the check's command, translated by `delivery.path_map`; the allowlist
judges the template, and the substitution comes after. `deliver.py release --package P`
removes the worktree and keeps the branch, and the `run` route does that by itself once
the verdict is in and the evidence is written — a blocked tree stays, for a person to read. Measured on the third real run: the suite ran
over the worktree inside the container, every test executed, the same reds by name as
the base, and the checkout never moved.

**Who writes does not approve.** `deliver` ends where `task-review` begins, and the two
never share a context. The writer runs the tests it touches and nothing else; what
landed is checked once by a script through the profile's allowlist; a sceptic that
never saw the writer reads the proof of an item of some size; and the judge is a pure
function over the record.

**Delivery kinds are closed recipes.** `reference/delivery-kinds.md` holds them:
`coverage-gap` — a guard with no test, proved by a mutation the script makes by hand and
reverts, over the test files the change touched, with the tests the item says must stay
green checked beside it — and `behaviour-change` — the code does the wrong thing, proved
red on the base's files and green on the writer's, the changed test files only — and `refactor` — the shape changes and the behaviour does not,
proved by the existing tests that guard it staying green, and refused outright when none
stands guard. An `author_fix` route a review opened is a `behaviour-change`
delivered with `--fix`, on the reviewed branch, against its head; the answer to a review
made outside the harness is a `resolve` round, with `--threads`. The writer of every
delivery reads what earlier reviews learned of the repository, when there is any. A kind the profile
does not list is `unsupported`, and the run stops rather than improvises.

**The whole route runs only on the person's words.** `run` is closed to the model's
invocation and refuses to start without the ask on disk; every step after that is read
from the packages by `run.py next` and pasted, never composed.

---

## What it never does

Across every capability:

- **Merge.** The hook blocks it — unless the person who owns the installation delegated
  it with `forge.delegated_merge: true` in `prumo.yml`, and even then never while a review
  or a delivery runs. The method itself still approves at most.
- **Move an item between columns.**
- **Push.** A branch leaves the machine by a person's hand — with one door an
  installation may open: a round of answers that stands is pushed, replied and closed by
  `resolve.py publish` when its owner set `forge.delegated_answers: true`, and still only
  with the person's word in the conversation. Never a protected branch, never while a
  review or the round runs.
- **Publish without authorisation.** The item comment, the proposal comment and the
  Approve are three external acts, each with its own yes.
- **Approve what it could not assess.** See the third guardrail state.

And per capability:

- **nothing lands directly on a protected branch** — `homolog`, `main`, `master`, `prod`,
  `develop` by default, `forge.protected_branches` in `prumo.yml` to say otherwise. Not a
  push, not a commit, not a rewrite, in any repository under `paths.repositories`; the
  hook asks `scripts/branch_guard.py` on every `git` command, and `deliver` refuses to cut
  a delivery under a protected name. A delivery is cut *from* one and handed over as a
  proposal; landing is a person's act, through the forge.
- **task-review** writes nothing into the repository under review, and never fixes — the
  author fixes.
- **deliver** writes only inside the item's own worktree, on a branch cut from the base,
  runs the whole suite at most once per item, raises nothing to show a change before the
  item is done, and never judges its own work: its end is the review's beginning. A
  blocked tree is left as it is, for a person to read.
- **run** never decides what comes next, never repairs a finding, and never starts on an
  inference.

---

## Running the checks

```bash
cd scripts
python3 -m unittest discover -s tests          # the whole suite
python3 -m unittest discover -s tests -t .     # must collect the SAME number
python3 i18n.py --check                        # catalogues, key by key
python3 agnosticism_check.py                   # the four rules
```

> The two discovery modes must collect **the same number**. They once diverged by 41
> without a word, because one module imported another as a top-level name. If they
> diverge again, that is the bug — do not run only one of them.

`metrics.py` aggregates cost across `runs.jsonl`: median per run, **tokens per changed
line** — the only figure that compares reviews of different sizes — and spend per agent
type.
