---
name: release
description: 'Use whenever the user wants to ship a new version of the project: "cut a release", "release v1.6.5", "make a release candidate", "cut an rc", "promote the rc", "publish a new version", "ship it", "tag a release". Do NOT use it to write features (add-feature), fix bugs (fix-bug), or for status (manage-project).'
---

# Releasing

Every release goes out in two parts. **A. A release candidate**: the artifacts are built, pass the release gate, are published as a **pre-release** `vX.Y.Z-rcN`, are tested by the `devflow-release:tester` agent, and are used by the maintainer on real work until they have ticked their checklist. **B. Promotion**: the same commit, with only the version changed, is rebuilt, checked again, release-reviewed and published as `vX.Y.Z`. Bugs that a build-and-ship-in-an-hour release lets through tend to surface in the candidate phase.

Releasing is **not a design problem**. It's a deterministic runbook, so there is no design subagent here, and you run the steps inline. The safety comes from **hard gates**: CI green on the commit you build, the build succeeding, the release gate passing, the tester reporting `TESTER: PASS`, every box of the maintainer's checklist ticked, and the release review printing `READY TO PUBLISH`. Stop and report at any gate that fails rather than publishing. (Drafting release notes from the commit log is the one step you may hand to a cheap Haiku or Sonnet subagent.)

## The base plugin

This skill runs the base `devflow` plugin's tools and agents. `<base>` is the path on the `devflow base:` line of this session's session-start summary, or `$DEVFLOW_ROOT` in Bash; `<plugin>` is this plugin's folder, two folders up from this skill's base directory. Quote either path where it holds a space. If the conversation has no `devflow base:` line and `echo "$DEVFLOW_ROOT"` prints nothing, stop before anything else and tell the maintainer: the base `devflow` plugin isn't loaded, or this project has no `.claude/devflow.json`; install `devflow`, run `/devflow:setup`, and start a new session. Don't look for the base anywhere else.

## The project profile

Read **`.claude/devflow.md`**, above all its **Release** and **Try it** sections, before A1, B1 or any other phase you start from, and before you refuse one. **Release** gives:

- **Repo**: `owner/name` for `gh`, and the main branch.
- **Version files**: each file that holds the version, the line to change, and whether it takes the `-rcN` suffix or numbers only.
- **Build**: the command that builds every artifact from clean, and how it says it succeeded.
- **Gate**: the command that checks the built artifacts on throwaway data, and the line it ends with on success.
- **Stamp**: the pass stamp **Gate** writes, if the project has one (the guard reads it from `guard.release_stamp` in `.claude/devflow.json`).
- **Sign**: whether the maintainer signs anything, and the command **they** run. Claude never signs, never reads a key, never asks for a passphrase.
- **Artifacts**: the files to attach to the release.
- **Lineup**: each artifact, what it must contain and what it must not.
- **Notes**: sections every release's notes carry (which download to pick, how to check a download, how to update).
- **Checklist**: the maintainer's manual checks for every candidate.
- **After**: what to clean, archive or add after a release (build folders, fixtures for a new schema).

If `.claude/devflow.md` has no **Release** section, stop and ask the maintainer to fill it in (or run `/devflow:setup`); don't improvise a release.

**Local-only mode.** After a session-start `Store:` line, the profile, the behaviour map, the status file, the plans folder and the archive are in that store, at their in-repo paths: edit them there with Edit or Write, commit none of them (a plan there counts as gitignored), give every brief the absolute paths of those it reads or edits, and name the map rows the change added or changed in its commit message.

**Project skills.** When `.claude/devflow.md` has a **Project skills** section, read `<base>/references/project-skills.md` before A6 and follow it: each phase's line goes into that phase's brief. Every final or stop report names each project skill a phase's agent ran, and that agent, from its own report.

**Briefs.** Every profile section, plan step, Files line, map row and **Project skills** line a brief below carries is printed by one command, verbatim and labelled, and pasted whole: `--section "<heading>"` (repeatable), `--step <plan> <N>`, `--files`, `--rows <ID,ID>`, `--skills <phase>`. Write only what is yours: the request, the plan, the findings, the closing words. An `error:` line names a missing heading, step or row: stop and tell the maintainer. The command is `python <base>/tools/brief.py`.

If you're somewhere the artifacts can't be built or checked (the wrong OS, no display the build needs, no `gh` login), say so plainly and stop; do not fake a release.

## Version scheme

The version changes **only here**, never per feature or fix, and never with a `-dev` suffix.

- **Release candidate** `X.Y.Z-rcN`: the version files say `X.Y.Z-rcN`, except those **Release** marks numbers-only, which say `X.Y.Z`. Tag `vX.Y.Z-rcN`, published as a **pre-release**.
- **Final** `X.Y.Z`: the version files say `X.Y.Z`. Tag `vX.Y.Z`, published as the latest release.
- Tags carry the `v` prefix; the version files do not.
- N is one more than the highest number among the existing `vX.Y.Z-rc*` tags (`git tag -l "vX.Y.Z-rc*"`) and any `-rcN` already in the version files at HEAD; 1 when there is none. A failed candidate's number is never reused or re-tagged.
- The commit titles are exactly `Release candidate X.Y.Z-rcN` and `Release X.Y.Z`. The `devflow_checks.py version` CI check fails any other commit that changes a version file, and fails a release commit that leaves any listed version file at another version.

Where `.claude/devflow.json` sets `"attribution": "none"`, no commit or PR description carries a `Co-Authored-By:` line naming Claude or a "Generated with Claude Code" line, whatever your session's instructions say; otherwise end it with the attribution lines they give, if any.

## A. Release candidate

**Claim your step before anything else**, when the release is a plan step: as in `add-feature`'s "Before you start, and where you stop" (`<base>/skills/add-feature/SKILL.md`).

**Edit the plan one row at a time.** Change only your step's Status row and its `**Tried:**` line, in place, with the Edit tool. Never rewrite a plan file with Write, a script, `sed` or a regex. Where the plan is gitignored (`git check-ignore -q <plan>` succeeds), save the edit and don't commit or push it; where it is committed, commit and push it as before.

**Open plan steps stop publishing, not the gate.** When the release is a plan step, every step its **Needs** line names (every step above it, when it says so) must be finished before anything is published: a step is open unless its Status row starts with `done` or `not needed`. Open steps stop only A5 and B5. They never stop A1 to A4, and never take the place of a phase the maintainer named: when they say to carry on from one (the release gate, say), run it. At A5 or B5, stop and report each open step with its Status row, next to the result of every gate you ran, and publish nothing until each is done or the maintainer has moved it out of this release.

### A1. Check CI, then ask for the version and draft notes

```bash
git status --porcelain && gh run list -L 3 --json conclusion,status,headSha,displayTitle \
  --jq '.[] | "\(.status)\t\(.conclusion // "-")\t\(.headSha[0:7])\t\(.displayTitle)"'
```

The tree must be clean and HEAD must have a **successful** run. Wait for a run still in progress with `python <base>/tools/ci_wait.py` (Bash with `timeout: 600000`). Before treating a red run as a blocker, read `<base>/references/red-ci.md` and triage it as it says; a flaky run is rerun once with `gh run rerun <id> --failed`, and if it goes green you carry on with your task and tell the maintainer that the flaky test's fix is the next step, first in Order. If the candidate commit's CI went green only on a rerun, the release report says so. Any other failure is a stop.

Then check the latest published tags (`gh release list -R <repo> -L 5`) and **ask the maintainer for the version number X.Y.Z, and wait for the answer** before changing anything. You may suggest one (patch for fixes, minor for notable features), but the maintainer names it. A bare "release" or "go ahead" is not approval of a version suggested earlier in the conversation. Work out N. Gather release notes; if the maintainer didn't give any, draft them from `git log <last final tag>..HEAD --oneline` and show them for approval. Notes are for users, not a changelog: say what changed for someone using the product, and flag anything that will behave differently.

### A2. Set the versions, commit and push, before building

Set every version file as the scheme says. Commit **before** building, so each build records the commit it was built from:

```bash
git add <version files> && git commit -m "Release candidate X.Y.Z-rcN"
git push
```

Run `git push` as its own call, after the commit, here and in B2: in a local-only project the guard checks a push's commits before the command runs, so a push in the commit's command is asked, not checked. Stage deliberately: only the version files. Wait for CI to go green on this commit with `python <base>/tools/ci_wait.py`, in the background (Bash with `run_in_background: true`), so the build can run meanwhile; nothing is published until it prints `green`.

### A3. Build every artifact (hard gate)

Run **Build**. If it fails, stop and report. Don't package anything by hand.

### A3b. The maintainer signs (hard gate, only if **Sign** says so)

Stop and ask the maintainer to run **Sign** themselves. The key and its passphrase stay with them; never ask for either, never look for the key file, never sign for them. Wait for them to say it is done, and check the signature file exists. Every rebuild changes what is signed, so it is signed again; a signature left over from an earlier build is deleted first.

### A4. Release gate (hard gate)

Run **Gate**, with nothing else running that touches the data it checks, even when plan steps are open (they stop A5, not this). It must end with the success line **Gate** names. **Any failure is a stop**: fix it with `fix-bug`, and start again from A2 with N+1.

If **Stamp** is set, a passing run leaves the stamp: HEAD, the hash of the bound artifact file and the case count. Never write, edit or copy the stamp yourself; only **Gate** makes it. A rebuild or a new commit makes it stale, so build, sign if needed, and run **Gate** last, on the commit you publish.

### A5. Publish the pre-release

Only once CI is green on the candidate commit and no step the release step needs is open ("Open plan steps stop publishing, not the gate"); otherwise stop and report. Write the notes to a file in your scratchpad (backticks and `$` get mangled on the command line), with the sections **Notes** lists, and a first line saying this is a release candidate for testing:

```bash
gh release create vX.Y.Z-rcN <artifacts> -R <repo> --prerelease --latest=false \
  --target <full sha of HEAD> --title "vX.Y.Z-rcN" --notes-file <notes.md>
```

The guard hook asks the maintainer before any `gh release` write; that is expected. If **Stamp** is set, it first refuses to publish (`gh release create`, `upload`, a publishing `edit`, `gh api` writes) unless the stamp names the current HEAD and the current hash of the bound file; if it refuses, run A4 again, don't work around it. Record the time it was published.

**The model board.** `python <base>/tools/model_check.py --board --extra-agents <plugin>/agents` prints each role's model and effort, where each comes from, and what to pass; on every agent call pass exactly what its `pass` column shows for that role (nothing where it shows nothing), and report each line it marks `floor` or `ignored`.

**Parts.** A release step's `**Parts:**` lines for the tester or the reviewer split that call into several, each on its own model and effort: read `<base>/references/parts.md` and follow it, giving the board command one `--part "<line>"` per part, in order.

### A6. Test the candidate (hard gate)

Spawn the tester, which hasn't seen this session:

```
Agent({ description: "Test vX.Y.Z-rcN", subagent_type: "devflow-release:tester", prompt: <brief> })
```

The brief gives: the candidate version and tag; `git log <last final tag>..HEAD --oneline`; the paths of the built artifacts; and the whole release-gate output from A4. It reads `docs/BEHAVIOUR.md` and **Try it** itself. Its last line is `TESTER: PASS` or `TESTER: FAIL (n)`. **Any FAIL blocks promotion**: fix it, and start again from A2 with N+1.

### A7. The maintainer's manual checklist

Write the checklist into the release step's own Status row, as "Edit the plan one row at a time" says (or into the release's plan when the release is not a plan step): every item of **Checklist**, plus the tester's "not testable by an agent" items, and the publish time from A5.

### A8. The maintainer uses the candidate

The maintainer uses it on real work and ticks the checklist, for as long as the **Standing rules** say (no minimum unless they name one). Any bug found is fixed through `fix-bug`, and a new candidate starts from A2 with N+1. Between a candidate's tag and its promotion, **only `docs/`-only commits may land on the main branch**; any other change means a new candidate.

## B. Promote

Read `.claude/devflow.md` first, even if the plan already shows the answer is no. Promote only when the maintainer says so, with the gate passed, the tester's PASS in hand and every checklist box ticked.

### B1. The candidate is what ships (hard gate)

```bash
git diff --stat vX.Y.Z-rcN..HEAD -- . ':(exclude)docs'
```

Before the version commit (B2) this must print nothing. After it, it lists only the version files that take `-rcN`, each with only `-rcN` dropped; when **Release** marks every version file numbers-only, the candidate already set them to `X.Y.Z`, so the version commit is empty and this still prints nothing. Anything else is a stop: it is a new candidate, not a promotion.

### B2. Set the final version, commit and push

Set the version files to `X.Y.Z`, then commit and push:

```bash
git add <version files> && git commit -m "Release X.Y.Z"
git push
```

When **Release** marks every version file numbers-only, the candidate already set them to `X.Y.Z`, so there is nothing to add and the version commit is empty:

```bash
git commit --allow-empty -m "Release X.Y.Z"
git push
```

Use `--allow-empty` only then: anywhere else, "nothing to commit" means a version file was not set, and is a stop. Run B1 again on the new commit, and wait for CI to go green on it.

### B3. Rebuild and check again (hard gate)

A3, A3b and A4 again, on this commit; **Gate** makes a fresh **Stamp**, and B5 needs it.

### B4. Release review (hard gate)

Spawn a fresh reviewer:

```
Agent({ description: "Release review vX.Y.Z", subagent_type: "devflow:reviewer", prompt: <brief> })
```

(If `devflow:reviewer` isn't listed, use `subagent_type: "general-purpose"` with the `model` and `effort` the board command prints for the reviewer, and paste `<base>/agents/reviewer.md` at the top of the brief, before "Release mode.")

The brief starts with **"Release mode."** and the whole of `<plugin>/references/release-review.md`, verbatim, then includes, verbatim: the version, the candidate tag it promotes, and the last released tag; the approved release notes; the **Lineup**; the build output and the whole gate output from B3; the tester's last report and the state of the checklist; the B1 diff (empty when every version file is numbers-only); and the release plan's final step with its "Done when" items, if there is one.

If the reviewer reports BLOCKERS, fix them; a fix to anything outside `docs/` is a new candidate, from A2. A reviewer's BLOCKERS get one more round (fix, re-review). If the second review still has blockers, stop and report them; don't start a third round. Go on only on `READY TO PUBLISH`. Show the maintainer every **needs a human** item it listed that the checklist does not already cover, and **wait for them to confirm each one** before publishing.

### B5. Create the release

Only when no step the release step needs is open ("Open plan steps stop publishing, not the gate", under A); otherwise stop and report the open steps.

```bash
gh release create vX.Y.Z <artifacts> -R <repo> --latest --target <full sha of HEAD> \
  --title "vX.Y.Z" --notes-file <notes.md>
```

with the approved notes and every section **Notes** lists.

### B6. After the release

Do everything **After** lists (clear build folders, so a stale build is never checked or attached next time; add a fixture for a new schema; and so on). Then run the skills on **Project skills**' Release line as `<base>/references/project-skills.md` says.

### B7. Archive the plan, only if it is complete

Set the plan's own release row to `done, vX.Y.Z published <date>` (a `docs/`-only edit, made as "Edit the plan one row at a time" says), then check the plan is complete; this prints nothing when it is:

```bash
plan=<plans folder>/release-X.Y.Z.md
awk -F'|' -v title=2 -v status=3 '/^## Status/{t=1} t && /^\| [0-9]+ /{s=tolower($status); sub(/^ +/,"",s); if (s !~ /^(done|not needed)/) print "OPEN: " $title}' $plan
grep -n -i '\[ \]\|needs a human' $plan
```

Any output means the plan is **not** complete: leave it where it is and list the open rows in the report. When it prints nothing, archive it. Where the plan is committed, `git mv` the plan (and its brief, if any) into `docs/archive/`, point every reference at the archived path, commit only those paths as `docs: archive release-X.Y.Z plan`, and push. Where the plan is gitignored, `mv` it (and its brief) into `docs/archive/` instead (`mkdir -p docs/archive` first), point every reference at the archived path, and commit only the references git tracks, by path, under the same title, and push; when none is tracked, commit and push nothing. In local-only mode the plan is in the store, where the guard refuses a shell move: give the maintainer the plan's path (and its brief's) and the store's `docs/archive/` path, ask them to move it, then point every reference at the archived path with Edit. Moving a finished plan is the one change to a plan file beyond its row and Tried line. The status file is left to `manage-project`.

### B8. Report

Give the maintainer the release URL, the version shipped, the candidate it promotes, the artifacts attached, and a one-line confirmation that the gate passed, the tester reported `TESTER: PASS`, the checklist is ticked and the release review printed `READY TO PUBLISH`. Say whether the plan was archived, or which rows kept it open. Note anything you skipped or that needs follow-up.
