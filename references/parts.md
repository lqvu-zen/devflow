# Parts (one phase split into several calls)

For the orchestrating session of `add-feature`, `fix-bug` and `release`. A part is one call of an agent's phase on its own model and effort, for a slice of the work. The roles that take parts are the locator, designer, implementer, reviewer and tester (`devflow-release:tester`); the planner takes none.

## Where parts come from

- A plan step's `**Parts:** <role>: <Model>, <effort>; <what>` lines, one per part, in order, for any of the five roles. They are the only source for locator and designer parts.
- The approved design's **Parts**, for the implementer, reviewer and tester. A design's list for a role replaces the step's lines for that role.
- Never make up a split: a role with no parts runs as one call.

## How a part runs

- The role's phase runs once per part, in order, never in parallel.
- Each part is a fresh call on that part's board row (`<role> part N of M`), which goes over the board, **Escalate** and that role's Model line.
- Describe it `<task>, part N of M`; its brief names `part N of M`, the part's line and the earlier parts' reports.

## The board command

- Before step 2, run it with one `--part "<line>"` per part the step's `**Parts:**` lines give, in order.
- After the design is approved, run it again with every part that will run, the design's lists in place of the step's for their roles.
- A role with parts gets its parts and no `--model` line; the command refuses both.
- In `fix-bug`, add `--diagnosis` whenever designer parts are given: every designer part there is the diagnosis, and none goes below Opus, medium.
- A part the command refuses (`not followed`) does not run as a part: say so in the report.

## Per role

- **Locator**: paste every part's return, in order, into the design brief.
- **Designer**: each part designs its slice on top of the earlier parts' plans. The design presented and approved is the parts' plans, in order. Only the last part writes **Parts** and **Done when**.
- **Implementer**: step 4's checks follow each part; a part still red stops the step on its model.
- **Reviewer**: each part reviews its slice of the one diff file. Then one final whole-diff review on the reviewer's row, described `<task>, final review` (never `part N of M`), whose brief adds every part's report, gives the one verdict (`READY TO COMMIT`, or `READY TO PUBLISH` in the release review).
- **Tester**: each part tests its flows. Promotion needs every part's `TESTER: PASS`; any `TESTER: FAIL` blocks it.

**After reviewer parts.** One final review of the whole diff always runs as its own call, even when a part reports a BLOCKER, **plan-mandated** or not; act on findings only after it. Every final or stop report lists each review part's model and verdict, then the final review's as the one overall verdict.

## Stop rules

The stop rules count rounds per step, not per part. The implementer's two fix rounds are per call, so per part. A BLOCKERS round starts after the final review: one implementer fix of every part's findings and its own, then one whole-diff re-review; if that re-review still has blockers, the step stops.

## Report and model check

Every final or stop report lists each part in order with role, model and result (an implementer's test result) and what the model check found. The result is the test result for an implementer part, the verdict for a reviewer part, and PASS or FAIL for a tester part.

For the model check, give one `--part "<line>"` per part, in order, the same lines as the board command. Run the model check before a stop report too.
