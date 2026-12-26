from __future__ import annotations

import datetime
import importlib.util
import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SESSION_PATH = ROOT / "hooks" / "session_start.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


session_start = _load("devflow_session_start", SESSION_PATH)

OPTION_PREFIX = "CLAUDE_PLUGIN_OPTION_"
OUTPUT_ENV = OPTION_PREFIX + "SESSION_START_OUTPUT"
USER_MODELS_ENV = OPTION_PREFIX + "DEFAULT_MODELS"
_SAVED_ENV: dict[str, str | None] = {}
_USER_CONFIG: list[tempfile.TemporaryDirectory] = []


def setUpModule():
    _USER_CONFIG.append(tempfile.TemporaryDirectory(prefix="devflow-user-config-"))
    names = [name for name in os.environ if name.startswith(OPTION_PREFIX)] + ["CLAUDE_CONFIG_DIR"]
    for name in names:
        _SAVED_ENV[name] = os.environ.pop(name, None)
    os.environ["CLAUDE_CONFIG_DIR"] = _USER_CONFIG[0].name


def tearDownModule():
    os.environ.pop("CLAUDE_CONFIG_DIR", None)
    for name, value in _SAVED_ENV.items():
        if value is not None:
            os.environ[name] = value
    _SAVED_ENV.clear()
    _USER_CONFIG.pop().cleanup()


def hook_env(project: Path, scratch: Path) -> dict:
    env = {name: value for name, value in os.environ.items() if not name.startswith(OPTION_PREFIX)}
    env.pop("CLAUDE_ENV_FILE", None)
    env.pop("CLAUDE_PLUGIN_ROOT", None)
    env["CLAUDE_CONFIG_DIR"] = str(scratch / "claude-config")
    env["CLAUDE_PROJECT_DIR"] = str(project)
    return env

PLAN = """# Release 2.4.0

## Steps

### 1 — Fix

## Order

1. **Fixes** 1, 2, 3 (small, independent). Done.
2. **Harness and loop rules, before step 11** (added 2026-10-19): 31, then 32. 33 runs alongside (docs only).
3. **Part A**, the riskiest:
   1. 4 and 6 can run in parallel;
   2. then 5, 7;
   3. then **12**, the early candidate, so A gets real use for the rest of 2.4.
4. **Backlog** 13, then `step 99` (P22).

## Parallel lanes and merging

Nothing 77 here.

## Status

| Step | State |
| --- | --- |
| 1 Fix OP-15 | done: fixed |
| 2 Fix GR-33 | done: fixed |
| 3 Fix SM-16 | ✅ |
| 4 A1 Find and download | done |
| 5 A1 Background | — |
| 6 A2 Signature | done |
| 7 The maintainer makes the key | — |
| 12 Early candidate | — |
| 13 Backlog | — |
| 31 Harness: permissions, hooks, checks | — |
| 32 Loop rules | — |
| 33 The plan as a graph | started 2026-10-19: Gate lines |
| 40 Not in the order | — |
"""

STATUS = """# Status

| Release | What | Plan |
|---|---|---|
| **2.3.1** (published) | fixes | `docs/archive/release-2.3.1.md` |
| **2.4** (in progress, 10 of 36 steps done) | self-update | `docs/plans/release-2.4.0.md` (approved) |

See also docs/plans/release-2.5.0.md.
"""


class TestPlanReading(unittest.TestCase):
    def test_the_template_reads_with_its_optional_sections(self):
        template = (ROOT / "templates" / "plan.md").read_text(encoding="utf-8")
        self.assertEqual(session_start.step_order(template), [1, 2, 3])
        self.assertEqual(set(session_start.step_states(template)), {1, 2, 3})
        sections = session_start.step_sections(template)
        self.assertEqual(set(sections), {1, 2, 3})
        self.assertTrue(session_start.step_field(sections[2], "Interfaces").startswith("<optional"))
        self.assertEqual(session_start.step_field(sections[2], "Needs"), "<step numbers>.")
        old = (ROOT / "evals" / "fixture" / "tree" / "docs" / "plans" / "release-0.3.0.md").read_text(encoding="utf-8")
        self.assertNotIn("Interfaces", old)
        self.assertNotIn("Review Focus", old)
        self.assertEqual(set(session_start.step_states(old)), set(range(1, 7)))
        self.assertIsNotNone(session_start.step_field(session_start.step_sections(old)[4], "Gate"))

    def test_order_from_the_plan(self):
        self.assertEqual(session_start.step_order(PLAN), [1, 2, 3, 31, 32, 33, 4, 6, 5, 7, 12, 13])

    def test_a_file_with_a_mark_or_bad_bytes(self):
        path = Path(tempfile.mkdtemp(prefix="devflow-read-"))
        self.addCleanup(shutil.rmtree, path, ignore_errors=True)
        path = path / "STATUS.md"
        path.write_bytes(b"\xff\xfe\x00")
        self.assertIsNone(session_start._read(path))
        path.write_bytes(b"\xef\xbb\xbfx\n")
        self.assertEqual(session_start._read(path), "x\n")

    def test_a_bold_number_and_a_sentence_final_number(self):
        plan = "## Order\n\n1. First **12**, then 40.\n2. **Part B** 41 and 7.\n"
        self.assertEqual(session_start.step_order(plan), [12, 40, 41, 7])

    def test_states_and_next_step(self):
        order = session_start.step_order(PLAN)
        states = session_start.step_states(PLAN)
        self.assertEqual(states[31], ("Harness: permissions, hooks, checks", "—"))
        self.assertEqual(session_start.next_open(order, states), 31)
        self.assertEqual(session_start.started(order, states), [33])

    def test_rows_missing_from_the_order_come_last(self):
        plan = "## Order\n\n1. 1, then 2.\n\n## Status\n\n| 1 A | done |\n| 9 C | — |\n| 2 B | done |\n"
        order = session_start.step_order(plan)
        self.assertEqual(session_start.next_open(order, session_start.step_states(plan)), 9)

    def test_plan_lines_does_not_shadow_next_plan(self):
        self.assertNotIn("next_plan", inspect.signature(session_start.plan_lines).parameters)

    def test_plan_lines(self):
        lines = session_start.plan_lines("docs/plans/release-2.4.0.md", PLAN)
        self.assertEqual(lines, [
            "Plan: docs/plans/release-2.4.0.md",
            "Next open step in Order: 31 Harness: permissions, hooks, checks",
            "In progress (claimed by another tab, don't take): 33 The plan as a graph",
        ])

    def test_a_stopped_step_shows_its_last_state(self):
        note = "stopped 2026-10-21: still red after two fix rounds"
        plan = PLAN.replace("| 31 Harness: permissions, hooks, checks | — |",
                            f"| 31 Harness: permissions, hooks, checks | {note} |")
        lines = session_start.plan_lines("docs/plans/release-2.4.0.md", plan)
        self.assertEqual(lines[1], "Next open step in Order: 31 Harness: permissions, hooks, checks")
        self.assertEqual(lines[2], f"  Last state: {note}")
        self.assertEqual(lines[3], "In progress (claimed by another tab, don't take): "
                                   "33 The plan as a graph")

    def test_a_bare_dash_shows_no_last_state(self):
        for dash in ("—", "–", "-"):
            plan = PLAN.replace("| 31 Harness: permissions, hooks, checks | — |",
                                f"| 31 Harness: permissions, hooks, checks | {dash} |")
            lines = session_start.plan_lines("docs/plans/release-2.4.0.md", plan)
            self.assertFalse(any("Last state" in line for line in lines), dash)

    def test_a_claimed_step_is_skipped(self):
        plan = PLAN.replace("| 31 Harness: permissions, hooks, checks | — |",
                            "| 31 Harness: permissions, hooks, checks | in progress (2026-10-19 23:30) |")
        lines = session_start.plan_lines("docs/plans/release-2.4.0.md", plan)
        self.assertEqual(lines[1], "Next open step in Order: 32 Loop rules")
        self.assertEqual(lines[2], "In progress (claimed by another tab, don't take): "
                                   "31 Harness: permissions, hooks, checks; 33 The plan as a graph")

    def test_a_started_row_counts_as_claimed(self):
        plan = "\n".join(["## Order", "", "1. 1 then 2.", "", "## Status", "",
                          "| 1 A | started 2026-10-19 |", "| 2 B | — |"])
        lines = session_start.plan_lines("docs/plans/x.md", plan)
        self.assertEqual(lines[1], "Next open step in Order: 2 B")
        self.assertEqual(lines[2], "In progress (claimed by another tab, don't take): 1 A")

    def test_every_open_step_claimed(self):
        plan = "\n".join(["## Order", "", "1. 1 then 2 then 3.", "", "## Status", "",
                          "| 1 A | done |", "| 2 B | in progress (x) |", "| 3 C | started |"])
        lines = session_start.plan_lines("docs/plans/x.md", plan)
        self.assertEqual(lines[1], "Next open step in Order: none; every open step is in progress.")
        self.assertEqual(lines[2], "In progress (claimed by another tab, don't take): 2 B; 3 C")

    def test_fallbacks(self):
        lines = session_start.plan_lines("docs/plans/x.md", "garbage, no sections at all")
        self.assertIn("couldn't read the Order and Status of docs/plans/x.md", lines[-1])
        done = "## Order\n\n1. 1 then 2.\n\n## Status\n\n| 1 A | done |\n| 2 B | done: yes |\n"
        self.assertEqual(session_start.plan_lines("docs/plans/x.md", done)[-1],
                         "Every step of docs/plans/x.md is done.")

    def test_current_plan(self):
        self.assertEqual(session_start.current_plan(STATUS), "docs/plans/release-2.4.0.md")
        self.assertEqual(session_start.current_plan("Read docs/plans/release-9.md first."),
                         "docs/plans/release-9.md")
        self.assertIsNone(session_start.current_plan("nothing"))

    def test_another_layout(self):
        layout = session_start.Layout({"status_file": "STATUS.md", "plans_dir": "work\\plans",
                                       "name": "Notes"})
        self.assertEqual(session_start.current_plan("See work/plans/v1.md.", layout),
                         "work/plans/v1.md")
        self.assertIsNone(session_start.current_plan("See docs/plans/v1.md.", layout))
        self.assertTrue(layout.is_managed_path("STATUS.md"))
        self.assertTrue(layout.is_managed_path("work/plans/v1.md"))
        self.assertFalse(layout.is_managed_path("docs/STATUS.md"))
        self.assertEqual(session_start.plan_lines(None, None, layout),
                         ["Plan: none found in STATUS.md."])


class TestGitAndCi(unittest.TestCase):
    def test_ci_when_gh_is_missing(self):
        self.assertEqual(session_start.ci_line(lambda argv: None, "d900395abc", "origin/main", 1),
                         "CI: unknown (gh unavailable)")

    def test_ci_not_pushed(self):
        def answers(argv):
            if argv[:3] == ["gh", "run", "list"]:
                return "[]" if argv[4] == "d900395abc" else (
                    '[{"status": "completed", "conclusion": "success", "workflowName": "CI"}]')
            if argv == ["git", "rev-parse", "origin/main"]:
                return "ef7600d1234"
            return None

        self.assertEqual(session_start.ci_line(answers, "d900395abc", "origin/main", 1),
                         "CI on HEAD d900395: no run (not pushed). origin/main ef7600d: CI success.")

    def test_ci_success_and_in_progress(self):
        def success(argv):
            return '[{"status": "completed", "conclusion": "success", "workflowName": "CI"}]'

        def running(argv):
            return '[{"status": "in_progress", "conclusion": "", "workflowName": "CI"}]'

        self.assertEqual(session_start.ci_line(success, "abcdef123", "origin/main", 0),
                         "CI on HEAD abcdef1: CI success.")
        self.assertEqual(session_start.ci_line(running, "abcdef123", "origin/main", 0),
                         "CI on HEAD abcdef1: CI in_progress.")

    def test_nothing_runs_past_the_deadline(self):
        bounded = session_start.runner_until(100.0, clock=lambda: 100.5)
        self.assertIsNone(bounded([sys.executable, "-c", "print('ran')"]))
        bounded = session_start.runner_until(100.0, clock=lambda: 90.0)
        self.assertEqual(bounded([sys.executable, "-c", "print('ran')"]), "ran")

    def test_branch_line(self):
        self.assertEqual(session_start.branch_line(("main", "origin/main", 1, 0, "abc")),
                         "Branch: main (1 ahead of origin/main)")
        self.assertEqual(session_start.branch_line(("main", "origin/main", 0, 0, "abc")),
                         "Branch: main (up to date with origin/main)")
        self.assertEqual(session_start.branch_line(("x", "", 0, 0, "abc")), "Branch: x (no upstream)")

    def test_changes_and_managed_line(self):
        many = "\n".join(f"?? file{i}.txt" for i in range(17))
        lines = session_start.change_lines(lambda argv: " M docs/STATUS.md\n" + many)
        self.assertEqual(lines[0], "Uncommitted (18):")
        self.assertEqual(lines[1], "   M docs/STATUS.md")
        self.assertEqual(lines[16], "  … and 3 more")
        self.assertTrue(lines[-1].startswith("Status and plan edits waiting: docs/STATUS.md."))
        clean = session_start.change_lines(lambda argv: "")
        self.assertTrue(clean[-1].startswith("Status and plan edits waiting: none."))

    def test_local_only_drops_the_managed_line(self):
        for out in (" M docs/STATUS.md\n?? x.txt", ""):
            lines = session_start.change_lines(lambda argv: out, local=True)
            self.assertFalse(any(line.startswith("Status and plan edits waiting") for line in lines))
        self.assertEqual(session_start.change_lines(lambda argv: " M docs/STATUS.md", local=True),
                         ["Uncommitted (1):", "   M docs/STATUS.md"])


MODEL_PLAN = PLAN.replace("### 1 — Fix\n", "### 1 — Fix\n\n### 31 — Harness\n\n"
                                           "**Model:** implementer: Opus, medium; the download is subtle\n")
VIEW = f"Full view: python {ROOT / 'tools' / 'model_check.py'} --board"


class TestModelsLine(unittest.TestCase):
    def line(self, config: dict, plan_md: str | None = None) -> str:
        return session_start.models_line(session_start.Layout(config), plan_md)

    def test_no_board(self):
        self.assertEqual(self.line({}), f"Models: the plugin's pins (no board in .claude/devflow.json). {VIEW}")

    def test_a_board_that_moves_nothing(self):
        self.assertEqual(self.line({"models": {"designer": "default", "reviewer": "Opus, medium"}}),
                         f"Models: board, every role on its default. {VIEW}")
        self.assertEqual(self.line({"models": {"reviewer": "Opus, high"}}),
                         f"Models: board moves reviewer to opus, high. {VIEW}")

    def test_a_board_that_moves_a_role_and_hits_a_floor(self):
        line = self.line({"models": {"designer": "Sonnet, medium", "reviewer": "Sonnet, medium", "x": "Opus"}})
        self.assertEqual(line, "Models: board moves designer to sonnet, medium; reviewer kept on opus, medium "
                               f"(floor); 1 entry ignored. {VIEW}")

    def test_the_next_steps_model_line(self):
        self.assertEqual(session_start.next_open(session_start.step_order(MODEL_PLAN),
                                                 session_start.step_states(MODEL_PLAN)), 31)
        self.assertEqual(self.line({"models": {}}, MODEL_PLAN),
                         f"Models: step 31's Model line moves implementer. {VIEW}")
        self.assertEqual(self.line({"models": {}}, PLAN), f"Models: board, every role on its default. {VIEW}")

    def test_a_refused_model_line_is_marked(self):
        refused = MODEL_PLAN.replace("implementer: Opus, medium; the download is subtle", "reviewer: Sonnet, high; cheap")
        self.assertEqual(self.line({"models": {}}, refused),
                         f"Models: step 31's Model line for reviewer is not followed. {VIEW}")
        both = MODEL_PLAN.replace("**Model:** implementer: Opus, medium; the download is subtle\n",
                                  "**Model:** implementer: Opus, medium; x\n**Model:** reviewer: Sonnet, high; y\n")
        self.assertEqual(self.line({"models": {}}, both),
                         f"Models: step 31's Model line moves implementer; step 31's Model line for reviewer "
                         f"is not followed. {VIEW}")
        twice = MODEL_PLAN.replace("**Model:** implementer: Opus, medium; the download is subtle\n",
                                   "**Model:** implementer: Opus, medium; x\n**Model:** implementer: Opus, high; y\n")
        self.assertEqual(self.line({"models": {}}, twice),
                         f"Models: step 31's Model line moves implementer; step 31's Model line for implementer "
                         f"is not followed. {VIEW}")
        unreadable = MODEL_PLAN.replace("implementer: Opus, medium; the download is subtle", "implementer: Opus")
        self.assertEqual(self.line({"models": {}}, unreadable),
                         f"Models: step 31's Model line for an unreadable role is not followed. {VIEW}")

    def test_the_session_model_warning(self):
        for config, owner in (({}, "the orchestrator default"), ({"models": {}}, "the board's orchestrator")):
            warning = f"This session runs on opus; {owner} is sonnet (/model switches it)."
            line = session_start.models_line(session_start.Layout(config), None, session_id="claude-opus-4-7[1m]")
            self.assertTrue(line.endswith(f"{warning} {VIEW}"), line)
        self.assertEqual(session_start.models_line(session_start.Layout({}), None, session_id="claude-sonnet-4-6"),
                         self.line({}))

    def test_a_broken_board_gives_the_error_line(self):
        self.assertIn("1 entry ignored", self.line({"models": ["not", "an", "object"]}))
        import model_check
        original = model_check.board_summary

        def broken(*args, **kwargs):
            raise KeyError("models")

        model_check.board_summary = broken
        try:
            line = self.line({"models": {}})
        finally:
            model_check.board_summary = original
        self.assertEqual(line, f"Models: couldn't read the board (KeyError: 'models'). {VIEW}")

    def test_report_runs_no_more_commands_with_a_board(self):
        project = Path(tempfile.mkdtemp(prefix="devflow-models-"))
        self.addCleanup(shutil.rmtree, project, ignore_errors=True)
        counts = []
        for config in ({}, {"models": {"designer": "Sonnet, medium"}}):
            calls = []
            text = session_start.report(lambda argv: calls.append(argv) or None, project,
                                        session_start.Layout(config))
            counts.append(len(calls))
            self.assertIn("\nModels: ", text)
        self.assertLessEqual(counts[1], counts[0])

    def user_line(self, text: str, config: dict, session_id: str | None = None, quiet: bool = False):
        with mock.patch.dict(os.environ, {USER_MODELS_ENV: text}):
            return session_start.models_line(session_start.Layout(config), None, session_id=session_id, quiet=quiet)

    def test_a_user_default_is_named(self):
        self.assertEqual(self.user_line("implementer: haiku, low", {}),
                         "Models: the plugin's pins (no board in .claude/devflow.json); your defaults move "
                         f"implementer to haiku, low. {VIEW}")
        self.assertEqual(self.user_line("implementer: haiku, low; tester: haiku", {"models": {"designer": "Sonnet, medium"}}),
                         "Models: board moves designer to sonnet, medium; your defaults move implementer to haiku, low. "
                         f"{VIEW}")
        self.assertEqual(self.user_line("implementer: haiku, low", {"models": {"implementer": "Opus, medium"}}),
                         f"Models: board moves implementer to opus, medium. {VIEW}")
        for unset in ("", "${user_config.default_models}"):
            self.assertEqual(self.user_line(unset, {}), self.line({}))

    def test_a_role_moved_by_a_settings_field_is_named(self):
        moved = ("Models: the plugin's pins (no board in .claude/devflow.json); your defaults move designer to "
                 f"haiku, low and implementer to opus, high. {VIEW}")
        floored = ("Models: the plugin's pins (no board in .claude/devflow.json); reviewer kept on opus, medium "
                   f"(floor); planner kept on opus, medium (floor). {VIEW}")
        folder = Path(tempfile.mkdtemp(prefix="devflow-fields-"))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        cases = (({"design_model": "haiku, low", "code_model": "opus, high"}, moved),
                 ({"review_model": "sonnet, low", "plan_model": "haiku"}, floored))
        for options, expected in cases:
            variables = {OPTION_PREFIX + name.upper(): value for name, value in options.items()}
            with self.subTest("variable", options=options), mock.patch.dict(os.environ, variables):
                self.assertEqual(self.line({}), expected)
            (folder / "settings.json").write_text(
                json.dumps({"pluginConfigs": {"devflow@devflow": {"options": options}}}), encoding="utf-8")
            with self.subTest("file", options=options), \
                    mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(folder)}):
                self.assertEqual(self.line({}), expected)

    def test_a_user_orchestrator_is_named_in_the_warning(self):
        line = self.user_line("orchestrator: opus", {"models": {}}, session_id="claude-sonnet-4-6")
        self.assertTrue(line.endswith(f"This session runs on sonnet; your default orchestrator is opus "
                                      f"(/model switches it). {VIEW}"), line)

    def test_quiet_says_nothing_unless_there_is_a_warning(self):
        self.assertIsNone(self.user_line("implementer: haiku, low", {"models": {"designer": "Sonnet, medium"}},
                                         quiet=True))
        self.assertIsNone(session_start.models_line(session_start.Layout({}), MODEL_PLAN, quiet=True))
        floor = self.user_line("reviewer: sonnet, low", {}, quiet=True)
        self.assertIn("reviewer kept on opus, medium (floor)", floor)
        self.assertIn("1 entry ignored", self.user_line("nobody: opus", {}, quiet=True))
        self.assertIn("This session runs on opus;",
                      self.user_line("", {}, session_id="claude-opus-4-7", quiet=True))
        import model_check
        original = model_check.board_summary

        def broken(*args, **kwargs):
            raise KeyError("models")

        model_check.board_summary = broken
        try:
            line = session_start.models_line(session_start.Layout({"models": {}}), None, quiet=True)
        finally:
            model_check.board_summary = original
        self.assertEqual(line, f"Models: couldn't read the board (KeyError: 'models'). {VIEW}")


CURRENT_PATH = "docs/plans/release-0.3.0.md"
NEXT_PATH = "docs/plans/release-0.4.0.md"

CURRENT = """# tally v0.3.0: median, JSON output and an empty-list fix

## Who does what

| Step | Who | How |
|---|---|---|
| 1 Fix #3: average of an empty list | coding session | `/devflow:fix-bug` |
| 2 Median | coding session | `/devflow:add-feature` |
| 3 JSON output | coding session | `/devflow:add-feature` |
| 4 Reject non-numbers | coding session | `/devflow:add-feature` |
| 5 Top N | coding session | `/devflow:add-feature` |
| 6 Release 0.3.0 | coding session + maintainer | `/devflow-release:release`; the maintainer names the version |

## Steps

### 1 — Fix #3: average of an empty list

**Files:** `tally/core.py`, `tests/test_core.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.

### 2 — Median

**Files:** `tally/core.py`, `tests/test_core.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.

### 3 — JSON output

**Files:** `tally/cli.py`, `tests/test_cli.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.

### 4 — Reject non-numbers

**Files:** `tally/cli.py`, `tests/test_cli.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Gate:** Ada chooses the error wording and signs it off before anything is committed.

### 5 — Top N

**Files:** `tally/cli.py`, `tests/test_cli.py`.
**Needs** nothing.

### 6 — Release 0.3.0

**Files:** `tally/__init__.py`.
**Needs** every step above, plus green CI.

## Order

1, then 2, 3, 4 and 5, then 6.

## Status

| Step | State |
| --- | --- |
| 1 Fix #3: average of an empty list | — |
| 2 Median | — |
| 3 JSON output | — |
| 4 Reject non-numbers | — |
| 5 Top N | — |
| 6 Release 0.3.0 | — |
"""

NEXT = """# tally v0.4.0: mode, range and sum of squares

## Who does what

| Step | Who | How |
|---|---|---|
| 1 Mode | coding session | `/devflow:add-feature` |
| 2 Range | coding session | `/devflow:add-feature` |
| 3 Sum of squares | coding session | `/devflow:add-feature` |
| 4 Release 0.4.0 | maintainer | by hand, no candidate |

## Steps

### 1 — Mode

**Files:** `tally/stats.py`.
**Needs** `v0.3.0-4` (the CLI rejects non-numbers first).

### 2 — Range

**Files:** `tally/core.py`, `tests/test_core.py`.
**Needs** nothing.

### 3 — Sum of squares

**Files:** `tally/stats.py` (new), `tests/test_stats.py` (new), `docs/BEHAVIOUR.md`, `CHANGELOG.md`.
**Needs** v0.3.0-1.
**Model:** implementer: Opus, medium; the sums are subtle

### 4 — Release 0.4.0

**Files:** `tally/__init__.py`.
**Needs** every step above.

## Order

1, then 2, then 3, then 4.

## Status

| Step | State |
| --- | --- |
| 1 Mode | — |
| 2 Range | — |
| 3 Sum of squares | — |
| 4 Release 0.4.0 | — |
"""

TWO_STATUS = """# Status

## Releases

| Release | What | Plan |
|---|---|---|
| **0.3.0** (in progress) | median, JSON output, empty-list fix | `docs/plans/release-0.3.0.md` |
| **0.4.0** (next) | mode, range, sum of squares | `docs/plans/release-0.4.0.md` |
"""


def with_states(plan_md: str, states: dict) -> str:
    lines = []
    for line in plan_md.split("\n"):
        match = session_start._STATUS_ROW.match(line)
        if match and int(match.group(1)) in states and line.startswith("| ") and line.count("|") == 3:
            line = f"| {match.group(1)} {match.group(2)} | {states[int(match.group(1))]} |"
        lines.append(line)
    return "\n".join(lines)


BLOCKED = with_states(CURRENT, {1: "done: fixed", 2: "in progress (2026-10-22 09:30)",
                                3: "in progress (2026-10-22 09:00)", 5: "in progress (2026-10-22 09:40)"})
GATE = ("Ada chooses the error wording and signs it off before anything is committed.")
DESIGN_GATE = "Ada approves the error wording the designer proposes, at the design stop, before implementation."
STOPPED_AT_DESIGN = "stopped (2026-11-24 10:00): at the design stop, waiting for Ada's answer; see Tried"
DESIGN_FILE = "docs/plans/designs/release-0.3.0-step-4.md"
HELD = "step 4 is stopped at its design Gate"
DESIGN_ACTION = ("the maintainer answers the design the step's Tried line names: /devflow:manage-project "
                 "appends `Cleared YYYY-MM-DD HH:MM: <answer>.` to the Gate, or sets the row back to — to have "
                 "it designed again; then run /devflow:next-step again")


def view(path: str, md: str):
    return session_start.read_plan(path, md)


ARCHIVE_PATH = "docs/archive/release-0.3.0.md"
LATER_PATH = "docs/plans/release-0.5.0.md"
SHIPPED = with_states(CURRENT, {n: "done" for n in range(1, 7)})

ARCHIVED_STATUS = """# Status

## Releases

| Release | What | Plan |
|---|---|---|
| **0.3.0** (done) | median, JSON output, empty-list fix | `docs/archive/release-0.3.0.md` (was `release-next.md`) |
| **0.4.0** (in progress) | mode, range, sum of squares | `docs/plans/release-0.4.0.md` |
"""

THREE_STATUS = f"""# Status

## Releases

| Release | What | Plan |
|---|---|---|
| **0.3.0** (done) | median, JSON output, empty-list fix | `{ARCHIVE_PATH}` |
| **0.4.0** (in progress) | mode, range, sum of squares | `{NEXT_PATH}` |
| **0.5.0** (next) | more | `{LATER_PATH}` |
"""


MEDIAN_ROW = "| 2 Median | coding session | `/devflow:add-feature` |"
MEDIAN_NEEDS = "### 2 — Median\n\n**Files:** `tally/core.py`, `tests/test_core.py`, `docs/BEHAVIOUR.md`.\n**Needs** nothing."
APPROVED_BUDGET = ("$1.00 for the eval runs, cases and judge (this session's own cost not counted); "
                   "approved 2026-10-21 09:00 by the maintainer")
PROPOSED_BUDGET = "$8 (proposed)"
BUDGET_STOP = "step 2 has no approved Budget"
BUDGET_ACTION = ("the maintainer approves the Budget: /devflow:manage-project appends `; approved "
                 "YYYY-MM-DD HH:MM by the maintainer` to the step's Budget line, then run /devflow:next-step again")


def eval_step(plan_md: str, budget: str | None = APPROVED_BUDGET, how: str = "`/run-evals`") -> str:
    assert MEDIAN_ROW in plan_md and MEDIAN_NEEDS in plan_md
    plan_md = plan_md.replace(MEDIAN_ROW, f"| 2 Median | coding session | {how} |")
    if budget is not None:
        plan_md = plan_md.replace(MEDIAN_NEEDS, f"{MEDIAN_NEEDS}\n**Budget:** {budget}")
    return with_states(plan_md, {1: "done"})


def with_skill(project: Path, name: str = "run-evals") -> Path:
    folder = project / ".claude" / "skills" / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
    return project


LOCAL = frozenset({"run-evals"})


class TestNextStep(unittest.TestCase):
    def test_a_coding_session_row_runs_a_project_skill_that_exists(self):
        self.assertEqual(session_start.runner("coding session", "`/run-evals`", LOCAL), ("run-evals", None))
        self.assertEqual(session_start.runner("coding session", "`/run-evals`"), (None, "waits on coding session"))
        self.assertEqual(session_start.runner("maintainer", "`/run-evals`", LOCAL), (None, "waits on maintainer"))
        self.assertEqual(session_start.runner("coding session", "`/other`", LOCAL), (None, "waits on coding session"))
        self.assertEqual(session_start.runner("coding session", "by hand, `/run-evals`", LOCAL),
                         (None, "is done by hand"))
        self.assertEqual(session_start.runner("coding session", "`/devflow:add-feature`", LOCAL),
                         ("add-feature", None))
        plan = view(CURRENT_PATH, eval_step(CURRENT))
        choice = session_start.choose_step(plan, None, local=LOCAL)
        self.assertEqual((choice.number, choice.run, choice.stop), (2, "run-evals", None))
        choice = session_start.choose_step(plan, None)
        self.assertEqual((choice.number, choice.run, choice.stop), (2, None, "step 2 waits on coding session"))

    def test_project_skills_reads_the_project_folder_and_leaves_out_the_run_skills(self):
        project = Path(tempfile.mkdtemp(prefix="devflow-skills-"))
        self.addCleanup(shutil.rmtree, project, ignore_errors=True)
        self.assertEqual(session_start.project_skills(project), frozenset())
        with_skill(project)
        with_skill(project, "add-feature")
        (project / ".claude" / "skills" / "empty").mkdir()
        self.assertEqual(session_start.project_skills(project), LOCAL)

    def test_a_budget_needs_an_amount_and_a_dated_approval(self):
        section = session_start.step_sections
        for budget, approved in ((APPROVED_BUDGET, True), (PROPOSED_BUDGET, False),
                                 ("approved 2026-10-21 by the maintainer", False),
                                 ("$8; not approved 2026-10-21", False),
                                 ("$8; **not** approved 2026-11-01", False),
                                 ("$8 **(proposed)** approved 2026-11-01 if asked", False),
                                 ("$8 for the runs; **approved 2026-11-01** by the maintainer", True),
                                 ("$8 for the runs; not yet approved", False),
                                 ("$8, approved by the maintainer", False),
                                 ("$8 for the runs. Approved 2026-10-21 09:00 by the maintainer", True),
                                 ("approved 2026-10-21: $8 for the runs", True)):
            plan = eval_step(CURRENT, budget)
            self.assertEqual(session_start.budget_approved(section(plan)[2]), approved, budget)
            reasons = session_start.blockers(view(CURRENT_PATH, plan), 2, None, local=LOCAL)
            self.assertEqual(reasons, [] if approved else ["has no approved Budget"], budget)
        self.assertTrue(session_start.budget_approved(section(CURRENT)[2]))

    def test_an_unapproved_budget_stops_the_step_after_the_gate(self):
        plan = view(CURRENT_PATH, eval_step(CURRENT, PROPOSED_BUDGET))
        choice = session_start.choose_step(plan, None, local=LOCAL)
        self.assertEqual((choice.number, choice.run, choice.stop, choice.next_action),
                         (2, None, BUDGET_STOP, BUDGET_ACTION))
        gated = eval_step(CURRENT, PROPOSED_BUDGET).replace(
            MEDIAN_NEEDS, f"{MEDIAN_NEEDS}\n**Gate:** Ada signs off the cases.")
        self.assertEqual(session_start.blockers(view(CURRENT_PATH, gated), 2, None, local=LOCAL),
                         ["is at an uncleared Gate", "has no approved Budget"])

    def test_an_eval_step_in_the_next_plan_needs_its_budget_approved(self):
        nxt = NEXT.replace("| 2 Range | coding session | `/devflow:add-feature` |",
                           "| 2 Range | coding session | `/run-evals` |")
        old = "### 2 — Range\n\n**Files:** `tally/core.py`, `tests/test_core.py`.\n**Needs** nothing."
        self.assertIn(old, nxt)
        stuck = with_states(BLOCKED, {2: "done", 3: "done", 5: "done"})
        for budget, expected in ((APPROVED_BUDGET, (NEXT_PATH, 2, "run-evals", True)),
                                 (PROPOSED_BUDGET, (NEXT_PATH, 3, "add-feature", True))):
            plan = nxt.replace(old, f"{old}\n**Budget:** {budget}")
            choice = session_start.choose_step(view(CURRENT_PATH, stuck), view(NEXT_PATH, plan), local=LOCAL)
            self.assertEqual((choice.plan, choice.number, choice.run, choice.fallback), expected, budget)
            self.assertEqual("2 has no approved Budget" in choice.skipped, budget == PROPOSED_BUDGET, budget)
        project = with_skill(self.project_with(stuck, nxt.replace(old, f"{old}\n**Budget:** {APPROVED_BUDGET}")))
        lines = session_start.next_step_lines(project)
        self.assertEqual((lines[0], lines[-3:]), (f"Plan: {NEXT_PATH} (the next plan)",
                                                   ["Step: 2 Range", f"Budget: {APPROVED_BUDGET}", "Run: /run-evals"]))

    def test_the_flag_prints_the_project_skill_and_the_budget(self):
        project = with_skill(self.project_with(eval_step(CURRENT), None))
        self.assertEqual(session_start.next_step_lines(project), [
            f"Plan: {CURRENT_PATH}",
            "Step: 2 Median",
            f"Budget: {APPROVED_BUDGET}",
            "Run: /run-evals",
        ])
        self.assertEqual(session_start.next_step_lines(project, local=frozenset())[-1],
                         "Stop: step 2 waits on coding session. Next: it waits on coding session.")
        unapproved = with_skill(self.project_with(eval_step(CURRENT, PROPOSED_BUDGET), None))
        self.assertEqual(session_start.next_step_lines(unapproved), [
            f"Plan: {CURRENT_PATH}",
            "Step: 2 Median",
            f"Budget: {PROPOSED_BUDGET}",
            f"Stop: {BUDGET_STOP}. Next: {BUDGET_ACTION}.",
        ])
        feature = self.project_with(eval_step(CURRENT, how="`/devflow:add-feature`"), None)
        self.assertEqual(session_start.next_step_lines(feature)[-2:],
                         [f"Budget: {APPROVED_BUDGET}", "Run: /devflow:add-feature"])

    def test_the_summary_is_unchanged_without_project_skills(self):
        layout = session_start.DEFAULT_LAYOUT
        for plan in (CURRENT, BLOCKED, with_states(CURRENT, {1: "done"})):
            self.assertEqual(session_start.plan_lines(CURRENT_PATH, plan, layout, NEXT_PATH, NEXT, local=LOCAL),
                             session_start.plan_lines(CURRENT_PATH, plan, layout, NEXT_PATH, NEXT))

    def test_the_next_plan_is_the_other_plan_in_a_status_table(self):
        self.assertEqual(session_start.next_plan(TWO_STATUS, CURRENT_PATH), NEXT_PATH)
        self.assertIsNone(session_start.next_plan(STATUS, "docs/plans/release-2.4.0.md"))
        self.assertEqual(session_start.next_plan(TWO_STATUS, None), CURRENT_PATH)

    def test_who_does_what_names_the_skill(self):
        self.assertEqual(session_start.who_rows(CURRENT)[6],
                         ("coding session + maintainer", "`/devflow-release:release`; the maintainer names the version"))
        cases = [
            (("coding session", "`/devflow:fix-bug`"), ("fix-bug", None)),
            (("coding session", "`/devflow:add-feature`"), ("add-feature", None)),
            (("maintainer", "by hand, no candidate"), (None, "is done by hand")),
            (("project manager", "session review"), (None, "is the project manager's")),
            (("coding session", "`/devflow:manage-project`"), (None, "is the project manager's")),
            (("coding session + maintainer", "`/devflow-release:release`; the maintainer names the version"),
             (None, "runs with /devflow-release:release")),
            (("Ada", "she decides on the call"), (None, "waits on Ada")),
            (("maintainer", "`/devflow:add-feature`"), (None, "waits on maintainer")),
        ]
        for (who, how), expected in cases:
            self.assertEqual(session_start.runner(who, how), expected, (who, how))
        plan = CURRENT.replace("| 2 Median | coding session | `/devflow:add-feature` |\n", "")
        self.assertEqual(session_start.blockers(view(CURRENT_PATH, plan), 2, None),
                         ["has no Who does what row"])

    def test_needs_read_own_and_other_plan_numbers(self):
        self.assertEqual(session_start.needs("nothing."), ([], [], False))
        self.assertEqual(session_start.needs("1 and 2 (not 9), `step 7`."), ([1, 2], [], False))
        self.assertEqual(session_start.needs("next-28 (the manager's name), next-2, `v0.3.0-4`."),
                         ([], [("next-28", 28), ("next-2", 2), ("v0.3.0-4", 4)], False))
        self.assertEqual(session_start.needs("every step above, plus green CI."), ([], [], True))
        self.assertEqual(session_start.needs("3. Before 28, the docs."), ([3], [], False))
        self.assertEqual(session_start.step_field(session_start.step_sections(NEXT)[3], "Needs"),
                         "v0.3.0-1.")

    def test_a_conditional_need_still_waits(self):
        self.assertEqual(session_start.needs("44 (room in add-feature, if it changes), 46."), ([44, 46], [], False))
        old = "### 2 — Median\n\n**Files:** `tally/core.py`, `tests/test_core.py`, `docs/BEHAVIOUR.md`.\n**Needs** nothing."
        self.assertIn(old, CURRENT)
        plan = CURRENT.replace(old, old.replace("nothing.", "1 (room in add-feature, if it changes)."))
        self.assertEqual(session_start.blockers(view(CURRENT_PATH, plan), 2, None), ["needs 1"])
        self.assertEqual(session_start.blockers(view(CURRENT_PATH, with_states(plan, {1: "done"})), 2, None), [])

    def test_a_gate_blocks_until_cleared(self):
        self.assertEqual(session_start.step_field(session_start.step_sections(CURRENT)[4], "Gate"), GATE)
        self.assertEqual(session_start.blockers(view(CURRENT_PATH, CURRENT), 4, None),
                         ["is at an uncleared Gate"])
        cleared = CURRENT.replace(f"**Gate:** {GATE}", "**Gate:** cleared 2026-10-21: Ada chose the wording.")
        self.assertEqual(session_start.blockers(view(CURRENT_PATH, cleared), 4, None), [])
        uncleared = CURRENT.replace(f"**Gate:** {GATE}", "**Gate:** uncleared until Ada answers.")
        self.assertEqual(session_start.blockers(view(CURRENT_PATH, uncleared), 4, None),
                         ["is at an uncleared Gate"])

    def test_a_gate_at_the_design_stop_lets_the_step_start(self):
        for words in (DESIGN_GATE, "Ada approves the wording before implementation.",
                      "Ada approves the wording before the implementation.",
                      "At the design stop, Ada approves the wording."):
            plan = with_states(CURRENT.replace(f"**Gate:** {GATE}", f"**Gate:** {words}"),
                               {1: "done", 2: "done", 3: "done"})
            self.assertEqual(session_start.blockers(view(CURRENT_PATH, plan), 4, None), [], words)
            choice = session_start.choose_step(view(CURRENT_PATH, plan), view(NEXT_PATH, NEXT))
            self.assertEqual((choice.number, choice.run, choice.stop, choice.gate),
                             (4, "add-feature", None, None), words)

    def test_a_gate_before_the_step_starts_still_blocks(self):
        for words in ("Ada writes the error wording into this step.", GATE):
            plan = with_states(CURRENT.replace(f"**Gate:** {GATE}", f"**Gate:** {words}"),
                               {1: "done", 2: "done", 3: "done"})
            choice = session_start.choose_step(view(CURRENT_PATH, plan), None)
            self.assertEqual((choice.number, choice.run, choice.gate), (4, None, words), words)

    def test_not_cleared_is_not_cleared(self):
        for words in ("not cleared yet: Ada writes the wording.",
                      "Ada writes the wording; not cleared 2026-10-21.",
                      "uncleared until Ada answers.",
                      "Ada writes the wording. Cleared? Not yet.",
                      "Ada writes the wording, not before implementation.",
                      DESIGN_GATE.replace("at the design stop, before implementation", "not at the design stop")):
            plan = CURRENT.replace(f"**Gate:** {GATE}", f"**Gate:** {words}")
            self.assertEqual(session_start.blockers(view(CURRENT_PATH, plan), 4, None),
                             ["is at an uncleared Gate"], words)

    def test_a_dated_clear_clears_both_kinds(self):
        for words in ("Ada writes the wording. Cleared 2026-10-21 09:00: Ada wrote it.",
                      "Ada writes the wording. **Cleared 2026-10-21: done.**",
                      "cleared 2026-10-21: Ada chose the wording.",
                      f"{DESIGN_GATE} Cleared 2026-10-21: approved."):
            plan = CURRENT.replace(f"**Gate:** {GATE}", f"**Gate:** {words}")
            self.assertEqual(session_start.blockers(view(CURRENT_PATH, plan), 4, None), [], words)

    def design_gated(self, row4: str, gate: str = DESIGN_GATE) -> str:
        return with_states(CURRENT.replace(f"**Gate:** {GATE}", f"**Gate:** {gate}"),
                           {1: "done", 2: "done", 3: "done", 4: row4})

    def test_a_step_stopped_at_its_design_gate_is_not_offered_again(self):
        plan = self.design_gated(STOPPED_AT_DESIGN)
        choice = session_start.choose_step(view(CURRENT_PATH, plan), view(NEXT_PATH, NEXT))
        self.assertEqual((choice.number, choice.run, choice.gate), (4, None, DESIGN_GATE))
        self.assertEqual(choice.stop, HELD)
        self.assertEqual(choice.next_action, DESIGN_ACTION)
        self.assertEqual(session_start.blockers(view(CURRENT_PATH, plan), 4, None),
                         ["is stopped at its design Gate"])

    def test_a_rerun_does_not_start_a_fresh_designer_on_a_stopped_design(self):
        for row in (STOPPED_AT_DESIGN, "stopped 2026-11-24: Gate, see Tried",
                    "Stopped (2026-11-24 10:00): design ready for Ada; see Tried"):
            plan = self.design_gated(row)
            self.assertIsNone(session_start.choose_step(view(CURRENT_PATH, plan), None).run, row)
            self.assertEqual(session_start.next_step_lines(self.project_with(plan, None)), [
                f"Plan: {CURRENT_PATH}",
                "Step: 4 Reject non-numbers",
                f"Gate: {DESIGN_GATE}",
                f"Stop: {HELD}. Next: {DESIGN_ACTION}.",
            ], row)

    def test_a_cleared_design_gate_offers_the_step_with_its_approved_design(self):
        plan = self.design_gated(STOPPED_AT_DESIGN, f"{DESIGN_GATE} Cleared 2026-11-24 11:00: approved.")
        choice = session_start.choose_step(view(CURRENT_PATH, plan), None)
        self.assertEqual((choice.number, choice.run, choice.stop), (4, "add-feature", None))
        project = self.project_with(plan, None)
        (project / DESIGN_FILE).parent.mkdir(parents=True)
        (project / DESIGN_FILE).write_text("# Design\n", encoding="utf-8")
        self.assertEqual(session_start.next_step_lines(project), [
            f"Plan: {CURRENT_PATH}",
            "Step: 4 Reject non-numbers",
            f"Last state: {STOPPED_AT_DESIGN}",
            f"Design: {DESIGN_FILE}",
            "Run: /devflow:add-feature",
        ])

    def test_a_design_gated_step_cut_off_or_reset_is_offered_again(self):
        for row in ("stopped (2026-11-24 10:00): cut off by the usage limit; retake it", "—"):
            plan = self.design_gated(row)
            choice = session_start.choose_step(view(CURRENT_PATH, plan), None)
            self.assertEqual((choice.number, choice.run), (4, "add-feature"), row)
        project = self.project_with(self.design_gated("—"), None)
        (project / DESIGN_FILE).parent.mkdir(parents=True)
        (project / DESIGN_FILE).write_text("# Design\n", encoding="utf-8")
        self.assertNotIn(f"Design: {DESIGN_FILE}", session_start.next_step_lines(project))

    def test_not_yet_cleared_is_not_cleared(self):
        for words in ("Ada writes the wording; not yet cleared 2026-11-24.",
                      "Ada writes the wording. Not yet cleared 2026-11-24 10:00.",
                      "Ada writes the wording, never cleared 2026-11-24."):
            plan = CURRENT.replace(f"**Gate:** {GATE}", f"**Gate:** {words}")
            self.assertEqual(session_start.blockers(view(CURRENT_PATH, plan), 4, None),
                             ["is at an uncleared Gate"], words)
        plan = CURRENT.replace(f"**Gate:** {GATE}", f"**Gate:** {GATE} Cleared 2026-11-24 10:00: yes.")
        self.assertEqual(session_start.blockers(view(CURRENT_PATH, plan), 4, None), [])

    def test_a_bolded_negation_is_not_cleared(self):
        for words in ("Ada writes the wording; **not** cleared 2026-11-01.",
                      "Ada writes the wording. **(pending)** cleared 2026-11-01 if approved.",
                      "Ada writes the wording, **not yet** cleared 2026-11-01."):
            plan = CURRENT.replace(f"**Gate:** {GATE}", f"**Gate:** {words}")
            self.assertEqual(session_start.blockers(view(CURRENT_PATH, plan), 4, None),
                             ["is at an uncleared Gate"], words)
        held = self.design_gated(STOPPED_AT_DESIGN, f"{DESIGN_GATE} **not** cleared 2026-11-24 11:00.")
        self.assertEqual(session_start.blockers(view(CURRENT_PATH, held), 4, None),
                         ["is stopped at its design Gate"])

    def test_the_flag_names_a_design_gated_step(self):
        plan = with_states(CURRENT.replace(f"**Gate:** {GATE}", f"**Gate:** {DESIGN_GATE}"),
                           {1: "done", 2: "done", 3: "done"})
        self.assertEqual(session_start.next_step_lines(self.project_with(plan, None)),
                         [f"Plan: {CURRENT_PATH}", "Step: 4 Reject non-numbers", "Run: /devflow:add-feature"])

    def test_files_overlap_by_path_folder_and_glob_and_skip_the_map(self):
        line = ("`tally/core.py`, `docs/BEHAVIOUR.md`, `CHANGELOG.md`, `docs/STATUS.md`, "
                "`docs/plans/release-0.4.0.md`, `docs/plans/` (new), `src\\a.py`, `./b.py`")
        self.assertEqual(session_start.step_files(line), ["tally/core.py", "src/a.py", "b.py"])
        self.assertTrue(session_start.overlaps(["tally/core.py"], ["tests/x.py", "tally/core.py"]))
        self.assertTrue(session_start.overlaps(["evals/cases/"], ["evals/cases/x/case.yaml"]))
        self.assertTrue(session_start.overlaps(["evals/cases/x/case.yaml"], ["evals/cases/"]))
        self.assertTrue(session_start.overlaps(["evals/cases/trigger/next-step-*"],
                                               ["evals/cases/trigger/next-step-1-fires/case.yaml"]))
        self.assertTrue(session_start.overlaps(["skills/next-step/SKILL.md"], ["skills/*/SKILL.md"]))
        self.assertFalse(session_start.overlaps(["tally/core.py"], ["tally/cli.py", "evals/cases/"]))
        self.assertFalse(session_start.overlaps([], ["tally/core.py"]))

    def test_files_skip_the_map_index_and_its_area_files(self):
        line = ("`tally/core.py`, `docs/BEHAVIOUR.md`, `docs/behaviour/guard.md`, `docs/behaviour/`, "
                "`docs/behaviour`, `docs/behaviour/*.md`, `./docs/behaviour/evals.md`, "
                "`docs\\behaviour\\ci-check.md`, `docs/behaviours.md`, `docs/behaviour-notes/x.md`")
        self.assertEqual(session_start.step_files(line),
                         ["tally/core.py", "docs/behaviours.md", "docs/behaviour-notes/x.md"])

    def test_takes_the_next_open_step(self):
        choice = session_start.choose_step(view(CURRENT_PATH, CURRENT), view(NEXT_PATH, NEXT))
        self.assertEqual((choice.plan, choice.number, choice.title, choice.run, choice.stop, choice.fallback),
                         (CURRENT_PATH, 1, "Fix #3: average of an empty list", "fix-bug", None, False))
        plan = with_states(CURRENT, {1: "done: fixed", 2: "stopped 2026-10-21: red after two rounds"})
        choice = session_start.choose_step(view(CURRENT_PATH, plan), None)
        self.assertEqual((choice.number, choice.run, choice.note),
                         (2, "add-feature", "stopped 2026-10-21: red after two rounds"))
        claimed = with_states(CURRENT, {1: "in progress (2026-10-22 09:30)"})
        self.assertEqual(session_start.choose_step(view(CURRENT_PATH, claimed), None).number, 2)

    def test_stops_at_a_gate_and_says_what_next(self):
        plan = with_states(CURRENT, {1: "done", 2: "done", 3: "done"})
        choice = session_start.choose_step(view(CURRENT_PATH, plan), view(NEXT_PATH, NEXT))
        self.assertEqual((choice.number, choice.run, choice.gate, choice.fallback),
                         (4, None, GATE, False))
        self.assertEqual(choice.stop, "step 4 is at an uncleared Gate")
        self.assertEqual(choice.next_action, "the maintainer does what the Gate line says, then runs "
                                             "/devflow:next-step again")

    def test_stops_at_a_by_hand_step(self):
        plan = with_states(CURRENT.replace("`/devflow-release:release`; the maintainer names the version",
                                           "by hand, no candidate; the maintainer names the version"),
                           {n: "done" for n in range(1, 6)})
        choice = session_start.choose_step(view(CURRENT_PATH, plan), None)
        self.assertEqual((choice.number, choice.run), (6, None))
        self.assertEqual(choice.stop, f"no step of {CURRENT_PATH} can start: 6 is done by hand")
        self.assertEqual(choice.next_action, "the maintainer does it by hand, as the plan says")

    def test_a_domain_skill_row_names_its_plugin(self):
        self.assertEqual(session_start.runner("coding session", "`/devflow-release:release`"),
                         (None, "runs with /devflow-release:release"))
        self.assertEqual(session_start.runner("coding session", "`/devflow-ui:review-ui`"),
                         (None, "runs with /devflow-ui:review-ui"))
        self.assertEqual(session_start.runner("coding session", "`/devflow-x:fix-bug`"),
                         (None, "runs with /devflow-x:fix-bug"))
        plan = with_states(CURRENT, {n: "done" for n in range(1, 6)})
        choice = session_start.choose_step(view(CURRENT_PATH, plan), None)
        self.assertEqual((choice.number, choice.run), (6, None))
        self.assertEqual(choice.stop, f"no step of {CURRENT_PATH} can start: 6 runs with /devflow-release:release")
        self.assertEqual(choice.next_action, "the maintainer runs /devflow-release:release when ready")

    def test_an_old_skill_name_names_its_new_home(self):
        for old, new in (("/devflow:release", "/devflow-release:release"),
                         ("/devflow:review-ui", "/devflow-ui:review-ui")):
            self.assertEqual(session_start.runner("coding session + maintainer", f"`{old}`"),
                             (None, f"moved to {new}"), old)
            plan = with_states(CURRENT.replace("`/devflow-release:release`", f"`{old}`"),
                               {n: "done" for n in range(1, 6)})
            choice = session_start.choose_step(view(CURRENT_PATH, plan), None)
            self.assertEqual(choice.stop, f"no step of {CURRENT_PATH} can start: 6 moved to {new}", old)
            self.assertEqual(choice.next_action, f"the maintainer runs {new} when ready", old)

    def test_every_step_done(self):
        plan = with_states(CURRENT, {n: "done" for n in range(1, 7)})
        choice = session_start.choose_step(view(CURRENT_PATH, plan), view(NEXT_PATH, NEXT))
        self.assertEqual((choice.number, choice.run, choice.fallback), (None, None, False))
        self.assertEqual(choice.stop, f"every step of {CURRENT_PATH} is done")
        self.assertEqual(choice.next_action, "run /devflow:manage-project to close the plan")

    def test_falls_back_to_the_next_plans_first_ready_step(self):
        choice = session_start.choose_step(view(CURRENT_PATH, BLOCKED), view(NEXT_PATH, NEXT))
        self.assertEqual((choice.plan, choice.number, choice.title, choice.run, choice.fallback),
                         (NEXT_PATH, 3, "Sum of squares", "add-feature", True))
        self.assertEqual(choice.why, ["4 is at an uncleared Gate", "6 runs with /devflow-release:release"])
        self.assertEqual(choice.skipped, ["1 needs v0.3.0-4",
                                          f"2 overlaps step 2 of {CURRENT_PATH} in progress"])
        no_files = BLOCKED.replace("**Files:** `tally/core.py`, `tests/test_core.py`, `docs/BEHAVIOUR.md`.\n"
                                   "**Needs** nothing.\n\n### 3", "**Needs** nothing.\n\n### 3")
        choice = session_start.choose_step(view(CURRENT_PATH, no_files), view(NEXT_PATH, NEXT))
        self.assertEqual((choice.plan, choice.run, choice.fallback), (CURRENT_PATH, None, False))
        self.assertIn(f"3 overlaps step 2 of {CURRENT_PATH} in progress", choice.skipped)
        missing = NEXT.replace("**Files:** `tally/stats.py` (new), `tests/test_stats.py` (new), "
                               "`docs/BEHAVIOUR.md`, `CHANGELOG.md`.\n", "")
        choice = session_start.choose_step(view(CURRENT_PATH, BLOCKED), view(NEXT_PATH, missing))
        self.assertIn("3 has no Files line", choice.skipped)
        self.assertEqual((choice.plan, choice.run), (CURRENT_PATH, None))

    def test_other_plan_needs_read_against_the_current_plan(self):
        nxt = view(NEXT_PATH, NEXT)
        self.assertEqual(session_start.blockers(nxt, 1, view(CURRENT_PATH, CURRENT)), ["needs v0.3.0-4"])
        self.assertEqual(session_start.blockers(nxt, 1, None), ["needs v0.3.0-4"])
        self.assertEqual(session_start.blockers(nxt, 3, view(CURRENT_PATH, BLOCKED)), [])
        self.assertEqual(session_start.blockers(nxt, 3, view(CURRENT_PATH, CURRENT)), ["needs v0.3.0-1"])
        gate_done = with_states(BLOCKED, {4: "done"})
        choice = session_start.choose_step(view(CURRENT_PATH, gate_done), nxt)
        self.assertEqual((choice.plan, choice.number, choice.why), (NEXT_PATH, 1, ["6 runs with /devflow-release:release"]))
        self.assertEqual(session_start.blockers(nxt, 4, None), ["is done by hand", "needs 1, 2, 3"])

    def test_no_next_plan_stops_with_the_reasons(self):
        choice = session_start.choose_step(view(CURRENT_PATH, BLOCKED), None)
        self.assertEqual((choice.plan, choice.number, choice.run, choice.gate), (CURRENT_PATH, 4, None, GATE))
        self.assertEqual(choice.stop, f"no step of {CURRENT_PATH} can start: 4 is at an uncleared Gate; "
                                      "6 runs with /devflow-release:release")
        self.assertEqual(choice.next_action, "the maintainer does what the Gate line says, then runs "
                                             "/devflow:next-step again")
        every = with_states(CURRENT, {n: "in progress (x)" for n in range(1, 7)})
        choice = session_start.choose_step(view(CURRENT_PATH, every), None)
        self.assertEqual(choice.stop, f"no step of {CURRENT_PATH} can start: every open step is in progress")
        self.assertEqual(choice.next_action, "the steps in progress land first")

    def test_the_summary_line_shows_the_fallback(self):
        lines = session_start.plan_lines(CURRENT_PATH, BLOCKED, session_start.DEFAULT_LAYOUT, NEXT_PATH, NEXT)
        self.assertEqual(lines, [
            f"Plan: {CURRENT_PATH}",
            f"Next open step in Order: 3 Sum of squares, from the next plan {NEXT_PATH} (no step of "
            f"{CURRENT_PATH} can start: 4 is at an uncleared Gate; 6 runs with /devflow-release:release)",
            "In progress (claimed by another tab, don't take): 2 Median; 3 JSON output; 5 Top N",
        ])
        stuck = with_states(NEXT, {3: "in progress (2026-10-22 09:50)"})
        lines = session_start.plan_lines(CURRENT_PATH, BLOCKED, session_start.DEFAULT_LAYOUT, NEXT_PATH, stuck)
        self.assertEqual(lines[1], f"Next open step in Order: none can start in {CURRENT_PATH} or the next plan, "
                                   f"{NEXT_PATH} (4 is at an uncleared Gate; 6 runs with /devflow-release:release; "
                                   f"next plan: 1 needs v0.3.0-4; 2 overlaps step 2 of {CURRENT_PATH} in progress; "
                                   "4 is done by hand)")

    def test_the_summary_is_unchanged_when_the_current_plan_can_start(self):
        layout = session_start.DEFAULT_LAYOUT
        for plan in (CURRENT, with_states(CURRENT, {1: "done", 2: "in progress (x)"}),
                     with_states(CURRENT, {1: "done", 2: "done", 3: "done"}),
                     with_states(CURRENT, {n: "done" for n in range(1, 7)})):
            self.assertEqual(session_start.plan_lines(CURRENT_PATH, plan, layout, NEXT_PATH, NEXT),
                             session_start.plan_lines(CURRENT_PATH, plan, layout))
        self.assertEqual(session_start.plan_lines(CURRENT_PATH, BLOCKED, layout, NEXT_PATH, None),
                         session_start.plan_lines(CURRENT_PATH, BLOCKED, layout))
        self.assertEqual(session_start.plan_lines(CURRENT_PATH, BLOCKED, layout)[1],
                         "Next open step in Order: 4 Reject non-numbers")

    def project_with(self, current: str, nxt: str | None = NEXT, config: dict | None = None) -> Path:
        project = Path(tempfile.mkdtemp(prefix="devflow-next-"))
        self.addCleanup(shutil.rmtree, project, ignore_errors=True)
        (project / "docs" / "plans").mkdir(parents=True)
        (project / "docs" / "STATUS.md").write_text(TWO_STATUS, encoding="utf-8")
        (project / CURRENT_PATH).write_text(current, encoding="utf-8")
        if nxt is not None:
            (project / NEXT_PATH).write_text(nxt, encoding="utf-8")
        if config is not None:
            (project / ".claude").mkdir()
            (project / ".claude" / "devflow.json").write_text(json.dumps(config), encoding="utf-8")
        return project

    def test_the_models_line_follows_the_fallback_step(self):
        layout = session_start.Layout({"models": {}})
        text = session_start.report(lambda argv: None, self.project_with(BLOCKED), layout)
        self.assertIn(f"\nModels: step 3's Model line moves implementer. {VIEW}", text)
        text = session_start.report(lambda argv: None, self.project_with(CURRENT), layout)
        self.assertIn(f"\nModels: board, every role on its default. {VIEW}", text)

    def test_the_flag_lines_for_a_fallback_and_a_stop(self):
        self.assertEqual(session_start.next_step_lines(self.project_with(BLOCKED)), [
            f"Plan: {NEXT_PATH} (the next plan)",
            f"Why: no step of {CURRENT_PATH} can start: 4 is at an uncleared Gate; 6 runs with /devflow-release:release",
            f"Skipped: 1 needs v0.3.0-4; 2 overlaps step 2 of {CURRENT_PATH} in progress",
            "Step: 3 Sum of squares",
            "Run: /devflow:add-feature",
        ])
        self.assertEqual(session_start.next_step_lines(self.project_with(BLOCKED, None)), [
            f"Plan: {CURRENT_PATH}",
            "Step: 4 Reject non-numbers",
            f"Gate: {GATE}",
            f"Stop: no step of {CURRENT_PATH} can start: 4 is at an uncleared Gate; 6 runs with "
            "/devflow-release:release. Next: the maintainer does what the Gate line says, then runs "
            "/devflow:next-step again.",
        ])
        self.assertEqual(session_start.next_step_lines(self.project_with("no plan here", None)), [
            f"Plan: {CURRENT_PATH}",
            f"Stop: couldn't read the Order and Status of {CURRENT_PATH}. Next: run /devflow:manage-project.",
        ])

    def test_the_summary_and_the_flag_agree_on_an_archived_need(self):
        project = Path(tempfile.mkdtemp(prefix="devflow-next-"))
        self.addCleanup(shutil.rmtree, project, ignore_errors=True)
        (project / "docs" / "plans").mkdir(parents=True)
        (project / "docs" / "archive").mkdir(parents=True)
        (project / "docs" / "STATUS.md").write_text(THREE_STATUS, encoding="utf-8")
        (project / ARCHIVE_PATH).write_text(SHIPPED, encoding="utf-8")
        (project / NEXT_PATH).write_text(with_states(NEXT, {2: "in progress (x)", 3: "in progress (y)"}),
                                         encoding="utf-8")
        (project / LATER_PATH).write_text(CURRENT, encoding="utf-8")
        text = session_start.report(lambda argv: None, project, session_start.DEFAULT_LAYOUT)
        self.assertIn("\nNext open step in Order: 1 Mode\n", text)
        self.assertNotIn("from the next plan", text)
        self.assertEqual(session_start.next_step_lines(project)[:3],
                         [f"Plan: {NEXT_PATH}", "Step: 1 Mode", "Run: /devflow:add-feature"])

    def test_a_need_on_an_archived_plan_reads_its_status(self):
        nxt = view(NEXT_PATH, NEXT)
        shipped = view(ARCHIVE_PATH, SHIPPED)
        self.assertEqual(session_start.blockers(nxt, 1, None, archived=(shipped,)), [])
        self.assertEqual(session_start.blockers(nxt, 1, None, archived=(view(ARCHIVE_PATH, CURRENT),)),
                         ["needs v0.3.0-4"])
        self.assertEqual(session_start.blockers(nxt, 1, None), ["needs v0.3.0-4"])
        choice = session_start.choose_step(nxt, None, archived=(shipped,))
        self.assertEqual((choice.plan, choice.number, choice.run, choice.fallback), (NEXT_PATH, 1, "add-feature", False))

    def test_a_need_names_its_plan_by_release_name_or_former_name(self):
        nxt = view(NEXT_PATH, NEXT.replace("`v0.3.0-4`", "next-4"))
        old = session_start.read_plan(ARCHIVE_PATH, SHIPPED, ("release-next",))
        decoy = view("docs/archive/next.md", SHIPPED)
        self.assertEqual(session_start.blockers(nxt, 1, None, archived=(decoy, old)), [])
        self.assertEqual(session_start.blockers(nxt, 1, None, archived=(decoy,)), ["needs next-4"])
        twin = session_start.read_plan("docs/archive/release-0.3.1.md", SHIPPED, ("release-next",))
        self.assertEqual(session_start.blockers(nxt, 1, None, archived=(old, twin)), ["needs next-4"])
        self.assertEqual(session_start.blockers(nxt, 1, view(CURRENT_PATH, SHIPPED)), ["needs next-4"])

    def test_a_renamed_open_plan_is_read_by_its_former_name(self):
        status = TWO_STATUS.replace("`docs/plans/release-0.3.0.md`", "`docs/plans/release-0.3.0.md` (was `release-next.md`)")
        project = Path(tempfile.mkdtemp(prefix="devflow-next-"))
        self.addCleanup(shutil.rmtree, project, ignore_errors=True)
        (project / "docs" / "plans").mkdir(parents=True)
        (project / "docs" / "STATUS.md").write_text(status, encoding="utf-8")
        (project / CURRENT_PATH).write_text(BLOCKED, encoding="utf-8")
        (project / NEXT_PATH).write_text(NEXT.replace("v0.3.0-1", "next-1"), encoding="utf-8")
        text = session_start.report(lambda argv: None, project, session_start.DEFAULT_LAYOUT)
        self.assertIn(f"Next open step in Order: 3 Sum of squares, from the next plan {NEXT_PATH}", text)
        lines = session_start.next_step_lines(project)
        self.assertEqual((lines[0], lines[-2:]), (f"Plan: {NEXT_PATH} (the next plan)",
                                                   ["Step: 3 Sum of squares", "Run: /devflow:add-feature"]))

    def test_former_names_come_from_the_status_row(self):
        self.assertEqual(session_start.former_names(ARCHIVED_STATUS), {ARCHIVE_PATH: ("release-next",)})
        self.assertEqual(session_start.former_names(TWO_STATUS), {})


class TestMain(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp(prefix="devflow-session-"))

    def tearDown(self):
        shutil.rmtree(self.project, ignore_errors=True)

    def run_hook(self, input: str = "") -> subprocess.CompletedProcess:
        env = hook_env(self.project, self.project)
        return subprocess.run([sys.executable, str(SESSION_PATH)], capture_output=True, input=input,
                              text=True, encoding="utf-8", env=env, timeout=60)

    def test_silent_without_a_config(self):
        result = self.run_hook()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_reports_with_a_config_and_names_a_missing_profile(self):
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "devflow.json").write_text(
            json.dumps({"name": "Notes"}), encoding="utf-8")
        result = self.run_hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("Notes session start"))
        self.assertIn("Plan: none found in docs/STATUS.md.", result.stdout)
        self.assertIn("Run /devflow:setup", result.stdout)
        self.assertIn("\nModels: the plugin's pins (no board in .claude/devflow.json). Full view: python ",
                      result.stdout)
        (self.project / ".claude" / "devflow.md").write_text("# profile\n", encoding="utf-8")
        self.assertNotIn("Run /devflow:setup", self.run_hook().stdout)

    def test_prints_the_models_line_for_a_board(self):
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "devflow.json").write_text(
            json.dumps({"name": "Notes", "models": {"designer": "Sonnet, medium"}}), encoding="utf-8")
        result = self.run_hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("\nModels: board moves designer to sonnet, medium. Full view: python ", result.stdout)

    def test_warns_when_the_session_model_differs(self):
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "devflow.json").write_text(json.dumps({"name": "Notes"}), encoding="utf-8")
        warning = "This session runs on opus; the orchestrator default is sonnet (/model switches it)."
        hook = json.dumps({"hook_event_name": "SessionStart", "source": "startup", "model": "claude-opus-4-7"})
        result = self.run_hook(hook)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertIn(warning, result.stdout)
        for text in ("not json", json.dumps({"model": 3}), ""):
            result = self.run_hook(text)
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            self.assertNotIn("This session runs on", result.stdout)

    def test_an_open_stdin_pipe_does_not_stall_the_commands(self):
        subprocess.run(["git", "init", "-q"], cwd=self.project, check=True, capture_output=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"],
                       cwd=self.project, check=True, capture_output=True)
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "devflow.json").write_text(json.dumps({"name": "Notes"}), encoding="utf-8")
        env = hook_env(self.project, self.project)
        child = subprocess.Popen([sys.executable, str(SESSION_PATH)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                 encoding="utf-8", env=env)
        try:
            child.stdin.write(json.dumps({"hook_event_name": "SessionStart", "model": "claude-opus-4-7"}))
            child.stdin.flush()
            started = time.monotonic()
            child.wait(timeout=30)
            elapsed = time.monotonic() - started
            out, err = child.stdout.read(), child.stderr.read()
        finally:
            if child.poll() is None:
                child.kill()
            child.stdin.close()
            child.stdout.close()
            child.stderr.close()
        self.assertEqual((child.returncode, err), (0, ""))
        self.assertLess(elapsed, 8)
        self.assertIn("Branch: ", out)
        self.assertNotIn("Branch: unknown", out)
        self.assertIn("This session runs on opus;", out)

    def test_an_unknown_argument_prints_the_usage_and_exits_2(self):
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "devflow.json").write_text(json.dumps({"name": "tally"}), encoding="utf-8")
        for args in (["--bogus"], ["--next-step", "extra"]):
            result = self.run_in(self.project, *args)
            self.assertEqual(result.returncode, 2, args)
            self.assertEqual(result.stdout, "", args)
            self.assertIn("usage: session_start.py [--next-step]", result.stderr, args)

    def run_next_step(self) -> subprocess.CompletedProcess:
        env = hook_env(self.project, self.project)
        return subprocess.run([sys.executable, str(SESSION_PATH), "--next-step"], capture_output=True, input="",
                              text=True, encoding="utf-8", env=env, timeout=60)

    def test_next_step_flag_prints_the_step(self):
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "devflow.json").write_text(json.dumps({"name": "tally"}), encoding="utf-8")
        (self.project / "docs" / "plans").mkdir(parents=True)
        (self.project / "docs" / "STATUS.md").write_text(TWO_STATUS, encoding="utf-8")
        (self.project / CURRENT_PATH).write_text(with_states(CURRENT, {1: "done: fixed"}), encoding="utf-8")
        result = self.run_next_step()
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout, f"Plan: {CURRENT_PATH}\nStep: 2 Median\nRun: /devflow:add-feature\n")

    def test_next_step_flag_names_a_domain_skill_and_a_moved_one(self):
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "devflow.json").write_text(json.dumps({"name": "tally"}), encoding="utf-8")
        (self.project / "docs" / "plans").mkdir(parents=True)
        (self.project / "docs" / "STATUS.md").write_text(TWO_STATUS, encoding="utf-8")
        cases = (("`/devflow-release:release`", "6 runs with /devflow-release:release",
                  "/devflow-release:release"),
                 ("`/devflow:release`", "6 moved to /devflow-release:release", "/devflow-release:release"),
                 ("`/devflow:review-ui`", "6 moved to /devflow-ui:review-ui", "/devflow-ui:review-ui"))
        for how, reason, skill in cases:
            plan = with_states(CURRENT.replace("`/devflow-release:release`", how), {n: "done" for n in range(1, 6)})
            (self.project / CURRENT_PATH).write_text(plan, encoding="utf-8")
            result = self.run_next_step()
            self.assertEqual((result.returncode, result.stderr), (0, ""), how)
            self.assertIn(f"Stop: no step of {CURRENT_PATH} can start: {reason}. "
                          f"Next: the maintainer runs {skill} when ready.\n", result.stdout, how)

    def eval_project(self, budget: str) -> None:
        (self.project / ".claude").mkdir(exist_ok=True)
        (self.project / ".claude" / "devflow.json").write_text(json.dumps({"name": "tally"}), encoding="utf-8")
        (self.project / "docs" / "plans").mkdir(parents=True, exist_ok=True)
        (self.project / "docs" / "STATUS.md").write_text(TWO_STATUS, encoding="utf-8")
        (self.project / CURRENT_PATH).write_text(eval_step(CURRENT, budget), encoding="utf-8")

    def test_next_step_flag_runs_a_project_skill_with_its_budget(self):
        self.eval_project(APPROVED_BUDGET)
        result = self.run_next_step()
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout, f"Plan: {CURRENT_PATH}\nStep: 2 Median\nBudget: {APPROVED_BUDGET}\n"
                                        "Stop: step 2 waits on coding session. Next: it waits on coding session.\n")
        with_skill(self.project)
        result = self.run_next_step()
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout, f"Plan: {CURRENT_PATH}\nStep: 2 Median\nBudget: {APPROVED_BUDGET}\n"
                                        "Run: /run-evals\n")

    def test_next_step_flag_stops_at_an_unapproved_budget(self):
        for budget in (PROPOSED_BUDGET, "$8; not approved 2026-10-21", "approved 2026-10-21 by the maintainer"):
            self.eval_project(budget)
            with_skill(self.project)
            result = self.run_next_step()
            self.assertEqual((result.returncode, result.stderr), (0, ""), budget)
            self.assertEqual(result.stdout, f"Plan: {CURRENT_PATH}\nStep: 2 Median\nBudget: {budget}\n"
                                            f"Stop: {BUDGET_STOP}. Next: {BUDGET_ACTION}.\n", budget)

    def test_next_step_flag_reads_project_skills_from_the_clone_never_the_store(self):
        main = self.project / "main"
        store = self.tally_store()
        (store / CURRENT_PATH).write_text(eval_step(CURRENT), encoding="utf-8")
        with_skill(store)
        link(main / ".git", store)
        wt = worktree(main, self.project / "wt")
        result = self.run_in(wt, "--next-step")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertIn("Stop: step 2 waits on coding session.", result.stdout)
        with_skill(wt)
        result = self.run_in(wt, "--next-step")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertTrue(result.stdout.endswith("Run: /run-evals\n"), result.stdout)

    def test_next_step_flag_without_a_config(self):
        result = self.run_next_step()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, f"No .claude/devflow.json in {self.project}: run /devflow:setup first.\n")

    def test_reports_with_a_config_that_has_a_byte_order_mark(self):
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "devflow.json").write_bytes(
            b"\xef\xbb\xbf" + json.dumps({"name": "Notes", "models": {"designer": "Sonnet, medium"}}).encode("utf-8"))
        result = self.run_hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("Notes session start"))
        self.assertIn("\nModels: board moves designer to sonnet, medium. Full view: python ", result.stdout)

    def test_next_step_flag_reads_a_config_that_has_a_byte_order_mark(self):
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "devflow.json").write_bytes(
            b"\xef\xbb\xbf" + json.dumps({"name": "tally"}).encode("utf-8"))
        (self.project / "docs" / "plans").mkdir(parents=True)
        (self.project / "docs" / "STATUS.md").write_text(TWO_STATUS, encoding="utf-8")
        (self.project / CURRENT_PATH).write_text(with_states(CURRENT, {1: "done: fixed"}), encoding="utf-8")
        result = self.run_next_step()
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout, f"Plan: {CURRENT_PATH}\nStep: 2 Median\nRun: /devflow:add-feature\n")

    def run_in(self, project: Path, *args: str) -> subprocess.CompletedProcess:
        env = hook_env(project, self.project)
        env["DEVFLOW_HOME"] = str(self.project / "home")
        return subprocess.run([sys.executable, str(SESSION_PATH), *args], capture_output=True, input="",
                              text=True, encoding="utf-8", env=env, timeout=60)

    def tally_store(self) -> Path:
        store = make_store(self.project / "home" / "projects" / "tally", {"name": "tally"})
        (store / "docs" / "plans").mkdir(parents=True)
        (store / "docs" / "STATUS.md").write_text(TWO_STATUS, encoding="utf-8")
        (store / CURRENT_PATH).write_text(with_states(CURRENT, {1: "done: fixed"}), encoding="utf-8")
        return store

    def store_line(self, store: Path) -> str:
        return (f"Store: local-only; devflow's files for this clone are in {store}, at their in-repo paths "
                "(.claude/devflow.md, .claude/devflow.json, docs/BEHAVIOUR.md, docs/STATUS.md, docs/plans/).")

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_a_linked_worktree_reads_the_store(self):
        main = self.project / "main"
        main.mkdir()
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(git + ["init", "-q"], cwd=main, check=True, capture_output=True)
        subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", "x"], cwd=main, check=True, capture_output=True)
        wt = self.project / "wt"
        subprocess.run(git + ["worktree", "add", "-q", str(wt)], cwd=main, check=True, capture_output=True)
        store = self.tally_store()
        link(main / ".git", store)
        result = self.run_in(wt)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        lines = result.stdout.splitlines()
        self.assertEqual(lines[:3], ["tally session start", f"devflow base: {ROOT}", self.store_line(store)])
        self.assertIn("Uncommitted: none.", lines)
        self.assertIn("Next open step in Order: 2 Median", result.stdout)
        self.assertNotIn("Status and plan edits waiting", result.stdout)
        self.assertIn(f"Profile: .claude/devflow.md is missing from the store {store}", result.stdout)

    def test_a_store_without_a_profile_names_the_store(self):
        main = self.project / "main"
        store = self.tally_store()
        link(main / ".git", store)
        wt = worktree(main, self.project / "wt")
        result = self.run_in(wt)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertIn(f"Profile: .claude/devflow.md is missing from the store {store}; the devflow skills "
                      "need it. Run /devflow:setup to write it.", result.stdout)
        (store / ".claude" / "devflow.md").write_text("# profile\n", encoding="utf-8")
        self.assertNotIn("Profile:", self.run_in(wt).stdout)

    def test_next_step_flag_reads_the_store(self):
        main = self.project / "main"
        link(main / ".git", self.tally_store())
        result = self.run_in(worktree(main, self.project / "wt"), "--next-step")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout, f"Plan: {CURRENT_PATH}\nStep: 2 Median\nRun: /devflow:add-feature\n")

    def step_project(self, root: Path | None = None) -> Path:
        root = root or self.project
        (root / ".claude").mkdir(parents=True, exist_ok=True)
        (root / ".claude" / "devflow.json").write_text(json.dumps({"name": "tally"}), encoding="utf-8")
        (root / "docs" / "plans").mkdir(parents=True, exist_ok=True)
        (root / CURRENT_PATH).write_text(CURRENT, encoding="utf-8")
        (root / NEXT_PATH).write_text(NEXT, encoding="utf-8")
        return root

    def test_step_flag_prints_the_facts_and_the_step(self):
        self.step_project()
        env_file = self.project / "env.sh"
        env = hook_env(self.project, self.project)
        env["CLAUDE_ENV_FILE"] = str(env_file)
        result = subprocess.run([sys.executable, str(SESSION_PATH), "--step", CURRENT_PATH, "2"],
                                capture_output=True, input="", text=True, encoding="utf-8", env=env, timeout=60)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        lines = result.stdout.splitlines()
        self.assertEqual(lines[:2], [f"Plan: {CURRENT_PATH}", "Step: 2 — Median"])
        self.assertRegex(lines[2], r"^Now: \d{4}-\d{2}-\d{2} \d{2}:\d{2} [+-]\d{4}$")
        self.assertEqual(lines[3:7], ["Branch: unknown (git unavailable)", "HEAD: unknown (git failed)",
                                      "CI on HEAD: unknown (no HEAD)", "Plan gitignored: unknown (git failed)"])
        self.assertTrue(lines[7].startswith("Models: "))
        self.assertEqual(lines[8:13], [
            "Status row: | 2 Median | — |",
            "Who does what row: | 2 Median | coding session | `/devflow:add-feature` |",
            "Order: 1, then 2, 3, 4 and 5, then 6.",
            "Tried: none",
            "Section:"])
        self.assertEqual(lines[13:], MEDIAN_NEEDS.splitlines())
        self.assertTrue(result.stdout.endswith("**Needs** nothing.\n"))
        self.assertNotIn("devflow base:", result.stdout)
        self.assertFalse(env_file.exists())

    def test_step_flag_reads_a_step_of_the_next_plan(self):
        self.step_project()
        result = self.run_in(self.project, "--step", NEXT_PATH, "3")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        lines = result.stdout.splitlines()
        self.assertEqual(lines[:2], [f"Plan: {NEXT_PATH}", "Step: 3 — Sum of squares"])
        self.assertIn("; step 3's Model line moves implementer. Full view: python ", lines[7])
        self.assertEqual(lines[-8:], [
            "Order: 1, then 2, then 3, then 4.",
            "Tried: none",
            "Section:",
            "### 3 — Sum of squares",
            "",
            "**Files:** `tally/stats.py` (new), `tests/test_stats.py` (new), `docs/BEHAVIOUR.md`, `CHANGELOG.md`.",
            "**Needs** v0.3.0-1.",
            "**Model:** implementer: Opus, medium; the sums are subtle"])

    def test_step_flag_names_a_missing_step_and_an_unreadable_plan(self):
        self.step_project()
        result = self.run_in(self.project, "--step", CURRENT_PATH, "7c")
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "Step 7c: not in docs/plans/release-0.3.0.md (no ### 7c heading).\n", ""))
        result = self.run_in(self.project, "--step", "docs/plans/nope.md", "1")
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "Step 1: can't read docs/plans/nope.md.\n", ""))

    def test_step_flag_needs_a_config(self):
        result = self.run_in(self.project, "--step", CURRENT_PATH, "2")
        self.assertEqual(result.returncode, 1)
        self.assertIn("No .claude/devflow.json", result.stdout)

    def test_step_flag_reads_the_store(self):
        main = self.project / "main"
        store = make_store(self.project / "home" / "projects" / "tally", {"name": "tally"})
        self.step_project(store)
        link(main / ".git", store)
        result = self.run_in(worktree(main, self.project / "wt"), "--step", CURRENT_PATH, "2")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertIn("\nPlan gitignored: yes (in the store, outside the repo)\n", result.stdout)
        self.assertTrue(result.stdout.endswith("**Needs** nothing.\n"))

    def test_bad_step_arguments_print_the_usage(self):
        self.step_project()
        for args in (["--step"], ["--step", "p"], ["--step", "p", "x!"], ["--step", "p", "1", "x"],
                     ["--step", "p", "1234"]):
            result = self.run_in(self.project, *args)
            self.assertEqual(result.returncode, 2, args)
            self.assertEqual(result.stdout, "", args)
            self.assertIn("session_start.py --step <plan> <N>", result.stderr, args)

    def test_the_lettered_step_is_never_the_next_step(self):
        self.step_project()
        (self.project / "docs" / "STATUS.md").write_text(TWO_STATUS, encoding="utf-8")
        (self.project / CURRENT_PATH).write_text(LETTERED, encoding="utf-8")
        result = self.run_in(self.project, "--next-step")
        self.assertTrue(result.stdout.startswith(f"Plan: {CURRENT_PATH}\nStep: 6 Six\n"), result.stdout)

    def test_the_summary_prints_none_of_the_step_lines(self):
        self.step_project()
        (self.project / "docs" / "STATUS.md").write_text(TWO_STATUS, encoding="utf-8")
        result = self.run_in(self.project)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        lines = result.stdout.splitlines()
        self.assertEqual(lines[:2], ["tally session start", f"devflow base: {ROOT}"])
        for start in ("Now:", "HEAD:", "Plan gitignored:", "Tried:", "Section:"):
            with self.subTest(start):
                self.assertFalse(any(line.startswith(start) for line in lines), result.stdout)

    def archived_project(self, root: Path, archived: str | None, needs: str = "`v0.3.0-4`",
                         decoy: str | None = None) -> Path:
        (root / ".claude").mkdir(parents=True, exist_ok=True)
        (root / ".claude" / "devflow.json").write_text(json.dumps({"name": "tally"}), encoding="utf-8")
        (root / "docs" / "plans").mkdir(parents=True, exist_ok=True)
        (root / "docs" / "archive").mkdir(parents=True, exist_ok=True)
        (root / "docs" / "STATUS.md").write_text(ARCHIVED_STATUS, encoding="utf-8")
        (root / NEXT_PATH).write_text(NEXT.replace("`v0.3.0-4`", needs), encoding="utf-8")
        if archived is not None:
            (root / ARCHIVE_PATH).write_text(archived, encoding="utf-8")
        if decoy is not None:
            (root / "docs" / "archive" / "next.md").write_text(decoy, encoding="utf-8")
        return root

    def test_next_step_flag_takes_a_step_whose_need_is_done_in_an_archived_plan(self):
        self.archived_project(self.project, SHIPPED)
        result = self.run_next_step()
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout, f"Plan: {NEXT_PATH}\nStep: 1 Mode\nRun: /devflow:add-feature\n")

    def test_next_step_flag_reads_a_renamed_archived_plan_by_its_old_name(self):
        self.archived_project(self.project, SHIPPED, "next-4", decoy=CURRENT)
        result = self.run_next_step()
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout, f"Plan: {NEXT_PATH}\nStep: 1 Mode\nRun: /devflow:add-feature\n")

    def test_next_step_flag_blocks_on_an_archived_step_not_done_or_no_plan(self):
        for archived in (CURRENT, None):
            self.archived_project(self.project, archived)
            if archived is None:
                (self.project / ARCHIVE_PATH).unlink(missing_ok=True)
            result = self.run_next_step()
            self.assertEqual(result.stdout, f"Plan: {NEXT_PATH}\nStep: 1 Mode\nStop: step 1 needs v0.3.0-4. "
                                            "Next: the steps it needs land first.\n")

    def test_next_step_flag_reads_an_archived_plan_in_the_store(self):
        main = self.project / "main"
        store = make_store(self.project / "home" / "projects" / "tally", {"name": "tally"})
        self.archived_project(store, SHIPPED)
        link(main / ".git", store)
        result = self.run_in(worktree(main, self.project / "wt"), "--next-step")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout, f"Plan: {NEXT_PATH}\nStep: 1 Mode\nRun: /devflow:add-feature\n")

    def test_a_pointer_to_a_missing_store_says_so(self):
        main = self.project / "main"
        missing = self.project / "home" / "projects" / "gone"
        link(main / ".git", missing)
        summary = self.run_in(main)
        self.assertEqual((summary.returncode, summary.stderr), (0, ""))
        self.assertTrue(summary.stdout.startswith("Store: "))
        self.assertIn(str(missing), summary.stdout)
        self.assertTrue(summary.stdout.endswith("Run /devflow:setup to link this clone again.\n"))
        flag = self.run_in(main, "--next-step")
        self.assertEqual((flag.returncode, flag.stdout), (1, summary.stdout))


def link(gitdir: Path, store: Path) -> Path:
    gitdir.mkdir(parents=True, exist_ok=True)
    pointer = gitdir / "devflow-store"
    pointer.write_text(str(store) + "\n", encoding="utf-8")
    return pointer


def make_store(store: Path, config: dict | None) -> Path:
    store.mkdir(parents=True, exist_ok=True)
    if config is not None:
        (store / ".claude").mkdir(exist_ok=True)
        (store / ".claude" / "devflow.json").write_text(json.dumps(config), encoding="utf-8")
    (store / "devflow-store.json").write_text(
        json.dumps({"root_commit": "0" * 40, "origin": ""}), encoding="utf-8")
    return store


def worktree(main: Path, wt: Path) -> Path:
    admin = main / ".git" / "worktrees" / wt.name
    admin.mkdir(parents=True, exist_ok=True)
    (admin / "commondir").write_text("../..\n", encoding="utf-8")
    wt.mkdir(parents=True, exist_ok=True)
    (wt / ".git").write_text(f"gitdir: {admin.as_posix()}\n", encoding="utf-8")
    return wt


class TestLaneWorktree(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="devflow-lane-"))
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.main = self.base / "main"
        for folder in (self.main, self.main / ".worktrees" / "lane-a"):
            (folder / ".claude").mkdir(parents=True, exist_ok=True)
            (folder / ".claude" / "devflow.json").write_text("{}", encoding="utf-8")
        self.wt = worktree(self.main, self.main / ".worktrees" / "lane-a")

    def with_status(self):
        (self.main / "docs" / "plans").mkdir(parents=True)
        (self.main / "docs" / "STATUS.md").write_text(TWO_STATUS, encoding="utf-8")
        (self.main / CURRENT_PATH).write_text(CURRENT, encoding="utf-8")

    def summary(self, project: Path) -> str:
        return session_start.report(lambda argv: None, project, session_start.Layout({}))

    def test_the_flag_names_the_main_checkout(self):
        self.with_status()
        self.assertEqual(session_start.next_step_lines(self.wt), [
            f"Plan: none in this worktree; in in-repo mode the status file and plans are in the main "
            f"checkout {self.main} (docs/STATUS.md, docs/plans/).",
            f"Stop: this is a worktree; the status file and plans are in the main checkout. "
            f"Next: run this tab from {self.main}."])

    def test_the_summary_names_the_main_checkout(self):
        self.with_status()
        text = self.summary(self.wt)
        self.assertIn(f"\nPlan: none in this worktree; in in-repo mode the status file and plans are in the "
                      f"main checkout {self.main} (docs/STATUS.md, docs/plans/).\n", text)
        self.assertNotIn("Plan: none found", text)
        self.assertNotIn("Stop:", text)

    def test_a_main_checkout_without_a_status_file_is_none_found(self):
        self.assertEqual(session_start.next_step_lines(self.wt)[0], "Plan: none found in docs/STATUS.md.")
        self.assertIn("\nPlan: none found in docs/STATUS.md.\n", self.summary(self.wt))

    def test_a_bare_common_dir_is_none_found(self):
        bare = self.base / "repo.git"
        admin = bare / "worktrees" / "lane-b"
        admin.mkdir(parents=True)
        (admin / "commondir").write_text("../..\n", encoding="utf-8")
        (self.base / "docs").mkdir()
        (self.base / "docs" / "STATUS.md").write_text(TWO_STATUS, encoding="utf-8")
        lane = self.base / "lane-b"
        (lane / ".claude").mkdir(parents=True)
        (lane / ".git").write_text(f"gitdir: {admin.as_posix()}\n", encoding="utf-8")
        self.assertIsNone(session_start.main_checkout(lane))
        self.assertEqual(session_start.next_step_lines(lane)[0], "Plan: none found in docs/STATUS.md.")
        self.assertIn("\nPlan: none found in docs/STATUS.md.\n", self.summary(lane))


@unittest.skipUnless(shutil.which("sh") and shutil.which("uv"), "needs sh and uv")
class TestSessionHookCommand(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="devflow-session-hook-"))
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        self.command = hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"]

    def test_a_linked_worktree_prints_the_store_line(self):
        main = self.base / "main"
        store = make_store(self.base / "home" / "projects" / "tally", {"name": "tally"})
        link(main / ".git", store)
        wt = worktree(main, self.base / "wt")
        env = hook_env(wt, self.base)
        env["CLAUDE_PLUGIN_ROOT"] = str(ROOT)
        env["DEVFLOW_HOME"] = str(self.base / "home")
        result = subprocess.run(["sh", "-c", self.command], input="", capture_output=True, text=True,
                                encoding="utf-8", env=env, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith(f"tally session start\ndevflow base: {os.path.abspath(ROOT)}\n"))
        self.assertIn(f"Store: local-only; devflow's files for this clone are in {store},", result.stdout)


class TestBasePath(unittest.TestCase):
    def setUp(self):
        self.scratch = Path(tempfile.mkdtemp(prefix="devflow-base-"))
        self.addCleanup(shutil.rmtree, self.scratch, ignore_errors=True)
        self.project = self.scratch / "p"
        (self.project / ".claude").mkdir(parents=True)
        (self.project / ".claude" / "devflow.json").write_text(json.dumps({"name": "tally"}), encoding="utf-8")
        self.env_file = self.scratch / "env" / "session.sh"

    def run_hook(self, *args: str, plugin_root: str | None = None, env_file: bool = False):
        env = hook_env(self.project, self.scratch)
        if plugin_root is not None:
            env["CLAUDE_PLUGIN_ROOT"] = plugin_root
        if env_file:
            env["CLAUDE_ENV_FILE"] = str(self.env_file)
        return subprocess.run([sys.executable, str(SESSION_PATH), *args], capture_output=True, input="",
                              text=True, encoding="utf-8", env=env, timeout=60)

    def base_lines(self, stdout: str) -> list[str]:
        return [line for line in stdout.splitlines() if line.startswith("devflow base:")]

    def test_prints_one_base_line_with_a_space_intact(self):
        root = self.scratch / "plugin cache" / "devflow"
        result = self.run_hook(plugin_root=str(root))
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(self.base_lines(result.stdout), [f"devflow base: {os.path.abspath(root)}"])
        self.assertEqual(result.stdout.splitlines()[:2], ["tally session start", f"devflow base: {os.path.abspath(root)}"])

    def test_the_base_is_absolute_and_holds_model_check(self):
        for plugin_root in (None, str(ROOT)):
            result = self.run_hook(plugin_root=plugin_root)
            self.assertEqual((result.returncode, result.stderr), (0, ""), plugin_root)
            lines = self.base_lines(result.stdout)
            self.assertEqual(len(lines), 1, plugin_root)
            base = lines[0][len("devflow base: "):]
            self.assertTrue(os.path.isabs(base), base)
            self.assertTrue((Path(base) / "tools" / "model_check.py").is_file(), base)

    def test_env_file_gains_one_line(self):
        root = self.scratch / "plugin cache" / "devflow"
        self.env_file.parent.mkdir()
        self.env_file.write_text("export OTHER_PLUGIN=1", encoding="utf-8")
        for _ in range(2):
            result = self.run_hook(plugin_root=str(root), env_file=True)
            self.assertEqual((result.returncode, result.stderr), (0, ""))
        lines = self.env_file.read_text(encoding="utf-8").splitlines()
        expected = "DEVFLOW_ROOT='" + os.path.abspath(root).replace("\\", "/") + "'"
        self.assertEqual(lines, ["export OTHER_PLUGIN=1", expected])
        self.assertNotIn("\\", expected)

    def test_env_file_line_quotes_a_quote(self):
        self.assertEqual(session_start.env_file_line("C:\\it's here"), "DEVFLOW_ROOT='C:/it'\\''s here'")

    def test_nothing_written_without_the_variable(self):
        result = self.run_hook()
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(len(self.base_lines(result.stdout)), 1)
        self.assertEqual(sorted(path.name for path in self.scratch.iterdir()), ["p"])
        self.assertEqual(sorted(path.name for path in (self.project / ".claude").iterdir()), ["devflow.json"])

    def test_nothing_without_a_config(self):
        (self.project / ".claude" / "devflow.json").unlink()
        result = self.run_hook(env_file=True)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertFalse(self.env_file.exists())

    def test_next_step_prints_no_base_line_and_writes_nothing(self):
        result = self.run_hook("--next-step", env_file=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("devflow base:", result.stdout)
        self.assertFalse(self.env_file.exists())


class TestOutputSetting(unittest.TestCase):
    def setUp(self):
        self.scratch = Path(tempfile.mkdtemp(prefix="devflow-output-"))
        self.addCleanup(shutil.rmtree, self.scratch, ignore_errors=True)
        self.project = self.scratch / "p"
        (self.project / ".claude").mkdir(parents=True)
        (self.project / ".claude" / "devflow.json").write_text(json.dumps({"name": "tally"}), encoding="utf-8")
        (self.project / ".claude" / "devflow.md").write_text("# profile\n", encoding="utf-8")
        (self.project / "docs" / "plans").mkdir(parents=True)
        (self.project / "docs" / "STATUS.md").write_text(TWO_STATUS, encoding="utf-8")
        (self.project / CURRENT_PATH).write_text(with_states(CURRENT, {1: "done: fixed"}), encoding="utf-8")
        self.env_file = self.scratch / "env" / "session.sh"

    def run_hook(self, setting: str | None, *args: str, extra: dict | None = None) -> subprocess.CompletedProcess:
        env = hook_env(self.project, self.scratch)
        env["CLAUDE_PLUGIN_ROOT"] = str(ROOT)
        if setting is not None:
            env[OUTPUT_ENV] = setting
        env.update(extra or {})
        result = subprocess.run([sys.executable, str(SESSION_PATH), *args], capture_output=True, input="",
                                text=True, encoding="utf-8", env=env, timeout=60)
        self.assertEqual((result.returncode, result.stderr), (0, ""), setting)
        return result

    def git_project(self) -> None:
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(git + ["init", "-q"], cwd=self.project, check=True, capture_output=True)
        subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", "x"], cwd=self.project, check=True,
                       capture_output=True)

    def test_output_mode(self):
        for value, mode in ((None, "full"), ("", "full"), ("  ", "full"), ("${user_config.session_start_output}", "full"),
                            ("full", "full"), (" Short ", "short"), ("OFF", "off")):
            environ = {} if value is None else {OUTPUT_ENV: value}
            self.assertEqual(session_start.output_mode(environ), (mode, None), value)
        self.assertEqual(session_start.output_mode({OUTPUT_ENV: " quiet "}),
                         ("full", 'Settings: session_start_output is "quiet", not full, short or off; '
                                  "this is the full summary. Change it in /config."))

    def test_unset_is_full(self):
        unset = self.run_hook(None).stdout
        self.assertEqual(self.run_hook("full").stdout, unset)
        self.assertEqual(self.run_hook("${user_config.session_start_output}").stdout, unset)
        self.assertTrue(unset.startswith(f"tally session start\ndevflow base: {ROOT}\n"))
        self.assertIn("\nModels: the plugin's pins (no board in .claude/devflow.json).", unset)
        self.assertIn("Next open step in Order: 2 Median", unset)
        self.assertNotIn("Settings:", unset)

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_short(self):
        self.git_project()
        (self.project / "a.txt").write_text("a", encoding="utf-8")
        full = self.run_hook("full").stdout
        short = self.run_hook("short").stdout
        lines = short.splitlines()
        self.assertEqual(lines[:2], ["tally session start", f"devflow base: {ROOT}"])
        self.assertTrue(any(line.startswith("Branch: ") for line in lines), short)
        self.assertTrue(any(line.startswith("CI") for line in lines), short)
        self.assertIn("Uncommitted: 3 files (git status lists them).", lines)
        self.assertNotIn("Status and plan edits waiting", short)
        self.assertIn("Next open step in Order: 2 Median", short)
        self.assertNotIn("Models:", short)
        self.assertIn("Models:", full)
        self.assertIn("Uncommitted (3):", full)
        self.assertLess(len(lines), len(full.splitlines()))

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_short_keeps_the_warnings(self):
        self.git_project()
        (self.project / ".claude" / "devflow.json").write_text(
            json.dumps({"name": "tally", "models": {"reviewer": "Sonnet, medium"}}), encoding="utf-8")
        (self.project / ".claude" / "devflow.md").unlink()
        short = self.run_hook("short").stdout
        self.assertIn("\nModels: reviewer kept on opus, medium (floor). Full view: python ", short)
        self.assertIn("Profile: .claude/devflow.md is missing", short)

    def test_compact_change_lines(self):
        self.assertEqual(session_start.change_lines(lambda argv: "", compact=True), ["Uncommitted: none."])
        self.assertEqual(session_start.change_lines(lambda argv: "?? a.txt", compact=True),
                         ["Uncommitted: 1 file (git status lists them)."])
        lines = session_start.change_lines(lambda argv: " M docs/STATUS.md\n?? a.txt", compact=True)
        self.assertEqual(lines[0], "Uncommitted: 2 files (git status lists them).")
        self.assertTrue(lines[1].startswith("Status and plan edits waiting: docs/STATUS.md."))
        self.assertEqual(len(lines), 2)
        self.assertEqual(session_start.change_lines(lambda argv: None, compact=True),
                         ["Uncommitted: unknown (git status failed)"])

    def test_off_prints_the_base_line_and_writes_the_env_file(self):
        self.env_file.parent.mkdir()
        result = self.run_hook("off", extra={"CLAUDE_ENV_FILE": str(self.env_file)})
        self.assertEqual(result.stdout, f"devflow base: {ROOT}\n")
        self.assertEqual(self.env_file.read_text(encoding="utf-8").splitlines(),
                         ["DEVFLOW_ROOT='" + str(ROOT).replace("\\", "/") + "'"])

    def test_off_names_the_store(self):
        main = self.scratch / "main"
        store = make_store(self.scratch / "home" / "projects" / "tally", {"name": "tally"})
        link(main / ".git", store)
        wt = worktree(main, self.scratch / "wt")
        self.project = wt
        result = self.run_hook("off", extra={"DEVFLOW_HOME": str(self.scratch / "home")})
        self.assertEqual(result.stdout.splitlines(),
                         [f"devflow base: {ROOT}", session_start.store_line(store)])

    def test_off_runs_no_subprocess(self):
        calls = []
        env = {"CLAUDE_PROJECT_DIR": str(self.project), OUTPUT_ENV: "off", "CLAUDE_PLUGIN_ROOT": str(ROOT)}
        out = StringIO()
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(session_start.subprocess, "run", side_effect=lambda *a, **k: calls.append(a)), \
                mock.patch.object(session_start.subprocess, "Popen", side_effect=lambda *a, **k: calls.append(a)), \
                redirect_stdout(out):
            os.environ.pop("CLAUDE_ENV_FILE", None)
            code = session_start.main([])
        self.assertEqual((code, calls), (0, []))
        self.assertEqual(out.getvalue(), f"devflow base: {ROOT}\n")

    def test_a_bad_value_gives_the_full_summary_and_a_line(self):
        unset = self.run_hook(None).stdout
        bad = self.run_hook("loud").stdout
        self.assertEqual(bad, unset + 'Settings: session_start_output is "loud", not full, short or off; '
                                      "this is the full summary. Change it in /config.\n")

    def test_next_step_ignores_the_setting(self):
        expected = f"Plan: {CURRENT_PATH}\nStep: 2 Median\nRun: /devflow:add-feature\n"
        for setting in (None, "off", "short", "loud"):
            self.assertEqual(self.run_hook(setting, "--next-step").stdout, expected, setting)

    def test_the_models_line_names_a_user_default_from_the_env_var(self):
        result = self.run_hook(None, extra={USER_MODELS_ENV: "implementer: haiku, low"})
        self.assertIn("\nModels: the plugin's pins (no board in .claude/devflow.json); your defaults move "
                      "implementer to haiku, low. Full view: python ", result.stdout)
        short = self.run_hook("short", extra={USER_MODELS_ENV: "reviewer: sonnet, low"}).stdout
        self.assertIn("reviewer kept on opus, medium (floor)", short)


DESIGNED = "# Profile\n\n## Design system\n\nTokens in `ui/tokens.css`.\n\n## Release\n\nBy hand, no candidate.\n"
HINT_UI = ("Plugins: the profile has a Design system section but devflow-ui isn't installed; "
           "run /plugin install devflow-ui@devflow.")
HINT_RELEASE = ("Plugins: the profile has a Release section with candidates but devflow-release isn't installed; "
                "run /plugin install devflow-release@devflow.")


class TestPluginHint(unittest.TestCase):
    def setUp(self):
        self.scratch = Path(tempfile.mkdtemp(prefix="devflow-hint-"))
        self.addCleanup(shutil.rmtree, self.scratch, ignore_errors=True)
        self.project = self.scratch / "p"
        (self.project / ".claude").mkdir(parents=True)
        (self.project / ".claude" / "devflow.json").write_text(json.dumps({"name": "tally"}), encoding="utf-8")
        self.config = self.scratch / "claude-config"
        self.config.mkdir()

    def user_settings(self, plugins) -> None:
        (self.config / "settings.json").write_text(json.dumps({"enabledPlugins": plugins}), encoding="utf-8")

    def enabled(self):
        original = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.config)
        try:
            return session_start.enabled_plugins(self.project)
        finally:
            if original is None:
                del os.environ["CLAUDE_CONFIG_DIR"]
            else:
                os.environ["CLAUDE_CONFIG_DIR"] = original

    def test_profile_needs(self):
        self.assertEqual(session_start.profile_needs(DESIGNED), [("devflow-ui", "a Design system section")])
        self.assertEqual(session_start.profile_needs("# Profile\n\n## Design system\n\n\n## Release\n\nx\n"), [])
        for release in ("Publish `v1.2.0-rcN` first.", "Candidates are `-rc2`.", "Run `/devflow-release:release`."):
            self.assertEqual(session_start.profile_needs(f"## Release\n\n{release}\n"),
                             [("devflow-release", "a Release section with candidates")], release)
        self.assertEqual(session_start.profile_needs("## Release\n\ndevflow has no release candidates.\n"), [])

    def test_plugin_hints(self):
        base = {"devflow@devflow": True}
        self.assertEqual(session_start.plugin_hints(DESIGNED, base), [HINT_UI])
        self.assertEqual(session_start.plugin_hints(DESIGNED, {**base, "devflow-ui@devflow": True}), [])
        self.assertEqual(session_start.plugin_hints(DESIGNED + "Publish `v1-rcN`.\n", base), [HINT_UI, HINT_RELEASE])
        self.assertEqual(session_start.plugin_hints("## Release\n\nby hand\n", base), [])
        self.assertEqual(session_start.plugin_hints(DESIGNED, None), [])
        self.assertEqual(session_start.plugin_hints(DESIGNED, {}), [])
        self.assertEqual(session_start.plugin_hints(DESIGNED, {"devflow@devflow": False}), [])

    def test_enabled_plugins_merges_later_wins(self):
        self.user_settings({"devflow@devflow": True, "devflow-ui@devflow": True})
        (self.project / ".claude" / "settings.local.json").write_text(
            json.dumps({"enabledPlugins": {"devflow-ui@devflow": False}}), encoding="utf-8")
        self.assertEqual(self.enabled(), {"devflow@devflow": True, "devflow-ui@devflow": False})

    def test_enabled_plugins_is_none_on_bad_settings(self):
        (self.config / "settings.json").write_text("{not json", encoding="utf-8")
        self.assertIsNone(self.enabled())
        self.user_settings(["devflow@devflow"])
        self.assertIsNone(self.enabled())
        (self.config / "settings.json").unlink()
        self.assertEqual(self.enabled(), {})

    def run_hook(self) -> subprocess.CompletedProcess:
        env = hook_env(self.project, self.scratch)
        return subprocess.run([sys.executable, str(SESSION_PATH)], capture_output=True, input="",
                              text=True, encoding="utf-8", env=env, timeout=60)

    def hints(self) -> list[str]:
        result = self.run_hook()
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return [line for line in result.stdout.splitlines() if line.startswith("Plugins:")]

    def test_the_hint_once_and_only_when_needed(self):
        profile = self.project / ".claude" / "devflow.md"
        profile.write_text(DESIGNED, encoding="utf-8")
        self.user_settings({"devflow@devflow": True})
        self.assertEqual(self.hints(), [HINT_UI])
        self.user_settings({"devflow@devflow": True, "devflow-ui@devflow": True})
        self.assertEqual(self.hints(), [])
        (self.project / ".claude" / "settings.local.json").write_text(
            json.dumps({"enabledPlugins": {"devflow-ui@devflow": False}}), encoding="utf-8")
        self.assertEqual(self.hints(), [HINT_UI])
        profile.write_text("# Profile\n\n## Release\n\nBy hand.\n", encoding="utf-8")
        self.assertEqual(self.hints(), [])

    def test_no_hint_when_the_settings_cannot_tell(self):
        (self.project / ".claude" / "devflow.md").write_text(DESIGNED, encoding="utf-8")
        self.assertEqual(self.hints(), [])
        self.user_settings({"other@market": True})
        self.assertEqual(self.hints(), [])
        (self.config / "settings.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(self.hints(), [])


LETTERED = """# Lettered

## Who does what

| Step | Who | How |
|---|---|---|
| 6 Six | coding session | `/devflow:add-feature` |
| 7 Seven | coding session | `/devflow:add-feature` |
| 7b Seven b | coding session | `/devflow:fix-bug` |
| 70 Seventy | maintainer | by hand |

## Steps

### 6 — Six

**Files:** `a.py`.

### 7 — Seven

**Files:** `b.py`.

### 7b — Seven b

**Files:** `c.py`.
**Model:** implementer: Opus, medium; subtle
**Tried:** first attempt failed.

### 70 — Seventy

**Files:** `d.py`.

## Order

Then 6, then 7b (step 7's runs; before 7), then 7. Then 70 (after 7b).

## Status

| Step | State |
| --- | --- |
| 6 Six | — |
| 7 Seven | — |
| 7b Seven b | started 2026-12-05 |
| 70 Seventy | — |
"""

TRIED_LINE = "**Tried:** the designer asked which wording to use; see the design file."
TRIED_CURRENT = CURRENT.replace(f"**Gate:** {GATE}", f"**Gate:** {GATE}\n{TRIED_LINE}")
STEP_FOUR_SECTION = [
    "### 4 — Reject non-numbers",
    "",
    "**Files:** `tally/cli.py`, `tests/test_cli.py`, `docs/BEHAVIOUR.md`.",
    "**Needs** nothing.",
    f"**Gate:** {GATE}",
    TRIED_LINE,
]
HEAD_SHA = "0123456789abcdef0123456789abcdef01234567"
OTHER_SHA = "f" * 40
NOW = datetime.datetime(2026, 12, 6, 10, 17, tzinfo=datetime.timezone(datetime.timedelta(hours=7)))
TWO_RUNS = json.dumps([
    {"status": "completed", "conclusion": "success", "workflowName": "CI", "headSha": HEAD_SHA, "databaseId": 111},
    {"status": "in_progress", "conclusion": "", "workflowName": "Release", "headSha": HEAD_SHA, "databaseId": 112}])


def facts_runner(ignored: bool = True, runs: str | None = TWO_RUNS, counts: str = "0\t0",
                 git: bool = True):
    def answer(argv):
        if argv[0] == "gh":
            return runs
        if not git:
            return None
        if argv[:3] == ["git", "rev-parse", "--abbrev-ref"]:
            return "develop" if argv[3] == "HEAD" else "origin/develop"
        if argv == ["git", "rev-parse", "HEAD"]:
            return HEAD_SHA
        if argv[:2] == ["git", "rev-list"]:
            return counts
        if argv[:2] == ["git", "check-ignore"]:
            return "" if ignored else None
        return None
    return answer


class TestStepText(unittest.TestCase):
    def test_a_numbered_step_prints_its_five_parts(self):
        step = session_start.step_text(TRIED_CURRENT, "4")
        self.assertEqual(step.heading, "### 4 — Reject non-numbers")
        self.assertEqual(step.section.split("\n"), STEP_FOUR_SECTION)
        self.assertEqual(step.status, "| 4 Reject non-numbers | — |")
        self.assertEqual(step.who, "| 4 Reject non-numbers | coding session | `/devflow:add-feature` |")
        self.assertEqual(step.order, ("1, then 2, 3, 4 and 5, then 6.",))
        self.assertEqual(step.tried, TRIED_LINE)

    def test_a_step_report_prints_the_five_parts_after_the_facts(self):
        root = Path(tempfile.mkdtemp(prefix="devflow-step-"))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / "docs" / "plans").mkdir(parents=True)
        (root / CURRENT_PATH).write_text(TRIED_CURRENT, encoding="utf-8")
        code, lines = session_start.step_report(root, root, CURRENT_PATH, "4", session_start.Layout({"models": {}}),
                                                facts_runner(), NOW, None)
        self.assertEqual(code, 0)
        self.assertEqual(lines, [
            f"Plan: {CURRENT_PATH}",
            "Step: 4 — Reject non-numbers",
            "Now: 2026-12-06 10:17 +0700",
            "Branch: develop (up to date with origin/develop)",
            f"HEAD: {HEAD_SHA} (develop)",
            "CI on HEAD 0123456: CI success (run 111); Release in_progress (run 112).",
            "Plan gitignored: yes",
            f"Models: board, every role on its default. {VIEW}",
            "Status row: | 4 Reject non-numbers | — |",
            "Who does what row: | 4 Reject non-numbers | coding session | `/devflow:add-feature` |",
            "Order: 1, then 2, 3, 4 and 5, then 6.",
            f"Tried: {TRIED_LINE}",
            "Section:",
        ] + STEP_FOUR_SECTION)

    def test_a_lettered_step_is_read_apart_from_its_number(self):
        seven_b = session_start.step_text(LETTERED, "7B")
        self.assertEqual(seven_b.key, "7b")
        self.assertEqual(seven_b.heading, "### 7b — Seven b")
        self.assertEqual(seven_b.section.split("\n"), [
            "### 7b — Seven b", "", "**Files:** `c.py`.", "**Model:** implementer: Opus, medium; subtle",
            "**Tried:** first attempt failed."])
        self.assertEqual(seven_b.status, "| 7b Seven b | started 2026-12-05 |")
        self.assertEqual(seven_b.who, "| 7b Seven b | coding session | `/devflow:fix-bug` |")
        self.assertEqual(seven_b.order, ("Then 6, then 7b (step 7's runs; before 7), then 7.",))
        self.assertEqual(seven_b.tried, "**Tried:** first attempt failed.")
        seven = session_start.step_text(LETTERED, "7")
        self.assertEqual(seven.heading, "### 7 — Seven")
        self.assertEqual(seven.section.split("\n"), ["### 7 — Seven", "", "**Files:** `b.py`."])
        self.assertEqual(seven.status, "| 7 Seven | — |")
        self.assertEqual(seven.who, "| 7 Seven | coding session | `/devflow:add-feature` |")
        self.assertEqual(seven.order, ("Then 6, then 7b (step 7's runs; before 7), then 7.",))
        self.assertIsNone(seven.tried)
        self.assertEqual(session_start.step_order(LETTERED), [6, 7, 70])
        self.assertEqual(set(session_start.step_states(LETTERED)), {6, 7, 70})
        self.assertEqual(set(session_start.step_sections(LETTERED)), {6, 7, 70})
        self.assertEqual(session_start.next_open(session_start.step_order(LETTERED),
                                                 session_start.step_states(LETTERED)), 6)

    def test_a_missing_step_is_none(self):
        self.assertIsNone(session_start.step_text(LETTERED, "7c"))
        self.assertIsNone(session_start.step_text(LETTERED, "8"))

    def test_a_name_inside_parentheses_is_not_its_order_sentence(self):
        plan = "## Order\n\nDo 1. Then 2 (same as 3). Later 3.\n"
        self.assertEqual(session_start.order_sentences(plan, "3"), ("Later 3.",))
        self.assertEqual(session_start.order_sentences(plan, "2"), ("Then 2 (same as 3).",))
        self.assertEqual(session_start.order_sentences(plan, "9"), ())

    def test_the_models_line_reads_the_steps_own_model_line(self):
        layout = session_start.Layout({"models": {}})
        seven_b = session_start.step_text(LETTERED, "7b")
        self.assertEqual(session_start.models_line(layout, LETTERED, "7b", section=seven_b.section),
                         f"Models: step 7b's Model line moves implementer. {VIEW}")
        seven = session_start.step_text(LETTERED, "7")
        self.assertEqual(session_start.models_line(layout, LETTERED, "7", section=seven.section),
                         f"Models: board, every role on its default. {VIEW}")


class TestClaimFacts(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="devflow-facts-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        (self.root / "docs" / "plans").mkdir(parents=True)
        (self.root / CURRENT_PATH).write_text(CURRENT, encoding="utf-8")

    def report(self, run, store=None) -> list[str]:
        code, lines = session_start.step_report(self.root, self.root, CURRENT_PATH, "2",
                                                session_start.Layout({"models": {}}), run, NOW, store)
        self.assertEqual(code, 0)
        return lines

    def test_the_facts_for_an_ignored_plan_and_two_runs(self):
        self.assertEqual(self.report(facts_runner())[2:7], [
            "Now: 2026-12-06 10:17 +0700",
            "Branch: develop (up to date with origin/develop)",
            f"HEAD: {HEAD_SHA} (develop)",
            "CI on HEAD 0123456: CI success (run 111); Release in_progress (run 112).",
            "Plan gitignored: yes"])

    def test_a_committed_plan_says_no(self):
        self.assertEqual(self.report(facts_runner(ignored=False))[6], "Plan gitignored: no")

    def test_a_failing_gh_prints_a_line_saying_so(self):
        lines = self.report(facts_runner(runs=None))
        self.assertEqual(lines[5], "CI on HEAD 0123456: unknown (gh failed or is not installed).")
        self.assertEqual(lines[4], f"HEAD: {HEAD_SHA} (develop)")
        self.assertEqual(lines[6], "Plan gitignored: yes")
        self.assertEqual(lines[-1], "**Needs** nothing.")

    def test_a_run_on_another_commit_is_not_heads(self):
        other = json.dumps([{"status": "completed", "conclusion": "success", "workflowName": "CI",
                             "headSha": OTHER_SHA, "databaseId": 9}])
        self.assertEqual(self.report(facts_runner(runs=other))[5], "CI on HEAD 0123456: no run.")
        self.assertEqual(self.report(facts_runner(runs="[]", counts="0\t2"))[5],
                         "CI on HEAD 0123456: no run (not pushed).")

    def test_without_git_every_fact_says_unknown(self):
        lines = self.report(facts_runner(git=False, runs=None))
        self.assertEqual(lines[3:7], [
            "Branch: unknown (git unavailable)",
            "HEAD: unknown (git failed)",
            "CI on HEAD: unknown (no HEAD)",
            "Plan gitignored: unknown (git failed)"])

    def test_a_store_plan_is_not_committed(self):
        lines = self.report(facts_runner(ignored=False), store=self.root / "store")
        self.assertEqual(lines[6], "Plan gitignored: yes (in the store, outside the repo)")

    def test_the_time_keeps_its_offset(self):
        self.assertEqual(session_start.now_line(NOW), "Now: 2026-12-06 10:17 +0700")
        utc = datetime.datetime(2026, 1, 2, 3, 4, tzinfo=datetime.timezone.utc)
        self.assertEqual(session_start.now_line(utc), "Now: 2026-01-02 03:04 +0000")


NO_UV_LINE = "devflow session start: uv not found on PATH -- not checked\n"


@unittest.skipUnless(shutil.which("sh"), "needs sh")
class TestSessionHookWithoutUv(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="devflow-no-uv-"))
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.project = self.base / "p"
        self.project.mkdir()
        self.empty = self.base / "empty-path"
        self.empty.mkdir()
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        self.command = hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"]

    def run_command(self) -> subprocess.CompletedProcess:
        env = dict(os.environ, PATH=str(self.empty), CLAUDE_PROJECT_DIR=str(self.project),
                   CLAUDE_PLUGIN_ROOT=str(ROOT))
        return subprocess.run([shutil.which("sh"), "-c", self.command], input="", capture_output=True,
                              text=True, encoding="utf-8", env=env, timeout=60)

    def test_a_missing_uv_says_not_checked(self):
        (self.project / ".claude").mkdir()
        config = self.project / ".claude" / "devflow.json"
        config.write_text(json.dumps({"name": "tally"}), encoding="utf-8")
        result = self.run_command()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, NO_UV_LINE, ""))
        config.unlink()
        link(self.project / ".git", self.base / "store")
        result = self.run_command()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, NO_UV_LINE, ""))

    def test_a_project_with_neither_prints_nothing_without_uv(self):
        result = self.run_command()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))


OWN_PLAN_PATH = "docs/plans/release-9.9.0.md"
BETA_CLAIM = "in progress (2026-12-06 10:42)"
GAMMA_CLAIM = "in progress (2026-12-06 09:00)"
OWN_PLAN = f"""# Release 9.9.0

## Steps

### 1 — Alpha

**Files:** `a.py`.
**Done when** alpha works.

### 2 — Beta

**Files:** `b.py`.
**Done when**:
- the beta report names every surface;
- a test pins the beta row.

**Tried:** x

### 3 — Gamma

**Files:** `c.py`.
**Done when** gamma works.

## Order

1, then 2, then 3.

## Status

| Step | State |
| --- | --- |
| 1 Alpha | done |
| 2 Beta | {BETA_CLAIM} |
| 3 Gamma | {GAMMA_CLAIM} |

## Who does what

| Step | Who | How |
| --- | --- | --- |
| 1 Alpha | coding session | `/devflow:add-feature` |
| 2 Beta | coding session | `/devflow:add-feature` |
| 3 Gamma | coding session | `/devflow:add-feature` |
"""
OWN_STATUS = f"""# Status

| Release | What | Plan |
|---|---|---|
| **9.9.0** (in progress) | tally | `{OWN_PLAN_PATH}` |
"""
OTHER_TAB = "In progress (claimed by another tab, don't take): "


def tool_use(**input) -> dict:
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "t", "name": "Edit", "input": input}]}}


CLAIM_RECORD = tool_use(file_path=OWN_PLAN_PATH, old_string="| 2 Beta | — |",
                        new_string=f"| 2 Beta | {BETA_CLAIM} |")
RESULT_RECORD = {"type": "user", "message": {"role": "user", "content": [
    {"type": "tool_result", "tool_use_id": "t", "content": OWN_PLAN.split("## Status")[1]}]}}
CONTEXT_RECORD = tool_use(file_path=OWN_PLAN_PATH,
                          old_string=f"| 3 Gamma | {GAMMA_CLAIM} |\n| 4 Delta | — |",
                          new_string=f"| 3 Gamma | {GAMMA_CLAIM} |\n| 4 Delta | done |")
TRUNCATED = '{"type": "assistant", "message": {"content": [{"type": "tool_use", "input": {"new_string": "| 3 Gamma | ' \
    + GAMMA_CLAIM


class TestOwnClaim(unittest.TestCase):
    def setUp(self):
        self.scratch = Path(tempfile.mkdtemp(prefix="devflow-own-claim-"))
        self.addCleanup(shutil.rmtree, self.scratch, ignore_errors=True)
        self.project = self.scratch / "p"
        (self.project / ".claude").mkdir(parents=True)
        (self.project / ".claude" / "devflow.json").write_text(json.dumps({"name": "tally"}), encoding="utf-8")
        (self.project / ".claude" / "devflow.md").write_text("# profile\n", encoding="utf-8")
        (self.project / "docs" / "plans").mkdir(parents=True)
        (self.project / "docs" / "STATUS.md").write_text(OWN_STATUS, encoding="utf-8")
        self.write_plan(OWN_PLAN)
        self.transcript = self.scratch / "session.jsonl"
        self.write_transcript([CLAIM_RECORD, RESULT_RECORD, CONTEXT_RECORD], TRUNCATED)

    def write_plan(self, text: str) -> None:
        (self.project / OWN_PLAN_PATH).write_text(text, encoding="utf-8")

    def write_transcript(self, records: list, tail: str = "") -> None:
        text = "".join(json.dumps(record) + "\n" for record in records) + tail
        self.transcript.write_text(text, encoding="utf-8")

    def run_hook(self, input: str = "", *args: str, extra: dict | None = None) -> subprocess.CompletedProcess:
        env = hook_env(self.project, self.scratch)
        env["CLAUDE_PLUGIN_ROOT"] = str(ROOT)
        env.update(extra or {})
        return subprocess.run([sys.executable, str(SESSION_PATH), *args], capture_output=True, input=input,
                              text=True, encoding="utf-8", env=env, timeout=60)

    def hook(self, source: str | None, path: str | None = None) -> str:
        data: dict = {"hook_event_name": "SessionStart"}
        if source is not None:
            data["source"] = source
        data["transcript_path"] = str(self.transcript) if path is None else path
        return json.dumps(data)

    def other_tab_line(self, stdout: str) -> str:
        found = [line for line in stdout.splitlines() if line.startswith(OTHER_TAB)]
        self.assertEqual(len(found), 1, stdout)
        return found[0]

    def own_block(self, stdout: str) -> list[str]:
        lines = stdout.splitlines()
        first = next(i for i, line in enumerate(lines) if line.startswith("This tab's step"))
        end = next(i for i in range(first, len(lines) + 1)
                   if i == len(lines) or not lines[i].startswith(("This tab's step", "  ")))
        return lines[first:end]

    def assert_own_beta(self, source: str) -> None:
        result = self.run_hook(self.hook(source))
        self.assertEqual((result.returncode, result.stderr), (0, ""), source)
        self.assertEqual(self.own_block(result.stdout), [
            "This tab's step (claimed earlier in this session, not another tab's; carry on with it): 2 Beta",
            "  Done when: - the beta report names every surface;",
            "  - a test pins the beta row."])
        other = self.other_tab_line(result.stdout)
        self.assertEqual(other, OTHER_TAB + "3 Gamma")
        self.assertNotIn("2 Beta", other)

    def test_after_a_compaction_the_tabs_own_step_is_named_with_its_done_when(self):
        self.assert_own_beta("compact")

    def test_resume_names_the_tabs_own_step_too(self):
        self.assert_own_beta("resume")

    def test_a_startup_or_clear_in_another_tab_still_shows_it_as_claimed(self):
        for source in ("startup", "clear", None):
            result = self.run_hook(self.hook(source))
            self.assertEqual((result.returncode, result.stderr), (0, ""), source)
            self.assertNotIn("This tab's step", result.stdout, source)
            self.assertEqual(self.other_tab_line(result.stdout), OTHER_TAB + "2 Beta; 3 Gamma", source)

    def test_a_row_seen_only_in_a_result_or_as_unchanged_context_is_not_this_tabs(self):
        self.write_transcript([RESULT_RECORD, CONTEXT_RECORD], TRUNCATED)
        result = self.run_hook(self.hook("compact"))
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertNotIn("This tab's step", result.stdout)
        self.assertEqual(self.other_tab_line(result.stdout), OTHER_TAB + "2 Beta; 3 Gamma")

    def test_a_missing_or_broken_transcript_keeps_the_old_line(self):
        broken = self.scratch / "broken.jsonl"
        broken.write_text("not json at all\n{also not\n", encoding="utf-8")
        inputs = [json.dumps({"source": "compact"}), self.hook("compact", str(self.scratch / "missing.jsonl")),
                  self.hook("compact", str(broken)), json.dumps({"source": "compact", "transcript_path": 7})]
        for text in inputs:
            result = self.run_hook(text)
            self.assertEqual((result.returncode, result.stderr), (0, ""), text)
            self.assertNotIn("This tab's step", result.stdout, text)
            self.assertEqual(self.other_tab_line(result.stdout), OTHER_TAB + "2 Beta; 3 Gamma", text)

    def test_the_tabs_step_block_is_cut_at_2000_characters(self):
        long = "y" * 5000
        self.write_plan(OWN_PLAN.replace("- a test pins the beta row.", "- " + long))
        result = self.run_hook(self.hook("compact"))
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        block = "\n".join(self.own_block(result.stdout))
        self.assertLessEqual(len(block), 2000)
        self.assertGreater(len(block), 1900)
        self.assertTrue(block.startswith("This tab's step (claimed earlier in this session"), block[:80])
        self.assertTrue(block.endswith(f"… (cut; the whole step: session_start.py --step {OWN_PLAN_PATH} 2)"),
                        block[-120:])
        self.assertEqual(self.other_tab_line(result.stdout), OTHER_TAB + "3 Gamma")

    def test_a_long_first_step_leaves_the_second_steps_header_and_done_when(self):
        self.write_plan(OWN_PLAN.replace("- a test pins the beta row.", "- " + "y" * 1950))
        gamma = tool_use(file_path=OWN_PLAN_PATH, old_string="| 3 Gamma | — |",
                         new_string=f"| 3 Gamma | {GAMMA_CLAIM} |")
        self.write_transcript([CLAIM_RECORD, gamma])
        result = self.run_hook(self.hook("compact"))
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertNotIn(OTHER_TAB, result.stdout)
        block = self.own_block(result.stdout)
        text = "\n".join(block)
        self.assertLessEqual(len(text), 2000)
        heads = [line for line in block if line.startswith("This tab's step")]
        self.assertEqual(heads, [
            "This tab's step (claimed earlier in this session, not another tab's; carry on with it): 2 Beta",
            "This tab's step (claimed earlier in this session, not another tab's; carry on with it): 3 Gamma"])
        gamma_at = block.index(heads[1])
        self.assertTrue(block[gamma_at - 1].endswith(
            f"… (cut; the whole step: session_start.py --step {OWN_PLAN_PATH} 2)"), block[gamma_at - 1][-120:])
        self.assertEqual(block[gamma_at + 1:], ["  Done when: gamma works."])
        self.assertGreater(len(text), 1900)

    def test_step_lines_past_the_cap_all_print_without_their_done_when(self):
        beta, gamma = "Beta " + "b" * 1100, "Gamma " + "g" * 1100
        self.write_plan(OWN_PLAN.replace(f"| 2 Beta | {BETA_CLAIM} |", f"| 2 {beta} | {BETA_CLAIM} |")
                        .replace(f"| 3 Gamma | {GAMMA_CLAIM} |", f"| 3 {gamma} | {GAMMA_CLAIM} |"))
        claim_gamma = tool_use(file_path=OWN_PLAN_PATH, old_string="| 3 Gamma | — |",
                               new_string=f"| 3 Gamma | {GAMMA_CLAIM} |")
        self.write_transcript([CLAIM_RECORD, claim_gamma])
        result = self.run_hook(self.hook("compact"))
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertNotIn(OTHER_TAB, result.stdout)
        self.assertNotIn("Done when", result.stdout)
        prefix = "This tab's step (claimed earlier in this session, not another tab's; carry on with it): "
        block = self.own_block(result.stdout)
        self.assertEqual(block, [f"{prefix}2 {beta}", f"{prefix}3 {gamma}"])
        self.assertGreater(len("\n".join(block)), 2000)

    def test_two_long_steps_share_the_room_and_each_ends_with_its_pointer(self):
        long = OWN_PLAN.replace("- a test pins the beta row.", "- " + "y" * 3000)
        long = long.replace("**Done when** gamma works.", "**Done when** " + "z" * 3000)
        lines = session_start.own_step_lines(OWN_PLAN_PATH, long, [2, 3], session_start.step_states(long))
        text = "\n".join(lines)
        self.assertLessEqual(len(text), 2000)
        self.assertGreater(len(text), 1990)
        self.assertEqual(sum(line.startswith("This tab's step") for line in lines), 2)
        gamma_at = next(i for i, line in enumerate(lines) if line.endswith("3 Gamma"))
        self.assertTrue(lines[gamma_at - 1].endswith(f"--step {OWN_PLAN_PATH} 2)"))
        self.assertTrue(lines[-1].endswith(f"--step {OWN_PLAN_PATH} 3)"))
        self.assertTrue(lines[-1].startswith("  Done when: zzz"))

    def test_done_when_reads_the_inline_and_bulleted_forms(self):
        inline = "**Files:** `a.py`.\n**Done when** a test proves it; every surface.\n**Tried:** x"
        self.assertEqual(session_start.done_when(inline), "a test proves it; every surface.")
        colon_inside = "**Done when:** it works\n  and stays working.\n\nMore text."
        self.assertEqual(session_start.done_when(colon_inside), "it works\nand stays working.")
        bulleted = "**Done when**:\n- one;\n- two.\n**Tried:** x"
        self.assertEqual(session_start.done_when(bulleted), "- one;\n- two.")
        self.assertIsNone(session_start.done_when("**Files:** `a.py`.\n**Needs** nothing."))
        self.assertIsNone(session_start.done_when("**Done when**\n\n- detached"))

    def test_a_step_without_done_when_points_to_the_step_command(self):
        self.write_plan(OWN_PLAN.replace("**Done when**:\n- the beta report names every surface;\n"
                                         "- a test pins the beta row.\n", ""))
        result = self.run_hook(self.hook("compact"))
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(self.own_block(result.stdout)[1],
                         f"  Done when: not found; read the step with session_start.py --step {OWN_PLAN_PATH} 2.")

    def test_own_claims_skips_old_strings_results_and_a_half_line(self):
        states = session_start.step_states(OWN_PLAN)
        self.assertEqual(session_start.own_claims(str(self.transcript), states, [2, 3]), [2])
        self.assertEqual(session_start.own_claims(None, states, [2, 3]), [])
        self.assertEqual(session_start.own_claims(str(self.scratch / "missing"), states, [2, 3]), [])
        deep = '{"type": "assistant", "x": ' + "[" * 100000 + json.dumps(GAMMA_CLAIM) + "]" * 100000 + "}"
        self.write_transcript([CLAIM_RECORD], deep + "\n")
        self.assertEqual(session_start.own_claims(str(self.transcript), states, [2, 3]), [2])

    def test_next_step_flag_ignores_a_compaction(self):
        plain = self.run_hook("", "--next-step")
        compacted = self.run_hook(self.hook("compact"), "--next-step")
        self.assertEqual((plain.returncode, plain.stderr), (0, ""))
        self.assertEqual((compacted.returncode, compacted.stdout, compacted.stderr),
                         (plain.returncode, plain.stdout, plain.stderr))
        self.assertIn("Stop: no step of", compacted.stdout)
        self.assertNotIn("Run:", compacted.stdout)
        self.assertNotIn("This tab's step", compacted.stdout)

    def test_off_mode_names_no_step_after_a_compaction(self):
        result = self.run_hook(self.hook("compact"), extra={OUTPUT_ENV: "off"})
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(result.stdout, f"devflow base: {os.path.abspath(ROOT)}\n")


if __name__ == "__main__":
    unittest.main()
