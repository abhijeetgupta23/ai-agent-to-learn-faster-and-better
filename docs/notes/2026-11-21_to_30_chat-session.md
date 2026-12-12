# Chat session notes, 21 to 30 Nov 2026

**In plain words:** AG and Claude spent this chat on a second project, a customer support agent, because it was quicker to turn into a proof of work. This page records the few things from that chat that concern Learn Faster, so a new session here knows why the rebuild went quiet and what was learned elsewhere.

```
before: this repo shows Phase 1 stopping after step 3, with no reason given
after:  one page says where the work went and what to bring back
```

Written on 5 Dec 2026 from the chat. This repo is public, so business planning from the same chat is left out.

## Where the rebuild stood

| Item | State on 21 Nov |
|---|---|
| Phase 1, steps 1 to 3 | Done (#104 is the last merged step). The PII redactor from step 3 was still to do. |
| Phase 1, step 4 | Next: the scripted-learner eval harness |
| Phases 2 to 4 | Not started |

Nothing in this repo changed during the chat.

## What AG decided

| Date | Decision |
|---|---|
| 21 Nov | A proof of work is needed quickly. It must show agent building, decision making, evals and product sense. |
| 21 Nov | The proof of work moved to a separate repo, `vigilant-ecommerce-support-agent-and-evals`, because a support agent's failures are easier to count and explain. |
| 21 Nov | The first course direction is an employee building one AI workflow for their real job. Teaching agent building comes later, as one course among several. |
| 21 Nov | A small Excel tutor was scoped as a possible proof of work and then set aside in favour of the support agent. |
| 29 Nov | Learn Faster has no natural end point, so it has no completion percentage. It is sold as a monthly subscription. |
| 29 Nov | Users will have a daily usage limit. |

## How AG wants design work done

These apply to any session in this repo.

- AG makes the design call first, and Claude then compares and fills in. He finds reviewing a design that an AI produced much more boring than thinking it through together.
- Start at the level of the whole project, then go into detail.
- A pasted handoff is context. It is not permission to start building. Claude began coding from one during this chat and AG stopped it.

## Ideas from the support agent to consider here

None of these is a decision for this repo. They are patterns that held up in the other project and may matter once Learn Faster takes payments or runs longer sessions.

| Pattern | What it means |
|---|---|
| Score from stored state | A check reads what was recorded, such as a ledger row or a tool call. It never trusts what the agent says it did. |
| Check at the moment of action | A value read earlier may be out of date. Code reads it again when money moves. |
| Gate the order of steps | Code can require that one step happened before another, for example that help was offered before a refund. |
| Code computes amounts | The model chooses the action. Code works out the number. |
| A human approves exceptions | The agent may ask for a discount. It may never promise one. |
| An answer key with more than one field | Each test case states the expected outcome on each thing that matters, for example money paid and whether a human was called. |
| Memory holds what a database cannot | Structured facts go in the database. Memory keeps what a person explained in their own words, so the agent does not ask twice. |

A refund rule worked out for the support agent may suit a subscription like this one: offer help first, and if the customer still wants to leave, refund the unused days at the daily price.

## Open

- When the rebuild resumes, does it continue at Phase 1 step 4 as written, or does the first course decision change the build order?
- Does the PII redactor still belong in Phase 1?
