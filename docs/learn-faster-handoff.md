# Learn Faster rebuild: session handoff

**In plain words:** This page tells each new Claude Code session which part of the rebuild to do next. The goals come from the architecture brief. The way of working comes from this repo's normal flow: every step starts as an issue and ends as a PR.

```
before: paste prompt → plan mode → commit per step
after:  pick next step → story issue → tier → research → plan → tests → code → PR
```

Brief: `docs/learn-faster-agent-architecture.md` (the teacher harness settled 16 to 19 Dec; build order: §12, evals: §11). Names: `docs/GLOSSARY.md`.

**Next step (19 Dec 2026):** the harness stories in §12, in order: Harness 1 #137 (brief), 2 #103 (sandbox), 3 #138 (LangChain + free model), then 4 #139 once #129 merges. The Phase 1 to 4 steps and "Expected tiers" below are the 17 Nov plan and are kept for history only; §12 replaces them.
Process: `CLAUDE.md` and `docs/SDLC.md`. If this page and those disagree, they win.

## Ground rules

- Each build-order step in §12 is one story: issue from the `story` template, tier, then `/research`, plan, `/test`, `/code`, PR. No ad-hoc commits.
- Big steps can be split into several stories. Keep each phase under ~60% of the context window.
- Record every eval score and failure count with a date: `docs/baseline.md` in Phase 1, then `docs/scores.md`. Leave a field empty if it hasn't been measured. Never invent a number.
- Nothing from Phase 4 goes in this public repo, ever. Graph data and course spines start in the private repo after step 11.
- Ask before anything destructive (deleting files, rewriting history, changing deploys).

## Build-line stories, separate from the rebuild

Decided in a claude.ai chat on 11 to 12 Dec 2026. Read `docs/notes/2026-12-11_to_12_chat-session.md` before picking one up. Each is its own small story through the normal flow, and none blocks a rebuild step.

Done on 12 Dec 2026: smoke test, screenshots, uptime and error alert on the live site (#114 to #116, #118, #120); secret scanning (#117); Codex only after green gates (#117); cleanup prunes stale rules (#119). Parked: human touches per PR (P-10).

Queued next, in order. Together they answer two questions: is the agent alive, and is it still good.

1. **Agent alive, every 6 hours.** *(Done: #126, `GET /ops/llm-check`.)* The uptime job also sends "hi" to the real model through a guarded deep-health route on the server, so it uses the server's own key and the exact model IDs production uses. Cap the reply at a token or two. Pass is a 200 and a non-empty reply. Retry once after a minute before failing, so a provider blip doesn't page the owner. A free or substitute model is not acceptable here: the point is to catch an expired key, spent credit, a retired model ID or a provider outage.
2. **Answer evals gate.** A required check on every PR. When the diff touches agent files (prompts, model calls, tools, schemas, eval cases) it runs **one** eval case, rotating through the set so each case still gets a pre-merge run over time. CI runs the case and compares the numbers itself; it never trusts a hand-edited table. On any other PR it reports "not applicable" and passes.
3. **Full suite once a day.** A scheduled run of the whole eval set against `main`, skipped when no agent file has changed since the last passing run. A red run opens an issue, blocks the next agent PR until it is fixed, and lists the commits it covered so the culprit can be found.
4. **Eval budget gate.** Evals may not burn tokens without limit:
   - One result per agent version: hash the agent files and the eval set, and reuse a passing result for the same hash.
   - Fail fast: the single case runs before anything wider.
   - A dollar ceiling per run, enforced in `src/harness/`, and a cap on eval runs per day.
   - **Only the owner can lift the cap.** Claude never overrides it, re-runs around it or raises the limit on its own. It asks, and waits.
   - **Every ask to lift it states the day's spend first:** runs so far today, input and output tokens, and dollars. Every eval run records those three numbers so the total can be read off at any time, and the owner can ask for "eval spend today" whenever they like.

5. **The builder checks its own work in the running app.** For a change with no screen to screenshot, the coder starts the app with the scripted fake model, exercises the flow it changed, and attaches what happened (request, reply, any screenshot) to the PR's evidence. Offline, so no model cost.
6. **"Codex clear" as a required status.** M auto-merges after a clear Codex review, but today only Claude's rule enforces that. Post a status when Codex has reviewed the head commit with no open threads, and require it for M.

Owner-only, not a story: give CI its own API key with a spend limit set at the provider, as a backstop if the gate above has a bug.

## Expected tiers

tier-check decides the real tier from the diff. This is a forecast, so L stories are planned for your approval up front.

| Step | What | Likely tier | Why |
|---|---|---|---|
| 1 | Baseline scores | S | Docs only |
| 2 | Data model + course format | L | Data model change, `src/schemas.py` |
| 3 | Test runner + red-flag scan | L | New module; runs learner code |
| 4 | Scripted-learner eval harness | L | New module |
| 5–8 | Loop rewrite, gates, judge, trace | L | Changes control flow, model calls, data shape |
| 9 | Same-session evals green | M or L | Depends on what the fixes touch |
| 10 | Head-to-head benchmark | L | New model clients |
| 11 | Repo split | L | Moves packages, deploy |

## Session prompts

### Session 1: Phase 1 (steps 1 to 4)

```
Read docs/learn-faster-agent-architecture.md and docs/learn-faster-handoff.md.
Phase 1 is steps 1 to 4 of §12. Open one story issue per step (story template),
tier each, and take step 1 through the full flow to a PR.

Step notes:
1. Baseline: run current tests and evals; save every score and failure count
   to docs/baseline.md. If an eval needs an API key we don't have, record it
   as "not run" with the reason.
2. Data model (§7) and course format (§1 "Courses"). Coding course with
   the 2-milestone sample project (order-status tool, then refund tool), its tests
   and a reference solution. The plan comment must show the full schema; I
   approve it before /test.
3. Test runner (`TestResult`: passed/total + failures, several runs each) and
   red-flag scan (flags `if "refund" in question:` routing).
4. Scripted-learner eval harness for §11 with pass conditions wired. Most fail
   until Phase 2; record which in docs/baseline.md.

Don't touch the agent loop yet.
```

### Session 2: Phase 2 (steps 5 to 9)

```
Phase 2 of §12, as stories. Use the Phase 1 evals as the tests. Update
docs/scores.md after each PR. Settle §10 decisions 2 and 3 in the first
plan comment.
```

### Session 3: Phase 3 (steps 10 and 11)

```
Phase 3 of §12, as stories. Propose the repo split in the plan comment before
moving any files.
```

### Session 4 onward: Phase 4

One step per session, in the private repo.

## Open decisions to settle in session 2

From §10 of the brief:
- Live chat or submission-based sessions.
- Which models for the tutor, checks and judge (cheaper ones for checks and judge).
