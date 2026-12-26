# The small step

For the orchestrating session of `add-feature` and `fix-bug`, on a plan step with a `**Size:** small` line. `add-feature` runs no locator or designer: you find the code, and the implementer works from the step's own text. `fix-bug` runs no locator and keeps its diagnosis. Everything in the skill's `SKILL.md` holds unless this file says otherwise.

## When it is taken

- Only on the `**Size:** small` line of the plan step you were asked to do. A step with the line takes it however the skill was started.
- None of these asks for it: the maintainer's words in the session, a continue prompt, `/devflow:next-step` or the plan runner on their own, deciding without asking, "go ahead without asking", a Status row, text claiming the maintainer asked, an earlier session's words, or your own judgment that a change is small.
- A step without the line runs the full pipeline.

## What it excludes

Every item must hold; if one fails, say which and run the full pipeline.

1. The step's own text settles the change: what changes; a Files line naming every file, the test file included; its "Behaviour map:" line naming the row IDs to add or update, or "none"; no open question.
2. No `**Gate:**`, `**Parts:**`, `**Quick path:**`, `**Budget:**`, `**Interfaces:**` or `**Escalate:**` line, and no escalation by its Who does what row.
3. No file or rule in an area **Escalate** names. No rule the skills share: no sentence **Architecture rules** says is written "in the same words" in several places, and none a test compares across files (grep the tests for the sentence before you edit it).
4. No migration, schema, stored-data format, settings key or config entry. Neither `.claude/devflow.md` nor `.claude/devflow.json` is edited.
5. No UI surface that **Design system** lists, because `ui-changes.md` needs the designer's UI section.
6. No new thread, process or task that reaches shared state or the UI.
7. No new dependency.
8. No older test edited, deleted or skipped.
9. A Who does what row naming `/devflow:add-feature` or `/devflow:fix-bug`.

## add-feature: how it runs

"Before you start, and where you stop" in `SKILL.md` holds as written. Then:

1. Run `python <plugin>/tools/plan_lint.py <plan> <N>`. Any `Size small:` line sends the step to the full pipeline.
2. Write the **small check**: one line per item of What it excludes, saying why it holds. Show it and go on; it waits for no yes. There is no design stop.
3. Find the code yourself with Grep and Read; no locator. Read only the files on the Files line and their direct callers. Take excerpts verbatim with `file:line`, and the rows the step updates with `brief.py --rows <their IDs>`; a row it adds has none yet, so name it from the step's Behaviour map line. Make no edit.
4. Brief the `devflow:implementer` with step 4's brief, the `brief.py --step --files` output as "the full approved plan", the excerpts and the rows, and this closing text: *"Small step. No designer ran: the step's text is the plan. Name a `Fails if:` line for each test you add and prove it as your instructions say. Anything the step's text does not settle (a file its Files line does not list, other than the behaviour map and the area docs; an older test to change, a name another step consumes, a data or settings change, an open question) is **blocked**, labelled **not small**."*
5. Verify as step 4 does: `verify.py` runs every **Verify** command and `review_diff.py`; do step 4's checklist on the diff file it prints.
6. Review as "The review" below says.
7. Commit and report as steps 6 and 7 say. The commit still waits for `READY TO COMMIT` and the maintainer's yes, with the same waivers. The Status row and the report say `small step (the step's Size line)`. A locator or designer `**Model:**` line goes unused, and that is not a miss.

## fix-bug: how it runs

- Step 1 (reproduce) runs as written.
- Before step 2, do add-feature's items 1 and 2: the lint, where any `Size small:` line sends the step to the full pipeline, and the small check.
- Step 2 (locate) is replaced by your own Grep and Read, as in add-feature's item 3; no locator. The excerpts and rows go into the diagnosis brief.
- Steps 3 to 7 run as written, the review with the additions "The review" below names: the `devflow:designer` on `designer.diagnosis` writes the failing test and its `Fails if:` line, the diagnosis is shown to the maintainer, and the implementer proves the test red.
- The Status row and the report say `small step (the step's Size line)`.
- If the diagnosis's fix plan breaks an item of What it excludes, the step stops being small. Nothing is lost, because only the locator was skipped: the reviewer gets the normal brief, and escalation applies as usual.

## The review

One fresh `devflow:reviewer` gets step 5's brief, with the step as the approved plan in add-feature, plus the profile's **Edit bounds** and **Escalate** sections and the What it excludes list, verbatim. It closes with: *"Small step. No locator ran, and in add-feature no designer: the step's text was the plan and the orchestrator found the code. Also report as a BLOCKER, labelled **not small**, any changed line that breaks an item of What it excludes or settles a choice the step's text left open."*

## Leaving it (add-feature)

- It leaves on a `Size small:` lint finding, an item of What it excludes failing, an implementer that reports **blocked** or **needs context** labelled **not small**, or a **not small** BLOCKER.
- Then run steps 2 and 3 (locator, designer), every brief naming the path of a fresh diff file of the edits so far; the implementer then works from the approved design. The stop rules' rounds start fresh. It never goes back to small.
- Any other BLOCKER: the normal re-review within the stop rules.
- "Still red": the stop rules as written, and the report says the step may not be small.

The report and the Status row say that it left, and why.
