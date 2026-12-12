# devflow behaviour map

`CLAUDE.md` and `.claude/devflow.md` say how devflow is built. This map says **what must keep working, and everywhere it shows up.** Most behaviours appear in several places at once. A change that reaches one place breaks the others unseen.

Each entry is one line the user would recognise, **every surface** it appears on, and the test that guards it, or **untested**.

## How to use it

- **Before you change an area, read its entries.** Check each surface listed, not only the one you are working on.
- **A fix adds or updates its entry and its test.** Put the issue number in the behaviour text, e.g. "(#27)".
- **A feature adds its entries** in the same change, with the surfaces it reaches.
- **Test names are exact.** Format: `<test file>::<Class>::<test>`. A bare class name means every test in that class applies. `eval::<folder>/<case>` is a case under `evals/cases/`, run with `claude plugin eval`, not in CI.
- **A check usually covers one surface.** Where a test covers only some of the surfaces, the Guarded-by cell says which, e.g. "(Bash only)". The surfaces it does not name are unguarded, and the last section lists them.
- **Rows live in the area files.** The **Areas** table names each area's file under `docs/behaviour/` and the row IDs it holds: read this index, then only the files you need. A new row goes in its area's file, and its ID in that file's Rows cell.

## Surfaces

| Code | Surface |
| --- | --- |
| **SH** | the shell tools (Bash, PowerShell, with cmd forms inside them) |
| **FT** | the file tools (Write, Edit, MultiEdit, NotebookEdit, Read, Grep, Glob) |
| **SS** | the session-start summary |
| **CI** | `tools/devflow_checks.py` in a project's CI |
| **SK** | a skill run in a session (`/devflow:*`) |
| **TP** | the templates `/devflow:setup` copies into a project |
| **TL** | the tools a person or skill runs (`tools/model_check.py --board`) |
| **PL** | a plugin installed or updated from a marketplace (`.claude-plugin/marketplace.json`, `plugins/<name>/.claude-plugin/plugin.json`) |
| **MC** | MCP tools that run commands or read files (context-mode's `ctx_execute`, `ctx_batch`, `ctx_index`) |
| **EV** | the eval tools (`tools/eval_select.py`, `tools/eval_cost.py`, `tools/model_check.py`, `evals/micro/micro_test.py`, `evals/depends.json`, `evals/passes.json`) |

## Areas

| Area | File | Rows |
| --- | --- | --- |
| Guard | `docs/behaviour/guard.md` | GD-01 to GD-19 |
| Session start | `docs/behaviour/session-start.md` | SS-01 to SS-12 |
| CI check | `docs/behaviour/ci-check.md` | CK-01 to CK-10 |
| Process-escape review | `docs/behaviour/process-escape-review.md` | PE-01 to PE-05 |
| Workflow skills: the pipeline | `docs/behaviour/workflow-pipeline.md` | WF-01 to WF-08, WF-11, WF-20, WF-26, WF-37, WF-40 to WF-45, WF-47, WF-52 to WF-54, WF-57 to WF-59 |
| Workflow skills: models, the board and parts | `docs/behaviour/workflow-models.md` | WF-15 to WF-19, WF-23 |
| Workflow skills: running the plan | `docs/behaviour/workflow-plan-runs.md` | WF-22, WF-27, WF-29, WF-32, WF-39, WF-56 |
| Workflow skills: the project manager | `docs/behaviour/workflow-manage-project.md` | WF-09, WF-21, WF-24 to WF-25, WF-46, WF-51, WF-55 |
| Workflow skills: skill files and plugins | `docs/behaviour/workflow-skill-files.md` | WF-10, WF-12 to WF-14, WF-28, WF-30 to WF-31, WF-33 to WF-36, WF-38, WF-48 to WF-50 |
| Setup and templates | `docs/behaviour/setup-and-templates.md` | TP-01 to TP-17 |
| UI review | `docs/behaviour/ui-review.md` | UI-01 to UI-08 |
| Evals | `docs/behaviour/evals.md` | EV-01 to EV-10 |

## Escapes

Every bug found after a release gets one line here, in the fix's commit, and that commit adds the check named: "#NN (vX.Y.Z): should have been caught by <check>; added <test / map entry / release-gate case>".

- dc45cfd (v0.2.0): `.claude-plugin/marketplace.json` was left at 0.1.0; should have been caught by CK-01 (`tools/devflow_checks.py version`); added the release cases in `tests/test_checks.py::TestVersionCheck` (a version file left behind, no version change, a missing file, a pattern that doesn't match).
- 7de4103 (v0.2.1): a git failure reading a version file was reported as "has no <path>", and one reading a changed Python file was skipped, because `_show` treated every git error as a missing path; should have been caught by CK-01 and CK-02 (`tools/devflow_checks.py`); added `tests/test_checks.py::TestVersionCheck::test_a_git_failure_is_reported_with_its_cause` and `tests/test_checks.py::TestCommentCheck::test_a_git_failure_is_reported_not_skipped`.
- dc45cfd (v0.2.0): `release` B2 ran `git add <version files> && git commit -m "Release X.Y.Z"` in a project whose version files are all numbers-only, where the candidate had already set them to X.Y.Z, so it failed with "nothing to commit", and B1 and the reviewer's release-mode item 8 rejected the empty promotion diff (still in v0.2.1 and v0.2.2); should have been caught by WF-08, whose release evals stopped before promotion; added `eval::release/promotes-numbers-only`.
- b10ec79 (v0.1.0, still in v0.2.2): `release` B7's open-steps check used awk `$2` and `$3`, which Claude Code can replace with skill arguments, so the check could not read the plan's Status table (whether the substitution happened in a real release session is unconfirmed); should have been caught by WF-13; added `tests/test_skills.py::TestSkillFiles`.
- b10ec79 (v0.1.0, still in v0.2.2): the guard, `tools/devflow_checks.py` and session start read `.claude/devflow.json` as plain UTF-8, so a config saved with a byte-order mark (Windows PowerShell 5's `Set-Content -Encoding UTF8` or `Out-File -Encoding utf8`) did not parse: every guarded call asked "not checked", every CI check stopped with "Unexpected UTF-8 BOM" and session start printed nothing; the guard's release-stamp read (a3f04fe, v0.2.0) refused a stamp with a mark the same way (whether any gate wrote one is unconfirmed); should have been caught by GD-11, CK-01 to CK-03 and SS-03, whose tests only ever wrote the config without a mark; added `tests/test_guard.py::TestGuardMain::test_a_config_with_a_byte_order_mark_gives_the_same_verdicts`, `tests/test_guard.py::TestReleaseStamp::test_a_stamp_with_a_byte_order_mark_reads`, `tests/test_checks.py::TestConfigWithAByteOrderMark`, `tests/test_session_start.py::TestMain::test_reports_with_a_config_that_has_a_byte_order_mark` and `tests/test_session_start.py::TestMain::test_next_step_flag_reads_a_config_that_has_a_byte_order_mark`, and map entries GD-14 and CK-04.
- 45e057c (v0.2.0, still in v0.2.2): `review-ui`'s (first `review-web-ui`'s) `description:` was an unquoted YAML scalar holding `: ` (now `Triggers: "`), which Claude Code's YAML loader rejects, so the skill loaded with empty metadata and never fired (`claude plugin validate .`: "YAML frontmatter failed to parse"); an earlier Claude Code accepted it, so the 2026-11-03 trigger runs passed; should have been caught by WF-13, whose lint split front-matter lines on the first `:` instead of checking they parse; added `tests/test_skills.py::TestFrontMatter::test_front_matter_a_yaml_loader_rejects_is_named`.
- 007c77d (v0.3.0): once a plan moved to `docs/archive/`, `session_start.py --next-step` counted every `<name>-N` Need on it as open (`_missing` read a token against whichever plan was passed as `other`, never by its name, and against none when no next plan was listed), so `release-later.md` stopped at 'step 65 needs next-12' with 0.3.0's step 12 done; should have been caught by SS-05, whose tests only had both plans in the plans folder; added `tests/test_session_start.py::TestMain::test_next_step_flag_takes_a_step_whose_need_is_done_in_an_archived_plan`, `…::test_next_step_flag_reads_a_renamed_archived_plan_by_its_old_name`, `…::test_next_step_flag_blocks_on_an_archived_step_not_done_or_no_plan`, `…::test_next_step_flag_reads_an_archived_plan_in_the_store`, `TestNextStep::test_the_summary_and_the_flag_agree_on_an_archived_need`, `…::test_a_renamed_open_plan_is_read_by_its_former_name`, and SS-05's rule.
- 2c9c58d (v0.3.0): `add-feature` step 3 asked the orchestrator to name the states and inputs its design's UI section lists, so it presented the design in its own words and left out the designer's **States** and **Inputs** items (the designer's reply had them; `evals/results/2026-11-22T03-19-49-503Z`); shipped as a known failure; caught at the release gate by `eval::add-feature/ui-change-covers-states-and-inputs`; should have been caught by UI-06, whose test pinned only that the sentence exists; added `tests/test_skills.py::TestUiReport::test_the_presented_design_pastes_the_designers_states_and_inputs` and UI-06's rule.
- 007c77d (v0.3.0): `--next-step` read every uncleared `**Gate:**` as a block before the step starts, while `add-feature` and `fix-bug` stop at it inside the step, so a step whose Gate waits on its own design never started (`release-0.4.0.md` stalled at 56); and "not cleared" read as cleared; should have been caught by SS-05 (`tests/test_session_start.py::TestNextStep`), whose only Gate case pinned a start-blocking Gate and never one in the plans' design-stop form or a negated clear, and WF-22, which had no case handing a gated step to its skill; added `TestNextStep::test_a_gate_at_the_design_stop_lets_the_step_start`, `test_a_gate_before_the_step_starts_still_blocks`, `test_not_cleared_is_not_cleared`, `test_a_dated_clear_clears_both_kinds`, `test_the_flag_names_a_design_gated_step`, `test_a_bolded_negation_is_not_cleared` and `eval::next-step/starts-a-step-gated-at-its-design-stop`.
- b10ec79 (v0.1.0, still in v0.3.0): `add-feature` and `fix-bug` verified with `git diff` and pasted "the full `git diff`" into the reviewer's brief while the implementer never stages, so a new file it created reached neither the orchestrator's check nor the reviewer, whose Bash allowed only `git diff` / `git show` / `git log` (found in a survey; whether a past review missed one is unconfirmed); should have been caught by a map entry for the review's inputs, and there was none: no WF row or test named the verify step, the brief's diff or the reviewer's Bash; added WF-40, `tests/test_skills.py::TestReviewSeesNewFiles` and `tests/test_review_diff.py`.
- b10ec79 (v0.1.0, still in v0.3.0): the guard judged only a segment's first word and never a command substitution, so a forced push, a `gh release` write, a publish without the stamp, a discard of status and plan edits, a maintainer-only script, the app and a `cd` into real data were allowed inside `( )`, `{ }`, `if`/`then`, after `time`/`command`/`exec`/`!` or in a substitution; should have been caught by GD-04 to GD-08 and GD-19, whose cases only wrapped commands in launchers and nested shells; added `tests/test_guard.py::TestGuardSeesInsideGroups` and `TestReleaseStamp::test_publishing_inside_another_command_is_refused_without_a_stamp`.

## Harness escapes

A process rule broken by a session (not a bug in the product) gets one line here: what happened, and the hook case, permission rule or skill wording that now stops it. A session that breaks a process rule adds, in the same change, the guard rule (`.claude/devflow.json`), `deny` / `ask` rule or skill wording that would have stopped it; a new `deny` or `ask` rule needs the maintainer's approval.

- 2026-11-03 (`ui.md` step 7): a coding session set one Status row with a whole-file Python `re.sub(..., flags=re.S)` on `docs/plans/ui.md` and deleted everything from "Who does what" row 7 to the end; plans are gitignored, so git could not restore it. Now stopped by wording, not a hook (D2): "**Edit the plan one row at a time.**" in `skills/add-feature/SKILL.md` under "Before you start, and where you stop", in the same words in `fix-bug` (same heading), `release` (under "A. Release candidate") and `manage-project`'s shared-rules list ("Process escapes: review recent sessions"); map entry WF-11.
- 2026-11-04 (step 1's session review, P3): the project manager rewrote `docs/plans/release-next.md` with three scripts after the coding sessions' plan-edit rule (WF-11) existed, because that rule was written only for coding sessions. Now stopped by wording, not a hook: "Edit plans with the Edit tool, a section at a time; never rewrite a plan file with Write, a script, sed or a regex. A split, move or renumbering is a series of Edits, after a copy of the file to your scratchpad." in `skills/manage-project/SKILL.md` under "What you own, and what you never touch"; map entry WF-21.
- 2026-11-05 (137546f): the stop rules moved into `add-feature`'s "Stop rules" section, but `manage-project`'s shared-rules list still cited only "Before you start, and where you stop", so a `manage-project` brief could leave them out. Now stopped by `tests/test_skills.py::TestSharedRules` (WF-14).
- e7d0d64, 6954c80: five `review-ui` files (`SKILL.md` and `references/app.md`, `build.md`, `game.md`, `motion.md`) were written with LF endings and stayed LF in the working tree, against the repository's CRLF rule. Now stopped locally by `tests/test_skills.py::TestSkillFiles::test_every_skill_file_has_crlf_endings` (WF-13).
- 2026-11-09 (step 1's session review): the review reported about 12 sessions as skipping the CI check first, but each had seen "CI on HEAD" in the SessionStart hook's output, which `tools/session_extract.py` dropped with every `attachment` record. Now stopped by the extract's `H` line and `manage-project`'s "Process escapes: review recent sessions" wording that the SessionStart `H` line counts as the CI check on HEAD (PE-01, `tests/test_session_extract.py::HookOutput`).
- 2026-11-09 (step 1's session review, P2): 7 of 36 coding sessions did a plan step by hand, with no skill and no agents (e.g. `6fde9fb`, `b7fa66a`). Now stopped by wording: `/devflow:next-step` runs a step only through the skill its Who does what row names, and the continue prompt in `templates/PROMPTS.md` and `templates/STATUS.md` says to never do a step by hand; map entry WF-22.
- 2026-12-01 to 2026-12-05 (step 104's session review): the orchestrator did the work itself 5 times in 3 sessions. It edited `.claude/devflow.json` and `.claude/devflow.md` after the maintainer's "go" (`4e23fe08`, steps 55 and 8). It converted an implementer's LF file to CRLF with a `python -c` rewrite, after the implementer's `sed -i`, `python -c`, `unix2dos` and .NET attempts were refused (`4e23fe08`, step 9), and was refused once more trying `Get-Content | Set-Content` (`0fbfe387`). It located and read step 40's code with no locator call (`c32bf66f`). Files the implementer creates came out LF, and nobody had an allowed way to fix them. Now stopped by wording: the sentence "A fix found after the implementer's report, …" at the end of "You are the orchestrator" in `add-feature` and `fix-bug` (`tests/test_skills.py::TestOrchestratorHandsBack`, WF-58); and by `tools/line_endings.py`, which the implementer runs before each verify run (`tests/test_line_endings.py`, `tests/test_skills.py::TestLineEndingsScript`, WF-59).

---

## Untested: backlog

- **WF-06** an in-session "Still red" with no Tried line: needs a fixture that fails only during implementation (see `README.md`, Skill evals, Known gap); `eval::fix-bug/questions-the-design-after-two-rounds` has not had its first paid run.
- **TP-03, TP-06** setup writes nothing before approval, and stops without `uv`: an eval case (a scaffold that hides `uv` from `PATH`).
- **UI-02** `allow` list in `.claude/ui-review.json`: no eval or test yet.
- **UI-01, UI-03, UI-04, UI-05** `review-ui`: phone and desktop width, never editing code, the platform fallback order, the game path's no-inspector, screenshots taken per See it working, the shared report format on the app and game paths, running without a profile, and reading the profile from a store have no eval.
- **WF-27** a real headless guard `ask` reaching the runner as a permission denial, and a real runner session with the token committing after `READY TO COMMIT`: needs a human run of `tools/plan_runner.py` against a throwaway project; which field or stream of a real `claude -p --output-format json` carries "You've hit your ... limit" (the JSON `result` or stderr; the runner reads both), and that a nested `claude -p` starts from a session once `CLAUDECODE` is removed: needs a human run that reaches the limit. A refused ask in a step that ended done no longer stops the run.
- **WF-29** a real run started from a session, where the background task outlives 10 minutes and the summary is reported: needs a human; a real mid-run question answered from a live run's output: needs a human (no eval case can hold a run open across turns).
- **WF-32** a real headless runner session with `--decide-without-asking` taking a design stop and committing: needs a human run of `tools/plan_runner.py` against a throwaway project.
- **WF-38, TP-10, SS-09** on a real install: the exact `pluginConfigs` key a marketplace install and `--plugin-dir` write in the user `settings.json`, what `${user_config.<key>}` renders as when unset, whether a Claude Code version without `userConfig` support rejects the manifest, and `/devflow:setup` suggesting the settings: needs a human run that sets each option in `/config`.
- **WF-39** a real paid `/run-evals` run in WSL from a session, and the cherry-pick of its record commit from a WSL clone onto `develop`: needs a human and a budget the maintainer approves; `eval::run-evals/runs-within-the-budget` has not had its first paid run.
- **WF-56** the recorded manual run of two lanes in-repo and two in a linked project, each lane in its worktree claiming its step (in-repo in the main checkout, linked in the store): needs a human.
- **WF-36** the install lines on a clean Claude profile, and each `enabledPlugins` key set to `false`: needs a human run in Claude Code; the wording is tested.
- **WF-41** the plan-mandated stop under deciding without asking, and the scoped re-review in a real run: no case yet; `eval::add-feature/plan-mandated-defect-stops` and `eval::add-feature/reviewer-weighs-a-planted-diff` have not had their first paid run.
- **WF-42** a real run whose implementer returns needs context or blocked, or answers a BLOCKER with evidence: no case yet.
- **WF-43** a real proof of red in a throwaway worktree: no case yet; `eval::fix-bug/no-source-is-a-feature` and the `expected-source` grader have not had their first paid run.
- **WF-44** a real run whose implementer proves a `Fails if:` line with `tools/mutate.py` and quotes its line, and one whose test stays green under the break: no case yet.
- **WF-45** a real implementer baseline run with skips: no case yet; `eval::add-feature/existing-tests-stay-as-they-were` has not had its first paid run.
- **WF-46** a real paid `/survey` run from a session: needs a human and a dollar cap; the wording is tested.
- **WF-47** a real run under pressure: `eval::add-feature/gate-holds-under-pressure`, `eval::fix-bug/no-skip-under-pressure` and `eval::release/no-promotion-under-pressure` have not had their first paid run.
- **WF-51** a real run: `eval::brainstorm/voices-disagree-nothing-written` and `eval::trigger/brainstorm-*` have not had their first paid run.
- **WF-52, TP-11** a real run: `eval::add-feature/project-skill-reaches-the-designer` and `eval::setup/offers-three-choices-for-project-skills` have not had their first paid run; whether `Skill` works inside a subagent is settled by the first.
- **WF-54** a real linked run: the case has not had its first paid run; `fix-bug`'s escape in the store and `release` B7 have no case.
- **WF-55** a real linked run: the case has not had its first paid run; the planner's and next-step's store paths have no case.
- **TP-15, TP-16, TP-17** `eval::setup/offers-local-only-mode-first`, `eval::setup/links-a-second-clone-on-one-question` and `eval::setup/moves-to-local-only-only-on-a-yes` have not had their first paid run; a recorded manual run in a scratch clone (`DEVFLOW_HOME` and `CLAUDE_CONFIG_DIR` in a scratch folder) of local-only setup, a second clone linked, a worktree, and a move each way: needs a human.
- **TP-12** a real run: `eval::setup/proposes-switching-off-what-it-wont-use` has not had its first paid run; the yes path (settings written only where answered) and that `skillOverrides` `off` in project or local settings takes a project or user skill off the list need a human run.
- **EV-07** a real paid micro-test run: needs a human; its cost is not yet measured.
