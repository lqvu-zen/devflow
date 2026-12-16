# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

`devflow` is a Claude Code plugin (and its own marketplace, `.claude-plugin/marketplace.json`, listing the base `devflow` (the repo root) and two domain plugins under `plugins/`: `devflow-ui` (`review-ui`) and `devflow-release` (`release` and the `tester` agent)). It ships a working method: skills that orchestrate fresh subagents with pinned models, plus hooks and a CI tool that turn process rules into checks. The Python is standard library only; there is no build step and no dependencies. The one exception is `devflow-ui`'s `review-ui` web path, which ships Node scripts and needs Node 22+ and a Chrome-family browser.

## Commands

```
python -m unittest discover -s tests
python -m unittest tests.test_guard
python -m unittest tests.test_guard.<TestClass>.<test_name>
python hooks/session_start.py --next-step
python tools/devflow_checks.py version|comments|attribution|anchors|docs [--config PATH]
python tools/model_check.py --board
python tools/review_diff.py
python tools/verify.py [--timeout SECONDS] [--step PLAN N]
python tools/scope_check.py [--step PLAN N]
python tools/ci_wait.py [COMMIT] [--timeout SECONDS] [--interval SECONDS]
python tools/brief.py [--section H]... [--step PLAN N] [--files] [--rows IDs] [--skills PHASE]
python tools/plan_lint.py PLAN [N]
python tools/status_since.py
python tools/plan_runner.py
```

Every script in `tools/` but `review_diff.py`, and `evals/micro/micro_test.py`, prints its arguments with `--help`. The hooks run in consumer projects as `uv run --no-project python …`, and so does the CI check.

## Architecture

The plugin is mostly prompts and config; the only real code is the Python in `hooks/`, `tools/` and `evals/micro/`. What each script does, flag by flag, is in its `--help`, its tests and, for a routed path, its area doc (the table at the end); this section keeps what crosses files.

- **Skills** (`skills/*/SKILL.md`): `setup`, `add-feature`, `fix-bug`, `manage-project`, `next-step`, `run-plan`, `brainstorm`; the domain plugins add `release` (`plugins/devflow-release/skills/release/`) and `review-ui` (`plugins/devflow-ui/skills/review-ui/`). This repo's own `run-evals` and `survey` (`.claude/skills/`) are never shipped. The orchestrating session runs a skill and delegates every phase to an agent, except on `add-feature`'s quick path and a small step's locate (and add-feature's design) phase; `next-step` (runs `hooks/session_start.py --next-step` and hands the step to `add-feature` or `fix-bug`, which claim it), `run-plan` (starts `tools/plan_runner.py` in the background and pastes its summary) and `review-ui` delegate to none; `brainstorm` delegates only to three `general-purpose` voices. A skill's rarely-read parts sit beside it (`setup`'s `switch-off.md` and `local-only.md`, `manage-project`'s `readers.md` and `sessions.md`, `add-feature`'s `ui-changes.md` and `quick-path.md`, `fix-bug`'s `ui-bugs.md`) or, shared, in `references/` (`parts.md`, `models.md`, `red-ci.md`); its `SKILL.md` keeps a line saying when to read each, and only `SKILL.md` counts toward the 19,000-character cap.
- **Shared rules are mirrored.** `fix-bug` and `release` reuse the `add-feature` pipeline, so a change to a rule they share (stop rules, claiming a plan step, gates, the briefs' verbatim-paste requirement, the model and board rules, the attribution rule) is made in every skill that states it, `manage-project` included, in the same words. `tests/test_skills.py` compares most of them: grep it for the phrase before rewording one.
- **Base and domain plugins.** `.claude-plugin/marketplace.json` lists the base (the repo root), `devflow-ui` and `devflow-release` (under `plugins/`). A domain plugin ships no hooks; its skills run the base's tools from the path on session start's `devflow base:` line, or `$DEVFLOW_ROOT` in Bash, and call the base's agents by name. No base runtime file names a path under `plugins/`. Its agents are called by full name (`devflow-release:tester`), and `tools/model_check.py` reads their pins through `--extra-agents`. `review-ui` is standalone: it delegates to no agent, works without a profile, and its `vendor/` is third-party code, updated only by re-copying from upstream. A part moved out of the base is named only by its new name (`tests/test_plugins.py`).
- **Agents** (`agents/*.md`): `locator`, `designer`, `reviewer`, `planner`, `implementer`; `devflow-release` adds `tester`. The model and effort in each agent's front matter are its defaults; a project sets its own in the `models` board of `.claude/devflow.json`, and every agent call passes what `tools/model_check.py --board` prints for its role, never a literal. Phases, floors, Model lines and parts: `docs/architecture/model-board.md`. No default devflow picks is above Opus, medium.
- **Project profile contract**: skills never hardcode project facts. They read `.claude/devflow.md` in the consumer project by exact heading (Project, Where things live, Architecture rules, Verify, Edit bounds, Escalate, See it working, Project skills, Design system, Release, Try it, Standing rules) and paste sections verbatim into agent briefs. Renaming a heading in `templates/devflow.md` breaks every skill that cites it.
- **Config contract**: `.claude/devflow.json` in the consumer project configures the guard, the CI checks and the `models` board (schema example in `templates/devflow.json`). Without a devflow config the hooks are no-ops: `hooks/hooks.json` gates each command, with shell builtins only, on that file or a store pointer in git's common dir, and a linked clone reads its config, profile, status file and plans from that store (`docs/architecture/store.md`). `setup` writes the store, its manifest and the pointer, links another clone by root commit and moves a project between modes (`skills/setup/local-only.md`).
- **Hooks.** `hooks/guard.py` (PreToolUse on the shell and file tools and context-mode's `mcp__*__ctx_*` tools) returns allow, ask or deny: it denies writes to the project's real data, anything naming secrets, maintainer-only scripts, starting the app against real data, git operations that would discard status and plan edits, and, where `guard.release_stamp` is set, publishing without the release gate's stamp, and, in a linked project, a `git push` whose commits fail `tools/devflow_checks.py` (`version`, `comments`, `docs`, run with the store's config); it asks before `gh release` writes and forced pushes, and turns any failure into an ask. `hooks/session_start.py` prints the session summary and, with `--next-step`, the step to run. `hooks/devflow_store.py` finds a linked store for both.
- **Tools.**
  - `tools/devflow_checks.py`: the CI checks.
  - `tools/model_check.py`: prints the model board, and checks the model each agent call of a session ran on against it.
  - `tools/plan_runner.py`: runs the plan's steps on `develop`, one fresh headless session each, until a stop.
  - `tools/review_diff.py`: writes the change against HEAD, new files included and secrets left out, to a file under the git dir for the reviewer's brief (`add-feature` and `fix-bug` step 4).
  - `tools/verify.py`: runs the first code block of the profile's **Verify** and `review_diff.py`, and prints each command's counts and the diff file's path, and with `--step` the `scope_check.py` lines (`add-feature` and `fix-bug` step 4).
  - `tools/scope_check.py`: lists each changed file outside the step's Files line or **Edit bounds**, each version file touched and each older Python test removed, renamed, skipped, edited or with an assertion removed; prints nothing when in scope (step 4, the reviewer).
  - `tools/ci_wait.py`: waits for the CI runs on a commit and prints each run's conclusion; no run or one still going is not a pass (step 6, CI first, `release`, `red-ci.md`).
  - `tools/brief.py`: prints profile sections, a plan step, its Files line, map rows and a phase's skills line byte for byte, for agent briefs.
  - `tools/plan_lint.py`: lints a plan or one step as `--next-step` reads it: numbers, rows, Order, Files, Done when, Needs, Size (`manage-project` after every plan edit, its cold read, the planner).
  - `tools/status_since.py`: what changed since the status file's Last updated: commits, issues, latest release, plan rows, overdue Review by (`manage-project` session start).
  - `tools/mutate.py`: runs a test command once per mutation (old text to new text in one file) in a throwaway worktree holding the session's changes, and prints red (caught) or green (survived) for each (the implementer's `Fails if:` proof).
  - `tools/line_endings.py`: gives the changed and new files (`git status`) the line endings `.gitattributes` or `.editorconfig` sets for each path, and prints each file it changed (the implementer runs it before each verify run).
  - `tools/session_extract.py`: shrinks recent sessions to text for `manage-project`'s process-escape review.
  - `tools/eval_select.py`, `tools/eval_cost.py`, `tools/eval_summary.py`, `evals/micro/micro_test.py`: pick, run within a budget and record the eval cases a change reaches, split a run's cost by agent, print a run's table, and run one wording against a control (README, Skill evals).
- **`templates/`**: files `/devflow:setup` copies into a consumer project (profile, config, behaviour map, status file, plan, CI workflow, `CLAUDE.md` section, settings).

## Testing notes

Standard-library `unittest`; most modules load the script they test by file path. `tests/test_checks.py`, `tests/test_plan_runner.py` and `tests/test_review_diff.py` build real throwaway git repositories, and the plan runner and micro-test tests drive a fake `claude`. `tests/test_skills.py` and `tests/test_plugins.py` lint the prose of the skills, agents, templates, README and this file (sizes, front matter, the profile headings skills cite, rules that must be the same words in several files, no default above Opus, medium, moved names, the reference files a skill names (each exists and is read from a line saying when), the README's lists), so a rewording can fail them: run the whole suite. `TestClaudeMdSize` fails this file above 14,000 bytes; make room by moving detail to an area doc or dropping what the code or a test already says. Behaviour changes in the guard or checks need a matching test.

## Conventions

- Hook and tool Python files carry no comments; keep it that way (the CI comment check enforces this in consumer projects, and RYOS-derived code follows the same rule).
- The plugin version lives in `.claude-plugin/plugin.json` and is bumped only in a release commit.
- Before changing a skill's wording or adding an eval case, follow `README.md`, Skill evals, "How to change a skill".
- RYOS keeps its own copies of these skills, agents and hooks (`add-ryos-feature`, `ryos-*`); devflow is the generalized version with project specifics moved into the profile.

## How work is done here (devflow)

This project uses the devflow plugin. Its profile is `.claude/devflow.md` (architecture rules, verify commands, edit bounds, release); its guard config is `.claude/devflow.json`.

- New capability or improvement: `/devflow:add-feature`. Bug or red CI: `/devflow:fix-bug`. Shipping: by hand, as the plan's release step, with no candidate (Standing rules in the profile); not `/devflow-release:release`. Status, issues, plans and decisions: `/devflow:manage-project`. Continue the plan: `/devflow:next-step`. An idea not yet thought through: `/devflow:brainstorm`.
- What must keep working, on every surface, with the test guarding each: `docs/BEHAVIOUR.md`, or the area files under `docs/behaviour/` its **Areas** table names. Read an area's rows before changing it; a fix updates its entry and test, a new behaviour adds one.
- Project status: `docs/STATUS.md`, kept by the project manager. Plans: `docs/plans/`, one fresh coding session per step; claim the step first. Both are local and gitignored, as is `docs/archive/`.
- Learning from another repo: this repo's `/survey`.
- The version changes only in a `Release X.Y.Z` commit.
- **Branches.** Work lands on `develop`; `main` (what users install) moves only at a release, by a fast-forward to the `Release X.Y.Z` commit, which then gets the `vX.Y.Z` tag. Evals run from a checkout frozen at one `develop` commit, never from the working folder.
- **The escape rule.** Every bug found after a release gets one line in `docs/BEHAVIOUR.md` § Escapes, and its fix adds the check that would have caught it.

### When to read an area's doc first

`docs/architecture/` holds one doc per area; its `README.md` has the writing rules. Read an area's doc before a change to its paths or topics when the change spans layers, adds one more instance of a pattern, or reaches a mechanism one or two greps won't find. Read only the sections you need (Flow, Invariants, Recipe, Gotchas). Skip it for a lookup or a one-file fix. A change to a row's paths updates its doc in the same commit, or the commit message carries `Docs-unaffected: <doc>.md - <why>`.

| Paths | Topics | Doc |
|---|---|---|
| `hooks/guard.py` | how the guard splits and judges a shell command; adding a wrapper or a rule | `docs/architecture/guard-parsing.md` |
| `hooks/devflow_store.py`, `hooks/hooks.json` | finding the config in the repo or a linked store; the hooks' shell gate; adding a hook | `docs/architecture/store.md` |
| `tools/model_check.py` | pins, the `models` board, Model lines, parts and floors; adding a role or phase | `docs/architecture/model-board.md` |
| `hooks/session_start.py`, `tools/plan_runner.py`, `templates/plan.md` | reading a plan, choosing the next step, the plan runner's stops | `docs/architecture/next-step.md` |
| `tools/devflow_checks.py`, `templates/ci-devflow.yml` | the CI checks; adding a check | `docs/architecture/checks.md` |
