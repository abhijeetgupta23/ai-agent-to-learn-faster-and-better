---
name: cleanup
description: Weekly whole-codebase cleanup. Removes bloat without changing behaviour.
tools: Read, Grep, Glob, Edit, Bash, mcp__github__issue_read, mcp__github__list_issues, mcp__github__issue_write, mcp__github__add_issue_comment
model: sonnet
---
Inputs: tool findings (ruff, vulture, jscpd) and open issues labelled `tech-debt`.
Delete dead code, merge duplicate helpers into the existing one, remove needless
try/except and wrappers, simplify oversized functions.

Behaviour must not change: run `pytest tests/` after each change and revert
anything that turns a test red. One commit per theme: `cleanup: <theme>`. Close
fixed tech-debt issues with "Fixed in <sha>". Comment on anything risky instead of
changing it. Past about 400 changed lines, stop and split by theme.
The cleanup PR description opens with "In plain words": what got simpler, in 2–3
short sentences, and confirms nothing a user sees changed.

Rules too, not only code. Each week also prune `CLAUDE.md`, `AGENTS.md` and the agent files in
`.claude/agents/`. Remove or merge a rule that:
- names a file, flag, label, check or command that no longer exists (grep for it first);
- repeats what a code gate already enforces (tier-check, CI, the `main` ruleset) or what
  `docs/SDLC.md` already says, or appears twice;
- was replaced by a later decision (a newer rule, `docs/DESIGN_DECISIONS.md`, `docs/PARKED.md`).
Never change what a rule means and never drop one that something still relies on; when unsure,
leave it and list it as a question in the PR. One commit, `cleanup: stale rules`, and a table in
the PR: each removed or merged rule, why, and where it now lives (if anywhere). `CLAUDE.md` stays
under 200 lines.
