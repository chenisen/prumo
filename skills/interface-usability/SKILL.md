---
name: interface-usability
description: How to read a change to an interface — a screen, a flow, a form, the words a person reads — for usability and experience: the journey, the states every surface has, the ten usability heuristics as questions on a diff, forms, feedback, wording, and the part of accessibility (WCAG 2.2) that code shows. Neutral of language, framework and design system. Use when reviewing the usability or the experience of a diff.
---

# Usability and experience for diff review

Knowledge, not method: what to do with a finding is decided by the harness that loads
this skill. Nothing here names a project, a framework or a component library. What a
project decided about its own interface — who uses it, which components exist, which
conformance level it adopted — comes from that project, never from here.

## How to use it in a review

1. **Find the person before the pixels.** Who opens this screen, to get what done, coming
   from where and going where next? The item says it, or the code around the change does.
   A reading with no person in it is a style review.
2. **Walk the journey the change touches, in order**, as that person: arrive, understand,
   act, wait, see the result, recover when it goes wrong. At each step ask the questions
   below.
3. Every finding names **file and line**, the **moment of the journey** it breaks, and
   **what the person sees or cannot do** — never "poor UX".
4. Every finding carries **what to do instead**, concrete and small, in terms of what the
   project already has. A critique with no proposal is half a finding.
5. **Say what code cannot tell you.** Contrast of computed colours, alignment, overflow
   with real content, how long a wait feels — list them as things to look at on the
   running screen. Do not guess them, and do not stay silent about them.
6. **List what you checked and what does not apply.** Silence is not "nothing found".

## The states every surface has

A screen is not one picture. For each view, list, form or action the change adds or
alters, find in the code what the person sees in each state — a state with no code is a
blank, a frozen screen or a lie:

| State | What to look for in the diff |
|---|---|
| Loading | a wait with nothing on screen; a control still clickable while its request runs; layout that jumps when the content lands |
| Empty | a list or a result with zero items rendering nothing, or rendering the header of a table with no row and no word about why |
| Error | a failed request swallowed, logged only, or shown as a code; an error that removes what the person typed; no way to try again |
| Partial | some items loaded and some failed, shown as if complete |
| Success | an action that ends with no confirmation; a confirmation that vanishes before it can be read; the person left on a stale screen |
| Disabled | a control greyed out with no reason given anywhere; a blocked path that never says what unblocks it |
| Long and extreme | a name of eighty characters, a list of two thousand rows, a value of zero, a missing optional field — truncation with no way to read the rest |
| Permission | a person without the right sees a broken screen instead of a sentence that says so |

## The ten heuristics, as questions on a diff

| # | Heuristic | Ask of the change |
|---|---|---|
| 1 | Visibility of system status | after every action, does the screen say what is happening and what happened, in time to matter? |
| 2 | Match with the real world | are the words the person's own — the trade's, the item's — or the database's and the code's? |
| 3 | User control and freedom | can the person back out, cancel, undo, close — without losing what they did before? |
| 4 | Consistency and standards | does the same thing look, read and behave the same as elsewhere in this product? is a platform convention broken for no reason? |
| 5 | Error prevention | is the mistake made impossible or caught before submitting — a constraint, a default, a confirmation only where the act cannot be undone? |
| 6 | Recognition over recall | does the person have to remember a value from another screen, a code, a format — or is it shown, offered, or carried over? |
| 7 | Flexibility and efficiency | is the frequent path short? does the keyboard work? is a repeated act a single act? |
| 8 | Minimalist design | does every element on the screen serve this task? what competes with the primary action? |
| 9 | Recognise, diagnose, recover from errors | does an error say, in plain words, what went wrong, where, and what to do now? |
| 10 | Help and documentation | where the task is not obvious, is the hint at the point of need — and not instead of a clearer design? |

## Forms and input

- Every field has a **visible label** tied to it in the markup; a placeholder is not a
  label — it disappears on the first keystroke.
- Required and optional are told apart **before** the person submits.
- Validation speaks **beside the field**, in words, when the person can still act on it —
  not as one banner listing codes, and not on every keystroke before they finished typing.
- A failed submit **keeps everything typed** and puts the focus on the first problem.
- The field's type and hints match its content (numeric keypad for a number, the right
  autocomplete token, a mask that accepts a pasted value in any common shape).
- Submitting **twice** does not act twice: the control is busy while the request runs.
- A destructive or irreversible act names what will be lost and asks once; a reversible
  act offers undo instead of asking.
- Defaults are the commonest answer, never the most convenient to implement.
- A long form saves progress, or says before the start what will be needed.

## Feedback and time

- Under about a tenth of a second an answer feels immediate; past one second the person
  needs a sign the system is working; past ten they need progress, or a way to leave and
  come back. Read what the code does at each of those marks for the request the change
  adds.
- Optimistic changes are rolled back **visibly** when the request fails.
- A message that matters does not auto-dismiss before it can be read, and is not the only
  record of what happened.
- A background change (a list refreshed, a status flipped by somebody else) does not
  move what the person is about to click.

## Words on the screen

- The primary action is a **verb that says what happens** ("Send the proposal"), never
  "OK", "Submit" or "Yes" under a question the person has to reread.
- One term for one thing, across the change and the screens around it.
- Error text states the problem and the next step; it carries no internal code, no stack,
  no name of a field as the database spells it.
- No sentence blames the person. No sentence that only the author understands.
- Text that is built from pieces survives plurals, zero, and a long translation.
- Dates, money and numbers are shown the way the audience writes them.

## Access for everyone — what code shows (WCAG 2.2, A and AA)

**Perceivable**
- an image that carries meaning has a text alternative; a decorative one is hidden from
  assistive technology (1.1.1);
- structure is in the markup — headings in order, lists as lists, tables with headers, a
  form control with a programmatic label (1.3.1);
- colour is never the **only** carrier of a state, an error or a link (1.4.1);
- text and essential graphics have contrast against their background — 4.5:1 for body
  text, 3:1 for large text and for the boundary of a control (1.4.3, 1.4.11). Decide it
  only when both colours are literal in the diff; otherwise it is an on-screen check;
- content reflows at a narrow width and at 200% zoom without two-way scrolling (1.4.10).

**Operable**
- everything a pointer can do, the keyboard can do, in a sensible order, with no trap
  (2.1.1, 2.1.2, 2.4.3);
- focus is **visible** and not hidden behind a sticky layer (2.4.7, 2.4.11);
- an overlay takes the focus when it opens, keeps it while open, and gives it back to
  what opened it on close;
- a click handler on an element that is not a control — no role, no key handling, no
  place in the tab order — is a control only some people can reach;
- a pointer target is at least 24 by 24 CSS pixels, or has that much space (2.5.8);
- motion that starts by itself can be stopped, and the reduced-motion preference is
  respected (2.2.2, 2.3.3);
- a time limit warns and can be extended (2.2.1).

**Understandable**
- the page and its parts declare their language; a control behaves as its kind predicts
  (3.1.1, 3.2.1, 3.2.2);
- an input error is **identified in text** and tied to its field, with a suggestion when
  one is known (3.3.1, 3.3.3);
- the person is not asked again for what they already gave in the same flow (3.3.7).

**Robust**
- every control has an accessible **name**, a **role** and its current **state** — an
  icon-only button with no name is a button nobody was told about (4.1.2);
- a change that appears without a page load — a result, an error, a counter — is
  announced through a live region or by moving focus (4.1.3);
- a native element is preferred over a generic one made to imitate it; an attribute that
  contradicts the element is worse than none.

## Layout and adaptation

- The primary action is findable without scrolling on the smallest width the product
  supports, and there is one of it per view.
- Hierarchy is carried by structure and spacing before colour and weight.
- Fixed widths and heights around text are where real content overflows.
- A table that cannot shrink says what it does on a narrow screen.
- Related things sit together; a control sits next to what it acts on.

## Consistency with what the project already has

- Before a new component, look for the one the product already uses for this — a second
  date picker, a second modal, a second way to show an error is a cost the person pays
  on every screen from then on.
- Spacing, colour and type come from the project's tokens, not from literals beside
  them.
- The same act keeps the same place and the same name across screens.

This part is judged **only against what the project itself has**: its components, its
tokens, its written guidelines. A preference the project never adopted is not a finding.

## What only the running screen shows

Hand these on, each as one line a person can act on, instead of guessing:

- contrast and legibility of colours that come from tokens, themes or runtime values;
- alignment, spacing rhythm, truncation and overflow with real data;
- how a wait feels, whether a transition helps or delays;
- the focus order as actually rendered, and a screen-reader pass of the changed flow;
- the flow at the narrowest supported width and at 200% zoom;
- whether the person understands the screen without being told — five seconds, cold.

## How heavy a finding is

- **It blocks a person**: on a real path through the changed interface, somebody cannot
  finish the task, cannot perceive what is needed to finish it, loses what they entered,
  or is told something false about what happened. State the path, the input and what
  they are left with. This is a defect in what the code does.
- **It breaks what the project adopted**: a conformance level, a guideline, a component
  rule the project wrote down — quote it.
- **It is friction**: the task can be finished, at a cost — an extra step, a reread, a
  hesitation, an avoidable mistake. A suggestion: concrete, with the alternative.
- **It is polish**: it would be nicer. Say it once, briefly, or not at all.

Most of what a careful reading finds is friction. Say it anyway — that is what this
reading is for — and never dress friction as a block.

## Sources

Jakob Nielsen's ten usability heuristics; W3C Web Content Accessibility Guidelines 2.2,
levels A and AA; the response-time limits from the human-computer-interaction literature
(0.1 s, 1 s, 10 s); common interface-guideline checklists for forms, focus and feedback.
