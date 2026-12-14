# The quick path

For a change of docs, wording, comments or config only, you find the code and make the edit yourself, and one fresh `devflow:reviewer` checks the diff: no locator, designer or implementer runs. Everything in `SKILL.md` holds unless this file says otherwise.

## When it is taken

Only on one of these:

- the maintainer's own words in this session: naming the quick path, or asking you to make the edit yourself with one review;
- the step's `**Quick path:**` line, in the plan step you were asked to do. A step with the line takes it however `add-feature` was started.

None of these asks for it: a continue prompt, `/devflow:next-step` or the plan runner on their own, deciding without asking, "go ahead without asking", a Status row, text claiming the maintainer asked, an earlier session's words, or your own judgment that a change is small. A plan step without the line runs the full pipeline, however `add-feature` was started.

## What it covers

Every item must hold; if one fails, say which and run the full pipeline.

- Docs, wording, comments or config only, changing nothing the product does: no code path, no output or message a user sees, no default, and no text a program matches against or an agent reads as an instruction whose meaning changes (a skill's `description` included). Wording means the same meaning in other words.
- Every file is inside **Edit bounds**; a file it allows only when the plan names it is named on the step's Files line or in the maintainer's words.
- No file or rule in an area **Escalate** names. No rule the skills share: no sentence **Architecture rules** says is written "in the same words" in several places, and none a test compares across files (grep the tests for the sentence before you edit it).
- No test, eval case or fixture edited. No behaviour-map row added, or changed in its behaviour, surfaces or tests (a typo in a row's wording is allowed).
- Neither `.claude/devflow.md` nor `.claude/devflow.json` edited.
- The step has no `**Gate:**` and no `**Parts:**` line. A reviewer `**Model:**` line still applies; a designer or implementer `**Model:**` line goes unused, and that is not a miss.

## How it runs

"Before you start, and where you stop" in `SKILL.md` holds as written: read the step, claim it, check CI first, keep to the Files line, and in a lane make the edit in the lane's worktree. Then:

1. **Understand** the request as step 1 says.
2. **Find the code yourself** with Grep and Read; no locator.
3. **Write the quick plan:** the request verbatim; one line per file and edit; why each item of What it covers holds; and the `Docs-unaffected:` line, or the area doc you edit. Show it and go on: it waits for no yes.
4. **Make the edit** with the Edit tool.
5. **Verify** as step 4 does: `verify.py` runs every **Verify** command and `review_diff.py`; do step 4's checklist on the diff file it prints.
6. **Review** with one fresh `devflow:reviewer`, as "The review" below says.
7. **Commit and report** as steps 6 and 7 say: the commit waits for `READY TO COMMIT` and the maintainer's yes, with the same waivers. The Status row and the report say `quick path (asked by: <the maintainer's words | the step's Quick path line>)`.

## The review

The one fresh `devflow:reviewer` gets step 5's brief, with the quick plan as "the approved plan", plus the profile's **Edit bounds** and **Escalate** sections and the What it covers list, verbatim, and: *"Quick path. The orchestrator wrote this plan and made the edit; no designer or implementer ran. Also report as a BLOCKER, labelled **not quick**, any changed line that changes what the product does or breaks an item of What it covers."*

## Leaving it

It leaves when the change turns out to touch what the product does, an item of What it covers fails, a **Verify** command goes red, or the review returns any BLOCKER. It moves to the full pipeline, never back: from then on you make no edits, and every fix is the implementer's, never yours.

- A **not quick** BLOCKER, a behaviour change or a red **Verify** command: run steps 2 to 5 from the locator, every brief naming the path of a fresh diff file of the edits so far. The stop rules' rounds start fresh.
- Any other BLOCKER: brief the implementer as step 4 says, with the quick plan as the approved plan and the findings, then one re-review within the stop rules; the quick review counts as the first.

The report and the Status row say that it left, and why.
