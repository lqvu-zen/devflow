# devflow: devflow profile

The devflow skills and agents read this file for everything specific to this project. Keep the headings exactly as they are: briefs paste these sections by name. Write each section as rules and facts, not history.

## Project

- **What it is:** a Claude Code plugin, and its own single-plugin marketplace. It ships a working method: skills that send each phase of a feature, bug fix or release to a fresh agent with a pinned model; a project manager that keeps the status file and plans; and hooks and a CI check that turn the process rules into checks. Maintainers of other projects install it from this repository and adopt it with `/devflow:setup`. RYOS keeps its own copies of these skills; devflow is the general version.
- **Repo:** lqvu-zen/devflow (main branch: `develop`, where work lands: every coding session commits and pushes there; release branch: `main`, the GitHub default that users install from, which moves only at a release, by a fast-forward to the `Release X.Y.Z` commit, which then gets the `vX.Y.Z` tag; `main_branch` in `.claude/devflow.json` names `main`, the base the CI check falls back to)
- **Maintainer:** Vu Le-Quang (lqvu-zen), time zone UTC+7. They decide, name versions, and run the manual checks.
- **Languages and stack:** Markdown (skills, agents, templates); Python 3.14 or newer, standard library only (hooks and tools; 3.14 is the floor, CI also tests 3.15, the newest); Node 22+ for `review-ui` only; bash for the hook commands and the eval scaffolds; GitHub Actions on Linux and Windows.

## Where things live

| Concern | File |
|---|---|
| Plugin manifest and version | `.claude-plugin/plugin.json` |
| Marketplace entry | `.claude-plugin/marketplace.json` |
| Workflow skills | `skills/{setup,add-feature,fix-bug,manage-project,next-step}/SKILL.md` |
| UI review plugin `devflow-ui` (standalone, Node) | `plugins/devflow-ui/` (skill in `skills/review-ui/`; its `vendor/` is third-party) |
| Release plugin `devflow-release` (candidate releases; devflow itself ships by hand) | `plugins/devflow-release/` (skill in `skills/release/`, the tester in `agents/tester.md`, the release review the skill pastes into the reviewer's brief in `references/release-review.md`) |
| UI checklists the base passes to its agents (copies; `devflow-ui`'s are the master) | `references/ui/{core,build,motion}.md` |
| Agents, with pinned model and effort | `agents/*.md`; the tester is `devflow-release`'s `agents/tester.md` |
| Hook registration | `hooks/hooks.json` |
| Guard (PreToolUse) | `hooks/guard.py` |
| Session-start summary | `hooks/session_start.py` |
| CI check (version, comments, attribution, anchors, docs) | `tools/devflow_checks.py` |
| Session extract for the process-escape review | `tools/session_extract.py` |
| Files setup copies into a project | `templates/` |
| Unit tests | `tests/test_*.py` |
| Skill evals, fixture and scaffolds | `evals/cases/`, `evals/fixture/` |
| CI workflow | `.github/workflows/test.yml` |
| Changelog | `CHANGELOG.md` |
| Version | `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json` |
| Area docs (read first: the routing table in `CLAUDE.md`, "When to read an area's doc first") | `docs/architecture/` |

## Architecture rules

The invariants that make this project work. Most "looked fine, broke in practice" bugs come from breaking one of them, so each rule says *why*. This is the canonical list: briefs paste it whole.

- **Python is standard library only, with no build step.** The hooks run in other people's projects as `uv run --no-project python …`, with no environment to install into. `review-ui` is the one exception (Node 22+ and a Chrome-family browser) and stays self-contained.
- **Skills never hardcode a project's facts.** They read `.claude/devflow.md` by exact heading and paste sections verbatim into agent briefs. Renaming or removing a heading in `templates/devflow.md` breaks every skill that cites it; adding one is safe. (inferred from CLAUDE.md, please check the "adding is safe" half)
- **A rule the skills share is written in the same words everywhere.** `fix-bug` and `release` reuse the `add-feature` pipeline, so a change to the stop rules, claiming a step, gates, the Files line, CI first or the verbatim-paste requirement is mirrored across `add-feature`, `fix-bug`, `release` and `manage-project` in one change. A rule that drifts in one skill is a rule the agents get two ways.
- **Each agent's model and effort default to its pin in `agents/*.md`; a project sets its own in the `models` board in `.claude/devflow.json`.** Every agent call passes what `tools/model_check.py --board` prints for its role and phase (nothing where the board and the pin agree), so one edit to the board changes every call in that project, and one edit to a pin changes every project that leaves that role on `default`. A step's `**Model:**` line or a design's part goes over the board; the locator, reviewer and planner never go below their pins, nor `fix-bug`'s diagnosis below Opus, medium, whatever the board says.
- **The hooks do nothing without a devflow config, in the repo or in a linked store.** `hooks/hooks.json` gates each command on `.claude/devflow.json` or a store pointer (`devflow-store` in git's common dir), checked with shell builtins only, so installing the plugin for a user account is safe. Keep that gate in every hook added.
- **The guard never lets a call through unchecked.** An exception, a broken config, missing `uv` or a guard that can't start produces an `ask` ("not checked"), never a silent allow. A deny is exit 2 with a reason on stderr; an ask is a JSON `permissionDecision: "ask"` on stdout.
- **Every behaviour change in the guard or the checks has a matching test.** `tests/test_guard.py` runs it against an RYOS-shaped config, a Linux-style project and a minimal config; `tests/test_checks.py` uses real throwaway git repositories.
- **`plugins/devflow-ui/skills/review-ui/vendor/` is third-party code.** Update it only by re-copying from upstream and recording the commit in `plugins/devflow-ui/skills/review-ui/SKILL.md`; never edit it in place.
- **CRLF line endings throughout** (`.gitattributes`, `.editorconfig`, commit `d30f107`).
- **Don't touch the version.** It changes only in a release commit titled `Release X.Y.Z`, never per change, and never with a `-dev` suffix.
- **No code comments** in new or changed code: not in Python (the `comments` CI check enforces it for `hooks/`, `tools/` and `tests/`), not in shell scripts, not in JSON or YAML. Names, structure and tests carry the intent; the why goes in the commit message and the docs.

## Verify

Run from the repo root. All must pass before a change is reviewed.

```bash
python -m unittest discover -s tests
```

When a change edits a skill's `description`, also run that skill's trigger cases (cheap; one run each):

```bash
claude plugin eval . --tag trigger --case "trigger-<skill>-*" --ablation none --runs 1 --trust-plugin --no-publish -j 2
```

Behaviour evals cost money (a full run is about $11 to $14). `python tools/eval_select.py select` lists the behaviour and trigger cases a change can reach, with the commands to run. Evals run from a checkout frozen at one `develop` commit, never from the working folder where coding sessions commit, because a skill edit during a run spoils it. `select`, the eval commands and `python tools/eval_select.py record evals/results/<timestamp>/aggregate-result.json` all run there, and the record commit is cherry-picked onto `develop`. A coding session runs them only from an eval step (an `**Evals:**` line and a `**Budget:**` the maintainer approved), through `/devflow:next-step`, which runs this repo's `/run-evals`; the format is in `README.md` under Skill evals. There is no lint or type check.

## Edit bounds

- **The implementer may edit:** `skills/`, `plugins/` (except `plugins/devflow-ui/skills/review-ui/vendor/` and `plugins/*/.claude-plugin/plugin.json`), `references/`, `agents/`, `hooks/guard.py`, `hooks/session_start.py`, `tools/`, `templates/`, `tests/`, `evals/cases/`, `evals/fixture/`, `evals/depends.json`, `README.md`, the `Unreleased` section of `CHANGELOG.md`, `CLAUDE.md`, `docs/BEHAVIOUR.md`, `docs/behaviour/`, `docs/architecture/`.
- **Only when the plan names them:** `hooks/hooks.json`, `.github/workflows/`, `.gitignore`, `.gitattributes`, `.editorconfig`, `plugins/devflow-ui/skills/review-ui/vendor/` (re-copied from upstream), `.claude/`, a new plugin's `plugins/<name>/.claude-plugin/plugin.json` and its entry in `.claude-plugin/marketplace.json` (both with no `version`).
- **Never edited outside a release commit:** `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json` and `plugins/*/.claude-plugin/plugin.json`, except a new plugin's, above.
- **Never staged:** `evals/results/`, `__pycache__/`, `docs/plans/`, `docs/STATUS.md`, `docs/archive/`, anything under `~/.claude/`.

## Escalate

The implementer runs on the board's `implementer.escalate` model, Opus at medium effort by default, for: the guard (`hooks/guard.py`, `hooks/hooks.json`), the CI check (`tools/devflow_checks.py`), and any change to a rule the skills share (see Architecture rules), because a wrong word there changes what every agent does in every project. A plan step's `**Model:**` line overrides this for that step.

## See it working

How to see a change working, safely:

- **The guard:** build a scratch project from the eval fixture (`cd <scratchpad>/p && bash D:/Projects/devflow/evals/fixture/build.sh`), then feed it calls: `echo '{"tool_name":"Bash","tool_input":{"command":"git reset --hard"}}' | CLAUDE_PROJECT_DIR="<scratchpad>/p" uv run --no-project python hooks/guard.py; echo "exit $?"`. Exit 2 is a deny.
- **The session-start hook:** `CLAUDE_PROJECT_DIR="<scratchpad>/p" uv run --no-project python hooks/session_start.py` on the same scratch project.
- **A skill or agent:** its eval cases (`claude plugin eval . --case "<glob>" …`, see `README.md`), or a session in the scratch project with `claude --plugin-dir D:/Projects/devflow`, which loads this checkout instead of the installed copy.
- **`review-ui`:** run it on a local `.html` file or the eval fixture's page, never on a live site the maintainer didn't name.
- Never against the maintainer's real setup: the installed plugin copies in `~/.claude/plugins`, `~/.claude/settings.json`, `~/.claude/CLAUDE.md`, or the session transcripts in `~/.claude/projects`. Never try a skill on a real project (RYOS or another) to see it work.

## Project skills

The skills each devflow phase runs besides its own: this project's (in `.claude/skills/`, named `<name>`) and installed plugins' (named `<plugin>:<name>`), each by the name the Skill tool takes, with what it is for. Each phase's line is pasted into that phase's brief and the agent runs the skills it names; `none` adds nothing. A skill never overrides the brief, the agent's own instructions or **Edit bounds**.

- **Locate:** none
- **Design:** none
- **Implement:** none
- **Review:** `devflow-ui:review-ui`: only for a change to a page under `evals/fixture/ui/`, run on the local file
- **Test:** none
- **Release:** none

## Release

- **Repo:** `lqvu-zen/devflow`.
- **Version files:** `.claude-plugin/plugin.json` (`"version": "X.Y.Z"`); `.claude-plugin/marketplace.json` (the plugin entry's `"version": "X.Y.Z"`). Both numbers only: devflow has no release candidates (see Standing rules).
- **Build:** none. Users install from `main`, which sits at the latest release.
- **Branches:** the `Release X.Y.Z` commit lands on `develop` like any other. Once the gate is green on it, `main` moves only by a fast-forward to it (`git push origin <release commit>:main`; never a merge or a force), which then gets the `vX.Y.Z` tag, so the tagged commit is the one the gate tested.
- **Gate:** green CI on the release commit on `develop` (Linux and Windows), plus the trigger evals, and the behaviour cases `python tools/eval_select.py select --release` lists (all trigger cases, plus the behaviour cases changed since their last recorded pass in `evals/passes.json`), each with its pass count recorded in `README.md` (run from a checkout frozen at one `develop` commit, see Verify).
- **Stamp:** none. `gh release` writes ask the maintainer.
- **Sign:** none.
- **Artifacts:** none. The GitHub release carries notes only.
- **Notes:** the release's `CHANGELOG.md` section, plus "Updating: `/plugin marketplace update devflow`".
- **After:** start a new `## Unreleased` section in `CHANGELOG.md` on `develop`; check that the README's skill, agent and template lists match the folders.

### Checklist

The maintainer's manual checks for every release:

- [ ] After `/plugin marketplace update devflow`, `/plugin` shows the new version.
- [ ] One real session with the updated plugin in a project that uses it starts cleanly (the session-start summary prints, the guard allows normal work).
- [ ] The docs audit (`docs/PROMPTS.md`, Upkeep) ran since the last release.
- [ ] One local-only session: in a scratch clone of a small repo (with `DEVFLOW_HOME` in a scratch folder), `/devflow:setup` in local-only mode, then a second clone linked by setup and a worktree of the first; session start in all three prints the same `Store:` line and the same next step, and `git status --ignored` in each shows nothing devflow wrote.

## Standing rules

Rules from the decision log that every session keeps (the project manager adds to these):

- Few release plans: the current one and the next at most.
- The version number is the maintainer's.
- **devflow releases without a candidate** (2026-10-28): a `Release X.Y.Z` commit on `develop` that changes both version files, `main` fast-forwarded to it, which then gets the `vX.Y.Z` tag, and a GitHub release with notes, done by hand as the plan's release step. Don't run `/devflow-release:release` here: its runbook always cuts a candidate.
- **Work lands on `develop`; `main` moves only at a release** (2026-11-19): every coding session commits and pushes to `develop`; `main`, what users install, moves only at a release, by a fast-forward to the `Release X.Y.Z` commit, which then gets the `vX.Y.Z` tag; evals run from a checkout frozen at one `develop` commit.
- **The status file, plans and archive stay local** (2026-10-28; the prompt book, `docs/PROMPTS.md`, is committed since 2026-12-05): `docs/STATUS.md`, `docs/plans/` and `docs/archive/` are gitignored. The project manager saves them and commits nothing; coding sessions never stage them.
- Every escaped bug adds its check.
- Coding sessions: one fresh conversation per plan step.
