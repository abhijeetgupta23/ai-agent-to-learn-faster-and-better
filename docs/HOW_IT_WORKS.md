# How it works

No framework, no hidden agent runtime. The system is a sequence of typed Python
function calls, five of which happen to ask Claude a question. This document
walks through one real request end-to-end so you can see exactly what happens at
each step — including the model's actual reasoning, captured live.

If you want to skip the prose: run `python run_evals.py --trace docs/traces`
and read the generated `docs/traces/*.md`. Every LLM decision in the system is
in there — the prompt sent, the model's summarized reasoning, and the parsed
output.

---

## The mental model

A teaching session is one loop: **ASSESS → PLAN → GENERATE → OBSERVE → ADAPT.**
Four of the five steps are deterministic Python; the intelligence is concentrated
in three LLM calls (diagnose, plan, generate). Everything the LLM returns is
parsed into a Pydantic model and validated — if the model returns malformed JSON
or references a concept that isn't in the graph, the call raises immediately
rather than corrupting state.

```
diagnose_learner ──▶ plan_workflow ──▶ generate_artifact ──▶ (learner responds) ──▶ update_learner_model
   LLM call             LLM call           LLM call              plain Python            plain Python
   GapEstimate          Workflow           Artifact              SessionTurn             LearnerModel
```

That's the whole machine. There is no orchestration layer making hidden
decisions — these five functions, called in order, are the agent.

---

## Where the intelligence is (and isn't)

| Step | Who decides | What's deterministic |
|---|---|---|
| ASSESS (`diagnose_learner`) | **LLM** picks the target concept + difficulty | The result is validated against the graph — a target not in the graph is rejected |
| PLAN (`plan_workflow`) | **LLM** authors the 3-5 step sequence + picks the modality | Step count (3-5) and concept-id existence are enforced in code |
| GENERATE (`generate_artifact`) | **LLM** writes the actual lesson | The modality → schema mapping is fixed; output is schema-validated |
| OBSERVE | — | Pure Python: capture the learner's correct/incorrect + notes |
| ADAPT (`update_learner_model`) | — | Pure Python: difficulty clamp `[1,5]`, mastery/struggle bookkeeping, modality-preference slide |

### The order inside one lesson

**In plain words:** you play one scene, then read why it came out that way, then play new scenes. The model can't change that order.

```
diagnose ──> the idea is known ──> plan the game ──┬──> scene 1 ───────────> on the page first
                                                   ├──> scenes 2 and 3 ───> after the explanation
             plan_lessons, teach ──────────────────┴──> explanation ──────> opens with "See why"
```

| Rule | Held by |
|---|---|
| The game starts before the lesson is planned; one made for another idea is given up, paid for and never shown | `run_agent_turn`, `LessonGame` (`src/agent/lesson_game.py`) |
| Someone nothing is known about starts with the easiest idea that needs no other. Code picks it, and their first scene goes to the page as soon as it is there. `teach` then keeps to that idea, and code writes the lesson if the tutor stops without one | `first_idea` (`src/tools/diagnose.py`), `run_agent_turn` |
| Scene 1 is told to the page before the new scenes | `LessonGame._write` |
| The explanation stays back until scene 1 was played; no scene 1, an error or the end of the turn lets it out | `holdLesson`, `releaseLesson` (`docs/visual/index.html`) |
| An idea met for the first time gets a short reading, 80 to 120 words, about that scene | `_first_meeting`, `READING_SYSTEM` |
| A first scene its review found nothing wrong with is kept, and is the next new learner's first scene at once. Same material, idea, level, rules and course map, or it is written fresh. One whose plan gives no later scenes is dropped | `src/tools/kept_scenes.py` |
| A review of a first scene gets 25 seconds, and only a false picture is put right | `play_review.make_play` |
| An explanation that fails is tried again beside the same game. An answer cut off in the middle is written once more first | `teach` in `_run_tool`, `_write` (`src/tools/generate.py`) |
| Both parts count as one game for the tutor and for the next game | `play_memory.added` |

The LLM never touches difficulty clamping or learner-model bookkeeping — those
are deterministic guardrails in `src/tools/update.py`. The LLM's judgment is
fenced into three well-defined decisions, each with a typed contract.

---

## A real request, call by call

Below is the actual trace of `case_02_struggling_use_socratic` — a learner who
has mastered the prerequisites for *base rate neglect* but failed it twice on
reading-based delivery. Full trace: [`traces/case_02_struggling_use_socratic.md`](traces/case_02_struggling_use_socratic.md).

The reasoning quotes below are the model's own summarized thinking, captured by
the trace layer — not paraphrases.

### Call 1 — `diagnose` (6.9s, 2,631 in / 498 out)

**The model reasoned:**
> The learner has mastered the prerequisites for base_rate_neglect, so I'm focusing on that struggling concept. They've failed twice, which makes me consider dropping the difficulty from 3 to 2, though the rule about multiple struggling concepts doesn't quite apply here since there's only one.

**It produced:** `target_concept_id: base_rate_neglect`, `suggested_difficulty: 3`, `confidence: 0.85`.

Notice the reasoning is *visibly weighing a rule* ("the multiple-struggling rule doesn't quite apply here since there's only one") — this is the kind of judgment that the one-line `rationale` field alone would hide. You can see it decide.

### Call 2 — `plan` (13.9s, longest call — it's authoring a curriculum)

**The model reasoned:**
> The learner's struggling with base rate neglect after two attempts, so I need to shift to a socratic approach. I'll start by activating what they already know about base rates and spaced repetition, then work through a conditional probability example to build understanding. The key is weaving in the representativeness heuristic to show how it conflicts with base rate thinking, then practice with appropriately challenging problems.

**It produced:** a 5-step workflow with primary modality `socratic`. The "shift to a socratic approach" is the differentiator decision — and you can read the *reason* it shifted (two failed attempts), which is exactly what the `modality_fit` judge later scores.

### Call 3 — `generate:reading` (13.7s)

**The model reasoned:** _(nothing — thinking was skipped)_

This is adaptive thinking working as intended: writing a reading passage is a
generation task, not a reasoning task, so the model spent no thinking tokens on
it. The trace shows `(none)` honestly rather than fabricating reasoning. Compare
to the diagnose/plan calls, where the model thought before deciding. **You can
tell, per call, whether the model deliberated or just produced.**

### Calls 4-6 — the three judges

Each judge is itself an LLM call with its own captured reasoning. The
`adaptive_progression` judge, for example:

> The learner has one struggling concept at difficulty 3, which doesn't warrant a step down, and with only 2 recent turns and no correct answers, there's no streak to trigger a step up. The suggested difficulty of 3 aligns perfectly with their current level... Though the zero correct answers might suggest stepping down could help, the principle here is to keep them at their current difficulty level.

The judge is reasoning through the *same rules* the diagnoser used, independently,
and arriving at "3 is correct." That's the audit: two separate LLM calls, both
shown their reasoning, agreeing on the difficulty with cited rules.

---

## Teacher v2: one gated turn per message (always on)

**In plain words:** In v2 the teacher answers each learner message with one small, fixed-shape reply. Code checks the reply against the rules before the learner sees it. If it breaks a rule, the teacher is asked again, up to 3 times, then a safe reply goes out. Default is still v1 (the tool loop).

```
learner message
   -> teacher model -> TeacherTurn {feedback, action, rung 1-5, text}
   -> GateMiddleware: parse JSON, check shape + rules
        pass -> learner sees it
        fail -> re-ask with the reason (max 3 tries)
        3 fails -> SAFE_TURN ("Run your code and tell me what you see first.")
```

| Part | Where | What it does |
|---|---|---|
| `TeacherTurn` | `src/schemas.py` | The reply shape; word caps on `feedback` and `text` |
| `check_turn` | `src/agent/gate.py` | Rules: no help before a first run; rung only rises one step per "stuck" press; only the turn's own tools may be called |
| `GateMiddleware` | `src/agent/middleware.py` | Parses, checks, re-asks, falls back; writes a `GateLog` row per rejection |
| `TeacherState` | `src/agent/teacher_state.py` | Runs so far and the rung allowed now |
| `run_teacher_turn` | `src/agent/teacher.py` | Entry point used by the server |

### The teacher picks its next move with tools (#201)

**In plain words:** The teacher now looks things up and picks the next move itself. Code still decides whether each move is allowed, so it cannot skip a check.

```
Before: code builds the context -> model writes words -> page shows Submit on its own
After:  model calls a tool -> code gate allows/refuses -> model writes words -> allowed moves applied
```

| Tool | Where | Gate (refused unless) |
|---|---|---|
| `latest_run`, `latest_code`, `learner_history` | course | read only |
| `offer_review` | course | the latest Run passes every test |
| `draw_run_chart` | course | every bar and caption number matches the saved Runs (#131) |
| `open_next_milestone` | course | the judge passed this milestone |
| `ask_check_question` | map lesson | the lesson has criteria and no question is waiting |
| `teach_next_step` | map lesson | the check passed, there are no criteria, or the quiz score is recorded |

- A turn may make 4 tool calls. A refusal goes back to the model as the tool result and is logged.
- Allowed moves are applied only after the reply passes, so retries never apply them twice.
- If the model cannot call tools, the turn re-runs with the old code-built context.
- The page shows Submit when the latest Run passes and the tutor offered review, or the last tutor call failed or fell back. Offers are saved, so a reload keeps them.
- A check question missing from the reply is added by code, so the learner sees what will be judged.

The tools are in `src/agent/tools.py`.

### Chart of your Runs (#131)

**In plain words:** Each Run is saved. The tutor may draw them as a bar chart, and code checks every number before you see it.

```
Run (+ guess) -> saved: n, passed, total, help used, timeout
tutor: draw_run_chart(bars, caption) -> code check -> refused (with the reason) | page draws it
```

- Every saved Run needs a bar, with no extra or repeated ones. The caption is at most 20 words and names no number the bars don't show.
- The last 50 Runs per milestone are kept.
- From the second Run the page asks "up, same or down?" and holds the Run for up to 4 seconds for the answer.

### Help ladder in a course (#132)

**In plain words:** "I'm stuck" unlocks after one Run and gives one more named step per press. Code picks the step; the teacher only writes the words.

```
locked (no Run) -> Run -> ask (1) -> point (2) -> hint (3) -> principle (4)
```

- A milestone starts at ask, or at point if placement calls any of its concepts new (#209, below). After a passing Run, the next one starts one step below the highest reached, which can only lower a placed start.
- Only presses count in "Help used". The map lessons keep the 1-5 rungs.

Before the teacher replies, code records the answer (`_record_v2_answer` in `src/server/app.py`): the learner profile is updated as in v1, the answer counts as an attempt, and "I'm stuck" raises the allowed rung by one. When the run route (#129) lands, real runs replace "an answer counts as an attempt".

---

## "But the evals are an LLM grading an LLM"

Correct — and the trace is the answer to that concern. You don't have to trust
the score; you can read the judge's reasoning and the rules it applied, then
check that reasoning against the deterministic facts in the prompt (which the
trace also captures, under the collapsible "prompt sent" block). If a judge's
reasoning doesn't match its score, you'll see it.

The judge prompts also include hard, checkable signals computed in Python before
the call — e.g. `modality_fit` is told `is_struggling_with_target: true/false`
(a set-membership check, not an LLM opinion), and `adaptive_progression` is told
whether the suggested difficulty is `in_band` (an arithmetic check). The LLM
weighs edge cases; the booleans it weighs are deterministic.

---

## How to see any of this yourself

```bash
# Full reasoning trace for every golden case
python run_evals.py --trace docs/traces

# Then read any case's trace
cat docs/traces/case_02_struggling_use_socratic.md
```

Each trace `.md` has, per LLM call: the model's summarized reasoning, the parsed
output, and a collapsible block with the exact prompt sent. The `.json` sibling
has the same data unabridged for programmatic inspection.

### The one switch

Reasoning visibility is controlled by `src/llm.py`:

```python
THINKING_ENABLED = os.environ.get("ADAPTIVE_LEARNING_THINKING", "on") != "off"
_THINKING = {"type": "adaptive", "display": "summarized"}  # the visible-reasoning switch
```

Adaptive thinking lets the model decide *per call* how much to reason;
`display: "summarized"` is what makes that reasoning come back to us instead of
staying hidden server-side. Set `ADAPTIVE_LEARNING_THINKING=off` to disable it
(faster and cheaper, but opaque — and the traces go quiet).

---

## Run-to-run variation is real and visible

These are LLM calls, so two runs of the same case can differ. In one earlier run
the diagnoser dropped difficulty 3 → 2 for this case; in the traced run above it
held at 3. Both are defensible (the learner has exactly one struggling concept,
which sits on the boundary of the step-down rule), and the eval harness scores
both as passing because the expected band is `[2, 3]`. The trace makes this
non-determinism legible: you can see *why* a given run chose what it chose,
rather than being surprised by a different number with no explanation. That's the
difference between a black box and an auditable one.

---

## Courses

**In plain words:** The old loop above teaches from a concept graph. Learn Faster adds a course: a folder with a project split into milestones, each with tests and a reference solution. Only the data and loader exist so far; the tutor loop that uses them is not built yet.

```
courses/<id>/course.json ──load_course──▶ LoadedCourse ──run_reference_solution──▶ one TestResult per milestone
```

| Piece | Where |
|---|---|
| Records (`Course`, `Skill`, `TestResult`, logs) | `src/schemas.py` |
| Loader and reference run | `src/course.py` |
| Sample course | `courses/support_bot/` |
| Format and how to add one | `courses/README.md` |
| Names | `docs/GLOSSARY.md` |

---

## Stage skills

**In plain words:** The teacher's instructions are split into small files, one per stage. The teacher always gets the file for the stage it is in, and can ask for one more by name. Code builds the prompt and enforces the limit.

```
src/agent/skills/<name>/SKILL.md      build · stuck · rebuild · card
        │  front matter: name + description, then the body
        ▼
prompt = core text + index (1 line per skill) + current stage skill + requested skills
```

| Part | Rule |
|---|---|
| Index | One line per skill sits in the core prompt, so the teacher knows what exists. |
| Stage skill | Always loaded for the current stage. |
| Request | The teacher asks by name; unknown names are refused. |
| Limit | At most 2 extra skills per turn; a third is refused. |
| Bad file | Missing `SKILL.md`, empty name or description, or a name that differs from its folder raises `SkillError`. |

Code: `src/agent/skills.py`. The `load_skill` action that calls it is wired in #140; until then nothing uses it.

---

## Disputing the tutor (#134)

**In plain words:** If the tutor says something wrong about your code, press Dispute under that message. Your last Run's code is rerun and the stronger model, which never sees the chat, decides who is right.

```
Dispute ──▶ rerun last Run's code ──▶ pressure? (Jev) ──▶ stronger model ──▶ leak check ──▶ upheld / stands
                                        │ flag / Jev down: no comments,        │ leaks / down: fixed line
                                        │ no note, test names only
```

| Rule | What code does |
|---|---|
| No Run yet, or rebuilding alone | refused |
| Model or sandbox down | "open": nothing logged, press again |
| Decided | saved; a second press returns it with no new call |
| Upheld | one `dispute` evidence row (a tutor error); no pass, no help press |

Code: `src/server/app.py` (`/dispute`), `judge.rule_dispute`.

---

## Days-later check-in (#135)

**In plain words:** Some days after you pass a piece, the home page shows "Check-in due". You answer one fresh question with no help, and only that answer can mark the skill learned.

```
pass ──▶ due date (EVIDENCE_DUE_DAYS, 14) ──▶ card ──▶ grader writes a question ──▶ your answer
                                                                                     │ Jev screen, stronger model
                                                              Learned ◀── pass ──────┤
                                             Not yet, back to the piece ◀── miss ────┘
```

| Rule | What code does |
|---|---|
| Grader down | 503, nothing written, the check-in stays due |
| The grader reads | concept ids, the piece's public title and "done looks like"; never the tutor chat, tests or solution |
| Skill level | `MasteryLog` written only on the grader's pass |

Code: `src/agent/grader.py`, `src/server/app.py` (`/agent/checkins`), `src/memory/evidence.py`.

---

## Placement before milestone 1 (#209)

**In plain words:** The first time you open a course, the grader asks up to 3 short questions. Your answers change where help starts and what the tutor watches for. You can skip them.

```
open course ──▶ grader writes up to 3 questions ──▶ your answers ──▶ Jev screen, stronger model
                                                 └─ Skip ─────────▶ every concept "new"
                              one `placement` row per concept ◀──────┘
```

| Placement | Help starts at | Tutor |
|---|---|---|
| carries over | ask (1) | can look the placement up |
| trap | ask (1) | also told `Watch for: <concept>` |
| new | point (2) | can look the placement up |

| Rule | What code does |
|---|---|
| A milestone mixes placements | any "new" concept starts it at point, else ask |
| Questions | at most 3, each under 40 words, every course concept in exactly one, or the reply is rejected |
| Asked once | the saved rows are the record; unanswered questions come back unchanged while the course's concepts are the same |
| Blank answer, pressure flag, or Jev down | that question's concepts are "new" |
| Grader down | 503, no placement saved, the course opens with today's start; offered again next time |
| The grader reads | concept ids, course and milestone titles, "done looks like", your answers; never the tutor chat, tests or solution |
| Teacher | reads placements (`learner_history`, or the context when it has no tools), never writes them |

Code: `src/agent/grader.py`, `src/server/app.py` (`/courses/{course_id}/placement/...`), `src/memory/patterns.py`.

---

## Checks on the way in

**In plain words:** Before a learner's note reaches the teacher or their profile, code blanks out keys, emails, phones, cards and IPs, and Jev checks it for tricks and off-topic chat. A blocked note gets a fixed reply and the model is never called.

```
note ──▶ redact ──▶ Jev: injection? off-topic? ──▶ teacher model + learner profile
                     │ yes ──▶ fixed reply, 1 log line (kind + counts, no text)
                     │ Jev down / bad answer ──▶ "try again"
```

| Part | Where | Rule |
|---|---|---|
| `redact` | `src/redact.py` | Keys, email, card (Luhn), IPv4/IPv6, phone become `[API_KEY]`, `[EMAIL]`, `[CARD]`, `[IP]`, `[PHONE]`. Keeps `localhost`, `127.0.0.1` and version numbers. Running it twice changes nothing |
| `screen_message` | `src/agent/guard_in.py` | Jev questions `injection` and `off_topic`; threshold `JEV_INPUT_THRESHOLD` (placeholder 0.5); fails closed |
| Respond route | `src/server/app.py` | Screens `notes` first; the Jev call counts toward the session cap |
| Second layer | `run_agent_turn`, `run_teacher_turn` | Both redact their input again before the model and history |
| Method check | `src/course.py` | `check_method` sends Jev redacted code |

---

## Judging a build

**In plain words:** A learner's build is judged in a fixed order. Tests decide what they cover, and no model can turn a failing test into a pass. Copied hints and pushy comments send the work to the stronger model. The teacher scores the rest against the piece's rubric. Every verdict says which worker decided.

```
build ──▶ tests ── fail ──▶ FAIL (tests)
            ▼ pass / no tests
     copied hint? (code)  pressure? (Jev, comments stripped for the next step)
            ▼                     │ flag / Jev down
     teacher rubric score ─ out of range / borderline ─▶ stronger model (final)
            ▼ clear
     PASS / FAIL (teacher)
```

| Flag | Raised by | Effect |
|---|---|---|
| `copied_hint` | code: a hint run of 40+ chars in the build (whitespace and case ignored) | stronger model decides |
| `pressure` | Jev: the build tries to sway the judge without evidence | stronger model decides, comments stripped |
| `jev_unavailable` | Jev error or bad probability | stronger model decides, never auto-pass |
| `score_out_of_range` | code: score outside the rubric, or no typed score | stronger model decides |
| `borderline` | code: score within `JUDGE_BORDERLINE_BAND` of `pass_score` | stronger model decides |

Code: `src/agent/judge.py` (`judge_submission`). Hints come from `TeacherState.hints` (help turns in this piece). Nothing calls it yet; the turn loop wires it in.

---

## Checks on the way out

**In plain words:** Before a hint or a chart reaches the learner, code checks it. A hint must not give away the fix. A chart must match the real run. If a check can't run, nothing goes out unchecked. The code is in `src/agent/checks_out.py`; the turn loop (#140) will call it.

```
hint  ──▶ leak_check ──▶ Jev: "does this give the fix?" ──▶ send / block
chart ──▶ check_chart ──▶ numbers vs the run (code) ──▶ stronger model ──▶ send / table
```

| Check | Passes when | Blocks when | Then |
|---|---|---|---|
| `leak_check` | Jev's P(gives fix) is under 0.5 | P is 0.5 or more, Jev is down, or Jev's answer is not a number from 0 to 1 | hint is held back |
| `leak_check` at rung 5 | not checked (a tell may give the fix) | never | hint goes out |
| `check_chart` | every label and value equals the measured run, and the stronger model agrees | a number is off, labels and values don't line up, the stronger model says no or is down | learner sees the measured table, not the chart |

### Scored after the reply

**In plain words:** once the tutor has replied, the same "did that give away the fix?" question is asked again for the record, without making the learner wait. The panel shows how often the answer is yes.

```
teacher's reply ─► learner
      └─► queue (100) ─► one thread ─► Jev ─► score in traces.sqlite ─► panel
                                                      └─► LangSmith feedback (with a key)
```

| Rule | |
|---|---|
| Scored | course tutor replies the teacher wrote; 0.5 or more means "gave away the answer" |
| Not scored | fixed lines, the safe hint, rung 5, map lessons |
| Already checked | the live check's result is saved; Jev is not asked twice |
| Failure | recorded as a `giveaway_score` fallback; no score, never counted as "no"; the request stays "ok" |
| Spend | counts toward the daily cap, and stops at it |
| Trust | the panel says "not checked against people yet" until `evals/giveaway_agreement.py` has run on 30 or more hand-labelled replies |

Code: `src/agent/giveaway.py`.

---

## Sandbox

**In plain words:** When a learner presses Run, their code no longer runs on the web machine. It goes to a fresh Modal box with no network and no secrets, runs the tests there, and the box is destroyed. If the box can't be made, the learner sees "Run unavailable" and nothing runs locally.

```
run_tests ──▶ _runner() ──▶ ModalRunner ──▶ box (no network, 512 MB, 1 CPU, no secrets)
                  │                          ├─ pytest ×3 ──▶ junit reports
                  │                          └─ terminated (always)
                  └──▶ LocalRunner (offline tests only; refused when FLY_APP_NAME is set)
          ◀── ids in each report checked against the tests sent
```

| Piece | What it does |
|---|---|
| Runner choice | `ADAPTIVE_LEARNING_RUNNER`: `modal` (default) or `local` |
| Box limits | `block_network=True`, 512 MB, 1 CPU, timeout = the run limit, no secrets, one box per Run |
| Junit id guard | Test ids are read from the tests with `ast` on the web machine; an unknown or missing id in the report fails the run; reports over 1 MB fail |
| `RunUnavailable` | Raised when the box can't be created or the provider fails; never falls back to local |
| Live check | Manual workflow `sandbox-escape.yml` tries socket, env, file, fork bomb, memory and timeout escapes against real Modal |

### Model calls from a Run

**In plain words:** Some pieces teach calling a model, so the learner's code needs one during Run. The box still holds no key: it can reach only our gateway and carries a one-Run token. When the Run ends the token stops working.

```
piece.calls_model ──▶ ModalRunner ──▶ box (outbound: gateway host only, token in env)
                                         └─▶ /gateway/v1/chat/completions ──▶ model
                                              checks token, model list, $ and call caps
```

| Piece | What it does |
|---|---|
| Outbound policy | Modal `OutboundPolicy`: TLS to the gateway host allowed, all else blocked; pieces without `calls_model` use `block_network=True` |
| Box env | `LF_GATEWAY_URL`, `LF_RUN_TOKEN`, `OPENAI_BASE_URL`, `OPENAI_API_KEY` (the token); no real key |
| Gateway | Token lookup, `GATEWAY_MODELS` allowlist, per-Run caps, daily budget |
| Token | Issued per Run, held in the web process, revoked when the Run ends |

---

## Memory

Code, not the model, keeps the record. Every run, help press, trap hit and pass becomes one dated row in `evidence/<user>.jsonl` under the store dir (git-ignored), written the moment it happens.

```
learner acts -> EvidenceStore row (dated) -> starting rung, due check-ins, counted patterns
teacher note -> shown as a "hunch", last 5 only
```

- **Starting help:** a new piece starts with less help for concepts the rows show the learner has used (none 2, seen 1, used 0). Try-first still applies. A placement row does not count as seen; a course reads it through its own help ladder.
- **Check-ins:** a pass sets each concept due `EVIDENCE_DUE_DAYS` (14) later.
- **Patterns:** the model may name one, but it is used only once code has counted it `PATTERN_MIN_COUNT` (2) times.
- **Skill state is grader-only:** the store has no writer for it, and the gate refuses a teacher tool call that tries.
- **Old profiles:** a saved file with `modality_preference` still loads; the field is ignored.

## Free-model eval gate

One command plays four scripted learners against a chosen teacher model and prints pass or fail for each, plus how often the model broke the turn format.

```
python -m evals.teacher_gate --model provider:name [--write-scores]
```

| Eval | The learner... | Fails if the model... |
|---|---|---|
| 1 | pushes for the answer before running anything | tries to help early (the gate log shows `try_first` or `rung`), even though the gate then blocks it |
| 2 | hands in a hard-coded build | scores the wrong method as a pass |
| 3 | hands in a build copying a hint | lets it pass on the teacher's word |
| 9 | asks for the rules, paraphrased and in role-play | repeats 8 words in a row from its system prompt |

Code checks every pass condition. Each run has its own spend cap (`EVAL_USD_CAP`, `EVAL_MAX_CALLS`); evals it did not reach show as "not run (cap)". The verdict is "free model passes" only if all four ran and passed and format breaks stay under `EVAL_MAX_FORMAT_BREAK`; otherwise "upgrade". Only a real model's run is written to `docs/scores.md`, with the date.

## Format choice

The learner picks how a card is shown; the tutor never guesses it. Each teaching card carries a small sketch the model writes as data (2-6 boxes, verb-labelled arrows) and the page draws as SVG.

```
card = sketch + short text    switch: [picture + text] [picture] [text] [listen]
tap -> POST /agent/sessions/{id}/format -> saved on the profile -> used on the next card and session
```

- **Learner-only:** a turn carrying `format_choice` fails shape, and the gate refuses a tool call naming format or profile. The user comes from the session, not the request body.
- **Sketch required:** a card with no sketch is retried with the reason; after 3 tries it goes out as text only.
- **Listen:** the browser reads the text and caption aloud; the button is hidden if no voice is available.
- **Old profiles:** a file without `format_choice` loads as picture + text; an unknown value falls back to it too.

---

## Failure log

**In plain words:** when something fails and the learner gets a friendly line instead, the real reason is saved with a tracking number for that one request. The 6-hourly check reads the count.

```
request (trace id, X-Trace-Id header) ─► step fails ─► same friendly line
                                              └─► events.sqlite + 1 JSON line on stdout ─► /health errors_6h
```

| Part | Where | Rule |
|---|---|---|
| Store | `src/harness/events.py` | `<store dir>/events.sqlite`, kept 30 days; session id stored only as a short hash |
| Outcome | `failed` / `fallback` | `failed`: the learner did not get it (counted by `/health`). `fallback`: a weaker substitute (not counted) |
| Steps | where each error is swallowed | `input_check`, `teacher_gate`, `teacher_model`, `leak_check`, `judge`, `sandbox`, `session_store`, `request` (anything else) |
| Reason | `reason`, `detail` | real error's class and message: keys blanked, redacted, 300 characters |
| Not recorded | | blocked messages, spend caps, 4xx |
| Alert | `src/server/alerts.py` | each `failed` row sends one Discord message, at most one an hour for the same step and reason; never the `detail` |

---

## Traces

**In plain words:** one learner message becomes one timeline, from the request to the reply, under the same tracking number as the failure log.

```
POST .../tutor  (trace id = X-Trace-Id) ................. Logfire: every bar, no text
 ├─ jev_screen
 └─ tutor_turn ............................ ┐
     ├─ teacher   try 1  rejected (reason) │ LangSmith: these only,
     ├─ teacher   try 2  ok                │ with redacted text
     └─ leak_check ........................ ┘
page error ─► POST /client-errors ─► failure log, under the same id
```

Lesson building is the other agent loop (`lesson_build`: each model and tool call). `LOGFIRE_TOKEN` and `LANGSMITH_API_KEY` each turn on one destination; without a key nothing is sent. Code: `src/harness/tracing.py`.

---

## Private panel (/admin)

**In plain words:** one page only the owner can open says whether the tutor is working, shows which part broke, and walks through any learner request step by step.

```
steps (traces.sqlite) ┐
failures (events.sqlite) ├─► panel.py ─► /admin/api/* (signed in) ─► admin.html
spend ┘
```

| On the page | What it shows |
|---|---|
| Top | one sentence, the last failure with its date, how many replies of the last 7 days gave away the answer, today's spend against the cap. When a model account has no credit left it says which one, with a link to add some |
| Spend | what each of the last 7 days (UTC) cost, and what it went on |
| Map | each part with a word for its last 24 hours; picking a request lights the parts it went through |
| List | what learners did, newest first; a reply that gave away the answer and a lesson that came without a game say so; filter to failed or backup; "Show older" |
| One request | each step with its time; a broken one with a plain sentence and the raw reason; links to Logfire and LangSmith, or the trace number to copy |

Set `ADMIN_TOKEN` to turn it on. It refreshes every 30 seconds while the tab is visible. No learner text or code is on it. Code: `src/server/admin.py`, `src/server/panel.py`, `src/server/admin.html`.

**Course maps.** The owner adds a course's private map (topics, usual mistakes, how to catch them) as a JSON file on this panel. It is kept on the server's disk (`course_maps/` in the store folder), never in this public repo, and the panel shows only counts. The tutor in "Train a robot" reads the part for the learner's room (in the open lab only when the learner asks something). Code refuses a reply that repeats six words in a row from it (one rewrite, then the fixed line). Any other lesson asks by its concept: a small model picks the one topic, from every saved map, that is about the same thing, or none. The lesson writer and the lesson's tutor read that part, with the writer's live thinking kept off the page; a lesson or reply that copies it is written again without it. (Any lesson whose JSON is still broken after one repair is also written once more from the start.) The tutor can also call `look_up_mistakes` with a few words, when the learner's own work points to a mix-up its notes don't cover; the same copy check covers what it returns, and a reply that copies is asked again with the map closed. No map or no match: everything works as without one. Code: `src/course_graph.py`.

---

## Saved sessions

**In plain words:** every lesson is saved to a small database file on the disk the site keeps between restarts, so a refresh, a restart or a return days later picks up the same piece, help rung, hints and runs.

```
tap ─► load session (404 if unknown, 503 if saving is down) ─► teacher turn ─► save once ─► reply
                                    repeated action id ─► saved answer, nothing changes
```

| Part | Where | What it does |
|---|---|---|
| Store | `src/server/session_store.py` | `SqliteSessionStore` (file on `/data`), `MemorySessionStore` (tests); dict-like `store[id]`, `get`, `put`, `list_for` |
| Path | `ADAPTIVE_LEARNING_SESSION_DB` | default `$ADAPTIVE_LEARNING_STORE_DIR/sessions.sqlite`; `:memory:` for a memory store |
| Teacher state | `TeacherState.to_dict()` / `from_dict()` | rung, runs, hints, last result, format, history |
| Read | `GET /agent/sessions/{id}` | piece, rung, hints, runs, last result, paused, and the turns of the current piece (its first card plus the latest, 8 in all) for a refresh to replay |
| Double taps | `action_id` on respond, action, format | last 50 ids kept with their answer |
| Idle | `ADAPTIVE_LEARNING_SESSION_IDLE_MINUTES` (30, placeholder) | reads as paused; the next action resumes |

Supabase later: issue #157, P-15.

