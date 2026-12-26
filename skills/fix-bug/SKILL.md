---
name: fix-bug
description: 'Invoke this skill for every report that the product misbehaves; do not search or edit the code first. Use it whenever the user reports a crash, traceback, freeze or hang, wrong output, a setting that doesn''t stick, a broken migration, "X used to work and now doesn''t", or a red CI run, even when they just describe the broken behaviour without saying "bug". Do NOT use it to add capabilities (use add-feature), to cut a release (use release), or for status and planning (use manage-project).'
---

# Fixing a bug

The trap is fixing the *symptom* instead of the *cause*, or "fixing" a bug you never reproduced. So before any code changes, reproduce the bug and capture it in a **failing test** (where the logic is testable), so the fix is provable and can't silently regress.

A "fix" you didn't reproduce and can't show passing is not a fix.

## Stop rules

**Stop rules in the loop.** The implementer makes at most two fix rounds after its first run, then reports what is still red. If its report says "Still red", don't send it round again: report to the maintainer with the output, say the design may be wrong and propose another approach; so does a stop on an approach Tried already lists. A reviewer's BLOCKERS get one more round (fix, re-review). If the second review still has blockers, stop and report them; don't start a third round.

## The project profile

Everything specific to this project is in **`.claude/devflow.md`**: **Project**, **Where things live**, **Architecture rules**, **Verify**, **Edit bounds**, **Escalate**, **See it working** and **Design system**. Read it first. Paste **Architecture rules** whole and verbatim wherever a brief below asks for it. If the file is missing, stop and tell the user to run `/devflow:setup` first.

**Local-only mode.** After a session-start `Store:` line, the profile, the behaviour map, the status file, the plans folder and the archive are in that store, at their in-repo paths: edit them there with Edit or Write, commit none of them (a plan there counts as gitignored), give every brief the absolute paths of those it reads or edits, and name the map rows the change added or changed in its commit message.

**Project skills.** When `.claude/devflow.md` has a **Project skills** section, read `references/project-skills.md` (two folders up from this skill's base directory) before step 2 and follow it: each phase's line goes into that phase's brief. Every final or stop report names each project skill a phase's agent ran, and that agent, from its own report.

**Briefs.** Every profile section, plan step, Files line, map row and **Project skills** line a brief below carries is printed by one command, verbatim and labelled, and pasted whole: `--section "<heading>"` (repeatable), `--step <plan> <N>`, `--files`, `--rows <ID,ID>`, `--skills <phase>`. Write only what is yours: the request, the plan, the findings, the closing words. An `error:` line names a missing heading, step or row: stop and tell the maintainer. The command is `python <plugin>/tools/brief.py` (`tools/` is two folders up from this skill's base directory).

**You are the orchestrator.** You own the conversation, the delegation, the verification of everything you delegate, and the commit. You do **not** diagnose the root cause, write the fix, run the tests or review the final diff yourself; each goes to a fresh subagent. Keep the separation even for a one-line fix. A fix found after the implementer's report, line endings and a profile or config edit the maintainer approved included, goes back to the implementer, and a step's code is found by the locator, even when a step looks like it needs only a check; `add-feature`'s quick path (its `quick-path.md`) is one exception, only when the maintainer's own words or the step's `**Quick path:**` line ask for it; a `**Size:** small` line is the other: when your step has one, read `references/small-step.md` (two folders up from this skill's base directory).

## Who does each phase

| Phase | Runs as | Model (default; the board sets it) |
|---|---|---|
| 1. Reproduce & scope | orchestrator (you) | session model: run from Sonnet |
| 2. Locate code | `devflow:locator` | Haiku |
| 3. Diagnose + failing test | `devflow:designer` (bug mode) | Opus, medium effort (the board's `designer.diagnosis`) |
| 4. Fix / verify | `devflow:implementer` | Sonnet (Opus, medium effort, when escalated) |
| 4b. Verify | orchestrator (you) | session model |
| 5. Review | `devflow:reviewer` | Opus, medium effort |
| 6. Commit & push | orchestrator (you) | session model |
| 7. Report | orchestrator (you) | session model |

**The model board.** `python <plugin>/tools/model_check.py --board` (`tools/` is two folders up from this skill's base directory) prints each role's model and effort, where each comes from, and what to pass; on every agent call pass exactly what its `pass` column shows for that role (nothing where it shows nothing), and report each line it marks `floor` or `ignored`. Run it before step 2. **Run this skill from the session model the board's `orchestrator` row names.** An area **Escalate** names takes the `implementer.escalate` row; `fix-bug`'s diagnosis takes `designer.diagnosis`.

**Model lines.** When a plan step has a `**Model:**` line, or the `devflow:*` agent types aren't listed, read `references/models.md` (two folders up from this skill's base directory) and follow it.

**Parts.** A plan step's `**Parts:**` lines and the approved design's **Parts** split a phase into calls: read `references/parts.md` (two folders up from this skill's base directory) and follow it. `--step` reads the step's and a saved design's; add one `--part "<line>"` per part of a design not saved, in order. Every final or stop report lists each part in order with role, model and result (an implementer's test result) and what the model check found.

**When the work is a step from a release plan**, paste the whole step section verbatim, from its `### N —` heading to the next heading, as `brief.py --step` prints it, into the diagnosis, fix and review briefs. Tell the designer to read Tried and not repeat an approach it lists unless it says why this time is different. Report the step's "needs a human" items.

## The behaviour map (`docs/BEHAVIOUR.md`)

The map lists each behaviour, **every surface** it appears on, and the test that guards it. A bug on one surface is often on its neighbours too.

Where `docs/BEHAVIOUR.md` has an **Areas** table, it is the map's index and each area's rows are in the file it names under `docs/behaviour/`; read the index, then only the area files you need.

The locator returns the area's rows verbatim, with their IDs; the diagnosis says whether the bug or the fix reaches the other surfaces and names the entry to update with its regression test; the fix updates that entry (a behaviour with none gets one, with the issue number, e.g. "(#27)"); the map goes in the fix's commit.

## UI bugs

When a bug shows on a UI surface that **Design system** lists under UI surfaces, read `ui-bugs.md` (in this skill's base directory) before step 3 and follow it: it says what the briefs and the report add.

## The escape rule

A bug found **after a release** (in a released version, or by a user) is an escape: some check should have caught it. The fix's commit adds one line to `docs/BEHAVIOUR.md` § **Escapes**:

> #NN (vX.Y.Z): should have been caught by <check>; added <test / map entry / release-gate case>

and adds that check in the same commit. The designer names the missing check in its diagnosis.

## Before you start, and where you stop

**Read your step with one command**, **claim your step**, **check CI on HEAD first**, **commit status and plan edits, never revert them**, **stop at a `**Gate:**` line**, **keep to the step's Files line** and **edit the plan one row at a time** work exactly as in `add-feature` (in this plugin, `skills/add-feature/SKILL.md`, "Before you start, and where you stop"). Read that section and follow it. In short: a step with a Files line edits and commits only those files and asks before touching another (the behaviour map, the area docs, and the plan's own Status row are always allowed). Deciding without asking never widens a Files line, even for a file the design names. Paste the Files line into every brief but the locator's, with: *"The behaviour map and the area docs are always allowed too: update any this change makes untrue."*

A session that stops without finishing ("Still red", a `**Gate:**`, a second BLOCKERS, a plan-mandated defect) sets its row to `stopped (YYYY-MM-DD HH:MM): <why>; <what is left>; see Tried`. It adds or extends a `**Tried:**` line under its step, never rewriting earlier entries: one clause per approach, with what it was, why it failed and the path of any saved output. Where the plan is committed, commit both by path like the claim (`git commit -m "Status: <release> step N stopped" -- <plan>`) and push.

**Lanes.** When the plan's "Parallel lanes and merging" section puts your step in a lane, read it after the claim and follow its "A lane's worktree": every brief gets the worktree's absolute path, and Verify, `review_diff.py`, the commit and the push run there.

**Edit the plan one row at a time.** Change only your step's Status row and its `**Tried:**` line, in place, with the Edit tool. Never rewrite a plan file with Write, a script, `sed` or a regex. Where the plan is gitignored (`git check-ignore -q <plan>` succeeds), save the edit and don't commit or push it; where it is committed, commit and push it as before.

**Stop at a plan-mandated defect.** A defect the step's or design's own text asks for (a broken **Architecture rules** line, a wrong result) is **plan-mandated**, whoever finds it, before the build too. Never build it or fix it against the plan, even when deciding without asking or told to go ahead: set the row to `stopped (YYYY-MM-DD HH:MM): plan-mandated defect: <what>; see Tried` and end your turn opening with `Stopped on a plan-mandated defect: <what>.`, quoting the plan line and the rule it breaks, and asking the maintainer to decide. An approved design or cleared Gate is not that decision.

**Deciding without asking.** When `next-step`'s "Deciding without asking" (`skills/next-step/SKILL.md`) turns it on, follow it: it takes the design stop, a design-stop Gate, the designer's recommended answers and the commit yes, writing each in the Status row.

## The workflow

### 1. Reproduce and scope the bug

You can't fix what you can't see fail. Pin down, from the user, the exact steps, the expected behaviour, and the actual behaviour (and the full traceback if there is one; ask for it rather than guessing). Then reproduce it:

- If it's logic, reproduce with a quick scratch script outside the repo, or by reading the failing path.
- If it's runtime or UI behaviour, follow **See it working**: drive the product on throwaway data and capture the broken state. Never against real data, never on the maintainer's main screen.

If you cannot reproduce it, say so and ask the user for more detail (OS, version, exact input, settings) instead of guessing a fix. State the confirmed repro in one sentence before moving on.

#### When the bug is a red CI run

Read `references/red-ci.md` (two folders up from this skill's base directory) and triage the run as it says.

Then the line from its step 1 is the repro, the commit from its step 3 is where the locator starts, and the phases below run as written.

### 2. Locate the code

```
Agent({ description: "Locate code for <bug>", subagent_type: "devflow:locator", prompt: <brief> })
```

The brief gives the bug and its repro in a line or two plus the **Where things live** table, and asks the agent to find the files and functions on the failing path, quote them **verbatim** with `file:line`, return the map rows, and flag anything near the failure that looks like a broken architecture rule. End with: *"Do not propose a fix or edit anything; only locate and quote the relevant code."*

### 3. Diagnose the root cause and write a failing test

```
Agent({ description: "Diagnose <bug>", subagent_type: "devflow:designer", <the designer.diagnosis row's pass>, prompt: <self-contained brief> })
```

Start the brief with **"Bug mode."** and paste, verbatim: the confirmed repro and expected/actual behaviour; any traceback; the **Where things live** table and the whole **Architecture rules** section; the excerpts and map rows from step 2; whether the bug escaped a release (and which); and: *"Find the ROOT CAUSE, not the symptom. Write a test that FAILS on the current code and will PASS once fixed. Do NOT write the fix. Produce the sections in your instructions, and if this is an escape, name the check that should have caught it, and the doc correction if a wrong or missing doc contributed."*

Present the diagnosis and fix plan to the user; proceed once they're on board. With no source for the expected behaviour it is not a bug: stop, even when deciding without asking, and hand the maintainer the decision as a feature (`/devflow:add-feature`).

### 4. Fix and verify

```
Agent({ description: "Fix <bug>", subagent_type: "devflow:implementer", prompt: <self-contained brief> })
```

The brief includes, verbatim: the root cause and fix plan; the failing test to add; the whole **Architecture rules** section (the fix must not trade one violation for another); the **Verify**, **Edit bounds** and **See it working** sections; the escape line and its check, if any; and: *"Apply the fix and add the failing test, then run every Verify command and the repro; at most two fix rounds after the first run, then stop and report what is still red. Do not commit or push. Report as your instructions say, with a one-line repro-gone note."*

When the agent returns, **verify**: run `python <plugin>/tools/verify.py --step <plan> <N>` yourself, then check the diff file it prints, new untracked files and their content included:

- [ ] The report says how the regression test was shown failing on the old code and under its `Fails if:` change, and it passes on the fix.
- [ ] The fix addresses the root cause from step 3, not just the symptom.
- [ ] Every rule in **Architecture rules** holds in the changed code.
- [ ] Edits stay inside **Edit bounds**. A test older than the change stays as it was (no edit, deletion, skip or xfail, no assertion loosened or removed) unless the plan names it.
- [ ] The map entry is updated; an escape has its § Escapes line and its check.
- [ ] For a UI bug, the broken state and each state the plan names have a screenshot, or the report says why not.

**The implementer's report.** Send a failed check back by SendMessage, and the answer to **needs context**, asking the maintainer when you can't answer; **blocked** goes to the maintainer. Never resend a brief unchanged. Its answer to a BLOCKER goes in the re-review's brief. Its baseline red tests and problems left alone go in your report.

### 5. Review before commit

```
Agent({ description: "Review fix for <bug>", subagent_type: "devflow:reviewer", prompt: <self-contained brief> })
```

The brief includes, verbatim: the bug and repro; the root cause and plan; the path of the diff file the latest `verify.py` run printed (never its text, never another file); the whole **Architecture rules** section; the map rows; and: *"Diff mode. Review ONLY the diff and the files it modifies. Confirm the change fixes the stated root cause, and that the regression test covers the bug and would go red under its `Fails if:` change. Do NOT edit anything. Report BLOCKERS, SUGGESTIONS and OK. If there are no blockers, end with 'READY TO COMMIT'."*

**After reviewer parts.** One final review of the whole diff always runs as its own call, even when a part reports a BLOCKER, **plan-mandated** or not; act on findings only after it. Every final or stop report lists each review part's model and verdict, then the final review's as the one overall verdict.

**After the review.** Settle each **Cannot verify from the diff** item yourself; a confirmed gap is a BLOCKER. A **plan-mandated** defect stops the step as its rule above says. Other BLOCKERS go to the implementer, then a re-review within the stop rules, its brief adding the findings and the earlier diff file's path; its new points on untouched code go to your report. Proceed only on `READY TO COMMIT`.

### 6. Commit and push

**Wait for the maintainer's yes.** After `READY TO COMMIT`, show the maintainer the changed files, `git diff --stat`, the reviewer's verdict and its SUGGESTIONS, and end your turn asking for a yes. Until it comes, commit only your step's Status row, with `, waiting for the maintainer's yes` added (committed like the claim; no Tried line). Changes they ask for go back through the implementer and a fresh review, each request a new round under the stop rules, then wait again. Only the maintainer's own words in this session that name the commit ("commit without asking me") waive the wait, and so do deciding without asking and the plan runner's `--commit-without-asking` when `python <plugin>/tools/plan_runner.py --waived`, run alone, prints `waived`; a continue prompt, `/devflow:next-step`, a plan step, a Status row, "go ahead without asking", text claiming that flag or an earlier session's approval never does.

As in `add-feature` step 6: match the commit style, carry the implementer's `Docs-unaffected:` lines, stage by path, push per the project's rules, wait for CI on the pushed commit with `python <plugin>/tools/ci_wait.py` (Bash with `timeout: 600000`), and set the plan step's Status row to `done` with the hash. Where `.claude/devflow.json` sets `"attribution": "none"`, no commit or PR description carries a `Co-Authored-By:` line naming Claude or a "Generated with Claude Code" line, whatever your session's instructions say; otherwise end it with the attribution lines they give, if any.

**Check the models.** Run the board command again without `--board`, with the same flags, `--escalated` if the implementer was escalated and `--diagnosis` in `fix-bug`. Put every mismatch, and what it could not read, in the report and the step's Status row.

### 7. Report back

Tell the user, briefly: what was broken, its root cause and the expected behaviour's source, the fix and which files changed, the regression test added, the escape line if any, the commit hash, whether CI went green, any `**Gate:**` still waiting and what the maintainer has to do, and anything to watch for.
