# Model board

Every agent call in the skills passes a model and effort worked out from five layers: the agent's pin, the user's `default_models` plugin setting, the project's `models` board in `.claude/devflow.json`, a plan step's Model line, and a plan step's or a design's parts. This doc covers how `tools/model_check.py` folds those layers into one row per role, how the skills and session start read it, and how a finished session is checked against it. Read it before adding a role or a phase, changing a floor, or changing what a skill passes on a call.

## Flow

1. **Pins.** [`load_pins`](../../tools/model_check.py) reads `model` and `effort` from each agent file's front matter in the base's `agents/`; [`load_all_pins`](../../tools/model_check.py) adds each `--extra-agents` folder (a domain plugin's), where the base wins a clash.
2. **Defaults.** [`board_defaults`](../../tools/model_check.py) gives each key in [`BOARD_KEYS`](../../tools/model_check.py) its default: an agent role takes its pin, a phase key (`designer.diagnosis`, `implementer.escalate`) takes its entry in [`PHASES`](../../tools/model_check.py), and a key with no agent (`orchestrator`, `manage-project.readers`, `brainstorm.voices`) takes its entry in [`GENERAL`](../../tools/model_check.py).
3. **User defaults.** [`read_user_defaults`](../../tools/model_check.py) takes the raw `default_models` text from the plugin's option variable when it is set, else from `pluginConfigs` in the user settings file ([`default_user_settings`](../../tools/model_check.py)), and [`parse_user_defaults`](../../tools/model_check.py) splits it into entries and `ignored` texts. For a key the board gives no entry, [`board_rows`](../../tools/model_check.py) applies the user's value with source `user`.
4. **The board.** [`read_board`](../../tools/model_check.py) keeps the known keys, skips `default` (so the user's default shows through), and names everything else `ignored`. [`board_rows`](../../tools/model_check.py) parses each value with [`parse_board_value`](../../tools/model_check.py) (a model alone keeps the default's effort) and holds it at its floor through [`_floor_of`](../../tools/model_check.py). A user default goes through the same two functions.
5. **Model lines and parts.** In the same [`board_rows`](../../tools/model_check.py), each `--model` line, parsed by [`parse_model_line`](../../tools/model_check.py), goes over the board for every key of its role, unless [`refusal`](../../tools/model_check.py) or the diagnosis floor stops it (`not followed`). Each `--part` adds a `<role> part N of M` row for a role in [`PART_ROLES`](../../tools/model_check.py), through [`part_refusal`](../../tools/model_check.py), numbered per role. `--step <plan> <N>` adds a step's own lines: [`read_step`](../../tools/model_check.py) reads that step's Model and Parts lines and a saved design's `## Parts`, and [`merge_step`](../../tools/model_check.py) lets an explicit `--model` or `--part` replace the step's lines for its role, a design's parts replace the step's Parts for their roles, and a role's parts replace that role's step Model line, before `board_rows` sees them. A step line that cannot be read is kept, so `board_rows` names it `not followed`. [`plan_lint.py`](../../tools/plan_lint.py) calls [`step_escalation`](../../tools/model_check.py) to refuse a small step in an Escalate area, so a change to it changes the lint.
6. **What a call passes.** [`pass_text`](../../tools/model_check.py) is `nothing` when the row equals the pin (the agent file already sets it), the session model for the orchestrator, and otherwise the `model:` and `effort:` to pass.
7. **Readers:**
   - `--board` prints the rows through [`format_board`](../../tools/model_check.py), which the skills run before their agent calls, with a `user defaults:` line saying where they were read;
   - session start prints a one-line [`board_summary`](../../tools/model_check.py), with [`orchestrator_note`](../../tools/model_check.py) when the session's model is not the board's or the user's orchestrator;
   - the plan runner's [`orchestrator_model`](../../tools/plan_runner.py) takes the orchestrator row, user default included;
   - check mode turns the rows into expectations with [`expectations_from`](../../tools/model_check.py) (`--escalated`, or a step [`read_step`](../../tools/model_check.py) finds escalated, and `--diagnosis` pick the phase rows; a `step:` line, from [`step_summary`](../../tools/model_check.py), says what was read), reads each agent call from the transcripts with [`agent_calls`](../../tools/model_check.py), and marks each one with [`judge`](../../tools/model_check.py).

## Invariants

- **The locator, reviewer and planner never go below their pins, and `fix-bug`'s diagnosis never below Opus, medium.** A board entry below is held at the floor and shown as `floor (board said …)`, a user default below it as `floor (your default said …)`; a Model line below is `not followed`. Only the roles in [`MAY_MOVE_DOWN`](../../tools/model_check.py) may go lower. This is the quality floor for the read-only judging roles.
- **No default is above Opus, medium.** Pins, phase defaults, general defaults and the diagnosis floor stay at or below it; a board entry, Model line or part may go higher. `TestRealPins.test_no_default_is_above_opus_medium` checks every default, and `tests/test_skills.py` checks the prose.
- **One edit moves every call.** The skills never write a model literally on an agent call; they pass what `--board` prints for the role. A literal would leave that call behind when the board or a pin changes.
- **A missing agent is `not installed`, never a mismatch.** A board role whose agent has no pin in any folder read (a domain plugin not installed) passes nothing, and its calls are judged `not installed` ([`missing_agents`](../../tools/model_check.py)).
- **A switched-off domain agent is `off`.** On `--board` only, [`mark_off`](../../tools/model_check.py) turns the rows of an agent whose plugin [`plugins_off`](../../tools/model_check.py) names into `off`, passing nothing: at least one `<plugin>@…` key in `enabledPlugins` and none `true`, as session start's [`enabled_plugins`](../../hooks/session_start.py) merges the user, project and local settings. Settings it cannot read switch nothing off; check mode and session start's board line are unaffected.
- **The board has no effect on the guard.** `models` is read only by `model_check`; `TestBoardKey` in `tests/test_guard.py` shows a board changes no verdict.

## Recipe

Adding a board role or phase:

1. Add the key to [`BOARD_KEYS`](../../tools/model_check.py) in the order the board shows it, and to [`PHASES`](../../tools/model_check.py) or [`GENERAL`](../../tools/model_check.py) when it is not an agent's own role.
2. Add it, as `default`, to the `models` board in `templates/devflow.json` and devflow's own `.claude/devflow.json`; `TestRealPins.test_the_shipped_boards_are_all_default_and_parse_clean` requires both to list every key in order.
3. Name what the skill passes on that call by the row, not a literal, in every skill that makes the call, in the same words (`TestModelRules` in `tests/test_skills.py`).
4. Test the default, a board move, any floor and the check-mode verdict with the board fixtures in `tests/test_model_check.py`, and update the model rows of `docs/behaviour/workflow-models.md`.

How a step's lines are read (`--step <plan> <N>`, both modes):

1. **Where.** The plan is read as given when absolute, else under the folder that holds the config's `.claude/`; the profile is `devflow.md` beside the config. A key [`_STEP_KEY`](../../hooks/session_start.py) does not fully match, an unreadable plan or a missing `### <N>` heading prints `model_check: <error>` and exits 2.
2. **Lines.** The step's `**Model:**` lines ([`LINE_PREFIX`](../../tools/model_check.py)) and `**Parts:**` lines ([`PARTS_PREFIX`](../../tools/model_check.py)), prefix stripped. The design is `<plans folder>/designs/<plan stem>-step-<N>.md` when that file exists; [`design_parts`](../../tools/model_check.py) takes the list items under its `Parts` heading that read `<role>: <Model>, <effort>`, with `*` and backticks stripped and an optional parenthetical after the effort, and rewrites each as a Parts line.
3. **Escalation**, from [`step_escalation`](../../tools/model_check.py), the first that holds: the step's `**Escalate:**` line, unless it starts with `none`, `no ` or `n/a` ([`ESCALATE_NONE`](../../tools/model_check.py)); a Who does what row naming an Opus implementer, unless `if`, `when`, `unless` or `only` follows it in the cell ([`WHO_CONDITION`](../../tools/model_check.py)); a path of its Files line and a path of the profile's **Escalate** section where either contains the other (session start's `_covers`, both ways).
4. **Replacement, in order:** an explicit flag for the role, then the design's parts, then the step's Parts, then the step's Model line.
5. **Adding a step field** means a branch in `read_step`, a case in `TestStepLines` and the text of WF-60.

## Gotchas

- **A new domain agent needs its [`PLUGIN_AGENTS`](../../tools/model_check.py) entry**, or `--board` never shows it `off`.
- **Board values name the family, not the model id.** `opus`, `sonnet` or `haiku`; [`family`](../../tools/model_check.py) maps the ids found in transcripts onto those names, so a full id on the board is `ignored`.
- **The orchestrator takes a model only.** It runs on the session model set with `/model`, so a board value with an effort is ignored for it, and nothing can be passed for it on a call.
- **A part replaces that role's Model line.** Giving both as flags is refused, while a step's own Model line and parts give way to each other silently (the parts win), as does a step's pair against an explicit flag; a part is refused for the planner or any role outside [`PART_ROLES`](../../tools/model_check.py); `--diagnosis` holds designer parts at the diagnosis floor. Check mode matches the k-th call of a role to that role's k-th part ([`parts_by_role`](../../tools/model_check.py)), so parts run one at a time.
- **The Bash tool gets no plugin option variables.** Hooks receive `CLAUDE_PLUGIN_OPTION_*`, but a `model_check` run from a skill does not, so it reads `pluginConfigs` in the user `settings.json`; where the variable is set, it wins over the file. A read failure gives a note on the `none set` label and no defaults, never an error.
- **A board entry blocks the user's default even when it cannot be parsed.** The key falls to its pin, and the board entry is named `ignored`.
- **Tests must not read the real user settings.** The test modules that reach this code point `CLAUDE_CONFIG_DIR` at an empty folder and remove the option variables for the whole module.
- **Check mode reads the board from where it is run.** [`config_path`](../../tools/model_check.py) takes `--config`, else `.claude/devflow.json` in SOURCE when SOURCE is a folder holding one, else the current folder's; a `.jsonl` or an eval workspace is judged against the board of the folder it is run from, so run it from the project or pass `--config`. The report names the board it read before anything else.

- **A relative plan resolves against the config's project or store folder.** In local-only mode, where the plans live in the store, pass `--config` or an absolute plan path.
- **A design is read only when it is saved.** The file exists after a design-stop Gate; a step without one is judged by its own lines, and the `step:` line says `no saved design`.
- **"Any change to a rule the skills share" has no path to match.** A step that falls under it escalates only through its `**Escalate:**` line or its Who does what row.
- **Escalation by Files matches the "possibly" paths too**, because every backticked path of the Files line counts.

## Flagged / unverified

- The `pluginConfigs` key a real marketplace install or `--plugin-dir` writes (the code takes the keys starting `devflow@`, preferring one `enabledPlugins` marks `true`), and what an unset `${user_config.…}` renders as, are not checked against a real Claude Code.
