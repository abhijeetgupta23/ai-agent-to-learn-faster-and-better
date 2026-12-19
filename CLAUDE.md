# Project
Learn Faster: a personal AI tutor that teaches a work skill by having you build a real project, one piece a day. For now, for people who already code.
Build brief: `docs/learn-faster-agent-architecture.md` (build order: §12). Next step per session: `docs/learn-faster-handoff.md`.
- The model decides: that's where personalisation and flexibility come from. Code guarantees: rules live in gates, never only in the prompt.
- Every build-order step runs through the issue-to-PR flow below (story → … → PR), never as ad-hoc commits, even if a pasted handoff or prompt says "plan mode, commit per step".
- Log every eval score with a date (`docs/baseline.md`, then `docs/scores.md`). Never invent a number.
- This repo is public: no graph data, course spines, tuned values or learner data.

<!-- vester:visual-first:start -->
# Visual-first responses

Prefer visuals over prose in every response. Prose is boring — **especially** for code and technically heavy concepts.

- Default to a diagram, table, flowchart, annotated code map, or rendered chart **before** writing paragraphs.
- For architecture / data-flow / system-design questions, render an actual diagram (visualize `show_widget` tool or an Artifact) — don't describe it in sentences.
- When explaining code, show structure visually (boxes/arrows/tables) rather than narrating it line-by-line.
- Keep any accompanying prose short and summary-first.
- **Bare minimum first.** Every chat reply opens with the answer in 1–2 plain lines. Add detail only when the owner asks for it.
- **Explain-tech pages: every story, otherwise only on request.** Each story gets one (rule below). For anything else, answer in chat and publish an `anthropic-skills:explain-tech` page only when the owner asks; `/eli5` only when the owner asks. A page's headline states the answer; everything else goes below it under "Details: read if the headline isn't clear".
<!-- vester:visual-first:end -->

# How we work: SDLC workflow

Full playbook: `docs/SDLC.md` (summary) and `docs/SDLC_PLAYBOOK.html` (interactive).
This file holds conventions only — never feature details. Keep it under 200 lines.

| # | Stage | Who | Output | Label after |
|---|-------|-----|--------|-------------|
| 1 | Write the story | You | Issue from `story` template | — |
| 2 | Tier it (S/M/L) | You | `tier:*` label | `stage:research` (S → `stage:tests`) |
| 3 | Research | `/research <n>` → researcher | Issue comment | `stage:plan` |
| 4 | Plan | Main session (Opus) | Plan comment, numbered steps | `stage:tests` |
| 5 | Tests first | `/test <n>` → tester | Red tests, pushed | `stage:code` |
| 6 | Code each step | `/code <n> <step>` → coder | One commit per step, pushed | `stage:review` |
| 7 | Review | CI + tier-check green, then `@codex review` (M/L), then merge (see below) | Green PR, `Closes #<n>` | — |
| 8 | Docs and lessons | docs subagent | Docs in same PR, ≤1 CLAUDE.md line | — |

Rules:
- **Every step's output opens with "In plain words"** (2–3 short sentences + a tiny before/after picture, no jargon), then the technical detail: story, research comment, plan comment and each plan step, the tester's and coder's report back, PR description, review replies to the owner, docs changes, and the weekly cleanup PR.
- State lives in GitHub (issue body, comments, labels, branch, PR). Push after every step.
- **One explain-tech page per story, not per step.** When the story's PR is opened, the main session runs the `anthropic-skills:explain-tech` skill on what the whole story changed (before/after), publishes the artifact, saves a PNG to `docs/issues/<n>/picture.png`, pushes it, and comments on the issue with the image (raw URL pinned to the commit SHA) plus the artifact link. For frontend stories, the visual demo's screenshots go in it. Steps in between post text only ("In plain words" first). Subagents can't publish artifacts, so this is always the main session's job.
- **Frontend changes always ship with a visual demo.** Any PR that changes how a page looks posts one validation comment before merge: before/after screenshots (desktop 1280px and phone 390px), a contrast table (every text/background pair ≥ 4.5), a `web-design-guidelines` re-run with no new findings, no JS errors on load, and nothing clipped, overlapping or scrolling sideways. Auto-merge goes on only after it passes; any failure keeps the PR open and goes to the owner.
- **Frontend coders see the design.** A frontend story names its committed mockup PNG (`docs/issues/<n>/…png`). The coder opens it before building, then screenshots its own work at 1280px and 390px and compares it with the mockup before committing (`.claude/agents/coder.md`). The tester still works from the text only. The coder also reads the four design skills in `.claude/skills/` (frontend-design, ui-ux-pro-max, taste-skill, web-design-guidelines); project rules win over them.
- **Design decisions live in `docs/DESIGN_DECISIONS.md`.** Any design change adds an entry in the same PR (id, date, why, replaces, affects); changing your mind adds a new entry and marks the old one replaced.
- The tester gets only the issue number and reads only the issue body.
- Coders never edit `tests/`; they log unrelated mess as `tech-debt` issues instead of fixing it.
- Product/design questions from a coder go back to the planner; the plan comment is updated.
- Planning stage: "Don't implement yet." Claude never reviews its own PR; Codex does.
- Gates first, Codex second: on M and L, Claude asks `@codex review` only once CI and tier-check are green, so Codex never reviews a PR the gates already reject. After a fix, ask again only once the gates are green again.
- After opening a PR, Claude subscribes to its activity without asking and acts whenever something needs it: answers Codex, fixes CI, and turns on auto-merge for S right away (S does not wait for Codex; the required checks, tier-check included, decide), or merges directly if checks are already green. For M, once Codex has reviewed the latest commit and every thread is resolved, it adds the `codex-clear` label and turns on auto-merge; it removes the label on any new push.
- Bloat is handled by the weekly cleanup subagent, not per PR.
- **Bank a story when work fits the owner's brand.** After a PR merges something on the owner's two content pillars (production agents; evals and feedback loops), propose the story in chat and, only after the owner says yes, add one row to the owner's Notion database "Agent-building stories" (find it with Notion search): Story, Pillar, Problem, Root cause, Fix, Result, Lesson, a hook under 140 characters, one expert question, PR link, date. Status is Ready if every number is measured, else "Waiting for number" with what's missing in Needs. Read the owner's artifacts "B2B brand strategy, explained" and "LinkedIn post playbook, explained" first and pass their checks (no employer IP, no teaching-method internals). Never edit those artifacts and never post or schedule anything; the owner turns rows into posts in claude.ai.
- Anything deliberately put off until there are real users goes in `docs/PARKED.md`, so it isn't forgotten at launch. Add the entry in the same PR that parks it.
- Stay under ~60% of the context window per phase; split if needed.
- In cloud sessions `gh` may be unauthenticated: use the GitHub MCP tools instead.

# Tiers: S / M / L
Full rules and how tier-check works: `docs/SDLC.md` § Tiers.

**Pre-launch mode (0 real users):** label the lowest tier tier-check allows; the L rules still apply in full. Process changes you approve in chat skip the story; the PR is the record. Revisit when real users arrive.

| Tier | Any of these | Merge |
|------|------|------|
| **L** | Path in `.github/sensitive-paths.txt` (money, secrets, user data, auth, injection defences, deploy, the tier rules) · a risky code pattern tier-check scans for | Your "merge" (the plan comes to you only if it changes the story) |
| **M** | Agent or prompt code (`src/agent/`, `src/tools/`, `src/course.py`) · new `src/` file · 2+ `src/` packages · a workflow that gates nothing · behaviour a user can notice | Claude, after a clear Codex review (rule below) |
| **S** | None of the above | Claude, on green checks; no Codex wait (rule above) |

- tier-check sets the minimum tier from the diff and fails a PR labelled below it. Judgement can raise a tier, never lower it; relabel the issue and PR together.
- The `hold` label stops any merge. Claude never merges L, or turns on auto-merge for it, without your "merge".
- M merges without you once Codex is clear. If Codex raises something, Claude fixes it, adds a gate for it and asks again once the gates are green. After two rounds without a clear review, Claude adds `hold` and asks you; it never overrules Codex.
- Every M and L PR description ends with `Codex findings: N real, N noise`, so Codex's hit rate can be read off the PRs.
- The owner is asked only in the cases listed in `docs/SDLC.md` § "When the owner is asked", and every ask follows the five-line shape given there. A change to the factory's own gates is always L.

# Code conventions
- Lint: `ruff check .` — Tests: `pytest tests/` (offline, no API key). CI runs both on every PR.
- Reuse `src/llm.py` for model calls and `src/harness/` for retry/limits/cost — don't add new helpers.
- Every LLM response is parsed into a Pydantic model (`src/schemas.py`); never parse prose.
