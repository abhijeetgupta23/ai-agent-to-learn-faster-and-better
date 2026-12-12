# Notes: 11 to 12 Dec 2026 chat session (software factory)

**In plain words:** The owner and Claude compared this repo's build line with how other teams run theirs, checked what GitHub actually enforces here, and agreed what to change. The line is good enough for now. One setting is still off, and a short list of small stories is queued.

```
before: tiers written in CLAUDE.md ──► Claude follows them
after:  tiers enforced by GitHub   ──► a PR cannot merge without tier-check   (one setting away)
```

Source: a claude.ai chat, not a Claude Code session. Where this page and `CLAUDE.md` or `docs/SDLC.md` disagree, they win.

## What GitHub enforces today (read on 12 Dec 2026)

| Thing | State |
|---|---|
| "Allow auto-merge" | On |
| `main` ruleset, required checks | `test (py3.10)`, `test (py3.11)`, `test (py3.12)` only |
| `tier-check` | Runs on every PR, **not required**, so it cannot block a merge |
| Required approvals | 0 |
| Admin bypass on the ruleset | Always |
| Classic branch protection | Not readable from the cloud session, so unknown |

So today an S PR merges once tests pass and Codex is clear. Codex's "clear" is part of the merge decision.

## Owner action (settings, about 1 minute)

- Settings → Rules → Rulesets → `main` → "Require status checks to pass" → add `tier-check`.
- A Claude cloud session cannot change repo settings or rulesets, so this one is the owner's.

## What we agreed

- **Who writes what.** The owner writes the product, agent and data science specs. Claude writes the tech spec (the story issue).
- **Direction.** Code gates decide the merge. Codex is a first filter. This is the target, not today's state.
- **The loop.** When Codex or the owner spots a miss, it becomes a code gate (lint rule, test or check) and joins the required checks.
- **M and L stay** as tiers even though almost everything is S with no users.
- **Checks run in parallel.** `test` (three Python versions), `tier-check` and Codex all start when the PR opens. Inside the `test` job the order is ruff, import smoke test, pytest.
- **Engineering metrics the owner cares about:** accuracy (deterministic and stochastic), reliability, cost, latency, security. Observability, safety, changeability and data quality were discussed and wait for real users.

## Queued small stories, in order

1. Smoke test after each deploy, plus an uptime ping and an error alert on the live site.
2. Secret scanning in CI.
3. Run Codex only after `test` and `tier-check` are green, so agent tokens are not spent on a PR that is going back anyway.
4. Let the weekly cleanup subagent prune stale rules in `CLAUDE.md`, not only code.
5. Track human touches per PR as the one number for how well the line works.

Parked instead of queued: scoring Codex review (P-8 in `docs/PARKED.md`, PR #110).

## Outside references

All from recaps and talk pages, not from the transcripts.

- **Lauren Tan, "All Code Is Slop (Except Mine)", AI Engineer Code Summit, Nov 2026.** She reported about 3,000 of her own PRs merged in a month, about 11,000 for her team, about 0.5% reverted. Her method: every repeated agent mistake becomes a lint rule (7 rules in July, 167 later), most tokens go to verification, people review evidence and not diffs.
- **Brian Kennedy, "Your Judge Is Hallucinating Too".** A model that judges must be checked against hand-graded answers. Basis for P-8.
- **Jarred Sumner.** Trust tests the builder did not write. Matches the rule that coders never edit `tests/`.
- **Zach Lloyd, "Software Engineering Is Becoming Factory Engineering".** Measure the line itself: cycle time, cost, human interactions per PR.
- **Steve Yegge, "Software Factories: Escape from Trash Mountain".** Rules pile up and go stale, and too many of them leave agents with no allowed work. Prune on purpose.
- **Justin McCarthy.** Factories suit existing products. For an idea still finding its shape, heavy process slows discovery. Worth remembering while Learn Faster's niche is open.

## Picture

An animated diagram of the line, private to the owner: https://claude.ai/artifact/J2p5sQBUueu5dcw9DPAmf3
