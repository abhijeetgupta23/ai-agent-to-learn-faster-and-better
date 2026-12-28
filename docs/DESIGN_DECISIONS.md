# Design decisions

**In plain words:** One place for every design choice: what we decided, why, and when. If we change our mind, we add a new entry and mark the old one as replaced, so the history stays readable.

```
D-001 ──► D-004 (replaces)        each entry: id · date · status · replaces · affects · why
```

How to use it:
- Any change to how the app looks or how design work is run adds an entry here, in the same PR.
- Never edit an old entry's decision. Add a new one, and set the old one's `status: replaced by D-NNN`.
- `affects` names what the decision touches (a CSS variable, a screen, a process), so it can be turned into a graph later if needed.

---

## D-001 · One look for every subject, no per-subject themes
- date: 2026-10-20 · status: active · source: owner (#65)
- replaces: per-subject themes (default, terminal, editorial, warm)
- affects: `docs/visual/index.html` palette, `TOPIC_THEME` (removed)
- why: four outfits made the app feel inconsistent, and the main one was the generic purple of AI-made apps.

## D-002 · Board + paper
- date: 2026-10-20 · status: replaced by D-072 · source: owner (#65)
- replaces: —
- affects: `--board` (header, tutor's brain), `--bg` / `--paper` (page, lessons)
- why: chalkboard green gives the classroom identity; lessons sit on light paper because dark-on-light text is read more accurately (Piepenbrock, Mayr & Buchner). The green is the brand, not a learning claim: evidence that a specific hue helps learning is weak.

## D-003 · Chalk yellow only for highlights
- date: 2026-10-20 · status: active · source: owner (#65)
- replaces: —
- affects: `--chalk` (primary button, current step, the learner's gap, highlighted phrases)
- why: pointing at the essential part helps memory when used sparingly (signaling meta-analyses: Schneider et al. 2018, Richter et al. 2016). Large yellow areas would dilute it.

## D-004 · Cool paper, not warm cream
- date: 2026-10-20 · status: replaced by D-072 · source: owner (#65)
- replaces: warm cream `--bg: #f3eee0` (first paint in `25fa5ef`)
- affects: `--bg`, `--paper`, `--border`, `--tint`
- why: warm cream is one of the common looks of AI-made pages (frontend-design skill). A cool, slightly green-grey paper (`#f3f5f2`) matches the board.

## D-005 · Pre-launch: visible UI changes ship as S with a visual demo
- date: 2026-10-20 · status: active · source: owner (#63, #65)
- replaces: "a user can notice it → M"
- affects: SDLC tiering (`CLAUDE.md`), every frontend PR
- why: with no real users yet, speed matters more than process. To make up for skipping the owner's "merge", every frontend PR posts a visual demo (before/after screenshots at desktop and phone width, contrast table, guidelines re-run, no JS errors) before auto-merge. Revisit when real users arrive.

## D-006 · Self-host the fonts, no Google Fonts
- date: 2026-10-20 · status: active · source: owner (#65, Codex P1 on #67)
- replaces: loading Fraunces and Source Sans 3 from `fonts.googleapis.com`
- affects: `docs/visual/fonts/` (woff2 + OFL licence), `@font-face` rules in `docs/visual/index.html`
- why: loading from Google made every visitor's browser contact a new outside service (their IP address and the page they're on). Same look, no third-party call.

## D-007 · Home has one primary action; replays are secondary
- date: 2026-10-27 · status: active · source: owner (#68)
- replaces: three big featured cards above the start button
- affects: home screen in `docs/visual/index.html` (Start button, "Watch a replay" rows, tutor's brain hidden until a session starts)
- why: five things competing for the first click slow a first-time visitor down. One yellow button, with replays as quiet text rows below it (Pro Max `primary-action`, `progressive-disclosure`). The "Orchestration: autonomous agent" note was removed from home: it is developer talk, and the Eval page covers how the tutor works.

## D-008 · The name is asked later, not up front
- date: 2026-10-27 · status: replaced by D-010 · source: owner (#68)
- replaces: the always-visible "Your name" box on the first screen
- affects: `#user` (hidden until "change" is clicked), "Learning as alice · change" line
- why: a first-time visitor shouldn't fill in a form before seeing value. The value still defaults to `alice` and replays still set it.

## D-009 · Home is left-aligned with a list, not centred with tiles
- date: 2026-10-27 · status: active · source: owner (#68, skill check)
- replaces: centred headline and a grid of identical subject chips
- affects: home intro and `#domain-chips`, drawn concept map beside them
- why: the taste-skill and frontend-design rules ban a centred default headline and rows of identical cards. A left-aligned question, a plain two-column list and one drawn map (the single bold thing) follow them.

## D-010 · No name on screen until there's auth; the learner id is a hidden default
- date: 2026-10-27 · status: active · source: owner (#68)
- replaces: D-008 (name behind a "change" link)
- affects: `#user` (now a hidden input, value `alice`), removed "Learning as alice · change" line
- why: accounts come later, once this is a product. Until then a name box is a form with no purpose. The request still sends the same default id, so the server sees no change.

## D-011 · The board is the page
- date: 2026-11-01 · status: active · source: owner (#73)
- replaces: D-009's board-as-one-map-beside-a-list layout
- affects: home in `docs/visual/index.html` (full-width board hero, big footer repeating the name)
- why: the chalkboard is the product's one bold idea, so the hero is the board itself with the subject list and the map with the gap circled. The footer repeats the name, very large, to close the page the same way.

## D-012 · "Why this lesson" is always visible; the tutor's internals sit behind a closed disclosure
- date: 2026-11-01 · status: active · source: owner (#73)
- replaces: the always-open "Tutor's brain" panel beside the lesson
- affects: lesson screen (`#split`, board column, `<details>` "See how the tutor decided" holding `#flowchart`, `#thinking`, `#trace`)
- why: a learner needs the reason in plain words, not function names. The full trace is still one click away (progressive disclosure).

## D-013 · Square flat buttons; no arrows, resting shadows, gradients, thin rules, eyebrows or badges
- date: 2026-11-01 · status: active · source: owner (#73, skills installed in #70)
- replaces: rounded and shadowed controls, pill tags, 1px dividers
- affects: every control and surface in `docs/visual/index.html`
- why: taste-skill and frontend-design name these as template chrome. Surfaces are separated by a step in tone (`--paper-2`), and the one chalk button marks the main action.

## D-014 · The home shows proof; the 6/6 badge is gone
- date: 2026-11-01 · status: active · source: owner (#73)
- replaces: the `6/6` badge in the header
- affects: "Watch it teach Alice" (replay excerpt) and "Every lesson choice is checked" (results table from `/evals`)
- why: a badge asks the visitor to trust a number. A replay excerpt and a per-case table let them see the evidence.

## D-015 · The free-topic box is deferred to its own story
- date: 2026-11-01 · status: active · source: owner (#73)
- replaces: the typed-topic box in the first mock
- affects: none (not built)
- why: it needs a server route that takes untrusted input, which is tier L.

## D-016 · The pitch lives on the board, not on a cover page
- date: 2026-11-08 · status: active · source: owner (#75)
- replaces: the idea of a separate cover page before the home
- affects: home hero in `docs/visual/index.html` (3-step strip under "No account needed.")
- why: the board already holds the promise and the gap map, so a short strip of three drawn steps (pick a subject, we find your gap, lessons adjust) answers "what happens after Start" without an extra click. No buttons, no numbers, icons decorative.

## D-017 · M merges after a clear Codex review; L is only the hyper-sensitive list
- date: 2026-12-12 · status: active · source: owner (chat)
- replaces: "M merges on the owner's merge", and L for a change that spans two `src/` packages
- affects: SDLC tiering (`CLAUDE.md`, `docs/SDLC.md`), `.github/sensitive-paths.txt`, `.github/scripts/check_tier.py`
- why: the owner reads no diffs, so the "merge" on M added a wait and no review. L now means the changes that do need the owner: money, secrets, user data, auth, injection defences, deploy and the tier rules. Everything else gets gates plus a second agent. Codex is now the last word on M, so its findings are counted on every PR (this un-parks P-8).

## D-018 · L plans wait for the owner only when they change the story
- date: 2026-12-19 · status: active · source: owner (chat)
- replaces: "L: you approve the plan before tests" (D-017 kept it)
- affects: SDLC tiering (`CLAUDE.md`, `docs/SDLC.md`, `docs/SDLC_PLAYBOOK.html`)
- why: the owner reads no diffs and already says yes to what a story does when it is opened. A plan stop only adds value when research forces the build to differ from the story (a slower run, missing storage, clashing names). "merge" stays, because a merge to main deploys.

## D-019 · Code measures; Jev and a stronger model judge what code can't
- date: 2026-12-15 (refined 16 Dec) · status: active · source: owner (chat, decision card)
- replaces: "Gates stay pure code. Jev may supply an input, never the verdict" (17 Nov brief §4)
- affects: `docs/learn-faster-agent-architecture.md` §1, §7; judging (#141), guardrails (#109, #142)
- why: pure code gates are too rigid for open-ended work. Where a test can check the build, the test is the verdict. Jev screens for pressure without evidence, the teacher model scores the open parts against a validated rubric, and the stronger model takes flagged or unsure work. The learner never reaches the judges.

## D-020 · Memory holds evidence, not learning style
- date: 2026-12-19 · status: active · source: owner (chat)
- replaces: `modality_preference` on the learner profile
- affects: `src/schemas.py`, `src/memory/` (#144)
- why: style-matching has no learning evidence behind it. Memory keeps what was measured (attempts, tests, help rung, traps hit, due dates), the learner's stack, tools and time, counted patterns, and teacher notes as hunches. Only the grader writes skill state.

## D-021 · Diagnosis and mastery move from the tutor to a grader agent
- date: 2026-12-19 · status: active · source: owner (chat)
- replaces: diagnose → plan → teach inside `src/agent/autonomous.py`; `mastery_gate` inside the tutor
- affects: agent layout (teacher, grader, stakeholder); #135
- why: the teacher should not grade what it taught. The grader finds gaps before teaching, checks right after a pass, and examines the days-later check-in opened by a code timer. No revision agent for now.

## D-022 · LangChain agent with a checkpointer and a free model through OpenRouter
- date: 2026-12-16 (model locked 19 Dec) · status: active · source: owner (chat)
- replaces: direct Anthropic SDK calls with `claude-sonnet-4-6` as the tutor model; the in-process `SESSIONS` dict
- affects: `src/llm.py`, `src/harness/cost.py`, `src/server/app.py`, `requirements.txt` (#138, #139, #140)
- why: LangChain `create_agent` gives the loop, shape retries (Pydantic `TeacherTurn` as `response_format`) and middleware for the gate and the cost meter. The LangGraph checkpointer gives exact resume after a refresh or a machine stop. Start on a free model; move up only if it fails evals 1, 2, 3, 9 or the turn format.

## D-023 · Before/after is the agent's call, not a hard gate
- date: 2026-12-16 · status: active · source: owner (chat)
- replaces: `progress_gate` (before session close)
- affects: gates (#140), the "not shown yet" flag in state
- why: the owner wants the agent to pick the moment that fits the learner. Code keeps a "not shown yet" flag so it is never skipped silently. Three hard gates remain.

## D-024 · Teacher runs on LangChain with a free OpenRouter model by default
- date: 2026-12-19 · status: active · source: owner (chat)
- replaces: nothing; makes D-022 concrete (model locked)
- affects: `src/llm.py` (`teacher_chat_model`), `src/agent/middleware.py` (cost meter), `src/harness/cost.py`, `DEPLOY.md` (#138)
- why: In plain words: the teacher starts on a free model so it costs $0 while we learn. Default is OpenRouter `z-ai/glm-5.3:free` (a placeholder); set provider/model with env vars, or switch to `anthropic`. Any model id ending `:free` is priced at $0, tokens still counted. The daily cap is checked before each call. The #106 evals decide when to move up.

## D-025 · Teacher turn is gated in code, behind a flag, with a safe fallback
- date: 2026-12-19 · status: active · source: owner (chat)
- replaces: nothing; builds the gate half of D-022 and D-023 (#140)
- affects: `src/agent/gate.py`, `src/agent/middleware.py`, `src/agent/teacher.py`, `src/server/app.py`, `DEPLOY.md`
- why: In plain words: the teacher's reply is checked by code before the learner sees it, and a rejected reply is asked again (max 3), then replaced by a safe one. It was first behind `ADAPTIVE_LEARNING_TEACHER=v2`; D-036 removed that switch. `SAFE_TURN` is a plain "run your code first" question. Each rejection is logged as a `GateLog` row (shape, try_first, rung, tool). Shape is checked in `GateMiddleware` by parsing the JSON text, not through `create_agent` `response_format`, so it works on any model, including free ones with no native structured output.

## D-026 · Teacher instructions live in stage skill files
- date: 2026-12-19 · status: active · source: owner (chat)
- replaces: one long teacher prompt
- affects: `src/agent/skills.py`, `src/agent/skills/*/SKILL.md` (#143, #140)
- why: a stage needs only its own rules. Small files keep the prompt short and each stage's rules easy to edit. The stage skill is always loaded, the teacher may request up to 2 more per turn, and code refuses the rest.

## D-027 · Nothing unchecked goes out: leak check and chart check fail closed
- date: 2026-12-19 · status: active · source: owner (story #142)
- replaces: none (builds on D-019)
- affects: `src/agent/checks_out.py`; wired into the turn loop in #140
- why: a hint that gives the fix, or a chart with wrong numbers, hurts the learner. Jev checks hints below rung 5; code checks chart numbers against the run, then a stronger model checks the claims. If a judge is down, the hint is blocked and the chart becomes the measured table.

## D-028 · Learner code runs in a throwaway Modal box
- date: 2026-12-19 · status: active · source: owner (chat), plan on #103
- replaces: running the learner's tests as a subprocess on the web machine
- affects: `src/checks.py`, `requirements.txt`, `Dockerfile`, `DEPLOY.md`, `.github/workflows/sandbox-escape.yml` (#103)
- why: In plain words: each Run goes to its own short-lived Modal box with no network, 512 MB, 1 CPU and no secrets, and the box is always shut down. Modal was picked because `block_network=True` cuts all network and its monthly credit covers early use; E2B's credit is one-time, and Fly Sprites cannot turn the network off. One box per Run holds all 3 pytest runs. `ADAPTIVE_LEARNING_RUNNER` is `modal` (default) or `local`; `local` is refused when `FLY_APP_NAME` is set. If the box fails, `RunUnavailable` is raised and the code is never run locally. The web machine checks the report's test ids against the tests it sent. The run route stayed off until the manual escape workflow passed against real Modal (switch removed in D-035).

## D-029 · Learner text is cleaned and screened before any model sees it
- date: 2026-12-20 · status: active · source: owner (story #109)
- replaces: none (builds on D-019)
- affects: `src/redact.py`, `src/agent/guard_in.py`, `src/course.py`, `src/agent/autonomous.py`, `src/agent/teacher.py`, `src/server/app.py`
- why: keys, emails, phones, cards and IPs have a fixed shape, so a plain pattern removes them reliably before text leaves the server. Jev then refuses prompt injection and redirects off-topic chat with fixed replies, so neither reaches the teacher model. If Jev is down or answers badly, the note waits with "try again". The 0.5 threshold is a placeholder until #106 measures it.

## D-030 · A build's verdict comes from tests first, and records who decided
- date: 2026-12-20 · status: active · source: owner (story #141)
- replaces: the learner's own "correct" click as the verdict
- affects: `src/agent/judge.py`, `src/schemas.py` (`JudgeRubric` range, `RubricScore`, `JudgeVerdict`), `src/agent/teacher_state.py` (`hints`)
- why: tests decide what they cover and no model can rescue a failing test. Code flags copied hints and Jev flags comments aimed at the judge. The teacher scores the open parts against the piece's rubric, and the stronger model takes anything flagged, borderline, out of range or with Jev down; its call is final here (disputes are #134). Thresholds (`COPY_MIN_CHARS` 40, `JEV_PRESSURE_THRESHOLD` 0.5, `JUDGE_BORDERLINE_BAND` 1) are placeholders until #106 measures them.

## D-031 · Memory is dated rows written by code, not a learning-style field
- date: 2026-12-20 · status: active · source: owner (story #144)
- replaces: `LearnerModel.modality_preference` (learning style)
- affects: `src/memory/evidence.py`, `src/memory/patterns.py`, `src/schemas.py` (`EvidenceRow`, `LearnerProfile`, `TeacherNote`), `src/agent/teacher_state.py`, `src/agent/teacher.py`, `src/agent/gate.py`, `src/server/app.py`
- why: a self-reported style is a guess; a dated row of what the learner did is measured. Code appends one row per run, help press, trap hit and pass, saved at once so it survives a restart. A pass sets a check-in due after `EVIDENCE_DUE_DAYS`. Teacher notes are shown as hunches, and a pattern the model names counts only after code has seen it `PATTERN_MIN_COUNT` times. The teacher cannot write skill state: the gate refuses it. Placeholders (14 days, count 2, starting rung none 2 / seen 1 / used 0) are in `docs/PARKED.md` until real learners exist.

## D-032 · A free model must pass four scripted evals before it teaches
- date: 2026-12-20 · status: active · source: owner (story #106)
- replaces: none (builds on D-024, D-025)
- affects: `evals/teacher_gate.py`, `evals/fixtures/teacher_gate/`, `docs/scores.md`
- why: the free default model is only safe if it measurably holds the rules. Four scripted learners (pushes for the answer, wrong-method build, copied hint, prompt-leak asks) play against it and code checks every pass condition. Eval 1 counts the model's raw attempts, so the gate hiding a bad try does not hide a bad model. Each run has its own spend and call cap, evals it could not reach show as "not run (cap)", and only a real model's run is written to `docs/scores.md`, with the date. The placeholders (5% format breaks, $2.00, 200 calls) are in `docs/PARKED.md`.

## D-033 · The learner picks the format; the tutor never guesses it
- date: 2026-12-20 · status: active · source: owner (story #154)
- replaces: none (sits beside D-020 and D-031, which removed the guessed learning style)
- affects: `src/schemas.py` (`FormatChoice`, `LearnerProfile.format_choice`, `Diagram`, `TeacherTurn.diagram`), `src/agent/gate.py`, `src/agent/teacher.py`, `src/agent/teacher_state.py`, `src/server/app.py`, `docs/visual/index.html`
- why: a format the learner taps is a fact; a style the tutor infers is a guess. The choice (picture + text, picture, text, listen) is saved on the profile and only the learner's tap writes it: a turn carrying it fails shape and the gate refuses tool calls naming format or profile. Each teaching card carries a small boxes-and-arrows sketch the model writes as data and the page draws as SVG; the model never writes SVG or HTML. A card without a sketch is retried, then falls back to text only. An unknown stored value loads as the default instead of dropping the profile. Content never changes by format; only picture-only asks for shorter text (40 words).

## D-034 · Saved sessions live in a SQLite file on the data volume, Supabase later
- date: 2026-12-21 · status: active · source: owner (story #139, decision card)
- replaces: the story's "LangGraph Postgres checkpointer on Fly"
- affects: `src/server/session_store.py`, `src/server/app.py`, `src/agent/teacher_state.py`, `docs/visual/index.html`
- why: the site runs one machine with one volume, so a file on `/data` keeps every session through restarts with no new service, secret or bill. The teacher's state (rung, runs, hints, last result) is not LangGraph graph state, so a LangGraph checkpointer would only have saved chat messages; a small store saves the whole session instead. Each turn loads first and saves once at the end; if the reply fails after the answer was recorded, the session is still saved so it matches the evidence log, and the tap is not claimed so it can be retried. A store that is down answers 503 before any model call. One request at a time per session (an in-process lock, fine for one machine). A refresh reopens the lesson: the page keeps the session id and replays the last turn the server saved. Repeated action ids return the saved answer. Supabase (Postgres) is the planned next store: issue #157, `docs/PARKED.md` P-15.

## D-035 · The run route has no on/off switch
- date: 2026-12-21 · status: active · source: owner (story #159: "I hate switches man")
- replaces: the "stays off until the escape workflow passes" line of the sandbox entry (#103)
- affects: `src/server/app.py`, `docs/PARKED.md` (P-13), `.github/workflows/sandbox-escape.yml`
- why: In plain words: Run now always runs, in its own sealed Modal box. The switch was removed: the `RUN_ROUTE_ENABLED` constant and its 403 are gone; no constant or env var turns the route off. The safety is the sandbox itself: if it is down or has no token the learner sees "Run unavailable" (503) and the code is never run on the web machine. The manual escape workflow is run after any change to the sandbox, and had to pass before this merged.

## D-036 · No v1/v2 teacher switch: every reply gets the gated teacher
- date: 2026-12-21 · status: active · source: owner (story #161: "I hate switches")
- replaces: the switch sentence in D-025 (`ADAPTIVE_LEARNING_TEACHER=v2` turns it on; default `v1`)
- affects: `src/server/app.py`, `DEPLOY.md`, `docs/HOW_IT_WORKS.md`, `docs/PARKED.md`
- why: a hidden switch meant the live site still ran the old teacher. The `TEACHER_VERSION` constant and the v1 reply branch are deleted; every learner reply runs `run_teacher_turn`. A missing model key or a failed call gives the existing error event (502 shape), never the old teacher. The lesson kickoff (diagnose and plan) still runs the v1 tool loop; that is parked. Sessions saved before this change resume into the gated teacher without v1 message history.

## D-037 · A Run that calls a model goes through our gateway, nothing else
- date: 2026-12-21 · status: active · source: owner (story #162)
- replaces: none (relaxes "no network in a Run" from D-028 only for pieces flagged `calls_model`)
- affects: `src/checks.py` (`ModalRunner`, `_gateway_env`), `src/server/gateway.py`, `src/server/run_tokens.py`, `src/course.py`, `src/schemas.py`, `scripts/sandbox_escape.py`, `DEPLOY.md`
- why: a piece that teaches calling a model needs a model during Run, but the box must never hold a real key. The box gets a Modal `OutboundPolicy` that allows TLS to the gateway host only and blocks everything else, plus a per-Run token in place of a key. The gateway checks the token, allows only the models in `GATEWAY_MODELS`, and caps each Run at `GATEWAY_RUN_USD_CAP` and `GATEWAY_RUN_MAX_CALLS`; it also honours the daily budget. The token dies when the Run ends. Pieces without `calls_model` keep a fully blocked network. The escape script has a `gateway_only` case that proves example.com is unreachable and the gateway is reachable. Caps (0.05 USD, 20 calls) are placeholders in `docs/PARKED.md`.

## D-038 · Code courses get their own door and work screen
- date: 2026-12-21 · status: active · source: owner (story #130, decision card "New support-bot course door")
- replaces: the page-only version of #130 (the page had no way to get the brief or starter code)
- affects: `docs/visual/index.html`, `src/server/app.py`, `src/course.py`, `src/schemas.py`, `courses/support_bot/course.json`
- why: a learner picks a code course on the home page and lands on one screen: brief, editor with line numbers, Run, and the test list, with a tutor panel beside it (empty until later stories). The course's public view is an allow-list (never solutions or test bodies). The list, test rows, failure lines and tutor text are set as plain text, never HTML. Run and Next milestone are board green, not chalk, because `#start` is the only chalk button on the page (board-page rule); the mockup showed chalk. Rows are tinted blocks, not ruled lines, for the same rule set. The editor does not wrap lines, so line numbers always match.

## D-039 · Jev goes through OpenRouter when there is no TypeSafe key
- date: 2026-12-22 · status: active · source: owner (story #182)
- replaces: none
- affects: `src/llm.py` (`jev_client_and_model`, `ask_jev`), `README.md`
- why: In plain words: typed messages are screened by Jev, the live site has no TypeSafe key, so every reply was blocked. `ask_jev` now picks the route from whichever key exists: `TYPESAFE_API_KEY` first (unchanged), else `OPENROUTER_API_KEY` against `https://openrouter.ai/api`, with `jev-latest` sent as `~typesafe/jev-latest` and `jev-<x>` as `typesafe/jev-<x>`. A blank key counts as not set. No new setting or switch. Jev text now passes through OpenRouter on that route. The live OpenRouter call is not covered by the offline tests, so it is checked by typing a reply on the site after deploy.

## D-040 · The Tutor panel is a stacked list of turns with "I'm stuck" and an ask box
- date: 2026-12-22 · status: active · source: owner (story #186, mockup `docs/issues/186/`)
- replaces: the empty Tutor panel of D-038
- affects: `docs/visual/index.html`
- why: In plain words: the tutor now talks in the panel, newest last, and the learner's own lines get a chalk edge. Send is a light fill, not chalk as in the mockup, because `#start` stays the only chalk button (board-page rule). Turns are built as plain text (backticks become code), never HTML, and a turn's diagram is not drawn. After a reload, "After Run" and "stuck" labels are gone because saved turns don't record what asked for them.

## D-041 · Moving on in a course is a submit box under the tests, not a free button
- date: 2026-12-22 · status: active; when the box shows is replaced by D-044 · source: owner (story #189, mockup `docs/issues/189/`)
- replaces: the "Next milestone" button of D-038 that appeared once all tests passed
- affects: `docs/visual/index.html`
- why: In plain words: when every test passes, the learner says why they built it that way and presses "Submit for review"; "Next milestone" shows only after the reviewer passes the work. The button is board green, not chalk (board-page rule). A fail shows the reason under the button and the tutor's turn in the Tutor panel. After the last milestone the panel says "Course complete. Nice work." After a reload, passed milestones are restored; an unpassed one needs a new Run before the box shows.

## D-042 · "I've got it" on a map lesson asks one check question; only a judge pass counts
- date: 2026-12-22 · status: active · source: owner (story #192)
- replaces: the one-tap "I've got it" self-report on reading and dialogue lessons (#161)
- affects: `src/server/app.py`, `src/agent/judge.py`, `src/agent/guard_in.py`
- why: In plain words: saying "I've got it" no longer proves anything. The tutor asks one question, and a hidden judge reads the typed answer; a pass marks the concept mastered and moves on, a fail says what is missing. A typed "I've got it" before any question is asked goes to the tutor and records nothing. Quizzes and lessons without check criteria move on as before.

## D-043 · Every hidden failure is written down with its real reason
- date: 2026-12-22 · status: active · source: owner (story #196)
- replaces: "class name only" for failure reasons (`errors.jsonl` itself is unchanged)
- affects: `src/harness/events.py`, `src/server/app.py`, `src/server/gateway.py`, `src/agent/` (`guard_in`, `middleware`, `teacher`, `checks_out`), `src/llm.py`, `src/server/ops_check.py`
- why: In plain words: a friendly line used to hide why something broke, so the error count stayed at zero. Now each failure saves its step, real reason and a trace id, and the 6-hourly check sees it. Each row is recorded where the error is swallowed; the learner sees the same text as before. The message is kept (keys blanked, redacted, 300 characters) because the reason is the point; `/health` still shows only a number. A spend cap and a 4xx are not failures. The Jev and teacher checks run with the other model checks; the teacher ping allows 256 output tokens, so a reasoning model is not reported as empty.

## D-044 · Rebuild it alone: the same work screen with the tutor switched off
- date: 2026-12-22 · status: active · source: owner (story #133, mockup `docs/issues/133/`)
- replaces: none
- affects: `docs/visual/index.html`
- why: In plain words: after the reviewer passes a milestone, "Rebuild it alone" puts the starter code back and the Tutor panel says "Hints locked". Earlier tutor turns, previous code and "Next milestone" are hidden until "Leave rebuild", which also brings back the code from before. A clean full pass shows "Built alone"; copied hint text shows a line asking for your own wording. The new buttons are outlined, and chalk marks only the "Rebuild alone" label (board-page rule).

## D-045 · The tutor offers review; the page no longer shows Submit on its own
- date: 2026-12-22 · status: active · source: owner (story #201)
- replaces: "Submit shows when every test passes" and "an unpassed milestone needs a new Run after a reload" (D-041)
- affects: `docs/visual/index.html`, `src/server/app.py`, `src/agent/tools.py`
- why: In plain words: the tutor decides when your work is ready to send in, and a broken tutor never locks you out. The submit box looks as before. It shows when the latest Run passes every test and either the tutor offered review or the last tutor call failed or fell back. Offers are saved, so the box is back after a reload. When the tutor moves a map lesson on, its reply stays as a "tutor" line above the new lesson, and takes no answer while that lesson is written.

## D-046 · "I'm stuck" is locked until a Run, then counted: four named steps
- date: 2026-12-22 · status: active · source: owner (story #132, mockup `docs/issues/132/`)
- replaces: "I'm stuck" always pressable in the course Tutor panel (#186)
- affects: `docs/visual/index.html`, `src/server/app.py`
- why: In plain words: help should follow a real attempt and grow slowly. Before the first Run on a milestone the button is disabled and reads "Run once to unlock help". After it, a line under the button shows "Help used: N · Next press:" and the step it opens (ask, point, hint, principle), with the count and step in chalk. The line is hidden while locked and during a rebuild.

## D-047 · One trace per learner message, in Logfire and LangSmith
- date: 2026-12-22 · status: active · source: owner (story #197)
- replaces: the opt-in `LANGSMITH_TRACING` wrap in `src/llm.py`
- affects: `src/harness/tracing.py`, `src/harness/timing.py`, `src/harness/events.py`, `src/server/app.py`, `src/agent/`, `docs/visual/index.html`, `DEPLOY.md`
- why: In plain words: each part knew a piece of what happened; now one tracking number joins them. OpenTelemetry with no vendor SDK. Logfire gets every step without text (attributes are an allow-list); LangSmith gets only the two agent loops, with redacted text, while the owner is the only tester (P-19). LangChain's own tracing is forced off so nothing goes out unredacted. The page reports its errors to `POST /client-errors`, recorded as `fallback` so strangers can't set off the uptime email. A missing key sends nothing; export runs in the background. LangSmith Engine stays off (billed per run). No switch. A refused model call also says who refused and the HTTP code (#215); the host's own message stays in our failure log.

## D-048 · The private panel is a drawn map, a list of requests and one request's steps
- date: 2026-12-22 · status: active · source: owner (story #198)
- replaces: none (the plain sign-in page from step 2 is replaced by this page)
- affects: `src/server/admin.html`
- why: In plain words: "is it working, and if not why?" should be answered without matching four websites by hand. A sentence says it, a map of the real parts shows where (a word under each part as well as colour), and picking a request lights its path and lists its steps with the raw reason beside a plain sentence. The mockup's "Reply shown" box is left out: nothing measures it. On a phone the map is redrawn in three columns without the words on the lines, so nothing scrolls sideways. Unlit parts dim their icons and lines only, so every word stays readable. No trace link means the trace number and a copy button.

## D-049 · Tutor replies are scored "gave away the answer" after they are sent
- date: 2026-12-22 · status: active · source: owner (story #199)
- replaces: none
- affects: `src/agent/giveaway.py`, `src/agent/` (`teacher`, `checks_out`), `src/harness/traces.py`, `src/server/` (`app`, `panel`, `admin.html`), `evals/giveaway_agreement.py`
- why: In plain words: a tutor that hands over the fix raises no error, so nobody knew how often it happened. Our own scorer asks Jev the live check's question in the background and reuses the live result when there is one. It works without LangSmith; a hosted evaluator may cost money. The background call is left out of the request's trace, so it adds no time or steps to the request. The panel says the rate is not checked against people until it has been compared with 30 or more hand-labelled replies. A reply that gave it away is marked in words.

## D-050 · Dispute a tutor turn: a quiet link, and the verdict sits on that turn
- date: 2026-12-22 · status: active · source: owner (story #134, no mockup)
- replaces: none
- affects: `docs/visual/index.html`
- why: In plain words: when the tutor is wrong you can say so right there. Each tutor turn has an underlined "Dispute" link, not a button block, so it stays quiet. It opens a one-line note and Send inside the turn, then reads "Checking…". An upheld turn is struck through, its bar turns chalk and "You're right: the tutor was wrong" shows in chalk. Otherwise "The tutor's point stands" shows in white with the reason. Decided turns keep the verdict after a reload. It is hidden with the rest of the tutor while rebuilding alone.

## D-051 · The learner's Runs as chalk bars, with a guess first
- date: 2026-12-22 · status: active · source: owner (story #131, mockup `docs/issues/131/`)
- replaces: none
- affects: `docs/visual/index.html`, `src/agent/` (`tools`, `checks_out`), `src/server/app.py`
- why: In plain words: the learner sees their own progress, not numbers a model made up. The tutor proposes the chart and code refuses any bar or caption number that differs from the saved Runs; the page draws it. It is a green board block above the test list with one chalk bar per Run, a dot on Runs after help and "timeout" on timed-out ones. Before there is a chart it is a quiet paper line, "Run your code to see your progress". From the second Run, "Up / Same / Down" shows directly under the Run button, above the chart and the test list, and is scrolled into view if it would be off screen. The guess goes in the Run's own request, so that request waits for a press, for 4 seconds at most; a press sends it at once.

## D-052 · A due check-in is a card on home, then one question on the board
- date: 2026-12-22 · status: active · source: owner (story #135, no mockup)
- replaces: none
- affects: `docs/visual/index.html`, `src/agent/grader.py`, `src/server/app.py`
- why: In plain words: a skill passed days ago should be checked without help before it counts as learned. The home page shows one "Check-in due" card per piece, in the course door's style, above the subject list. It opens a board screen with the grader's question, one answer box, Submit and no help buttons. The result reads "Learned" or "Not yet" with the reason; "Not yet" has a button back to the piece, reopened with its passes (a new session if this browser has none saved). A map lesson's piece cannot be reopened, so it has no button. Submit is light, not chalk, so "Start learning" stays the one chalk button. The grader also reads the piece's public title and "done looks like", never its tests or solution. No email reminder yet: it is its own story.

## D-053 · Up to 3 questions on the board before milestone 1, with Skip
- date: 2026-12-22 · status: active · source: owner (story #209, no mockup)
- replaces: "every course milestone's help starts at ask" (#132); D-046 otherwise stands
- affects: `docs/visual/index.html`, `src/agent/` (`grader`, `tools`), `src/memory/`, `src/schemas.py`, `src/server/app.py`
- why: In plain words: people who code already know some of a course, so help should not start the same for everyone. A learner who has not been placed on the course sees "3 quick questions before you start" (fewer if the grader writes fewer) in the check-in's board style, one box each, with a light Submit and an underlined Skip. "Writing your questions…" shows if that takes a moment. Carries over and trap start help at "ask", new at "point", and the tutor is told which traps to watch. The result is not shown to the learner. If the grader can't be reached, milestone 1 opens with a plain line saying the questions will be back.

## D-054 · You run the shop, and the course screen is in the evening look
- date: 2026-12-25 · status: active · source: owner (story #232, mockup `docs/issues/232/`)
- replaces: D-002 and D-004 on the course screen only; home, lessons and check-ins keep board and paper
- affects: `docs/visual/index.html`, `docs/visual/shop.js`, `docs/visual/shop-art.js`
- why: In plain words: the learner is the main character. They pick one of four people, run a small shop and own the bot at the desk. On the refund milestone each hidden test is a customer who is paid or refused by the code the learner really ran, so a failing test is something you see happen. On the first Run the learner picks what the bot should do before it acts, because watching alone teaches little. The scene says a refund was "let through" only when the test reports the code did not refuse it; anything else "broke". Every result is also plain text under the picture. It is one look for everyone, not a theme picker (D-001 stands). The drawings are our own shapes in code, so nothing is downloaded. The character and name stay on the learner's device.

## D-055 · Discord tells the owner when a learner hits an error
- date: 2026-12-25 · status: active · source: owner (story #235)
- replaces: none
- affects: `src/server/` (`alerts`, `app`, `panel`), `src/harness/` (`events`, `tracing`)
- why: In plain words: a failure used to wait for the 6-hourly check or for someone to open the panel. Every `failed` row now sends one Discord message with the step, the error class, who refused and a link to that request in the panel. Discord needs only a webhook address, so there is no email service to set up. A fallback sends nothing, because the learner still got a reply. The same step and reason is sent at most once an hour, remembered on disk because the server sleeps. The error's own text stays out: it can quote a learner. It is sent in the background, and a Discord problem is only a fallback row.

## D-056 · A deploy stops when a key the site needs is missing
- date: 2026-12-25 · status: active · source: owner (story #236)
- replaces: none
- affects: `scripts/check_secrets.py`, `.github/workflows/deploy.yml`
- why: In plain words: a missing key once made every learner reply fail while the site looked healthy. The deploy job now compares the secret names on Fly with a list in the repo that says what breaks without each. Names only, because Fly never shows values; a wrong value is caught by the 6-hourly model check. If the list can't be read the deploy stops too, and the old version keeps running. A test fails when code reads a secret that is not in the list, so the list can't fall behind.

## D-057 · Every milestone is a game, and its cast lives in the course
- date: 2026-12-25 · status: active · source: owner (story #233: "lets have this gamification of learning as a permanent feature")
- replaces: nothing; extends D-054 from one lesson to every milestone
- affects: `src/schemas.py` (`Scene`), `src/course.py`, `courses/README.md`, `docs/visual/shop.js`
- why: In plain words: the page used to know five refund customers by heart. Now each course says who walks in, what they ask and what each result means, so a new milestone brings its own game without new page code. A milestone without a scene, or a test nobody plays, stops the course from loading, so the game can't be forgotten. The right choices come with the Run's result, not with the page. There are no points, streaks or leaderboards: progress is what the learner's code can now do.

## D-058 · The agent writes the game for each lesson, and the choice moves the thing being learned
- date: 2026-12-25 · status: active · source: owner (story #242: "we need our agent to be flexible - no hardcoding per course atleast for now"; on the first version: "the animation has the same effect just different text")
- replaces: nothing yet; the course rule of D-057 goes when courses get their games the same way (#242)
- affects: `src/schemas.py` (`Play`), `src/tools/play.py`, `src/agent/autonomous.py`, `docs/visual/play.js`, `play-stages.js`, `people.js`, `index.html`
- why: In plain words: two hand-made shops can't teach attention or hard feedback. The agent fills in a form for the lesson it is about to teach, and picks a stage whose movement is the idea: things move between piles, links grow, a gate lets something through, levels rise and fall, a step is missing, someone backs away. When none of those is the idea, the agent makes up its own picture: it lists shapes, words and people and how each moves after each choice, and the page draws that list. It is a list and not code, so nothing the agent writes ever runs on the learner's page, and code can check it first (inside the frame, no words on words, at most four parts moving at once, and one named part must end differently for each choice). If its own picture is refused twice, it gets one more try with the ready-made stages. The rules in the prompt were put together from research on animation skills; no skill is installed, and none of them shows that its rules improve learning. Scenes show the real thing made simpler (the model's own error graph, the text an AI can see) and not a stand-in such as a ball on a hill: the owner could not follow that one, and we found no study where an analogy beat a plain picture of the real thing, so an analogy is only for what can't be drawn. The scenes of a game are one story, each starting from what the last one changed; the eval scores that as coherence. "Watch again" is there because a three-second scene is easy to miss. Animation helps when change is what is being learned (g = 0.65) and hardly at all when it isn't (0.04, Ploetzner 2021), so code refuses a game where two choices look the same with the words hidden. It is written beside the lesson, so the learner decides and sees what happens before reading why. A wrong choice shows its cost and offers another try. If the lesson arrives mid-game, the page stays put and offers "Read the lesson".

## D-059 · Your own call happens in the shop before the bot acts
- date: 2026-12-25 · status: active · source: owner's rule that a scene shows the impact of the learner's decision (#242), applied to the shop (#244)
- replaces: nothing; extends D-054 and D-057
- affects: `docs/visual/shop.js`
- why: In plain words: on the first Run you say Pay or Refuse, and the shop used to play the same scene either way, with only the words changing. Now your call is acted out first: a wrong Pay hands over the money, a wrong Refuse sends someone away unpaid, and any other wrong answer leaves them without help. Then the desk resets and the bot does what your code says. The sign "Let through by mistake" still counts only the code. A right call is a short nod, so only mistakes take longer to watch (about three seconds). The stage's shape now follows its framing, because narrow desktop windows were cutting off heads and speech bubbles.

## D-060 · A game can be heard, and the reason is spoken while the thing moves
- date: 2026-12-25 · status: active · source: owner ("Audio is great where applicable too"), story #248
- replaces: nothing; extends D-058
- affects: `docs/visual/play.js`, `docs/visual/index.html`
- why: In plain words: you can't watch a picture move and read about it at the same moment, but you can watch and listen. So with sound on, the reason is spoken while the picture moves, and written once it has stopped. It uses the browser's own voice, like Listen, so nothing is downloaded and it costs nothing. Sound is off until the learner turns it on (or already chose Listen), because a page that talks by itself is a nasty surprise. The lines are the game's own short sentences, never more than two at a time, and each is also on the page. How the voice sounds depends on the device, and nobody has yet tested whether it helps our learners.

## D-061 · A game may arrive 45 seconds after its lesson, and a missing one says why
- date: 2026-12-25 · status: active · source: first live run of the games, story #250
- replaces: the 20-second wait in the lesson turn
- affects: `src/agent/autonomous.py`, `src/tools/play.py`, `docs/visual/play.js`, `docs/visual/play-stages.js`
- why: In plain words: in the first live run, games took 96 to 120 seconds to write and lessons 79 to 133, so the quickest lesson got no game. Reading a lesson takes longer than 45 seconds, so a game that arrives a little late is still useful. When none comes, the reason travels with the lesson, so nobody has to guess whether it was slow or refused. The model is also told what each drawn person looks like and writes names or "they", because it had called a bearded person "she".

## D-062 · A scene shows the lesson's own thing, and a word never spills out of its shape
- date: 2026-12-25 · status: active · source: fifth live run of the games, story #258
- replaces: nothing; extends D-061
- affects: `src/tools/play.py`, `src/schemas.py`, `docs/visual/play-stages.js`
- why: In plain words: every game in the fifth live run had a scene where someone only stepped closer or away. That fits a lesson on feedback and says nothing about what a model charges for, so that scene is now only for lessons about dealing with people. The model sees two worked drawings of different kinds, so it copies neither. If it forgets to name the part that shows the result, code names it from its id. A word that is wider than its shape is written above it, because "Typo" in a small circle read "ypo".

## D-063 · A repeated picture beats no game, and words stay on top
- date: 2026-12-25 · status: active · source: sixth live run of the games, story #260
- replaces: nothing; narrows the "one bridge and one gate" rule of story #252 to the first try
- affects: `src/schemas.py`, `src/tools/play.py`, `docs/visual/play-stages.js`
- why: In plain words: the maths lesson got no game because its last try used the gate twice. Two scenes that move alike are dull, but no game is worse, so only the first try is refused for it. And when a shape slides over a word that stands outside its own shape, the page now draws the word on top, with its dark outline, instead of the whole drawing being refused.

## D-064 · A game is planned first, and a second model looks at its pictures
- date: 2026-12-25 · status: active · source: owner ("Does our ai need a better planning step? And some self reflectuon?"), story #262
- replaces: nothing; extends D-058
- affects: `src/tools/play_review.py`, `src/tools/play.py`, `src/schemas.py`, `src/agent/autonomous.py`
- why: In plain words: code can see that two words overlap, but not that "one letter at a time" shows three big blocks. So the game is planned first: the idea, the real thing, the usual mistake, and what must be seen after each choice. Then a model that didn't write it reads each picture with the words beside it, and the writer gets one round of fixes. We chose another model over asking the writer to think again, because a review of the research (arXiv 2406.01297) found that models rarely correct themselves without outside feedback. A picture that would teach something false is not shown if it can't be fixed. A plan or review that fails never costs the lesson its game.

## D-065 · Two writers draw each game, and the first good one is shown
- date: 2026-12-26 · status: active · source: ninth live run of the games, story #262
- replaces: nothing; extends D-064
- affects: `src/tools/play_review.py`, `src/schemas.py`, `src/tools/play.py`
- why: In plain words: about half of single tries are refused by our own checks, and trying again makes the learner wait. The writer model is cheap, so two write at once and the first game that passes is used. The other starts nothing new. The reviewer now writes down what each picture shows before it judges, because it had let "7 single letters" through as one long bar.

## D-066 · Bars can carry a limit, and what goes over it spills out
- date: 2026-12-26 · status: active · source: tenth live run of the games, story #266
- replaces: nothing; extends D-058
- affects: `src/schemas.py`, `src/tools/play.py`, `src/tools/play_review.py`, `docs/visual/play-stages.js`
- why: In plain words: a document "over the 200,000 limit" was drawn as a bar well inside its frame, so the picture said it fits. The bars had no way to show a limit. Now a scene can add one named line. The part of a bar above it turns red, gets stripes and sticks out of the frame, so it can be told apart without colour. The writer is told to use it when the words name a most that must not be passed, never for a minimum or a goal, because going over is drawn as bad, and the reviewer is told to object when they do and the picture doesn't.

## D-066b · Repeated things are big enough to count, and a wrong picture is redrawn
- date: 2026-12-26 · status: active · source: eleventh live run of the games, story #266
- replaces: nothing; extends D-062 and D-064
- affects: `src/schemas.py`, `src/tools/play.py`, `src/tools/play_review.py`
- why: In plain words: 28 letters were drawn as a patch of dots too small to read. The writer had given the size of one letter where the page expected the size of the whole group, and nobody had told it which was meant. Now it is told, and code reads a size that would make each thing under 3 units across as the size of one. When the reviewer found 10 cards beside the words "100 tokens", the writer kept the cards and changed the words. The fix now has to change the picture, with a smaller true number when the real one is too big to draw. (Numbered 066b because the next numbers are in use on another branch.)

## D-067 · Train a robot: the learner's rules run for real, and the tutor can run its own experiment
- date: 2026-12-26 · status: active · source: owner ("learner agent should wow me"), story #268
- replaces: nothing; sits beside the written lessons (D-058)
- affects: `docs/visual/lab*.{html,js}`, `docs/visual/index.html`, `src/server/lab.py`, `src/agent/lab_tutor.py`, `src/schemas.py` (`LabTurn`)
- why: In plain words: a lesson took one to three minutes to appear, and its scenes were written in advance. Here thirty small robots really learn in the learner's browser, in a fraction of a second, from the rules the learner sets. A bad rule gives real bad behaviour, so the page never has to pretend. The learner guesses, trains, sees it go wrong, reads two lines on why, and fixes it. Asked "what if the floor was wet?", the tutor answers by changing the room; the page runs it, and the tutor explains what happened, not what it expected. Code keeps the tutor in bounds: it changes a room only when asked, "I'm stuck" goes one step at a time, a sentence with a number that isn't in the run is dropped, and the last room has no tutor. Thirty robots and not one, because one can be lucky. This is one hand-made topic, against the owner's "no hardcoding per course": first a lesson worth copying, then an agent that builds others like it. The mistakes people make in this topic are not kept in this public repo.

## D-068 · Things don't act like people in our words, and a suggested question says why you'd ask it
- date: 2026-12-26 · status: active · source: owner ("door cant pay - its not a person"), story #276
- replaces: the wording of D-067
- affects: `docs/visual/lab-rooms.js`, `docs/visual/lab.html`, `docs/visual/lab.js`, `src/agent/lab_tutor.py`
- why: In plain words: "What if the door paid 100?" made no sense to someone new. The learner sets the reward and the robot earns points; a door or a tile does nothing by itself. Each suggested question now has one line on why you would wonder about it. A test reads every word on the page, and the tutor gets one more try when it writes "pays".

## D-066c · When time runs out, the finished game is shown before its review ends
- date: 2026-12-26 · status: active · source: twelfth live run of the games, story #266
- replaces: the part of D-064 that let a slow review cost the lesson its game
- affects: `src/agent/autonomous.py`, `src/tools/play_review.py`
- why: In plain words: planning, writing, reviewing and fixing take longer than the lesson waits, so two of four topics had no game at all. A game that passed our own checks is now kept ready from the moment it is written. If the 45 seconds end while the review or a small fix is still running, that one is shown. If the review has already said it would teach something false, it is not.

## D-066d · A gate is only for a real check, and a name on a picture says what the thing is
- date: 2026-12-26 · status: active · source: fifteenth live run of the games, story #278; owner on object wording
- replaces: the "one bridge and one gate" rule of story #252, for plans: now one of the two; extends D-064
- affects: `src/schemas.py`, `src/tools/play.py`, `src/tools/play_review.py`
- why: In plain words: a psychology game and a maths proof game both had the learner cross a bridge and then guard a gate. The gate had become a way to say "this answer is right, that one is wrong", which fits every lesson, so it showed nothing about either. Now a gate is for lessons about a check that really exists, a bridge is for a job done step by step, and a plan with both is sent back. A plan costs seconds to repair, so the rule sits there and not on the finished game. The gate also hid the two formulas behind "Candidate 1" and "Candidate 2", so a name like that is refused, except on the last try (D-063). And the words may not let an object act like a person: the owner pointed out that a door can't pay.

## D-066e · The second try shows the amounts, and words never name something that is not there yet
- date: 2026-12-26 · status: active · source: sixteenth live run of the games, story #278
- replaces: nothing; extends D-066d
- affects: `src/schemas.py`, `src/tools/play.py`
- why: In plain words: with the new rules the maths game showed the lines of its proof, but the psychology game still had a bridge and a gate. Its drawing had been refused, and the second try may not draw, so it reached for the same two scenes. The second try is now told which ready-made stage shows the same thing, such as one bar for each price. Separately, a game about tokens opened with the headings "Your word" and "Split into" and nothing under them, because the pieces were still hidden. Words at the start with only hidden things beside them are now sent back, with the name of what is missing.

## D-069 · Every screen has a way on: a stopped lesson says so, the logo goes home, and a replay is a recording
- date: 2026-12-26 · status: active · source: owner ("the website is broken"), story #282
- replaces: the live session behind "Watch this replay"; the old reset on the logo
- affects: `docs/visual/index.html`, `docs/visual/replays/`, `src/server/app.py`, `src/agent/autonomous.py`
- why: In plain words: walking the live site, a lesson froze for good when the server restarted, "I'm stuck" failed while the lesson's game was still being written, and the logo did nothing. Now the session is saved and ready the moment the lesson shows. The server pings every 15 seconds while it writes, so a page that hears nothing for a minute stops waiting and offers "Try again" and "Back to home". Home keeps the open lesson and offers it back. "Watch this replay" plays the events of a real session run on 26 December 2026 and stops where Alice would answer: it costs nothing and never touches the visitor's own lesson. The words beside each replay match what the tutor chose in it. "Why this lesson" is written by code from the map and the learner's record, because the model's own reason was full of rule numbers and ids; that one is still under "See how the tutor decided". The home page now says when the tests last ran, instead of "on every change", which was not true. Page layout: the two columns line up with the header, and robot and project doors sit beside the subject list instead of below it.

## D-066f · A small difference is drawn as a thing of its own
- date: 2026-12-26 · status: active · source: seventeenth live run of the games, story #278
- replaces: nothing; extends D-066e
- affects: `src/tools/play.py`, `src/tools/play_review.py`
- why: In plain words: in the bat-and-ball puzzle the wrong answer is 10 cents and the right one is 5. Drawn as they are, the two look the same, so our own check refused every try and the lesson got no game. The writer is now told to show the difference itself, such as a bar called "Too much" that stays empty when the sum is right. An earlier live game with an "Extra cents" bar passed this way.

## D-070 · Write the note: the learner makes the prompt, a live AI follows it, and code judges the order
- date: 2026-12-26 · status: active · source: owner ("this is lovely"), story #290
- replaces: nothing; a new page beside D-067
- affects: `src/agent/order_desk.py`, `src/server/desk.py`, `src/agent/guard_in.py`, `src/schemas.py`, `docs/visual/note.html`, `docs/visual/note.js`
- why: In plain words: picking between two ready-made answers is not prompting. Here you write the note yourself. A live AI gets that note and the customer's words, and nothing else, so what it does wrong is what your note left out. The cake on the counter is drawn from the order the AI wrote. A model never marks the result: plain code compares the order with the rules on the wall. The AI is told to decide for itself where the note is silent, because that is what makes a missing rule visible. The usual message filter asks whether the text changes an AI's instructions, which is exactly what this exercise is, so the note has its own question: does it use the AI for another job, or ask for harmful text? It also blocks when the check can't run. The last customers are new, so a note that only fits the first three doesn't pass.

## D-069 · The course map reaches the tutor through the owner's panel, and its words never reach a page
- date: 2026-12-26 · status: active · source: owner's order (a learner agent on a rough course map first)
- replaces: nothing
- affects: `src/course_graph.py`, `src/agent/lab_tutor.py`, `src/tools/generate.py`, `src/agent/teacher.py`, `src/server/admin.py`, `src/server/admin.html`
- why: In plain words: the map of what people usually get wrong is what makes the tutor aim well, and this code is public. So the owner adds the map on the private panel, the server keeps it, and the tutor reads one room's part. Any other lesson gets the one topic that is about the same thing, or nothing: a wrong topic does more harm than none. A check stops any reply that copies it. It cannot stop a reply that says the same thing in other words: teaching is doing that.

## D-066g · A game's plan starts from the course map, and only the planner reads it
- date: 2026-12-26 · status: active · source: owner ("plug them to agent online for game gen and stuff"), story #287
- replaces: nothing; extends D-064 and D-069
- affects: `src/tools/play_review.py`, `src/agent/autonomous.py`, `scripts/play_games.mjs`
- why: In plain words: the planner used to guess what people get wrong on a topic. When the owner's private map has the topic, the planner now gets its usual mistakes, picks one that fits, and plans a scene where the learner makes it and a scene where they catch it. The model that writes the game never sees the map, so it has nothing to copy. A plan that repeats the map is made again without it, and a finished game that does is not shown. A mistake the map marks as a guess may not be presented as something people often do. A topic without a map works as before.

## D-071 · The panel shows spend by day, names an empty account, and a test keeps it from falling behind
- date: 2026-12-26 · status: active · source: owner ("Admin panel needs updates???"), story #288
- replaces: nothing; extends D-048 and D-055
- affects: `src/server/` (`admin.html`, `panel`, `alerts`), `src/harness/` (`events`, `retry`, `traces`), `src/agent/autonomous.py`
- why: In plain words: games and the robot lesson arrived after the panel, so it did not list robot questions or say when a lesson had no game. On 26 December the Claude account ran dry and the panel could only have said "BadRequestError". Now the top line says which account is empty, with one button to add credit, until that account answers again; Discord says it once an hour, also when a backup hid it. Spend is seven bars and a ranked list, because "how much" and "on what" are two questions. A missing game is its own mark and not a failure: the lesson still came. The cause of the gap is fixed too: a test reads every step name and visitor route in the code, and fails when the panel has no name for one. The page no longer keeps its own copy of which step belongs to which part.

## D-073 · The tutor and the next game know how the last game went
- date: 2026-12-26 · status: active · source: owner ("do agent get any state on past turn ai generated scenario"), story #298
- replaces: nothing; extends D-064
- affects: `src/tools/play_memory.py`, `src/tools/play_review.py`, `src/agent/autonomous.py`, `src/server/app.py`, `docs/visual/play.js`, `docs/visual/index.html`
- why: In plain words: the picks in a game never left the page, so the tutor could not talk about them and the next game could tell the same story again. Now the page sends which choice was picked in which scene, as numbers, together with the learner's next answer. The server has saved the game's words itself, so it turns the numbers into lines like "First pick (wrong): ...". The tutor reads them with the lesson. The next game's planner reads them too, and comes back to a wrong first pick only when the new lesson builds on it. The tutor is not told the right choice of a scene the learner has not solved, so it can't give it away.

## D-072 · One evening look on every page, and nothing moves unless you moved it
- date: 2026-12-26 · status: active · source: owner ("Notice how the webpage changes on click"; look C, 25 December), story #296
- replaces: D-002 and D-004 (green board, light paper); the separate palette D-054 gave the course screen, which is now everyone's
- affects: `docs/visual/index.html`, `docs/visual/lab.html`, `docs/visual/note.html`, font caching in `src/server/app.py`
- why: In plain words: filmed frame by frame, one click changed the colours, the logo's place, the menu's place and sometimes how far the page was scrolled. So the site felt like several sites. Now there is one palette in `:root` and one top bar: same height, same edges (`--edge`), menu links that never come and go. The changing status text sits to the left of the menu, so it cannot push it. Anything that arrives later has its place kept, and a new lesson opens at its first line. Fonts are kept by the browser, because re-checking them on every page made the letters change shape. Lamp yellow still marks only what to press and where you are (D-003). On a phone the bar is one row, so "Watch a lesson" is reached by scrolling home.

## D-066h · Four drafts of a game at once, and a lost bracket is mended in code
- date: 2026-12-26 · status: active · source: live runs, story #301
- replaces: the number of writers in D-065; the checks and the review stay as they are
- affects: `src/tools/play_review.py`, `src/llm.py`
- why: In plain words: about one lesson in four had no game, because both drafts were refused by our own checks. The checks are right, so there are more drafts instead of weaker checks. A draft is written by the small model and costs about 2 cents at the very most, repair included; the first good one wins and the others start nothing new. The small model also loses a bracket now and then, and again when asked to repair it. Code now tries the few edits that could explain the place where the parser stopped. The result must still pass the form: in our sample games every mend gave the same game back or was refused.

## D-074 · Each learner has a graph of their own, and they can say "that's not why"
- date: 2026-12-27 · status: active · source: owner ("2 layers of graphs: context graph for subject and for a single learner"), story #304
- replaces: nothing; extends D-069 (the course map)
- affects: `src/memory/learner_graph.py`, `src/agent/why.py`, `src/course_graph.py`, `src/agent/teacher.py`, `src/agent/autonomous.py`, `src/tools/generate.py`, `src/server/learner.py`, `docs/visual/you.html`
- why: In plain words: the subject map says what usually goes wrong, and this one says what is true for one person. For each idea it holds what they did, why it went wrong and what came just before it went right. A small model suggests the reason, but code decides how sure we are: "you told us" needs the learner's own words, "we saw it" needs the same mistake in two separate misses, and all else is "our guess". The tutor reads it as a hint: what the learner does today wins, and nothing is ever locked because of it. The learner sees the same graph and can throw a reason out for good. A reason may point at a mistake in the private map by its id, never in its words.

## D-075 · A game that code plays, with four agents around it
- date: 2026-12-27 · status: active · source: owner ("real games"; "do we even need the game to be agentic or can it be deterministic, then teacher can modify it"; "stakeholder is an agent coz it must adapt to answers, and grader too"), story #305
- replaces: nothing; the cake shop (D-070) keeps its live AI, because prompt writing is what it teaches
- affects: `src/shift/`, `src/server/shift.py`, `src/schemas.py`, `docs/visual/shift.html`, `docs/visual/shift.js`
- why: In plain words: the learner writes the rules for an agent that runs a shop at night, and the rules play out in the scene. The night is plain code, so the same rules always give the same night, it costs nothing, and a missing model never stops it. Four agents work around it, each with its own goal and tools: a teacher picks who comes next from what this learner missed, a partner won't agree until she is convinced, a grader asks its own questions on one scale for everybody, and a game maker writes new shops. None of them is in charge of another. They share the play's record, and code checks each thing they ask for: the partner can't agree to rules that fail, a mark needs the learner's own words, and a new shop is played with and without the right rules before anyone sees it. What a learner types becomes settings only when they really wrote it, and the page shows how it was read.

## D-076 · One lasting story across the subject, and one thing that carries through it
- date: 2026-12-27 · status: active · source: owner ("game must be developed as a story across the subject graph"; "teaching is a story"; "world building is the mission"), story #315
- replaces: nothing; Night shift (D-075) becomes the long version of one place on the street
- affects: `src/street/`, `src/server/street.py`, `docs/visual/street.html`, `docs/visual/street.js`
- why: In plain words: a learner owns a small shop and hires an AI agent. Five places on one street each hold one idea, and nothing is locked. The agent only knows the papers on its desk, and the desk has limited room. What the learner leaves there is still there in the next place, and a customer who left unhappy comes back and says so. So every idea is felt through the same desk and the same people, where five separate games would start from nothing each time. Code plays every day, so the same desk always gives the same day. The words, people and places are data in one file, so another setting needs no new code. A place ends with one plain sentence, shown only after its customers left happy.

## D-066i · A draft with a false picture makes way for another finished draft
- date: 2026-12-27 · status: active · source: live runs, story #301
- replaces: nothing; extends D-066h
- affects: `src/tools/play_review.py`
- why: In plain words: four drafts are written, and only the first good one was ever looked at. When its picture was false and the fix was refused, the lesson had no game, while other finished drafts were thrown away unread. Now the fix and a review of the next finished draft start together, and the first good result is shown. The second review is bought only when the first draft was called false. A game with a false picture is still never shown.

## D-077 · A lesson is played first, explained second, and played again
- date: 2026-12-28 · status: active · source: owner ("ok" to "you'd play first, then read a short explanation, then play again"), story #321
- replaces: the game beside the lesson in D-065 and the number of writers in D-066h; the checks and the review stay as they are
- affects: `src/agent/lesson_game.py`, `src/agent/autonomous.py`, `src/tools/play.py`, `src/tools/play_review.py`, `src/tools/generate.py`, `docs/visual/index.html`, `docs/visual/play.js`
- why: In plain words: a page of text answers a question nobody has asked yet. Now the learner plays one scene that most people get wrong, presses "See why", reads about 100 words on that scene, and then plays new scenes on the same idea. Code holds the order, on the server and on the page, because a prompt is only a request. One plan covers all scenes, and the first scene and the later ones are written at the same time, three drafts each, so the learner waits for one scene and not for a whole game. The game starts as soon as the tutor knows the idea. The explanation is never locked away: without a first scene, after an error, or at the end of the turn it shows by itself. "Try again" stays next to "See why", so nobody has to leave a scene they want to get right.

## D-078 · Three games with different rules on one idea, and no setting around them
- date: 2026-12-28 · status: active · source: owner ("a world of learning through games"; "challenging games"; "different games for same topics"; the street was "something I didn't sign up for"), story #323
- replaces: the street (D-076) on the home page; the street's own page still opens
- affects: `docs/visual/window.html`, `docs/visual/window.js`, `docs/visual/window-engine.js`, `src/server/window.py`, `src/memory/plays.py`, `src/schemas.py`, `docs/visual/index.html`
- why: In plain words: one idea, what an AI can see, gets three games in which the player does different things: choose what stays, find out what is gone, or push a rule out. What is on the screen is the AI's window itself, with no shop, street or characters. A game starts easy and the player raises the level. Code makes each board from a number and tries it first: it can be won, and doing nothing loses. The player plays, reads one reason, and plays again. A finished play is saved as its board number and its moves, with the mistakes, so it can be judged again and one game can be compared with another later. No model is asked, so a play is free.

## D-079 · A checked first scene is used again for the next new learner
- date: 2026-12-28 · status: active · source: live runs (first scene after 63, 69 and 199 seconds), story #325
- replaces: nothing; extends D-077
- affects: `src/tools/kept_scenes.py`, `src/tools/play_review.py`, `src/agent/lesson_game.py`, `src/schemas.py`
- why: In plain words: a new learner waited one to three minutes for a scene that says nothing about them. It is written from the topic, the idea and the level only, so a good one can be used again. Only a scene whose review found nothing wrong is kept. The later scenes are still written fresh, and anyone we know something about gets their own first scene. The material's hash is in the key, so a scene from someone's own text never reaches anyone without that text. New rules or a new course map start over. When a scene does have to be written, its review gets 25 seconds, and small flaws are left as they are: one review took 84 seconds and the fix of a small flaw another 40.

## D-080 · A new learner's first scene doesn't wait for the tutor
- date: 2026-12-28 · status: active · source: live run (a kept first scene still came after 51 seconds), story #325
- replaces: nothing; extends D-079
- affects: `src/agent/autonomous.py`, `src/agent/lesson_game.py`, `src/tools/diagnose.py`, `src/tools/kept_scenes.py`, `docs/visual/index.html`
- why: In plain words: the kept scene was ready one second after the idea was known, and then waited until the tutor had found the idea, planned the lessons and started the explanation. For someone nothing is known about there is nothing to weigh, so code picks the easiest idea that needs no other, and the scene is shown at once. The tutor still decides the lessons, how each one is taught, and everything for someone we know something about. The price: this first lesson has to be about the idea they are playing.
