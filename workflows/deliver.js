export const meta = {
  name: 'deliver',
  description: 'Delivers a prepared item: measures it, and a writer with a shell writes it and runs its tests in the item\'s own worktree; a story is written task by task; the evidence is collected once, at the end',
  whenToUse: 'Called by the deliver skill after `deliver.py prepare`, with the stage that script printed: `deliver` (an item with no gate: measure and write in one call), `incident` (production is failing: root cause, fix and one reading in one call), `resolve` (the open threads of a review made elsewhere: one answer each and one reading, in one call), `design` (a story or an epic), `measure` then `write` (a shape a person approves in between), `tasks` (an approved story), `evidence` (a delivered item). Do not invoke it directly: with no package there is nothing to deliver.',
  phases: [
    { title: 'Design', detail: 'a story cut into tasks, an epic into stories, before anything is written' },
    { title: 'Measure', detail: 'every premise of the item against the code, with an address' },
    { title: 'Write', detail: 'the smallest change, written and run by one agent in the item\'s worktree' },
    { title: 'Refute', detail: 'a sceptic that has not seen the writer tries to break the proof — on a small item only when it answers a review or is itself a proof' },
    { title: 'Fix', detail: 'an incident: from the symptom to its root cause, the test that reproduces it, the smallest fix — one agent, one pass' },
    { title: 'Read', detail: 'an incident: one reader that has not seen the fixer says whether the cause is gone and whether anything that worked broke' },
    { title: 'Resolve', detail: 'a review made elsewhere: every open thread gets one answer — fixed, refuted, deferred or a person\'s — from one agent, in one pass' },
    { title: 'Reread', detail: 'a review made elsewhere: one reader that has not seen the resolver says, thread by thread, whether the defect survives its answer and whether anything that worked broke' },
    { title: 'Evidence', detail: 'what was done, shown — once, after the item is delivered' },
  ],
}

// The judge does NOT live here. `deliver.py conclude` checks what landed, once, and
// judges with a pure function; this workflow only produces what the agents produce. Who
// writes does not approve, and who approves — task-review — never sees this run.
//
// The agents EXECUTE. Until 3.0 the writer had no shell: it wrote blind, a script ran the
// whole suite after it, a red sent the item back for a second write with the first one's
// output pasted in — six of the first story's thirteen tasks were written twice that
// way, and the conductor filled the gaps with throwaway scripts. Now the writer runs the
// tests it touches, in the worktree, until they are green, and the script checks once.
function readArgs(raw) {
  if (raw && typeof raw === 'object') return raw
  if (typeof raw !== 'string' || !raw.trim().startsWith('{')) {
    throw new Error(
      'deliver received no package. It is not an entry point: run `deliver.py prepare …` ' +
      'first — it prints this workflow\'s invocation with every argument filled in.')
  }
  return JSON.parse(raw)
}

const input = readArgs(args)
for (const field of ['package', 'repo', 'item', 'delivery', 'stage']) {
  if (input[field] === undefined) {
    throw new Error(`deliver was given arguments with no \`${field}\` — pass the object ` +
                    '`deliver.py prepare` wrote to workflow-args.json, plus `stage`.')
  }
}
const { package: bundle, repo, item, delivery, stage } = input
const workdir = input.workdir ?? '(no working directory: nothing is written at this stage)'
const PREFIX = input.agent_prefix ?? 'prumo:'
// The agents travel with the plugin and answer by `${PREFIX}${name}`. A checkout that is
// not the installed plugin — a branch under development, a harness with no named
// subagents — hands their prompts in `agent_prompts` instead, and each runs as a plain
// subagent with that prompt in front.
const prompts = input.agent_prompts ?? {}
const spawn = (name, opts) => prompts[name]
  ? { ...opts, prompt: `${prompts[name]}\n\n---\n\n` }
  : { ...opts, agentType: `${PREFIX}${name}`, prompt: '' }
// The model follows the task's demand. `input.models` is the installation's name per
// tier (resolved by the spine from `prumo.yml`); each agent's tier is the method's
// reading of how hard its question is: planning a story and refuting a proof decide
// what ships (`heavy`); measuring and writing are ordinary readings (`standard`);
// collecting evidence illustrates and decides nothing (`light`). An incident is two
// readings that both decide what ships to a production that is failing — where the
// cause is, and whether the fix removed it — so both are `heavy`: a wrong cause costs
// a second pass, and the incident has no time for one. An absent map or tier spreads
// nothing, and the agent inherits the session's model.
const MODELS = input.models ?? {}
const TIER = {
  'premise-surveyor': 'standard',
  'change-writer': 'standard',
  'task-planner': 'heavy',
  'proof-skeptic': 'heavy',
  'evidence-collector': 'light',
  'incident-fixer': 'heavy',
  'incident-reader': 'heavy',
  // Answering a review is where the next round's blockers were born (2026-12): the
  // answer and its reading both decide what a reviewer reads next.
  'review-resolver': 'heavy',
  'resolution-reader': 'heavy',
}
const run = (name, body, opts) => {
  const o = spawn(name, opts)
  const { prompt, ...rest } = o
  const model = MODELS[TIER[name]]
  return agent(`${prompt}${body}`, model ? { ...rest, model } : rest)
}
const inlined = input.inline ?? {}
const embed = (name, label) => inlined[name]
  ? `--- ${label} (${name}) ---\n${inlined[name]}\n--- end ${name} ---`
  : `${label}: ${bundle}/${name}`

const MEASURE_SCHEMA = {
  type: 'object',
  required: ['premises', 'files', 'mutations', 'checked'],
  additionalProperties: false,
  properties: {
    premises: {
      type: 'array',
      items: {
        type: 'object', required: ['text', 'state', 'evidence', 'central'],
        additionalProperties: false,
        properties: {
          text: { type: 'string' },
          state: { enum: ['holds', 'fails', 'not_assessable'] },
          evidence: { type: ['string', 'null'] },
          central: { type: 'boolean' },
        },
      },
    },
    files: { type: 'array', items: { type: 'string' } },
    mutations: {
      type: 'array',
      items: {
        type: 'object', required: ['file', 'line', 'from', 'to', 'test'],
        additionalProperties: false,
        properties: {
          file: { type: 'string' }, line: { type: 'integer' },
          from: { type: 'string' }, to: { type: 'string' }, test: { type: 'string' },
          stays_green: { type: 'array', items: { type: 'string' } },
        },
      },
    },
    proving_tests: { type: 'array', items: { type: 'string' } },
    guarding_tests: { type: 'array', items: { type: 'string' } },
    related_tests: { type: 'array', items: { type: 'string' } },
    // What already stands and the writer builds on: the definition of a word the item
    // uses, the switch the behaviour sits behind, the readers of what will be written.
    existing: {
      type: 'array',
      items: {
        type: 'object', required: ['kind', 'what', 'where'],
        additionalProperties: false,
        properties: {
          kind: { enum: ['definition', 'switch', 'reader', 'writer', 'caller', 'guard'] },
          what: { type: 'string' },
          where: { type: ['string', 'null'] },
        },
      },
    },
    checked: { type: 'array', items: { type: 'string' } },
  },
}

const WRITTEN_SCHEMA = {
  type: 'object',
  required: ['files', 'skipped', 'reused', 'tests_run', 'blocked'],
  additionalProperties: false,
  properties: {
    files: { type: 'array', items: { type: 'string' } },
    skipped: { type: 'array', items: { type: 'string' } },
    reused: { type: 'array', items: { type: 'string' } },
    tests_run: {
      type: 'object', required: ['command', 'red_first', 'green'], additionalProperties: false,
      properties: {
        command: { type: ['string', 'null'] },
        red_first: { type: ['boolean', 'null'] },
        green: { type: ['boolean', 'null'] },
      },
    },
    blocked: { type: ['string', 'null'] },
    commit_message: { type: 'string' },
    commit: { type: ['string', 'null'] },
    lines_changed: { type: ['integer', 'null'] },
  },
}

const REFUTATION_SCHEMA = {
  type: 'object',
  required: ['verdict', 'reason', 'evidence'],
  additionalProperties: false,
  properties: {
    verdict: { enum: ['proves', 'does_not_prove', 'uncertain'] },
    reason: { type: 'string' },
    evidence: {
      type: 'array',
      items: {
        type: 'object', required: ['file'], additionalProperties: false,
        properties: { file: { type: 'string' }, line: { type: ['integer', 'null'] },
                      excerpt: { type: ['string', 'null'] } },
      },
    },
  },
}

const DESIGN_SCHEMA = {
  type: 'object',
  required: ['summary', 'tasks', 'stories', 'checked'],
  additionalProperties: false,
  properties: {
    summary: { type: 'string' },
    tasks: {
      type: 'array',
      items: {
        type: 'object', required: ['id', 'title', 'criteria', 'files', 'proving_tests', 'depends_on'],
        additionalProperties: false,
        properties: {
          id: { type: 'string' }, title: { type: 'string' },
          criteria: { type: 'array', items: { type: 'string' } },
          files: { type: 'array', items: { type: 'string' } },
          proving_tests: { type: 'array', items: { type: 'string' } },
          depends_on: { type: 'array', items: { type: 'string' } },
        },
      },
    },
    stories: {
      type: 'array',
      items: {
        type: 'object', required: ['title', 'criteria', 'out_of_scope'], additionalProperties: false,
        properties: { title: { type: 'string' }, criteria: { type: 'array', items: { type: 'string' } },
                      out_of_scope: { type: 'string' } },
      },
    },
    // What the cut decided that the item does not state, or states otherwise. Printed
    // apart in the plan, for the person who approves to confirm with the item's owner.
    beyond_item: {
      type: 'array',
      items: {
        type: 'object', required: ['task', 'criterion', 'why'], additionalProperties: false,
        properties: { task: { type: 'string' }, criterion: { type: 'string' }, why: { type: 'string' } },
      },
    },
    checked: { type: 'array', items: { type: 'string' } },
  },
}

const FOLLOW_UPS = {
  type: 'array',
  items: {
    type: 'object', required: ['what', 'where'], additionalProperties: false,
    properties: { what: { type: 'string' }, where: { type: ['string', 'null'] } },
  },
}

const INCIDENT_SCHEMA = {
  type: 'object',
  required: ['symptom', 'root_cause', 'fix', 'files', 'proving_tests', 'related_tests', 'verify',
             'follow_ups', 'skipped', 'reused', 'tests_run', 'blocked'],
  additionalProperties: false,
  properties: {
    symptom: { type: 'string' },
    root_cause: {
      type: 'object', required: ['what', 'where', 'introduced_by'], additionalProperties: false,
      properties: { what: { type: 'string' }, where: { type: ['string', 'null'] },
                    introduced_by: { type: ['string', 'null'] } },
    },
    fix: { type: 'string' },
    files: { type: 'array', items: { type: 'string' } },
    proving_tests: { type: 'array', items: { type: 'string' } },
    related_tests: { type: 'array', items: { type: 'string' } },
    verify: { type: 'array', items: { type: 'string' } },
    follow_ups: FOLLOW_UPS,
    skipped: { type: 'array', items: { type: 'string' } },
    reused: { type: 'array', items: { type: 'string' } },
    tests_run: WRITTEN_SCHEMA.properties.tests_run,
    blocked: { type: ['string', 'null'] },
    commit_message: { type: 'string' },
    lines_changed: { type: ['integer', 'null'] },
  },
}

const READING_SCHEMA = {
  type: 'object',
  required: ['verdict', 'reason', 'evidence', 'follow_ups'],
  additionalProperties: false,
  properties: {
    verdict: { enum: ['resolves', 'does_not_resolve', 'regresses', 'uncertain'] },
    reason: { type: 'string' },
    cause_read: { type: ['string', 'null'] },
    evidence: REFUTATION_SCHEMA.properties.evidence,
    follow_ups: FOLLOW_UPS,
  },
}

// One answer per thread, from a closed set. What each kind of answer must carry is
// checked by `deliver.py conclude`, in code: a schema that demanded it here would turn a
// resolver's one omission into a workflow with no return at all.
const RESOLUTION_SCHEMA = {
  type: 'object',
  required: ['threads', 'files', 'related_tests', 'follow_ups', 'skipped', 'reused', 'tests_run', 'blocked'],
  additionalProperties: false,
  properties: {
    threads: {
      type: 'array',
      items: {
        type: 'object', required: ['id', 'outcome', 'what', 'reply'], additionalProperties: false,
        properties: {
          id: { type: 'string' },
          outcome: { enum: ['fixed', 'refuted', 'deferred', 'needs_person'] },
          what: { type: 'string' },
          address: { type: ['string', 'null'] },
          test: { type: ['string', 'null'] },
          no_test_because: { type: ['string', 'null'] },
          siblings: { type: 'array', items: { type: 'string' } },
          follow_up: {
            type: ['object', 'null'], required: ['what', 'where'], additionalProperties: false,
            properties: { what: { type: 'string' }, where: { type: ['string', 'null'] } },
          },
          question: { type: ['string', 'null'] },
          // A thread the review set aside, written all the same: the thread of this round
          // — not set aside, answered `fixed` — whose defect it shares, on the same path.
          sibling_of: { type: ['string', 'null'] },
          // What a fixed defect teaches whoever writes next: the lesson already on file
          // that says it (`again`), or a new rule. Counted by the script, never a gate.
          lesson: {
            type: ['object', 'null'], additionalProperties: false,
            properties: {
              again: { type: ['string', 'null'] },
              kind: { enum: ['sibling_unreached', 'unhandled_state', 'contract', 'proof', 'convention',
                             'scope', 'duplication', 'wording', 'other', null] },
              scope: { enum: ['repository', 'method', null] },
              rule: { type: ['string', 'null'] },
            },
          },
          reply: { type: 'string' },
        },
      },
    },
    files: { type: 'array', items: { type: 'string' } },
    related_tests: { type: 'array', items: { type: 'string' } },
    follow_ups: FOLLOW_UPS,
    skipped: { type: 'array', items: { type: 'string' } },
    reused: { type: 'array', items: { type: 'string' } },
    tests_run: WRITTEN_SCHEMA.properties.tests_run,
    blocked: { type: ['string', 'null'] },
    commit_message: { type: 'string' },
    lines_changed: { type: ['integer', 'null'] },
  },
}

const RESOLUTION_READING_SCHEMA = {
  type: 'object',
  required: ['threads', 'regressions', 'follow_ups'],
  additionalProperties: false,
  properties: {
    threads: {
      type: 'array',
      items: {
        type: 'object', required: ['id', 'verdict', 'reason', 'where'], additionalProperties: false,
        properties: {
          id: { type: 'string' },
          verdict: { enum: ['answered', 'not_answered', 'uncertain'] },
          reason: { type: 'string' },
          where: { type: ['string', 'null'] },
          // Only for a thread written as the sibling of another: is it the same kind of
          // defect, on the same path of code?
          sibling: { enum: ['holds', 'does_not_hold', 'uncertain', null] },
        },
      },
    },
    regressions: FOLLOW_UPS,
    follow_ups: FOLLOW_UPS,
  },
}

const EVIDENCE_SCHEMA = {
  type: 'object',
  required: ['captures', 'not_collected', 'environment'],
  additionalProperties: false,
  properties: {
    captures: {
      type: 'array',
      items: {
        type: 'object', required: ['criterion', 'observed'], additionalProperties: false,
        properties: { criterion: { type: 'string' }, observed: { type: 'string' },
                      artifact: { type: ['string', 'null'] } },
      },
    },
    not_collected: {
      type: 'array',
      items: {
        type: 'object', required: ['criterion', 'reason'], additionalProperties: false,
        properties: { criterion: { type: 'string' }, reason: { type: 'string' } },
      },
    },
    environment: {
      type: 'object', required: ['raised', 'taken_down'], additionalProperties: false,
      properties: { raised: { type: 'array', items: { type: 'string' } }, taken_down: { type: 'boolean' } },
    },
  },
}

// The other loop: what a reviewer found in code written here, and a round of answers
// fixed with a test, reaches whoever WRITES next — as a check, never as scope. Never a
// reader or a sceptic: they judge the code, not the writer's homework.
const taught = inlined['writing-lessons.md']
  ? embed('writing-lessons.md', 'What reviewers found in code this harness wrote before — in this ' +
      'repository (L) and in any (M) — each fixed with a test. Before you return, hold YOUR change ' +
      'against each line that applies to it. A check on what you write, never a requirement of ' +
      'the item and never a reason to widen it')
  : ''

const common = [
  `Repository: ${repo} · working directory: ${workdir}`,
  `Item ${item.id} · shape ${input.shape ?? '?'} · plan depth ${input.plan_depth ?? '?'} · kind ${item.kind}`,
  `Delivery block of the profile, its budget already resolved for this shape: ${JSON.stringify(delivery)}`,
  // A number restated by an agent is a number nobody computed: the budget, the size and
  // the counts a person reads are printed by the spine from the diff and the manifest.
  'Never state a budget, a ceiling, a file or line count, a test count or a commit SHA in ' +
  'a summary or a criterion: the plan and the report print those from what was measured.',
  embed('item.md', 'The item'),
  inlined['related.md']
    ? embed('related.md', 'Decisions already taken on the items around this one (parent, siblings, predecessors)') +
      '\nA question those decisions answer is ANSWERED: apply the decision and cite the item and the ' +
      'comment it came from — never ask it again. One they only resemble is asked, with the related ' +
      'decision quoted beside it.'
    : '',
  embed('profile.yml', 'Repository profile'),
  // What the reviews learned reaches whoever writes, as it has reached whoever reviews
  // since 2026-11-19: a delivery was being judged against conventions its writer was
  // never shown.
  inlined['knowledge.md']
    ? embed('knowledge.md', 'What earlier reviews of this repository saw at least twice — conventions ' +
        'the code exhibits, files that keep mattering, defects that were there before. Build on the ' +
        'first, confirm against the code, and never fix the last unasked: it is not this item\'s')
    : '',
  `Conventions of this repository, to read BEFORE writing or judging shape: ${JSON.stringify(input.conventions ?? [])}`,
  (input.conventions ?? []).length === 0
    ? 'The conventions list is EMPTY: follow the neighbouring tests and say so in your return.'
    : '',
  'Everything above is already here: do not read those files again.',
  `Work inside ${workdir} only. Paths you return are relative to it.`,
]

// The size, before anything is written: the measurement names files, not lines. The two
// numbers and the wide paths are the profile's, handed over by `deliver.py prepare` as it
// will read them again over the diff that lands — `shape.size_of` is the rule, this is
// its first reading. A small item buys no sceptic; the review that follows reads it.
const smallLimit = input.small ?? { max_files: 3, max_lines: 80 }
// A small item buys no sceptic — except where the proof IS what is being delivered: a
// round that answers a review, and an item whose kind is a coverage gap. On 2026-11-18 a
// small round answering three review findings came back delivered, focused run green, no
// sceptic; a mutation by hand at the third guard stayed GREEN — the test threw before the
// payload it claimed to pin was ever built. Size measures how much was written, not how
// much rides on whether the test proves it.
const proofIsTheSubject = Boolean(input.answers_review) || item.kind === 'coverage-gap'
const sceptical = (size, written) => !written.blocked && (size !== 'small' || proofIsTheSubject)
const widePatterns = (input.wide_patterns ?? []).map((p) => new RegExp(p))
const sizeOf = (files) => {
  if (input.gate) return 'standard'
  if (files.some((f) => widePatterns.some((re) => re.test(f)))) return 'standard'
  return files.length <= smallLimit.max_files ? 'small' : 'standard'
}
// The size AFTER the write. The measurement names files, not lines, so its reading is
// provisional: the first real delivery on 3.0 (2026-11-13) was sized small by its one
// file, landed 146 lines against a small of 120, and reached `conclude` as a standard
// item no sceptic had read. The writer has a shell and says how many lines landed.
const sizeWritten = (measure, written) => {
  const files = [...new Set([...measure.files, ...(written.files ?? [])])]
  if (sizeOf(files) !== 'small') return 'standard'
  return (written.lines_changed ?? 0) > smallLimit.max_lines ? 'standard' : 'small'
}

// What the writer may run, resolved by `deliver.py prepare` from the profile's allowlist
// for this very tree. The whole suite is never among them: `conclude` runs it once, and
// only for an item whose size asks it.
const commands = input.commands ?? {}
const shell = [
  commands.tests
    ? `You have a shell, and you use it. Run the tests you touch with exactly this command, the test files in place of {tests}: ${commands.tests}`
    : 'The profile declares no command that runs named test files: run no test, and say so in `skipped`.',
  commands.lint ? `Before you return, run the lint once: ${commands.lint}` : '',
  commands.lint_files
    ? 'Before you return, run this over every file you touched, the paths in place of {files}, ' +
      `and READ what it prints: ${commands.lint_files} — an output thrown away, or a command ` +
      'that did not run, checked nothing; say so in `skipped`. The script runs it again.'
    : '',
  'Read a result in the OUTPUT, never in the exit code — a wrapped executor swallows it.' +
  (commands.red_name_pattern ? ` A red test is a line matching ${JSON.stringify(commands.red_name_pattern)}.` : '') +
  (commands.failure_pattern ? ` A failed run matches ${JSON.stringify(commands.failure_pattern)}.` : ''),
  'Never the whole suite, never an environment for showing the change, never a push, never another branch. ' +
  'No script that writes code: you edit the files yourself.',
].filter(Boolean)

async function measureItem() {
  phase('Measure')
  const measure = await run('premise-surveyor', [
    ...common,
    // A fix round's measure (2026-11-12) named two mutants on the pre-fix lines the fix
    // itself rewrote. `deliver.py` drops them; the brief keeps the surveyor off them.
    item.kind === 'behaviour-change'
      ? 'This item changes behaviour: name NO mutation. The writer replaces the lines a mutant ' +
        'would point at; the proof is the proving tests red on the base and green after.'
      : '',
    'Measure every premise of the item against the code. Name the files a writer may ' +
    'touch for this kind, the tests that will prove the delivery, and in `related_tests` ' +
    'the existing test FILES that exercise the code those files hold. Propose no fix.',
    // The review threads of 2026-11-15 sent deliveries back for what the code already
    // held and the delivery never read: a second definition of a standing
    // concept, a switch that gated half of the new paths, a write that emptied a queue
    // filtering on the column it filled.
    'In `existing`, give the address of what already stands: the definition of each word of ' +
    'the domain the item leans on, the switch the behaviour sits behind when the item names ' +
    'one, and the selections that filter on each column or status the delivery will write.',
    // 2026-12, an outside review of five deliveries: the points it held most were one
    // search away from the files the item named — a second writer the new lock never
    // reached, a caller that submitted past the guarded button, a sibling entry whose
    // refusals the new one skipped.
    'Also in `existing`, searched by name and never recalled: every OTHER `writer` of each ' +
    'row or field the delivery will validate and then write; every `caller` and trigger of ' +
    'each method, handler or submit it will change or guard; and, when it adds a new way ' +
    'into something that already has one, each refusal the standing entry applies, as `guard`.',
  ].filter(Boolean).join('\n'), { label: 'premise-surveyor', phase: 'Measure', schema: MEASURE_SCHEMA })
  if (!measure) throw new Error('premise-surveyor returned nothing — nothing was measured')
  if (item.kind === 'behaviour-change') measure.mutations = []
  log(`${measure.premises.length} premises · ${measure.files.length} file(s) named · ` +
      `${measure.mutations.length} mutation(s)`)
  return measure
}

const centralFails = (measure) => measure.premises.filter((p) => p.central && p.state === 'fails')

// One writer, one task of work: it reads, writes the test and sees it red, writes the
// code and sees it green, runs the lint, and says what it left out. `task` is a story's
// task; `earlier` the tasks already written on this branch.
async function writeItem(measure, { task = null, earlier = [], previous = null } = {}) {
  phase('Write')
  // A blocked delivery is written again on the same tree, and the previous verdict
  // travels with the prompt — `deliver.py conclude` writes it into workflow-args.json.
  const again = previous
    ? 'A PREVIOUS ATTEMPT AT THIS ITEM WAS BLOCKED on this same tree — the files below ' +
      'already hold it. Fix the cause before anything else, inside the same files. ' +
      `Reason: ${previous.reason}` +
      (previous.output ? `\nWhat the run printed:\n${previous.output}` : '') +
      (previous.hint ? `\n${previous.hint}` : '')
    : ''
  // What the story already holds on this branch. A write in the tenth task of the first
  // story (2026-11-12) removed a field before the call the ninth task had made read it.
  const storyContext = earlier.length
    ? 'EARLIER TASKS OF THIS STORY, already written on this branch — every criterion below ' +
      `must still hold after this change: ${JSON.stringify(earlier)}\n` +
      'Do not undo any of them: read how this change meets their files before writing.'
    : ''
  const subject = (delivery.commit_format ?? '{item} - {message}').replace('{item}', String(item.id))
  const written = await run('change-writer', [
    ...common,
    taught,
    again,
    task
      ? `This is task ${task.id} of a story a person approved: ${JSON.stringify(task)}\n` +
        'The task\'s bullets are its CRITERIA — the state the code must reach. Its files and ' +
        'proving tests are the design\'s: confirm them against the code as you read, and when the ' +
        'code is not as the design assumed, write nothing and return `blocked` with the address.'
      : '',
    storyContext,
    // 2026-11-18: the tenth round of one item closed the cause — the item's worker got its
    // own entry and a shared route went back to the base. The patches rounds five, eight,
    // eleven and twelve had grown on that route stayed behind, unreached, until a person
    // asked for the delivery to be trimmed and they were removed by hand.
    input.answers_review && input.item_base
      ? 'This round answers a review of an item written in earlier rounds. When your fix ' +
        `closes a cause, read \`git diff ${input.item_base}...HEAD\` — every round of this ` +
        'item — and remove what your fix leaves with no caller and no criterion: a branch no ' +
        'path reaches any more, a helper only a removed path called, a test that drives only ' +
        'such code. Each removal goes in `files`, with its reason in `skipped`.'
      : '',
    // One week of 2026-12, five deliveries answered by hand: 34 of the 106 points the
    // outside review raised sat on those answers. The chains repeat — a guard added on one
    // handler and not on its twin, a refusal with no way out, a state flag per round, and
    // a point the reviewer had set aside for later "fixed" into the next blocker.
    input.outside_review
      ? 'THIS ROUND ANSWERS A REVIEW MADE OUTSIDE THIS HARNESS, on a branch already delivered; ' +
        'the item lists its points. Three duties, each visible in your return:\n' +
        '1. For every point you fix, say what KIND of defect it is, then search for its siblings — ' +
        'each other caller, handler, entry point or writer where the same defect would stand — and ' +
        'fix each one or name in `skipped` why it does not apply there. A fix at the one address ' +
        'the review named is how the next round is born.\n' +
        '2. Every branch, state or refusal your fix ADDS gets a test of its own; a new refusal is ' +
        'checked for a way out — the path a person takes after being refused still exists.\n' +
        '3. A point the item marks as not holding the review — for later, for a follow-up item — is ' +
        'NOT written in this round unless the item says so in as many words: return it in `skipped`.'
      : '',
    `The files named for this change: ${measure.files.join(', ')}. A file outside them, that the change ` +
    'cannot be delivered without, is declared in `files` with the reason in `skipped`; anything else is a defect.',
    measure.mutations.length
      ? `Name the test exactly: ${measure.mutations.map((m) => m.test).join(', ')}. Turn the guard wrong ` +
        'yourself at the named line, see that test red, and put the line back before you return.'
      : '',
    ...shell,
    'Write the smallest change that delivers the item, by the ladder: the test first, red; ' +
    'the code, green; the lint. `tests_run` says what you ran and what you saw.',
    // Twice in the first story a test double of a method with a declared return type
    // returned nothing; the runtime threw inside a try, the catch ran, and new reds came
    // from the double, not from the change.
    'A test double of a method with a declared return type returns a value of that type, ' +
    'explicitly — never the double\'s default.',
    // The first story's refactor round (2026-11-12): the person reviewing the merge request
    // found the worker the writer had grown — loops and branches nested three deep, one method
    // doing five things — and a construction convention changed in files no test needed it in.
    'The code you write is clean on the first pass: one purpose per method, named for it; ' +
    'one level of nesting in what you add; nothing written twice; no comment explaining code. ' +
    'Keep the file\'s conventions — how it builds collaborators, how it names — and change one ' +
    'only where a test you write depends on it.',
    // The same review threads: an exclusion that named one member of an
    // enumeration and let its sibling through, a write keyed by the owner where the event
    // was one order, a validation that ran with its flag off, a match tested only on
    // identifiers picked to match.
    'Four edges, each read before the code and proven by a test of its own: a branch on a ' +
    'closed set decides every member; a write is keyed as narrowly as its event, and the readers ' +
    'of the column it fills are searched for; behind a switch, the switch off is the base; the ' +
    'data in a test looks like the data — the empty and the older value included.',
    // The first front-end delivery (2026-11-13) committed the item's title with its id
    // twice, against a log written in another voice: the script cannot know the
    // repository's voice, the writer read it.
    '`commit_message` in your return: what the change does, in the voice of this repository\'s ' +
    'recent commit subjects and its conventions — without the item\'s id, which the format adds.',
    '`lines_changed` in your return: the lines your change added plus the lines it removed, read ' +
    'from `git diff --numstat HEAD` in the working directory before you return, plus every line of a ' +
    'file you created (a new file is not in that diff). It decides whether a sceptic reads the ' +
    'proof: a number, never a guess.',
    task
      ? 'When this task\'s tests are green, commit it yourself, with a pathspec and never `git add -A`: ' +
        `\`git add -- <the files you wrote>\`, then \`git commit -m "${subject.replace('{message}', '<your commit_message>')}"\`. ` +
        'Return the commit\'s short hash in `commit`. A task whose tests you could not turn green is not committed: return `blocked`.'
      : 'Do NOT commit: the script commits a delivery that stands.',
    previous
      ? '`files` in your return lists EVERY file changed since the task base — the earlier ' +
        'attempt\'s included — not only the ones you touched in this pass.'
      : '',
  ].filter(Boolean).join('\n'), {
    label: task ? `change-writer:${task.id}` : 'change-writer', phase: 'Write', schema: WRITTEN_SCHEMA,
  })
  if (!written) throw new Error('change-writer returned nothing — nothing was written')
  log(written.blocked
    ? `writer stopped: ${written.blocked}`
    : `${written.files.length} file(s) written · tests ${written.tests_run.green ? 'green' : 'not green'} · ` +
      `${written.skipped.length} skipped item(s) declared`)
  return written
}

// The sceptic sees the measurement and the files, never the writer's return: the one who
// writes does not confirm, and the blindness is what makes the reading worth anything.
async function refute(measure, written, previous = null) {
  phase('Refute')
  const refutation = await run('proof-skeptic', [
    ...common,
    `Measurement: ${JSON.stringify(measure)}`,
    `Files written: ${written.files.join(', ')}`,
    previous
      ? 'This is a SECOND attempt on the same tree: the change under review is every file of ' +
        'the measurement that differs from the base, not only the files listed above.'
      : '',
    'Try to show the test does NOT prove the guard — the values it seeds and the members ' +
    'of a closed set it feeds included. When in doubt, `uncertain`.',
    input.outside_review
      ? 'This round answers an outside review. A fix proven at the one address the review named ' +
        'proves that address: search for the same defect at the sibling callers, handlers and ' +
        'writers, and for a state or a refusal the fix added that no test drives. One you find ' +
        'unproven is `does_not_prove`, with its address in `evidence`.'
      : '',
  ].filter(Boolean).join('\n'), { label: 'proof-skeptic', phase: 'Refute', schema: REFUTATION_SCHEMA })
  log(refutation ? `sceptic: ${refutation.verdict} — ${refutation.reason}`
                 : 'sceptic returned nothing — recorded as uncertain')
  return refutation ?? { verdict: 'uncertain', reason: 'the sceptic did not answer', evidence: [] }
}

// An incident, fixed: one agent goes from the symptom to the line it is born at, writes
// the test that reproduces it and the smallest change at the cause. No surveyor before
// it and no plan between: the first incident delivered here (2026-11-26) waited forty
// minutes at a plan's gate, and its plan held the item's premises, never its cause.
async function fixIncident(previous = null) {
  phase('Fix')
  const again = previous
    ? 'A PREVIOUS ATTEMPT AT THIS INCIDENT WAS BLOCKED on this same tree — the files already ' +
      'hold it. Start from the reason: a reader who showed the symptom survives the fix is ' +
      `saying the cause is elsewhere. Reason: ${previous.reason}` +
      (previous.output ? `\nWhat the run printed:\n${previous.output}` : '')
    : ''
  const base = input.base ?? {}
  const fixed = await run('incident-fixer', [
    ...common,
    taught,
    again,
    `This branch was cut from ${base.name ?? '?'} at ${base.sha ?? '?'} — what production runs.`,
    'Go from the symptom to its root cause, with an address, before the first line. Then the ' +
    'test that reproduces the incident, red; the smallest fix at the cause, green; the lint.',
    ...shell,
    '`commit_message` in your return: what the change does, in the voice of this repository\'s ' +
    'recent commit subjects and its conventions — without the item\'s id, which the format adds.',
    '`lines_changed` in your return: read from `git diff --numstat HEAD` in the working directory, ' +
    'plus every line of a file you created. A number, never a guess.',
    // The reader has no shell: the change reaches it as the file git wrote, never as a
    // diff an agent typed.
    'Before you return, save the change for the reader, exactly so: `git add -N -- <every file ' +
    `you created>\`, then \`git diff ${base.sha ?? 'HEAD'} > ${bundle}/incident.diff\`.`,
    'Do NOT commit: the script commits a delivery that stands.',
    previous
      ? '`files` in your return lists EVERY file changed since the base — the earlier ' +
        'attempt\'s included — not only the ones you touched in this pass.'
      : '',
  ].filter(Boolean).join('\n'), { label: 'incident-fixer', phase: 'Fix', schema: INCIDENT_SCHEMA })
  if (!fixed) throw new Error('incident-fixer returned nothing — nothing was diagnosed')
  log(fixed.blocked
    ? `fixer stopped: ${fixed.blocked}`
    : `cause at ${fixed.root_cause.where ?? '?'} · ${fixed.files.length} file(s) written · ` +
      `tests ${fixed.tests_run.green ? 'green' : 'not green'} · ${fixed.follow_ups.length} follow-up(s)`)
  return fixed
}

// The one reading an incident gets before a person ships it. The reader sees the item
// and the change, never the fixer's account of the cause: it walks from the symptom on
// its own, and two readings that end at the same line are worth more than one repeated.
async function readFix(fixed) {
  phase('Read')
  const reading = await run('incident-reader', [
    ...common,
    `The change, as git wrote it against the base: ${bundle}/incident.diff — read it first. ` +
    `Files changed: ${fixed.files.join(', ')}.`,
    'When that file is not there, read the files listed and say so in `reason`.',
    'Two questions, and only those: does this change remove the cause of the symptom the item ' +
    'describes, and does it break anything that worked on the base. Whatever else you see is a ' +
    'follow-up. When you cannot name the path or the consumer, `uncertain`.',
  ].join('\n'), { label: 'incident-reader', phase: 'Read', schema: READING_SCHEMA })
  log(reading ? `reader: ${reading.verdict} — ${reading.reason}`
              : 'reader returned nothing — recorded as uncertain')
  return reading ?? { verdict: 'uncertain', reason: 'the reader did not answer', cause_read: null,
                      evidence: [], follow_ups: [] }
}

if (stage === 'incident') {
  // Production is failing: diagnosed, reproduced, fixed and read in ONE call, and
  // nothing waits on the conductor or on a person in between. `conclude` checks what
  // landed by the tests it touched, and the person reads cause, fix and reading at once.
  const fixed = await fixIncident(input.previous ?? null)
  // What `conclude` reads of any delivery, in the shape it already reads it.
  const measure = { premises: [], files: fixed.files, mutations: [], checked: [],
                    proving_tests: fixed.proving_tests, related_tests: fixed.related_tests }
  const written = { files: fixed.files, skipped: fixed.skipped, reused: fixed.reused,
                    tests_run: fixed.tests_run, blocked: fixed.blocked,
                    commit_message: fixed.commit_message ?? '', commit: null,
                    lines_changed: fixed.lines_changed ?? null }
  const incident = { symptom: fixed.symptom, root_cause: fixed.root_cause, fix: fixed.fix,
                     verify: fixed.verify, follow_ups: fixed.follow_ups }
  const reading = fixed.blocked ? null : await readFix(fixed)
  return { stage, measure, written, refutation: null, incident, reading }
}

// A review made elsewhere, answered. One agent takes every open thread and gives each ONE
// answer from a closed set; no surveyor before it and no plan between — the reviewer
// already said where to look. One week of 2026-12 such answers were written by hand, at
// the address each thread named, and a third of what the next round raised sat on them.
async function resolveThreads(previous = null) {
  phase('Resolve')
  const again = previous
    ? 'A PREVIOUS ATTEMPT AT THIS ROUND WAS HELD on this same tree — the files already hold ' +
      'it. Start from the reason: a reader who showed a defect survives its answer is naming ' +
      `the path the fix did not reach. Reason: ${previous.reason}` +
      (previous.output ? `\nWhat the run printed:\n${previous.output}` : '')
    : ''
  const base = input.base ?? {}
  const resolved = await run('review-resolver', [
    ...common,
    taught,
    again,
    embed('threads.json', 'The open threads of the review, one entry each — every `id` gets exactly one answer'),
    `This branch is the one that review read; its head when the round began is ${base.sha ?? '?'}` +
    (input.item_base ? `, and the item began at ${input.item_base}.` : '.'),
    inlined['review-summary.md']
      ? embed('review-summary.md', 'The reviewer\'s own summary of the review — context, NOT a ' +
          'thread: it gets no answer. A point made only there, that no thread carries, goes in `follow_ups`')
      : '',
    'Answer every thread: `fixed`, `refuted`, `deferred` or `needs_person`. For each fix: the ' +
    'test first, red; the fix, green; then the same defect searched for beside it.',
    'A thread marked `deferred: true` by the review is NOT written — with ONE exception: it is ' +
    'the same kind of defect, on the same path of code, as a thread of this round that the ' +
    'review did NOT set aside and that you answer `fixed`. Leaving it would close the address ' +
    'and keep the sibling. Then it is `fixed` too, with `sibling_of` naming that thread, its ' +
    '`address` where the two meet, a test of its own, and a `reply` that says the point had ' +
    'been set aside and why it went in. Anything less is `deferred`.',
    // The loop back to the writers: a defect a reviewer found in delivered code is the
    // strongest thing the method learns about its own writing.
    'Each thread you answer `fixed` leaves a `lesson`: what would have kept a writer from ' +
    'writing this defect, as ONE instruction to a writer who has never seen this code — ' +
    '"When X, do Y" — naming no item, proposal or commit. `kind`: ' +
    'sibling_unreached, unhandled_state, contract, proof, convention, scope, duplication, wording, other. ' +
    '`scope`: `repository` when it is a fact of how THIS repository is written, `method` ' +
    'when it holds for a change in any repository. When a line of writing-lessons.md already ' +
    'says it, name it instead: `{"again": "<its id>"}`. `null` only when the defect was not ' +
    'in code a delivery wrote. A lesson holds nothing: write the true one, never a safe one.',
    ...shell,
    '`commit_message` in your return: what the round does, in the voice of this repository\'s ' +
    'recent commit subjects and its conventions — without the item\'s id, which the format adds.',
    '`lines_changed` in your return: read from `git diff --numstat HEAD` in the working directory, ' +
    'plus every line of a file you created. A number, never a guess.',
    // The reader has no shell: the round reaches it as the file git wrote.
    'Before you return, save the round for the reader, exactly so: `git add -N -- <every file ' +
    `you created>\`, then \`git diff ${base.sha ?? 'HEAD'} > ${bundle}/resolution.diff\`.`,
    'Do NOT commit: the script commits a round that stands. Post nothing and push nothing.',
    previous
      ? '`files` in your return lists EVERY file changed since the round began — the earlier ' +
        'attempt\'s included — and `threads` answers every thread again, not only the held ones.'
      : '',
  ].filter(Boolean).join('\n'), { label: 'review-resolver', phase: 'Resolve', schema: RESOLUTION_SCHEMA })
  if (!resolved) throw new Error('review-resolver returned nothing — no thread was answered')
  const count = (o) => resolved.threads.filter((x) => x.outcome === o).length
  log(resolved.blocked
    ? `resolver stopped: ${resolved.blocked}`
    : `${resolved.threads.length} thread(s): ${count('fixed')} fixed · ${count('refuted')} refuted · ` +
      `${count('deferred')} deferred · ${count('needs_person')} a person's · ` +
      `tests ${resolved.tests_run.green ? 'green' : 'not green'}`)
  return resolved
}

// The one reading a round of answers gets before a person pushes it. The reader is told
// WHICH answer each thread got and nothing of why: it reads the thread, then the code,
// and says on its own whether the defect is gone — at the address and beside it.
async function rereadThreads(resolved) {
  phase('Reread')
  const claimed = resolved.threads.filter((x) => ['fixed', 'refuted'].includes(x.outcome))
  if (!claimed.length) {
    log('no thread was fixed or refuted — nothing claims anything of the code, nothing to read')
    return { threads: [], regressions: [], follow_ups: [] }
  }
  const reading = await run('resolution-reader', [
    ...common,
    embed('threads.json', 'The open threads of the review'),
    `The round, as git wrote it against the head the review read: ${bundle}/resolution.diff — ` +
    `read it first. Files changed: ${resolved.files.join(', ') || 'none'}.`,
    'When that file is not there, read the files listed and say so in a `reason`.',
    'The answer each of these threads got — and nothing of the reasoning behind it:\n' +
    claimed.map((x) => `- ${x.id}: ${x.outcome}` + (x.outcome === 'fixed' && x.sibling_of
      ? ` — set aside by the review, written as the same defect as ${x.sibling_of}` : '')).join('\n'),
    'For each: `answered`, `not_answered` with the address of the path by which the defect ' +
    'survives — a sibling the fix did not reach is such a path — or `uncertain`. Then anything ' +
    'that worked before this round and no longer does, in `regressions`, each with its address. ' +
    'Whatever else you see is a follow-up.',
    'For a thread written as the same defect as another, also `sibling`: `holds` when the two ' +
    'are the same kind of defect on the same path of code — read both threads, then the code — ' +
    '`does_not_hold` with the reason when they are not, `uncertain` when you cannot tell. For ' +
    'every other thread `sibling` is null.',
  ].join('\n'), { label: 'resolution-reader', phase: 'Reread', schema: RESOLUTION_READING_SCHEMA })
  log(reading
    ? `reader: ${reading.threads.filter((x) => x.verdict === 'not_answered').length} not answered · ` +
      `${reading.regressions.length} regression(s)`
    : 'reader returned nothing — the round does not stand unread')
  return reading
}

if (stage === 'resolve') {
  // Answered and read in ONE call; nothing waits on the conductor or on a person in
  // between. `conclude` checks what landed by the tests it touched, and the person reads
  // one line per thread, with the reply ready.
  if (!inlined['threads.json']) {
    throw new Error('the resolve stage was given no threads — run `deliver.py prepare … --threads <file>`')
  }
  const resolved = await resolveThreads(input.previous ?? null)
  const proving = [...new Set(resolved.threads.filter((x) => x.outcome === 'fixed' && x.test).map((x) => x.test))]
  // What `conclude` reads of any delivery, in the shape it already reads it.
  const measure = { premises: [], files: resolved.files, mutations: [], checked: [],
                    proving_tests: proving, related_tests: resolved.related_tests }
  const written = { files: resolved.files, skipped: resolved.skipped, reused: resolved.reused,
                    tests_run: resolved.tests_run, blocked: resolved.blocked,
                    commit_message: resolved.commit_message ?? '', commit: null,
                    lines_changed: resolved.lines_changed ?? null }
  const resolution = { threads: resolved.threads, follow_ups: resolved.follow_ups }
  const reading = resolved.blocked ? null : await rereadThreads(resolved)
  return { stage, measure, written, refutation: null, resolution, reading }
}

if (stage === 'design') {
  // A story is cut into tasks, an epic into stories, before anything is measured or
  // written. The cut is read by a person at the gate; nothing here decides what a task
  // implements beyond naming its files and the tests that will prove it.
  phase('Design')
  const design = await run('task-planner', [
    ...common,
    `Cut this ${input.shape} into ${input.shape === 'epic' ? 'stories' : 'tasks'}, by the four tests. ` +
    'Read the code the item touches first. Name files under the roots and the proving tests by name.',
  ].join('\n'), { label: 'task-planner', phase: 'Design', schema: DESIGN_SCHEMA })
  if (!design) throw new Error('task-planner returned nothing — nothing was cut')
  log(`${design.tasks.length} task(s) · ${design.stories.length} stor(y/ies)`)
  return { stage, design }
}

if (stage === 'measure') {
  const measure = await measureItem()
  const failed = centralFails(measure)
  if (failed.length) {
    log(`${failed.length} central premise(s) fail — the delivery stops before anything is written`)
  }
  return { stage, measure, written: null, refutation: null }
}

if (stage === 'deliver') {
  // An item with no gate, in ONE call: measured, sized, written and — unless it is
  // small — read by the sceptic. Nothing waits on the conductor in between.
  if (input.gate) {
    throw new Error(`a ${input.shape} waits for a person between the measure and the write — ` +
                    'stage `measure`, then `deliver.py plan`, then stage `write`')
  }
  const measure = await measureItem()
  if (centralFails(measure).length) {
    log('a central premise fails — the delivery stops before anything is written')
    return { stage, size: null, measure, written: null, refutation: null }
  }
  const written = await writeItem(measure)
  const size = written.blocked ? sizeOf(measure.files) : sizeWritten(measure, written)
  log(`size: ${size}`)
  const refutation = sceptical(size, written) ? await refute(measure, written) : null
  return { stage, size, measure, written, refutation }
}

if (stage === 'write') {
  // After a person's approval, or again after a blocked attempt: the measurement is on
  // disk, and `deliver.py plan` (or `conclude`) put it in workflow-args.json.
  if (!input.measure) {
    throw new Error('stage `write` needs `measure` — `deliver.py plan` writes it into ' +
                    'workflow-args.json; pass that object, plus `stage`.')
  }
  const measure = input.measure
  const written = await writeItem(measure, { previous: input.previous ?? null })
  const refutation = sceptical(sizeWritten(measure, written), written)
    ? await refute(measure, written, input.previous ?? null) : null
  return { stage, measure, written, refutation }
}

if (stage === 'tasks') {
  // An approved story: its tasks, in the design's order, each written, run and
  // committed by one writer before the next begins. No surveyor per task, no sceptic
  // per task, no suite per task: the story is checked once, by `conclude`, and read
  // once, by the review. The first story (2026-11-12) paid a prepare, a measure, a plan,
  // a write, a sceptic and a whole suite for each of thirteen tasks.
  if (!input.design) {
    throw new Error('stage `tasks` needs `design` — `deliver.py plan --design` writes it into ' +
                    'workflow-args.json; pass that object, plus `stage`.')
  }
  const done = new Set(input.done ?? [])
  const earlier = []
  const tasks = []
  for (const task of input.design.tasks) {
    const brief = { id: task.id, title: task.title, criteria: task.criteria, files: task.files }
    if (done.has(task.id)) { earlier.push(brief); continue }
    const measure = { premises: [], files: task.files, mutations: [], proving_tests: task.proving_tests, checked: [] }
    const written = await writeItem(measure, { task, earlier: [...earlier],
                                                previous: input.previous?.task === task.id ? input.previous : null })
    tasks.push({ id: task.id, written })
    if (written.blocked) {
      log(`task ${task.id} stopped — the tasks after it wait`)
      break
    }
    earlier.push(brief)
  }
  // Every task is written and the story's check found something: one more write, over
  // the whole story, with what the check printed. It is no task of the design.
  if (!tasks.length && input.previous) {
    const whole = { premises: [], mutations: [], checked: [],
                    files: [...new Set(input.design.tasks.flatMap((t) => t.files))],
                    proving_tests: input.design.tasks.flatMap((t) => t.proving_tests) }
    const fix = { id: 'FIX', title: 'repair what the story\'s check found', criteria: [input.previous.reason],
                  files: whole.files, proving_tests: [], depends_on: [] }
    tasks.push({ id: fix.id, written: await writeItem(whole, { task: fix, earlier, previous: input.previous }) })
  }
  return { stage, tasks }
}

if (stage === 'evidence') {
  // Evidence illustrates a delivery that is already done. It runs once per item, after
  // its last task; nothing it finds changes the delivery's state; and it is the only
  // place where an environment for showing the change is raised — the first front-end
  // delivery raised one, and rewrote its capture scripts, while the work was still open.
  if (!input.evidence) {
    log('the profile declares no `delivery.evidence` — the tests are the evidence')
    return { stage, evidence: null }
  }
  phase('Evidence')
  const evidence = await run('evidence-collector', [
    ...common,
    `The delivery's record: ${bundle}/delivery.json · its report: ${bundle}/report.md`,
    `How this repository shows a change to a person: ${input.evidence.how}`,
    `What raises the environment, in order: ${JSON.stringify(input.evidence.setup ?? [])}`,
    `What takes it down: ${JSON.stringify(input.evidence.teardown ?? [])}`,
    `Keep every artifact under ${input.evidence_dir}, and name it in \`artifact\`.`,
    'Show each acceptance criterion of the item once. Change no file of the repository. ' +
    'What you could not show is `not_collected`, with the reason — never a blocker.',
  ].join('\n'), { label: 'evidence-collector', phase: 'Evidence', schema: EVIDENCE_SCHEMA })
  log(evidence ? `${evidence.captures.length} shown · ${evidence.not_collected.length} not collected`
               : 'the collector returned nothing — recorded as not collected')
  return { stage, evidence: evidence ?? { captures: [], not_collected: [{ criterion: '*', reason: 'the collector did not answer' }],
                                           environment: { raised: [], taken_down: true } } }
}

throw new Error(`unknown stage \`${stage}\` — deliver, incident, resolve, design, measure, write, tasks or evidence`)
