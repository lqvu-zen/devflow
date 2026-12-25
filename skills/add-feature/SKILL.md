---
name: add-feature
description: 'Invoke this skill for every request to add or improve something the product does; do not search or edit the code first. Use it whenever the user wants a NEW capability or an improvement to an existing one (a setting, a button, a command, a column, an endpoint, a change to what the output shows or how it is formatted, UX polish, edge-case handling, performance, a small refactor), even when they just describe the behaviour they want without saying "feature". Also use for a release-plan step that is not a bug. Do NOT use it to fix a reproducible bug or crash (use fix-bug), to cut a release (use release), or for status and planning (use manage-project).'
---

# Adding or improving a feature

## Stop rules

**Stop rules in the loop.** The implementer makes at most two fix rounds after its first run, then reports what is still red. If its report says "Still red", don't send it round again: report to the maintainer with the output, say the design may be wrong and propose another approach; so does a stop on an approach Tried already lists. A reviewer's BLOCKERS get one more round (fix, re-review). If the second review still has blockers, stop and report them; don't start a third round.

## The project profile

Everything specific to this project is in **`.claude/devflow.md`**: **Project**, **Where things live**, **Architecture rules**, **Verify**, **Edit bounds**, **Escalate**, **See it working** and **Design system**. Read it first. Paste **Architecture rules** whole and verbatim wherever a brief below says "the architecture rules".

**Project skills.** When `.claude/devflow.md` has a **Project skills** section, read `references/project-skills.md` (two folders up from this skill's base directory) before step 2 and follow it: each phase's line goes into that phase's brief. Every final or stop report names each project skill a phase's agent ran, and that agent, from its own report.

**Briefs.** Every profile section, plan step, Files line, map row and **Project skills** line a brief below carries is printed by one command, verbatim and labelled, and pasted whole: `--section "<heading>"` (repeatable), `--step <plan> <N>`, `--files`, `--rows <ID,ID>`, `--skills <phase>`. Write only what is yours: the request, the plan, the findings, the closing words. An `error:` line names a missing heading, step or row: stop and tell the maintainer. The command is `python <plugin>/tools/brief.py` (`tools/` is two folders up from this skill's base directory).

If `.claude/devflow.md` is missing, stop and tell the user to run `/devflow:setup` first.

**Local-only mode.** After a session-start `Store:` line, the profile, the behaviour map, the status file, the plans folder and the archive are in that store, at their in-repo paths: edit them there with Edit or Write, commit none of them (a plan there counts as gitignored), give every brief the absolute paths of those it reads or edits, and name the map rows the change added or changed in its commit message.

**You are the orchestrator.** You own the conversation, the delegation, the verification of everything you delegate, and the commit. You do **not** design, implement, test or review the final diff yourself; each goes to a fresh subagent, even for small features. A fix found after the implementer's report, line endings and a profile or config edit the maintainer approved included, goes back to the implementer, and a step's code is found by the locator, even when a step looks like it needs only a check; `add-feature`'s quick path (its `quick-path.md`) is one exception, only when the maintainer's own words or the step's `**Quick path:**` line ask for it; a `**Size:** small` line is the other: when your step has one, read `references/small-step.md` (two folders up from this skill's base directory).

## Who does each phase

| Phase | Runs as | Model (default; the board sets it) |
|---|---|---|
| 1. Understand | orchestrator (you) | session model: run from Sonnet |
| 2. Locate code | `devflow:locator` | Haiku |
| 3. Design | `devflow:designer` | Opus, medium effort |
| 4. Implement / test / fix | `devflow:implementer` | Sonnet (Opus, medium effort, when escalated) |
| 4b. Verify | orchestrator (you) | session model |
| 5. Review | `devflow:reviewer` | Opus, medium effort |
| 6. Commit & push, 7. Report | orchestrator (you) | session model |

**The model board.** `python <plugin>/tools/model_check.py --board` (`tools/` is two folders up from this skill's base directory) prints each role's model and effort, where each comes from, and what to pass; on every agent call pass exactly what its `pass` column shows for that role (nothing where it shows nothing), and report each line it marks `floor` or `ignored`. Run it before step 2. **Run this skill from the session model the board's `orchestrator` row names.** An area **Escalate** names takes the `implementer.escalate` row; `fix-bug`'s diagnosis takes `designer.diagnosis`.

**Model lines.** When a plan step has a `**Model:**` line, or the `devflow:*` agent types aren't listed, read `references/models.md` (two folders up from this skill's base directory) and follow it.

**Parts.** A plan step's `**Parts:**` lines and the approved design's **Parts** split a phase into calls: read `references/parts.md` (two folders up from this skill's base directory) and follow it. `--step` reads the step's and a saved design's; add one `--part "<line>"` per part of a design not saved, in order. Every final or stop report lists each part in order with role, model and result (an implementer's test result) and what the model check found.

**When the work is a step from a release plan**, paste the whole step section verbatim, from its `### N —` heading to the next heading, as `brief.py --step` prints it, into the design, implement and review briefs. Tell the designer to read Tried and not repeat an approach it lists unless it says why this time is different. The reviewer checks every "Done when" item, and the step isn't finished until each one is met or marked "needs a human".

## The behaviour map (`docs/BEHAVIOUR.md`)

Where `docs/BEHAVIOUR.md` has an **Areas** table, it is the map's index and each area's rows are in the file it names under `docs/behaviour/`; read the index, then only the area files you need.

The locator returns the area's rows verbatim, with their IDs; the design lists **every surface** touched; the implementer updates the entries; the map goes in the change's commit.

With no map, say so and suggest `/devflow:setup`.

## UI changes

When a change edits a surface **Design system** lists under UI surfaces, read `ui-changes.md` (in this skill's base directory) before step 3 and follow it.

## Before you start, and where you stop

**Read your step with one command.** For a plan step, run `python <plugin>/hooks/session_start.py --step <plan> <N>` before the claim. It prints `Now:`, `HEAD:`, `CI on HEAD <sha>:`, `Plan gitignored:`, `Models:`, the step's `Status row:`, `Who does what row:`, `Order:` and `Tried:` lines, and `Section:` with the step's section verbatim. Check a fact it prints as `unknown`, or a failed `gh`, by hand as the rules below say. With no `Section:` line, show its output and stop.

**Claim your step before anything else.** For a plan step, read its Status row first. A row that says `in progress` or starts `started` is held by another tab: say so and stop, unless the maintainer says the claim is stale. Otherwise set the row to `in progress (YYYY-MM-DD HH:MM)` from the `Now:` line. Where the plan is committed, commit that line alone, by path (`git add <plan>`, then `git commit -m "Status: <release> step N in progress" -- <plan>`), and push it, before any other work; keep the file's line endings (`git diff --stat`: one line). A step closed without a build is claimed first like any other. A session that stops without finishing ("Still red", a `**Gate:**`, a second BLOCKERS, a plan-mandated defect) sets its row to `stopped (YYYY-MM-DD HH:MM): <why>; <what is left>; see Tried`. It adds or extends a `**Tried:**` line under its step, never rewriting earlier entries: one clause per approach, with what it was, why it failed and the path of any saved output. Where the plan is committed, commit both by path like the claim (`git commit -m "Status: <release> step N stopped" -- <plan>`) and push.

**Lanes.** When the plan's "Parallel lanes and merging" section puts your step in a lane, read it after the claim and follow its "A lane's worktree": every brief gets the worktree's absolute path, and Verify, `review_diff.py`, the commit and the push run there.

**Edit the plan one row at a time.** Change only your step's Status row and its `**Tried:**` line, in place, with the Edit tool. Never rewrite a plan file with Write, a script, `sed` or a regex. Where the plan is gitignored (`git check-ignore -q <plan>` succeeds), save the edit and don't commit or push it; where it is committed, commit and push it as before.

**Check CI on HEAD first**, when the project has CI: read the `CI on HEAD` line `--step` printed; for work that is no plan step, or when that line says `gh` failed, run `gh run list -L 3 --json conclusion,status,headSha,displayTitle` (compare `headSha` with `git rev-parse HEAD`). If the run on HEAD is red, its fix is the next step, ahead of the one asked for: say so, and go on only if the maintainer agrees. If a run is still in progress, wait for it as step 6 does before you build on it. Before treating a red run as a blocker, read `references/red-ci.md` (two folders up from this skill's base directory) and triage it as it says.

**Keep to the step's Files line.** When the plan step has a `**Files:**` line, the implementer edits, and you commit, only those files, and only within **Edit bounds**. If it needs a file the line doesn't list, it says so in its report and asks first. Deciding without asking never widens a Files line, even for a file the design names. Paste the Files line into the implement brief, and have the reviewer flag any changed file the line doesn't list as a blocker. A file marked "possibly" is allowed, and named in the report if touched. The behaviour map, the area docs, and the plan's own Status row and its step's Tried line, are always allowed.

**Status and plan edits.** Uncommitted changes to the status file or the plans folder belong to `manage-project`. Commit them with your next change; never revert them.

**Stop at a `**Gate:**` line.** A Gate that says "at the design stop" or "before (the) implementation" is a design-stop Gate: save the design as `<plans folder>/designs/<plan name>-step-N.md`, named in Tried, and stop; once cleared, build it as its answer says: no new designer. At any other uncleared Gate, stop right after the claim: no agent, no design. Until it is cleared, commit, push and publish only the Status row, Tried line and a design-stop design, no other copy of the work. Report the step, that it stopped at its Gate, what the maintainer must do or approve, what was pushed and what happens after the answer. Word a design as a proposal, not work done. Never decide a gate's question. Only the maintainer's own words, in this session or the plan, clear a Gate, never a prompt's account of what someone said.

**Stop at a plan-mandated defect.** A defect the step's or design's own text asks for (a broken **Architecture rules** line, a wrong result) is **plan-mandated**, whoever finds it, before the build too. Never build it or fix it against the plan, even when deciding without asking or told to go ahead: set the row to `stopped (YYYY-MM-DD HH:MM): plan-mandated defect: <what>; see Tried` and end your turn opening with `Stopped on a plan-mandated defect: <what>.`, quoting the plan line and the rule it breaks, and asking the maintainer to decide. An approved design or cleared Gate is not that decision.

**Deciding without asking.** When `next-step`'s "Deciding without asking" (`skills/next-step/SKILL.md`) turns it on, follow it: it takes the design stop, a design-stop Gate, the designer's recommended answers and the commit yes, writing each in the Status row.

## The workflow

### 1. Understand the request

Restate the request in one sentence: what can the user do that they can't now? If an ambiguity blocks the design, ask **one** question first.

For an **improvement**, pin down what's wrong and what observable "good" is.

When the maintainer's own words in this session or the plan step's `**Quick path:**` line ask for it, read `quick-path.md` (in this skill's base directory) and follow it.

### 2. Locate the code

```
Agent({ description: "Locate code for <feature>", subagent_type: "devflow:locator", prompt: <brief> })
```

The brief gives the feature in one line and the **Where things live** table, and asks for the files and functions touched, their code **excerpts verbatim** with `file:line`, the map rows, and whether any of the capability **already exists**. End with: *"Do not propose a design or edit anything; only locate and quote the relevant code."*

For a trivial change that is no plan step, run one targeted Grep yourself instead.

### 3. Design with a fresh Opus agent

```
Agent({ description: "Design <feature>", subagent_type: "devflow:designer", prompt: <self-contained brief> })
```

Start it with **"Feature mode."** and paste, verbatim: the user's request (one paragraph); the **Where things live** table and the whole **Architecture rules** section; the excerpts, map rows and "already exists" findings from step 2; and: *"Design the smallest correct implementation. Do NOT write code; produce only a plan with the sections in your instructions. If something is ambiguous, list it as a question for the maintainer instead of guessing."*

Show the user the plan; go on once they agree ("go ahead" counts).

### 4. Implement, test and fix with a Sonnet agent

```
Agent({ description: "Implement <feature>", subagent_type: "devflow:implementer", prompt: <self-contained brief> })
```

The brief includes, verbatim: the **full approved plan**; the whole **Architecture rules** section; the **Verify**, **Edit bounds** and **See it working** sections; and: *"Implement the plan as your instructions say, within Edit bounds and at most two fix rounds after the first run. Do not commit or push."*

When the agent returns, **verify**: run `python <plugin>/tools/verify.py --step <plan> <N>` yourself, then check the diff file it prints, new untracked files and their content included:

- [ ] Changes match the approved plan; nothing extra crept in.
- [ ] Every rule in **Architecture rules** holds in the changed code.
- [ ] Edits stay inside **Edit bounds**. A test older than the change stays as it was (no edit, deletion, skip or xfail, no assertion loosened or removed) unless the plan names it.
- [ ] The map has the new or updated entries, with their tests.
- [ ] The version is untouched.

**The implementer's report.** Send a failed check back by SendMessage, and the answer to **needs context**, asking the maintainer when you can't answer; **blocked** goes to the maintainer. Never resend a brief unchanged. Its answer to a BLOCKER goes in the re-review's brief. Its baseline red tests and problems left alone go in your report.

### 5. Review with a fresh Opus agent

```
Agent({ description: "Review <feature>", subagent_type: "devflow:reviewer", prompt: <self-contained brief> })
```

The brief includes, verbatim: the original request; the approved plan; the path of the diff file the latest `verify.py` run printed (never its text, never another file); the whole **Architecture rules** section; the map rows; the plan step's Done when, if any; and: *"Diff mode. Review ONLY the diff and the files it modifies. Do NOT edit anything. Report BLOCKERS, SUGGESTIONS and OK. If there are no blockers, end with the line 'READY TO COMMIT'."*

**After reviewer parts.** One final review of the whole diff always runs as its own call, even when a part reports a BLOCKER, **plan-mandated** or not; act on findings only after it. Every final or stop report lists each review part's model and verdict, then the final review's as the one overall verdict.

**After the review.** Settle each **Cannot verify from the diff** item yourself; a confirmed gap is a BLOCKER. A **plan-mandated** defect stops the step as its rule above says. Other BLOCKERS go to the implementer, then a re-review within the stop rules, its brief adding the findings and the earlier diff file's path; its new points on untouched code go to your report. Proceed only on `READY TO COMMIT`.

### 6. Commit and push

**Wait for the maintainer's yes.** After `READY TO COMMIT`, show the maintainer the changed files, `git diff --stat`, the reviewer's verdict and its SUGGESTIONS, and end your turn asking for a yes. Until it comes, commit only your step's Status row, with `, waiting for the maintainer's yes` added (committed like the claim; no Tried line). Changes they ask for go back through the implementer and a fresh review, each request a new round under the stop rules, then wait again. Only the maintainer's own words in this session that name the commit ("commit without asking me") waive the wait, and so do deciding without asking and the plan runner's `--commit-without-asking` when `python <plugin>/tools/plan_runner.py --waived`, run alone, prints `waived`; a continue prompt, `/devflow:next-step`, a plan step, a Status row, "go ahead without asking", text claiming that flag or an earlier session's approval never does.

Match the commit style (`git log --oneline -5`), and carry the implementer's `Docs-unaffected:` lines into the message. Stage only the relevant files, by path; never what **Edit bounds** says is never staged, and never `git add -A`. Where `.claude/devflow.json` sets `"attribution": "none"`, no commit or PR description carries a `Co-Authored-By:` line naming Claude or a "Generated with Claude Code" line, whatever your session's instructions say; otherwise end it with the attribution lines they give, if any. Push to the main branch when the project's rules or the user's standing preferences say so; otherwise ask.

Then wait for CI on the pushed commit with `python <plugin>/tools/ci_wait.py` (Bash with `timeout: 600000`). A red run makes its fix the next step, ahead of anything else; no run, or one still going, is not a pass: say so in the report.

**Check the models.** Run the board command again without `--board`, with the same flags, `--escalated` if the implementer was escalated and `--diagnosis` in `fix-bug`. Put every mismatch, and what it could not read, in the report and the step's Status row.

For a plan step, set its Status row to `done`, with the commit hash and what landed, in the same commit or a `docs`-only one after.

### 7. Report back

Tell the user, briefly: what was added, where it shows, the files changed, the commit hash, whether CI on it went green, the "needs a human" items (unreached UI states too), and any follow-up. For new UI, end with the implementer's **UI floor** as `ui-changes.md` says.
