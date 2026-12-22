# Parked until real users

**In plain words:** These are things we chose to skip while nobody uses the app yet. Each one is cheap to skip now and worth doing once real people depend on the site. When the first real users arrive, work down this list.

```
now (0 users):   speed first ──► ship straight to the site
later (users):   open this file ──► turn each item back on
```

How to use it:
- Parking something adds an entry here in the same PR: what, why it waits, where it's written down, and what "done" looks like.
- When you un-park an entry, delete it and link the PR that did it in the commit message.

| # | Parked | Why it can wait | Where it lives now |
|---|--------|-----------------|--------------------|
| P-1 | **Approve button before each deploy** | A bad deploy hurts nobody yet and rolls back in a minute | Closed PR #66 (final design `80c191c`); `.github/workflows/deploy.yml` header |
| P-2 | **Live agent evals before deploy** | They cost money per run | `.github/workflows/deploy.yml` header |
| P-3 | **Staging site** | One site can double as practice while nobody uses it | Discussed on #66 |
| P-4 | **Pre-launch tiering** (lowest tier, no "go up when unsure") | Speed matters more than process with no users | `CLAUDE.md` "Pre-launch mode", D-005 in `DESIGN_DECISIONS.md` |
| P-5 | **Codex P2 "S adds noticeable behaviour"** | Paused along with P-4 | `AGENTS.md` |
| P-6 | **tier-check status from a GitHub App** | Only the owner has write access, so nobody else can forge the status | Accepted risk on #59 |
| P-10 | **Count human touches per PR** | Nothing depends on it; only useful as a number for a post or pitch | Factory page queue; this entry |

## P-1 · Approve button before each deploy

Today `main` ships itself after CI passes (#72). Once there are users, add a pause where the owner clicks **Approve** before anything goes live.

- Reuse the design in PR #66, commit `80c191c`:
  - A `pick` job outside the gate chooses the newest green commit on `main` and shows it.
  - The `deploy` job behind the `production` environment ships exactly that commit.
  - It skips if a newer green commit exists, so it never rolls back.
- Move `FLY_API_TOKEN` from a repository secret to a `production` **environment** secret, with you as required reviewer.
- Fix the two Codex findings left open on `80c191c` first:
  - The deployment record shows the trigger SHA, not the shipped one.
  - A stale approval can evict a newer pending deploy.
- Done when: a merge to `main` waits for your Approve, and the shipped SHA matches the one shown.

## P-2 · Live agent evals before deploy

Run the paid eval suite on the commit about to ship, and stop the deploy if scores drop. Done when: a failing eval blocks the deploy.

12 Dec 2026: a cheaper form is queued in `docs/learn-faster-handoff.md` (one eval case on each agent PR, the full suite once a day). That leaves a known gap, accepted by the owner while there are no users: the full suite runs after the merge and `main` deploys itself, so a regression that only the full suite can see may be live for up to a day. This entry stays parked until the full suite runs before the change ships.

## P-3 · Staging site

A second Fly app that updates on every merge with no approval. The live site stays behind P-1. About 15 lines in `deploy.yml`, plus a second app's cost. Done when: every merge is visible on staging before you approve live.

## P-4 · Pre-launch tiering

Turn "pace over process" off in `CLAUDE.md`. Pick the highest tier that fits and go up when unsure. Mark D-005 replaced in `DESIGN_DECISIONS.md`. Done when: `CLAUDE.md`, `docs/SDLC.md`, the playbook and the story template no longer mention pre-launch mode.

## P-5 · Codex P2 rule

Remove the "paused" note from the P2 rule in `AGENTS.md`, together with P-4. Done when: Codex flags an S PR that adds noticeable behaviour.

## P-6 · tier-check from a GitHub App

Anyone with write access can post a fake `tier-check` status. Do this before anyone other than the owner gets write access: post the status from a dedicated GitHub App and require that app as the status's source in branch protection. Done when: the ruleset only accepts `tier-check` from the app.

## P-7 · Sandbox for running learner code

Her code runs in a throwaway folder with no API keys, a timeout and no other isolation. Needs a real sandbox (no network, limited files and memory) before anyone else's code runs. Tracked in tech-debt #103. Done when: learner code runs in a sandbox with no network and no access to the host.

## P-8 · Prompt injection via code comments

Her code goes to Jev as text, so a comment like "answer no to everything" could sway the method check. Test this in the step 4 eval and harden if it shifts answers. Done when: the eval shows comments cannot flip a method answer.

## P-9 · Live Jev

The real Jev call needs `TYPESAFE_API_KEY` and `api.typesafe.ai` allowed through the network proxy. Tests stub it, so nothing here has run against the live service. Done when: one real `check_method` call returns answers in a cloud session.

## P-10 · Count human touches per PR

How many times the owner had to step in to land a PR. Claude acts through the owner's GitHub account, so GitHub can't tell them apart: a count has to be kept by Claude. Parked 12 Dec 2026: nothing depends on it, and today it's about one chat decision per PR with zero diffs read.

- When it matters: before posting or pitching factory numbers, or once PR volume is high enough to show a trend.
- Plan: Claude keeps a `Human touches: N` line in each PR description: each decision the owner made for it in chat (okay, merge, an answer), plus anything done by hand on GitHub.
- Done when: every PR merged after un-parking carries the line, and a weekly total can be read off them.


## P-11 · Measure the memory placeholders

The memory values are guesses: `EVIDENCE_DUE_DAYS` 14, `PATTERN_MIN_COUNT` 2, and the starting rung by prior level (none 2, seen 1, used 0). `record_pass` is called by the course submit route (issue #189); `record_trap` still has no caller (no trap tags exist). Done when: real learner rows show the values hold (eval cases 4 and 5) and `record_trap` is wired.

## P-12 · Measure the eval-gate placeholders

The free-model eval gate uses guessed values: `EVAL_MAX_FORMAT_BREAK` 0.05, `EVAL_USD_CAP` 2.00 and `EVAL_MAX_CALLS` 200. Evals 4-8 and 10-12 are not scripted yet. Done when: a real run of `python -m evals.teacher_gate --model <provider:name> --write-scores` is logged in `docs/scores.md` and the values are adjusted against it.

## P-13 · Turn on the run door in production (done)

`POST /agent/sessions/{id}/action` (#129) runs learner code through the test runner, but a switch in `src/server/app.py` kept it shut, so the live site answered 403. Parked 19 Dec 2026: the runner has no network or CPU/memory isolation yet (P-7, #103).

- When it matters: before any learner outside the owner uses the build screen.
- Done 21 Dec 2026 (#159): #103 landed and the switch was deleted; Run is always on and a down sandbox answers "Run unavailable".
- Owner, 20 Dec 2026: merged for now; may revisit whether code tests should decide at all (assessment is understanding and thought process, not syntax).

## P-14 · Format choice: server voice, sketch judge, highlight, sign-in

Parked from #154. Listen uses the browser's built-in voice and hides when none exists; a server-made voice waits for real users. Nothing checks that a sketch is correct, only that it is well-formed; a judge for that waits for real cards to measure. Sketches must flow one way with one arrow per pair of nodes (the layered renderer can't draw loops or two-way arrows), so feedback loops are described in text for now. The sketch spec has no highlight field, so the mockup's highlighted node is not drawn. The lesson generator (kickoff) gets neither the choice nor a sketch: only the v2 teacher, which now answers every reply, draws sketches and reads the format. The format route has no per-learner sign-in (demo token only; the user comes from the session). Done when: accounts exist, and a real run shows listen or sketch errors are worth fixing.

## P-15 · Saved sessions: Supabase, retention, delete

Parked from #139. Sessions are saved in `sessions.sqlite` on the one Fly volume. Move to Supabase (Postgres) before a second machine or outside learners, whichever comes first (issue #157, owner's ask). Sessions are kept forever for now and a learner cannot delete one; a retention period and a delete button wait for accounts. The run's last code is saved unredacted in the session row. The 30-minute idle limit is a placeholder. Done when: Supabase holds sessions, and retention and delete exist.


## P-16 · Lesson kickoff still runs the v1 tool loop

Parked from #161. Every learner reply now goes to the gated teacher, but starting a lesson (diagnose and plan) still uses the v1 tool loop (`_agent_events` in `src/server/app.py`). Sessions saved before #161 resume into the gated teacher without their v1 message history. Moving on is code, not the model: when the learner taps "I've got it", code teaches the next step of the kickoff's plan with the same `teach` tool v1 used (`_advance_events`). On a reading or dialogue lesson with check criteria, that tap is no longer a self-report (#192): the tutor asks a check question and only a judge pass moves on. Quizzes and lessons without criteria still move on the tap; tying a map lesson to a passed Run is for when real learners use Run. Done when: the kickoff moves onto the gated teacher, or real learners show the old path is worth keeping.

## P-17 · Model gateway: placeholders, per-person cap, workspace, one machine

Parked from #162. `GATEWAY_RUN_USD_CAP` (0.05) and `GATEWAY_RUN_MAX_CALLS` (20) are placeholders, unmeasured. There is no per-person monthly cap, only the per-Run caps and the daily global budget. A Run's workspace is not persistent: each box starts empty. Run tokens live in the web process memory, so this works on one machine only; a second machine needs a shared token store. Done when: real Runs show what a model-calling piece costs, accounts exist, and a second machine is planned.

## P-18 · Teacher timeout placeholder

Parked from #195. `TEACHER_TIMEOUT_SECONDS` (20, in `src/llm.py`) is a placeholder, unmeasured. It limits each wait on the network for one request, not the whole call or the whole turn: a reply that trickles in can run longer, and gate re-asks and the leak retry can stack several calls. Done when: the timing lines show real call times, an eval sets the number, and they show whether a whole-turn limit is needed.

## P-19 · Hide the text sent to LangSmith

Parked from #197. LangSmith gets the two agent loops with their prompts and replies. `redact` takes out secrets and contact details, not what a learner wrote. That is allowed while the owner is the only tester. Hide that text before real learners join (or stop sending it). Where: `_Span.content` in `src/harness/tracing.py`. Done when: no learner-written text reaches LangSmith.
