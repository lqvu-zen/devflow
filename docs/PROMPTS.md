# devflow prompt book

Paste-ready prompts for running devflow with the devflow team. Replace anything in `{braces}`. Kept by the project manager (`/devflow:manage-project`) next to `docs/STATUS.md`; it adds a prompt when a new one proves useful. Committed to the repo; the status file and plans stay local.

**Which tab, which model:**

| Tab | Model and effort | For |
|---|---|---|
| Project manager | Sonnet | `/devflow:manage-project`: status, issues, decisions, plan steps |
| Coding | Sonnet | one plan step per fresh tab; the agents run on the model board (`python tools/model_check.py --board`) |
| Planning | Opus, medium effort | a whole release plan, a big design question |
| Brainstorm | Sonnet | an idea not yet thought through; its three voices run on the board's `brainstorm.voices` entry |

Open a new tab for each session. Switch the model from the model picker under the prompt box.

---

## 1. Starting a session

**Project manager, in Claude Code (once the plugin is installed):**
```
/devflow:manage-project
```

**Project manager, in claude.ai or a Claude Code tab without the plugin:**
```
You're my devflow project manager: not the planner, and you never write code.
You keep docs/STATUS.md (decisions, open items, issues) and add plan steps
to docs/plans/ when I decide something. Read docs/STATUS.md, then check
git log, gh issue list -R lqvu-zen/devflow and the current plan's Status table
for anything newer, and tell me where we are.
```

**Coding: continue the plan** (one fresh tab per step):
```
/devflow:next-step
```

The same in words, for a session where the skill doesn't fire:
```
Read docs/STATUS.md to find the current plan, then continue with its next open step in Order that is not already in progress. If no open step in the current plan can start (each is claimed by another tab, at a Gate that must be met before the step starts, waiting on a human, or needs a step that isn't done), take the next plan's first open step in Order whose Needs are all done and whose Files line overlaps no step in progress, and say which and why. Claim it first, and update the Status table when it's done. Run it with the skill its Who does what row names (/devflow:add-feature or /devflow:fix-bug); never do a step by hand.
```

**Coding: several steps unattended, without my approval** (the plan runner, one fresh headless session per step; this passes `--decide-without-asking`, which includes `--commit-without-asking`: each step commits without stopping for your yes, design choices are made without asking and listed in the run's summary; the runner still stops at a red check, a spent budget, a Gate or foreign changes):
```
/devflow:run-plan Run the plan, all of it, with no step or dollar limit.
Commit without asking me, and decide without asking me.
```

With no limit it runs until the plan has no step it can take or one of the stops above. To cap it, put "the next {N} steps, {amount} dollars max" in place of "all of it, with no step or dollar limit". To approve the design choices yourself but not each commit, drop "and decide without asking me". To approve every commit as well, drop the whole second sentence: the run then ends at the first step's code commit.

**Coding: a second tab beside another** (the session-start hook lists what is in progress):
```
Do step {N} of docs/plans/release-{X.Y.Z}.md. If its Status row says in progress,
stop and tell me. Otherwise claim it first, work and commit only in the files the
step's **Files** line names, and update the Status table when it's done. If the
step needs any other file, stop and tell me before touching it.
```

**Coding: one specific step:**
```
Do step {N} of docs/plans/release-{X.Y.Z}.md. Paste the step and its
"Done when" into every agent brief. Update the Status table when it's done.
```

---

## 2. Planning (project-manager tab, unless marked)

**What should we do this week?**
```
What should we do this week? Check what's open in the current plan, new
GitHub issues and anything waiting on me, and propose an order. Don't start
a new release plan.
```

**An idea not yet thought through** (brainstorm tab):
```
/devflow:brainstorm {the idea, in your words}. Why I want it: {why, if you know}.
```

**A new feature idea:**
```
I want {feature, in a sentence or two}. Is it worth it, and does it belong
in the current release or the next? Give me your recommendation, then add it
as a plan step once I agree.
```

**Check GitHub issues:**
```
Check the GitHub issues opened or updated since the last status update and
triage them into the plans. Ask me before adding anything.
```

**User feedback:**
```
A user said: "{feedback}". What do you think, and what should we change?
Log it in the status file, and draft a short reply I can send.
```

**Log a decision:**
```
Decision: {decision}. Log it, update the plans it affects, and give me the
prompt for the coding session.
```

**Learn from another repo** (coding tab; this repo's own skill; give a dollar cap):
```
/survey {repo or link} [{repo or link} ...]. Cap: {amount} dollars.
Hand the proposals to /devflow:manage-project; plan nothing yourself.
```

**Turn a brief into a plan** (planning tab on Opus at medium effort, or the project manager calling `devflow:planner`):
```
Turn {docs/plans/release-X.Y.Z-brief.md} into docs/plans/release-{X.Y.Z}.md, in
the format of {the latest plan in docs/archive/, or templates/plan.md}. Check every
step against the code and docs/BEHAVIOUR.md, and give each a Files line. Give me
the open questions before writing the file.
```

**The next release after the current one:**
```
{X.Y.Z} has shipped. Close its plan (Status complete, issues closed),
archive it to docs/archive/, and draft the next release from what's
parked, the behaviour map's untested rows and open issues. Ask me what
goes in.
```

---

## 3. Building (coding tab)

**A feature that isn't in a plan yet (small):**
```
/devflow:add-feature {what the user should be able to do}. Read the relevant
docs/BEHAVIOUR.md entries first and check every surface they list. Add or
update the map entry with its test.
```

**A bug report:**
```
/devflow:fix-bug GitHub issue #{N}: {one-line summary}. Reproduce it first.
Check every surface the docs/BEHAVIOUR.md entries list, add the regression
test and the map entry, and reference #{N} in the commit.
```

**Work in an Escalate area:**
```
{Feature or bug prompt from above.} This touches {an area the Escalate section
of .claude/devflow.md names}: escalate the implementer to the board's `implementer.escalate` entry
(Opus at medium effort by default).
```

**An independent review of work that already landed:**
```
Use devflow:reviewer in diff mode to review {commit range, e.g. v0.3.0..develop}
against docs/plans/release-{X.Y.Z}.md and docs/BEHAVIOUR.md. Report
blockers only; fix nothing.
```

**Behaviour map upkeep:**
```
Check docs/BEHAVIOUR.md against the code changed since {commit or tag}: add
missing entries, update the surfaces, and list new "untested" entries.
Don't change code.
```

---

## 4. Evals (coding tab; paid, in WSL)

**Run an eval step** (the step needs an `**Evals:**` line and a `**Budget:**` the maintainer approved; `/devflow:next-step` starts it when the step's Who does what row names `/run-evals`):
```
/run-evals step {N} of docs/plans/release-{X.Y.Z}.md
```

**Try one skill wording against a control** (before a skill change; give a dollar cap):
```
Test this wording for {skill}'s {section} with evals/micro/micro_test.py:
{the wording}. Scenario: {the prompt that showed the failure}. Marker: {what
a good reply contains}. --model {sonnet} --runs {5} --dollars {amount}.
Report the marked count in each arm; change no skill.
```

---

## 5. Releasing (coding tab)

devflow releases without a candidate, by hand, as the plan's release step (Standing rules and **Release** in `.claude/devflow.md`). Don't run `/devflow-release:release` here.

**Do the release step:**
```
/devflow:next-step
```
(or, by its number: "Do step {N} of docs/plans/release-{X.Y.Z}.md, the release: follow
Release in .claude/devflow.md; the version is {X.Y.Z}. Stop before moving main
and before gh release, and ask me.")

**Report a problem you found using a release** (project-manager tab):
```
While using v{X.Y.Z} I found: {what happened, steps}. File it as a GitHub
issue, triage it, and add its line to docs/BEHAVIOUR.md § Escapes through
the fix step.
```

**Something is wrong with a published release:**
```
v{X.Y.Z} has {problem}, affecting {who}. First tell me the options (mark it
pre-release so update checks skip it, or a {X.Y.Z+1} hotfix), and what each
means for people who already updated. Don't touch the release until I
choose.
```

---

## 6. Upkeep (coding tab unless noted)

The UI review prompts need the `devflow-ui` plugin (`/plugin install devflow-ui@devflow`).

**A UI review (web):**
```
/devflow-ui:review-ui Review {page or URL} at phone and desktop width.
Findings first; change nothing until I agree.
```

**A UI review (desktop or mobile app):**
```
/devflow-ui:review-ui Review the {screen or dialog} of the {desktop | mobile}
app, every state at every size the design system names. Take the screenshots the
way See it working says, or use the ones in {folder}. Findings first; change
nothing until I agree.
```

**A UI review (game):**
```
/devflow-ui:review-ui Review the {HUD | menu | settings screen} at {resolutions},
with a controller and at TV distance. Take the screenshots the way See it
working says, or use the ones in {folder}. Findings first; change nothing until
I agree.
```

**Tech debt check-in:**
```
Compare the newest docs/tech-debt-*.md (if there is one) with the code today.
What's fixed, what's new, and the top three worth doing next. Score every
item by priority = (Impact + Risk) × (6 − Effort), each of Impact, Risk and
Effort from 1 to 5, and show the three numbers beside each score. Write it as
a new dated tech-debt doc and mark the old one superseded.
```

**Docs cleanup:**
```
Audit docs/ and the repo root for superseded or finished documents. Propose
remove, archive or keep for each, and fix links in the same commit once I
agree.
```

**Docs audit** (each release, or quarterly):
```
Audit the area docs in docs/architecture/. Run
`uv run --no-project python tools/devflow_checks.py anchors` over every doc.
List the areas added since {date of the last audit} that meet a trigger in
docs/architecture/README.md and have no doc. Spot-check against the code the
three docs whose anchored files changed most (`git log --since={date of the
last audit} --stat -- <the files they anchor>`). Fix what is small, flag the
rest in each doc's "Flagged / unverified" section, and propose a plan step for
anything larger. Change nothing until I agree.
```

**Review recent sessions for process escapes** (project-manager tab; after a release, or every couple of weeks):
```
Review my last {15} sessions for process escapes, as the manage-project skill
describes: extract them to the scratchpad, read them in batches, and report
each broken rule with how often, a short quote and its session id, and a
proposed Harness escapes line. List the rules nobody needed, and the work
done in words that came up twice or more, each with a proposed script. I'll
approve each proposal; change nothing yourself.
```

**Turn the scripts sessions wrote into tools** (project-manager tab; after a few busy days, before a reboot clears the temp folder):
```
Look through the scripts sessions left in their scratchpads under
{C:\Users\Admin\AppData\Local\Temp\claude}: skip package caches, repo copies,
worktrees and other projects' files. Group them by the job they do and list
each job seen twice or more with its scripts, sessions and dates, whether a
tool in tools/ or a skill already covers it, and the script you'd propose,
what it replaces and what would call it. Recommend the ones worth a step.
Once I pick, copy their scripts into docs/plans/script-evidence/<step>/ and
add each as a /devflow:add-feature step; run nothing from them.
```

**Both at once: session review and scratchpad scripts** (project-manager tab; until step 110 of release-0.4.0 lands, after which the plain session review above does both):
```
Review my last {15} sessions for process escapes, as the manage-project skill
describes, and in the same round give one more reader the scripts sessions
left in their scratchpads under {C:\Users\Admin\AppData\Local\Temp\claude}
(skip package caches, repo copies, worktrees and other projects' files):
the job each script does, its session id, and how many times it recurs.
Merge both into one report: each broken rule with how often, a short quote,
its session id and a proposed Harness escapes line; the rules nobody needed;
and one Work done in words list, where a job seen in words and as a script
counts once, with both sources named and a proposed script. Copy the scripts
of each proposal I approve into docs/plans/script-evidence/<step>/. I'll
approve each proposal; change nothing yourself.
```

**Why one session went wrong** (project-manager tab):
```
Diagnose session {session id or "the last one in this folder"}: what went
wrong, where, and which rule or brief would have stopped it. Change nothing.
```

**Dependency updates:**
```
Check for newer versions of {the dependencies, or "all of them"}. Tell me what
changed that matters to devflow and the risk of upgrading. Upgrade only what
I approve, then run every Verify command and the release gate.
```

---

## 7. Housekeeping

**Too much context in a coding tab:** finish the current step, then open a new tab with `/devflow:next-step`.

**A status or plan edit got reverted** (coding tab):
```
The project manager's edit to {file} was reverted. Restore it from {where}.
docs/STATUS.md and docs/plans/ are local and gitignored: never stage,
commit or revert them.
```

**Where did this decision come from?** (project-manager tab):
```
Why did we decide {thing}? Find it in the decision log, and the commit or
plan step that carried it out.
```
