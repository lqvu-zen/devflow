# <Project> vX.Y.Z: <one-line theme>

_Created <YYYY-MM-DD> by the project manager from <the brief / the maintainer's decisions>. Replaces <nothing / the earlier plan>. Each code step goes through the devflow agent team via its skill._

## Goals

1. <Goal, in the user's terms.>
2. Ship **X.Y.Z** through the release-candidate phase (with `devflow-release`; without it, by hand as **Release** says).

## Decisions

| # | Question | Default | Why | Confirm? |
|---|---|---|---|---|
| D1 | <open question> | <the default the team uses> | <reason> | <maintainer must confirm / no> |

## Who does what

| Step | Who | How |
|---|---|---|
| 1 <title> | coding session | `/devflow:fix-bug` |
| 2 <title> | coding session | `/devflow:add-feature` |
| 3 Release X.Y.Z | coding session + maintainer | `/devflow-release:release`; the maintainer names the version |

A coding-session row may also name a skill of the project's own as `` `/<name>` ``, when `.claude/skills/<name>/SKILL.md` exists; `/devflow:next-step` runs it as it runs `add-feature`.

## Review Focus

_Optional; leave it out when nothing needs naming. Two to five ways this release could go wrong that a test can catch. A step whose work could cause one names it in its Done when, in its own words, so the reviewer checks it._

- **R1** <what goes wrong, for whom, and where>.

## Steps

### 1 — <Fix #NN: short title>

<What and why. Facts for the team: files, modules, existing helpers, related commits. Not a diagnosis.>

Behaviour map: <IDs and their surfaces>.

**Files:** `<path/to/module>`, `<path/to/its/test>`, possibly `<path/to/a/helper>`.
**Needs** nothing.
**Done when** a regression test reproduces the bug on the old code and passes on the fix; <every surface>; the map entry <ID> names the test.

### 2 — <Feature: short title>

<What and why.>

Behaviour map: <IDs to add or update, and their surfaces>.

**Files:** `<path/to/new/module>` (new), `<path/to/existing/module>`, `docs/BEHAVIOUR.md`, possibly `<path/to/config>`.
**Interfaces:** <optional; the exact names the step uses from other steps and makes for them, as `consumes core.median(items) from step 1; produces --precision N for step 3`>.
**Needs** <step numbers>.
**Escalate:** <only for an area Escalate names>.
**Model:** <optional; one line per role, as `designer: Sonnet, medium; a one-line wording fix`. Any role may move up; only the designer, implementer and tester may move down, and never a fix-bug diagnosis below Opus, medium. Overrides the board and Escalate for this step>.
**Parts:** <optional; one line per call, in order, as `reviewer: Opus, medium; the code and its tests`, for the locator, designer, implementer, reviewer or tester; the floors of the Model line hold; see references/parts.md>.
**Quick path:** <optional, only on the maintainer's words: why the change is docs, wording, comments or config only; add-feature then makes the edit itself and one reviewer checks it, as its quick-path.md says; never with a Gate or Parts line>.
**Size:** <optional, only on the maintainer's words: small, for a change the step's own text settles (its Files line names every file and the test, its Behaviour map line the rows); add-feature then runs no locator or designer and fix-bug no locator, as references/small-step.md says; never with a Gate, Parts, Quick path, Budget, Interfaces or Escalate line, nor in an area Escalate names>.
**Gate:** <only when the maintainer must do or decide something: what they do or decide. When what they approve is the step's own design, add "at the design stop" and a session starts the step and stops there; without those words the step waits until the Gate is cleared. A cleared Gate gets `Cleared YYYY-MM-DD HH:MM: <answer>.` appended; a step stopped there waits for that line, and its design is kept in `<plans folder>/designs/`>.
**Budget:** <only for a step that spends money, such as paid eval runs: `$<amount> for <what it pays for>`. The step waits until the maintainer approves it, which appends `; approved YYYY-MM-DD HH:MM by the maintainer`; "(proposed)", "not approved" or an undated "approved" keeps it waiting>.
**Done when** <what a test proves>; <every surface>; the new map entries with their tests; <for each Review Focus item the step could cause, "a test pins R1: <the failure mode>">.
**Tried:** <optional; written by a coding session that stopped. One clause per approach: what it was and why it failed (output: <path>); a later stop adds to the end>.

### 3 — Release X.Y.Z

**Files:** `.claude-plugin/plugin.json` or the project's version files, `README.md`, possibly the changelog.
**Needs** every step above, plus green CI.
Run `/devflow-release:release`. The maintainer names the version. The release gate passes; `vX.Y.Z-rc1` is published as a pre-release; the tester reports no FAIL; the maintainer ticks the checklist; the same commit is promoted after the release review prints `READY TO PUBLISH`. Without the `devflow-release` plugin, the maintainer releases by hand as **Release** in `.claude/devflow.md` says: this step says how, and its Who does what row reads `maintainer` | `by hand; the maintainer names the version`.
**Done when** vX.Y.Z is published with every artifact in the lineup, and the issues it fixes are closed with a link to the release.

## Order

Bug fixes first: 1. Then 2. Then 3, the release: through the candidate phase with `devflow-release`, else by hand.

## Parallel lanes and merging

_Keep this section only when two tabs will work at once. The project manager keeps it up to date._ When two lanes run at once:

1. One worktree and branch per lane (`lane/a`, `lane/b`), each made from the main branch. Each lane's tab runs in the main checkout, where it claims its step and edits its own Status row as usual; only the agents work in the worktree. In local-only mode a tab may also run inside its worktree, since the store is shared.
2. A lane edits only its own rows of the Status table, and only its own new `docs/BEHAVIOUR.md` entries.
3. To merge, the lane rebases on the main branch, runs every **Verify** command from `.claude/devflow.md`, pushes the branch and waits for green CI. The rebase and Verify run in the lane's worktree.
4. The maintainer approves each merge. Merges are fast-forward only, one lane at a time.
5. After a merge, the other lane rebases before its next step.

Run at most two lanes, and only where the steps' **Files** lines don't overlap: one maintainer reviews every merge.

**A lane's worktree**, done after the claim:

1. **Where you are.** Run `git rev-parse --path-format=absolute --git-dir --git-common-dir`; when its two lines differ, the tab is in a worktree.
   - In local-only mode (a session-start `Store:` line), use that worktree as the lane.
   - In in-repo mode the status file and plans are not there: they are gitignored, or on the lane's branch. Stop, and run the lane's tab from the main checkout, the folder above the common dir.
2. **Make it.** `git check-ignore -q .worktrees/lane-a` must succeed. If it fails, ask the maintainer to add `.worktrees/` to `.gitignore` or to `<common dir>/info/exclude` (only the latter in local-only mode), and wait. Then run `git worktree add .worktrees/lane-a -b lane/a <main branch>`.
3. **A clean baseline.** Run every **Verify** command in the worktree (`cd .worktrees/lane-a && <command>`). If one fails, say so and stop: a lane never starts on red.
4. **The briefs.** Every agent brief gets the worktree's absolute path: every file the agent reads or edits, and every command it runs, is there. `review_diff.py`, Verify, the commit and the push run in the worktree, on the lane's branch.
5. **Remove it** after the lane's last merge: `git worktree remove .worktrees/lane-a`, then `git branch -d lane/a`. Never use `--force` or `-D`. A refusal means the lane holds work that is not merged: say so and leave it.

Lanes: <lane a: steps N, M> and <lane b: steps P, Q>. Shared files that keep them in sequence: <paths, or none>.

## Status

| Step | State |
| --- | --- |
| 1 <title> | — |
| 2 <title> | — |
| 3 Release X.Y.Z | — |
