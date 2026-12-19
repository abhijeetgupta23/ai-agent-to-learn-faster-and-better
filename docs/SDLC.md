# SDLC workflow

One long-lived planner keeps the big picture; every other job is a subagent that
starts with a clean context and hands off through GitHub, not chat.
Interactive version: [`SDLC_PLAYBOOK.html`](SDLC_PLAYBOOK.html).

```mermaid
flowchart TD
  S1[1. Write the story<br/>you · issue] --> S2[2. Tier it<br/>S / M / L]
  S2 --> S3[3. Research<br/>researcher · issue comment]
  S3 --> S4[4. Plan<br/>main · Opus · plan comment]
  S4 --> S5[5. Tests first<br/>tester · issue body only]
  S5 --> S6[6. Code each step<br/>coder · one per step]
  S6 --> S7[7. Review<br/>CI + Codex · you merge]
  S7 --> S8[8. Docs and lessons<br/>docs subagent]
  S2 -. tier S .-> S5
  S6 -. questions .-> S4
  S7 -. fixes .-> S6
  W[W. Weekly cleanup<br/>cleanup subagent · whole repo]
```

## Tiers

| Tier | Any of these makes it this tier | Stages | Merge |
|------|-----------|--------|-------|
| L | Touches `.github/sensitive-paths.txt` (money, secrets, user data, auth, injection defences, deploy, the tier rules) · a risky code pattern tier-check scans for | All; the plan comes to you only if it changes what the story promised | On your instruction, after Claude checks CI + Codex |
| M | Agent or prompt code (`src/agent/`, `src/tools/`, `src/course.py`) · new `src/` file · more than one `src/` package · a workflow that gates nothing · new behaviour a user can notice | All | Auto-merge after green checks and a clear Codex review; no owner |
| S | None of the above | 5, 6, 7 | Auto-merge on green required checks (tests + tier-check); no Codex wait |

> **Pre-launch mode (0 real users):** "a user can notice" doesn't raise the tier and "when unsure, go up" is off. Label the lowest tier tier-check allows; the L rules still apply. Revisit when real users arrive.

After launch: pick the **highest** row that matches, and when unsure go one tier up.

Merge mechanics:
- The PR carries the same `tier:*` label as its issue. If tier-check raises it, relabel both.
- S: Claude turns on GitHub auto-merge as soon as the PR is open; if checks are already green, it merges directly. S does not wait for Codex: the required checks (tests and `tier-check`) decide. If Codex comments on an S PR, before or after merge, a real miss becomes a code gate.
- M: Claude asks `@codex review` once CI and tier-check are green (gates first, Codex second). When Codex has reviewed the latest commit and every thread is resolved, Claude adds the `codex-clear` label and turns on auto-merge; tier-check fails auto-merge on an M PR without that label. Any new push removes the label until Codex has reviewed again. If Codex raises something, Claude fixes it, adds a gate that would have caught it, and asks again once the gates are green. After two rounds without a clear review, Claude adds `hold` and asks you. Claude never overrules Codex.
- L: gates, then Codex, then Claude merges only when you say "merge". Opening the story is your yes to what it does, so the plan does not wait for you unless it changes that (see "When the owner is asked").
- If an S or M PR waiting on auto-merge is promoted to L, tier-check fails it and Claude turns auto-merge off.
- The `codex-clear` label is set by Claude, so it is a guard against accidents (an S PR promoted to M while queued), not proof: tier-check cannot see Codex's review itself, and a push after the label is only caught by Claude removing it. Replacing the label with a status posted from Codex's actual review is queued in `docs/learn-faster-handoff.md`.
- Every M and L PR description ends with `Codex findings: N real, N noise`.

```mermaid
flowchart TD
  D[PR diff] --> Q1{Sensitive path?<br/>Risky code pattern?}
  Q1 -- yes --> L[min tier L]
  Q1 -- no --> Q2{Agent or prompt code?<br/>New src file?<br/>2+ src packages?<br/>Non-gating workflow?}
  Q2 -- yes --> M[min tier M]
  Q2 -- no --> S[min tier S]
  L & M & S --> C{label below min?}
  C -- yes --> F[tier-check fails]
  C -- no --> P[tier-check passes]
```

The check (`.github/workflows/tier.yml` → `.github/scripts/check_tier.py`) sets a
floor from the diff. It also scans the changed lines of non-test
Python: reading env vars or secrets, a model client outside `src/llm.py`, a new
HTTP route, `UNTRUSTED` prompt text, or running commands all force L, whatever the
file. The grading workflow (`tier.yml`) runs from the default branch via
`workflow_run`, triggered by the no-op `tier-trigger.yml`, and the PR's commits
are only diffed, never run, so a PR cannot loosen its own grading. The trigger
itself is loaded from the PR, so tier-check fails any PR whose `tier-trigger.yml`
differs from the default branch's (a changed trigger could stop label or
auto-merge changes from being re-graded); a deliberate change merges as an admin. Edits to the workflow, checker or rules take
effect only after they merge. It also fails while a PR has the `hold` label,
or while auto-merge is on for an L PR. Behaviour changes it cannot see are judgement: the planner
raises the tier, never lowers it.

### Who picks the tier, in plain words

Think of the tier as a size sticker on every change. Two helpers pick it, and
one rule keeps them honest.

```
              L ┃  money, user data, secrets, auth, deploy, the tier rules
              M ┃  agent or prompt code, new src/ file, 2+ src/ packages
- - - - - - - - ┃ - - - - tier-check's line: nothing goes below it - -
              S ┃  small fix in one area
```

| Helper | What it looks at | Uses AI? | What it can do |
|---|---|---|---|
| tier-check (`check_tier.py`) | Which files changed and risky patterns in the changed lines (not how many: size isn't risk) | No. Plain rules: same change, same answer | Draws the line: the lowest tier allowed |
| Codex, following `AGENTS.md` | What the change means (money, data, secrets, auth, injection defences) | Yes | Flags a too-low label as P1, never lowers it |
| The researcher agent, then you | The story: does it change what users see? | Yes, the agent suggests; you set the label | Push the tier **up**, never below the line |

- tier-check can't see intent, so it can't tell a risky one-line change from a
  harmless one. That's why people and the AI helper can raise the tier.
- The AI helper can be wrong, so it can't lower the tier. If it suggests too
  low a tier, tier-check fails the PR.
- tier-check and its rules come from `main`, never from the PR being graded,
  so a change can't rewrite the rules that grade it.

## Who specifies what, and what happens to a miss

Settled with the owner on 12 Dec 2026.

- **The owner's specs:** product (the story), agent behaviour, and data science (evals and metrics).
- **Claude's spec:** the tech spec, which is the plan comment in stage 4.
- **Every miss becomes a code gate.** When Codex or the owner catches something in review, the fix includes a lint rule, test or check that would have caught it, so the next PR has to pass it. A note in `CLAUDE.md` alone is not enough.
- **Code gates decide the merge; Codex is a first filter.** S merges on the required checks alone (since 12 Dec 2026). M merges after a clear Codex review with no owner step (since 12 Dec 2026, D-017). L needs Codex and your "merge". Codex is the last word on M, so its findings are counted on every PR.

## When the owner is asked, and what the ask says

**In plain words:** The line runs without you. It stops and asks in six cases only, and each ask has to fit on a phone screen.

```
S ──► never asks          M ──► asks only if stuck          L ──► always asks
```

| You are asked when | Why |
|---|---|
| An L plan changes what the story promised | Research found the story can't be built as written (too slow, data missing, names clash), so what the learner sees or waits for would change. One line: "Plan changes X to Y because Z. OK?" A plan that keeps the story goes straight to tests. |
| An L PR is ready | It touches money, secrets, user data, auth, a deploy, or the factory's own gates (workflows, `check_tier.py`, `sensitive-paths.txt`, these rules). A change to the gates is always L, however small. |
| An M PR is stuck | Codex and the builder have gone two rounds without a clear review. Claude adds `hold` and does not overrule Codex. |
| Codex objects to something you asked for | The builder cannot settle a disagreement between you and the reviewer. |
| The eval budget cap would be exceeded | Only you can lift it. |
| A repository setting must change | Rulesets, secrets and the like are outside what Claude can do. |

Every ask to merge states, in this order:

1. What the change is, in one line.
2. Why it reached you: the tier, and which rule put it there.
3. `Codex findings: N real, N noise`, and any objection still open.
4. The risk if it merges, and how to undo it.
5. One question, last, that "merge" answers.

Claude never asks for anything else. A question the rules already answer is not put to the owner.

## Where state lives

| State | Lives in |
|-------|----------|
| Spec | Issue body (`story` template) |
| Research | Issue comment |
| Plan | Issue comment |
| Current stage | Issue label `stage:*` |
| Tests and code | Branch commits, pushed after every step |
| Review | PR comments |
| Tech debt | Issues labelled `tech-debt` |
| Lessons | CLAUDE.md |

## Files

| Path | Role |
|------|------|
| `.claude/agents/researcher.md` | Read-only code map → issue comment |
| `.claude/agents/tester.md` | Red tests from the issue body, edits `tests/` only |
| `.claude/agents/coder.md` | One plan step, never edits `tests/` |
| `.claude/agents/docs.md` | Docs from `git diff main...HEAD` |
| `.claude/agents/cleanup.md` | Weekly bloat removal, no behaviour change |
| `.claude/commands/{research,test,code}.md` | `/research <n>`, `/test <n>`, `/code <n> <step>` |
| `.github/ISSUE_TEMPLATE/story.yml` | Story shape: who, action, outcome, criteria, tier |
| `.github/workflows/ci.yml` | ruff + pytest — make it a required check |
| `.github/workflows/tier-trigger.yml`, `tier.yml` | No-op trigger on PR events → trusted grader on the default branch, posts the `tier-check` status |
| `.github/scripts/check_tier.py`, `.github/sensitive-paths.txt` | The tier rules: sensitive paths, size, spread and changed-line patterns |
| `AGENTS.md` | Codex review guidelines: meaning-level tier and safety rules |

## Weekly cleanup

```bash
git switch -c cleanup/$(date +%G-w%V)
ruff check . --select F401,F841,ERA001 --fix
vulture src/ --min-confidence 80
npx jscpd src/
# then: "Use the cleanup subagent on the findings and open tech-debt issues."
pytest tests/
```

## One-time setup (manual)

- Labels: `stage:research`, `stage:plan`, `stage:tests`, `stage:code`, `stage:review`,
  `tier:S`, `tier:M`, `tier:L`, `story`, `tech-debt`, `cleanup`, `hold` (blocks any merge while applied)
  (`for l in research plan tests code review; do gh label create "stage:$l"; done`).
- Branch protection on `main`: require the `test (py3.10/3.11/3.12)` checks and the
  `tier-check` status, and "Require conversation resolution before merging" (so Codex
  threads block). `tier-check` first appears once `tier.yml` is on `main`.
- Settings → General → "Allow auto-merge" (needed for tier S).
- Enable the Codex GitHub reviewer for `@codex review`.
