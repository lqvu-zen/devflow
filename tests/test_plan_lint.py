from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "plan_lint.py"

spec = importlib.util.spec_from_file_location("plan_lint", TOOL)
plan_lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plan_lint)

session_start = plan_lint.session_start

PLAN_PATH = "docs/plans/release-1.0.0.md"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def step(key, files="`src/a.py`", needs="nothing.", done="a test passes."):
    lines = [f"### {key} — Step {key}", "", "What and why."]
    if files is not None:
        lines.append(f"**Files:** {files}.")
    if needs is not None:
        lines.append(f"**Needs** {needs}")
    if done is not None:
        lines.append(f"**Done when** {done}")
    return "\n".join(lines) + "\n"


def status_row(key, state="—"):
    return f"| {key} Step {key} | {state} |"


def who_row(key):
    return f"| {key} Step {key} | coding session | `/devflow:add-feature` |"


def plan(steps=None, order="1, 2, 3.", status=None, who=None):
    steps = [step(1), step(2), step(3)] if steps is None else steps
    keys = [text.split()[1] for text in steps]
    status = [status_row(key) for key in keys] if status is None else status
    who = [who_row(key) for key in keys] if who is None else who
    return "\n".join(["# Plan", "", "## Who does what", "", "| Step | Who | How |", "|---|---|---|", *who, "",
                      "## Steps", "", *steps, "## Order", "", order, "", "## Status", "",
                      "| Step | State |", "| --- | --- |", *status, ""])


class LintCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.repo = self.tmp / "repo"
        write(self.repo / ".claude" / "devflow.json", "{}")
        write(self.repo / "src" / "a.py", "")
        write(self.repo / "tests" / "test_a.py", "")

    def run_tool(self, *argv: str, project: Path | None = None) -> tuple[int, list[str]]:
        stream = io.StringIO()
        with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(project or self.repo)}):
            with contextlib.redirect_stdout(stream):
                code = plan_lint.main(list(argv))
        return code, stream.getvalue().splitlines()

    def lint(self, text: str, *argv: str) -> tuple[int, list[str]]:
        write(self.repo / PLAN_PATH, text)
        return self.run_tool(PLAN_PATH, *argv)


class TestFindings(LintCase):
    def test_a_clean_plan_prints_nothing(self):
        self.assertEqual(self.lint(plan()), (0, []))

    def test_a_number_used_twice_is_a_finding(self):
        text = plan([step(1), step(2), step(2), step(3)],
                    status=[status_row(1), status_row(2), status_row(2), status_row(3)],
                    who=[who_row(1), who_row(2), who_row(2), who_row(3)])
        self.assertEqual(self.lint(text), (1, [
            "lint: step 2: duplicate number: 2 step headings",
            "lint: step 2: duplicate number: 2 Status rows",
            "lint: step 2: duplicate number: 2 Who does what rows",
        ]))

    def test_a_heading_or_row_without_a_number_is_a_finding(self):
        release = "### Release\n\nShip it.\n"
        text = plan([step(1), step(2), step(3), release], status=[
            status_row(1), status_row(2), status_row(3), "| Release | — |"],
            who=[who_row(1), who_row(2), who_row(3)])
        self.assertEqual(self.lint(text), (1, [
            "lint: plan: no step number: heading \"### Release\"",
            "lint: plan: no step number: Status row \"| Release | — |\"",
        ]))

    def test_a_heading_without_a_row_and_a_row_without_a_heading_are_findings(self):
        text = plan(status=[status_row(1), status_row(3), status_row(8)],
                    who=[who_row(1), who_row(2), who_row(9)])
        self.assertEqual(self.lint(text), (1, [
            "lint: step 2: missing row: no Status row",
            "lint: step 3: missing row: no Who does what row",
            "lint: step 8: row without a heading: Status row",
            "lint: step 9: row without a heading: Who does what row",
        ]))

    def test_a_bold_status_row_the_next_step_cannot_read_is_missing(self):
        text = plan(status=[status_row(1), "| **2** Step 2 | — |", status_row(3)])
        self.assertEqual(self.lint(text), (1, ["lint: step 2: missing row: no Status row"]))

    def test_a_step_missing_from_order_is_a_finding_and_a_lettered_one_is_not(self):
        text = plan([step(1), step(2), step(3), step("3b")], order="1, then 3 (with 2).")
        self.assertEqual(self.lint(text), (1, ["lint: step 2: not in Order"]))

    def test_a_missing_files_path_is_a_finding(self):
        text = plan([step(1, files="`src/a.py`, `src/gone.py`, `tests/test_*.py`, `tools/*.sh`"),
                     step(2), step(3)])
        self.assertEqual(self.lint(text), (1, [
            "lint: step 1: Files path not found: src/gone.py",
            "lint: step 1: Files path not found: tools/*.sh",
        ]))

    def test_a_path_called_possibly_or_new_or_not_a_real_path_is_not_checked(self):
        files = ("`src/a.py`, possibly `src/gone.py`, `src/made.py` (new), a new `src/other.py`, "
                 "`<path/to/x>`, `src/{b,c}.py`, `docs/plans/p.md`, `docs/STATUS.md`")
        self.assertEqual(self.lint(plan([step(1, files=files), step(2), step(3)])), (0, []))

    def test_files_and_done_when_and_needs_are_checked_on_open_steps_only(self):
        steps = [step(1, files="`src/gone.py`", needs="140.", done=None), step(2, files=None), step(3)]
        done = [status_row(1, "done abc1234"), status_row(2, "not needed"), status_row(3)]
        self.assertEqual(self.lint(plan(steps, status=done)), (0, []))
        self.assertEqual(self.lint(plan(steps)), (1, [
            "lint: step 1: Files path not found: src/gone.py",
            "lint: step 1: no Done when",
            "lint: step 1: Needs 140: not a step of this plan",
            "lint: step 2: no **Files:** line",
        ]))

    def test_a_need_naming_another_plan_is_read_from_the_archive(self):
        write(self.repo / "docs" / "archive" / "release-0.3.0.md",
              plan([step(12)], order="12.", status=[status_row(12, "done")]))
        self.assertEqual(self.lint(plan([step(1, needs="v0.3.0-12."), step(2), step(3)])), (0, []))
        self.assertEqual(self.lint(plan([step(1, needs="v0.3.0-9 and nope-3."), step(2), step(3)])), (1, [
            "lint: step 1: Needs v0.3.0-9: not a step of docs/archive/release-0.3.0.md",
            "lint: step 1: Needs nope-3: names no plan",
        ]))

    def test_step_106_as_first_written_needs_steps_that_come_after_it(self):
        first_written = ("nothing open: it runs before 19 …, sharing skill files with "
                         "19, 20, 104 and 105")
        steps = [step(19), step(20), step(104), step(105), step(106, needs=first_written)]
        text = plan(steps, order="Then 104 and 105. Then 106. Then 19 and 20.")
        self.assertEqual(self.lint(text), (1, [
            "lint: step 106: Needs 19: comes after it in Order, so it can never be met",
            "lint: step 106: Needs 20: comes after it in Order, so it can never be met",
        ]))

    def test_every_step_needs_the_steps_after_it_in_order_too(self):
        text = plan([step(1), step(2, needs="every step above."), step(3)])
        self.assertEqual(self.lint(text), (1, [
            "lint: step 2: Needs 3: comes after it in Order, so it can never be met",
        ]))

    def test_a_done_step_later_in_order_is_a_met_need(self):
        text = plan([step(1, needs="3."), step(2), step(3)],
                    status=[status_row(1), status_row(2), status_row(3, "done")])
        self.assertEqual(self.lint(text), (0, []))

    def test_the_lint_reads_needs_and_order_as_next_step_does(self):
        text = plan([step(1), step(2, needs="3 (after 9 lands). Then 9 too."), step(3), step(4), step(9)],
                    order="1, 2, 3, 9 (see 4).")
        self.assertEqual(self.lint(text), (1, [
            "lint: step 2: Needs 3: comes after it in Order, so it can never be met",
            "lint: step 4: not in Order",
        ]))
        reasons = session_start.blockers(session_start.read_plan(PLAN_PATH, text), 2, None)
        self.assertIn("needs 3", reasons)
        self.assertNotIn(4, session_start.step_order(text))

    def test_the_template_plan_lints_clean(self):
        self.assertEqual(self.run_tool("templates/plan.md", project=ROOT), (0, []))


class TestSize(LintCase):
    def setUp(self):
        super().setUp()
        write(self.repo / ".claude" / "devflow.md", "# P\n\n## Verify\n")

    def sized(self, size, extra=None, files="`src/a.py`", who=None):
        lines = [step(2, files=files).rstrip("\n"), f"**Size:** {size}"]
        if extra:
            lines.append(extra)
        rows = None if who is None else [who_row(1), who, who_row(3)]
        return plan([step(1), "\n".join(lines) + "\n", step(3)], who=rows)

    def test_a_small_step_with_another_line_is_a_finding(self):
        for label in ("Gate", "Parts", "Quick path", "Budget", "Interfaces"):
            with self.subTest(label=label):
                text = self.sized("small", f"**{label}:** something.")
                self.assertEqual(self.lint(text), (1, [f"lint: step 2: Size small: its **{label}:** line"]))

    def test_a_small_step_in_an_escalate_area_is_a_finding(self):
        write(self.repo / ".claude" / "devflow.md", "# P\n\n## Escalate\n\n- `src/`\n\n## Verify\n")
        self.assertEqual(self.lint(self.sized("small")), (1, [
            "lint: step 2: Size small: its Files line names `src/a.py`, an **Escalate** area"]))

    def test_a_size_other_than_small_is_a_finding(self):
        self.assertEqual(self.lint(self.sized("medium")), (1, ['lint: step 2: Size: "medium" is not small']))

    def test_a_small_step_given_to_another_skill_is_a_finding(self):
        who = "| 2 Step 2 | coding session | `/devflow:manage-project` |"
        self.assertEqual(self.lint(self.sized("small", who=who)), (1, [
            "lint: step 2: Size small: its Who does what row names neither /devflow:add-feature "
            "nor /devflow:fix-bug"]))

    def test_a_clean_small_step_and_a_closed_steps_size_print_nothing(self):
        self.assertEqual(self.lint(self.sized("small")), (0, []))
        self.assertEqual(self.lint(self.sized("<optional, small>")), (0, []))
        text = self.sized("medium", "**Gate:** x.")
        done = [status_row(1), status_row(2, "done abc1234"), status_row(3)]
        write(self.repo / PLAN_PATH, text.replace(status_row(2), done[1]))
        self.assertEqual(self.run_tool(PLAN_PATH), (0, []))

    def test_a_small_step_without_a_profile_prints_a_note(self):
        (self.repo / ".claude" / "devflow.md").unlink()
        self.assertEqual(self.lint(self.sized("small")), (0, [
            "lint note: step 2: no .claude/devflow.md, Escalate areas not read"]))
        self.assertEqual(self.lint(self.sized("small"), "2"), (0, [
            "lint note: step 2: no .claude/devflow.md, Escalate areas not read"]))
        self.assertEqual(self.lint(self.sized("small", "**Gate:** x."), "1"), (0, []))
        self.assertEqual(self.lint(self.sized("small", "**Gate:** x.")), (1, [
            "lint: step 2: Size small: its **Gate:** line",
            "lint note: step 2: no .claude/devflow.md, Escalate areas not read"]))
        self.assertEqual(self.lint(self.sized("medium")), (1, ['lint: step 2: Size: "medium" is not small']))
        self.assertEqual(self.lint(plan()), (0, []))


class TestCommandLine(LintCase):
    def test_a_step_argument_prints_only_that_steps_findings(self):
        text = plan([step(1, done=None), step(2, done=None), step(3)])
        self.assertEqual(self.lint(text, "2"), (1, ["lint: step 2: no Done when"]))
        self.assertEqual(self.lint(text, "3"), (0, []))
        self.assertEqual(self.lint(text, "99"), (2, [f"error: {PLAN_PATH} has no step 99"]))

    def test_an_absolute_path_to_a_draft_is_read(self):
        draft = self.tmp / "scratch" / "draft.md"
        write(draft, plan([step(1, done=None), step(2), step(3)]))
        self.assertEqual(self.run_tool(str(draft)), (1, ["lint: step 1: no Done when"]))

    def test_an_unreadable_plan_is_an_error(self):
        unreadable = [f"error: couldn't read the Order and Status of {PLAN_PATH}"]
        self.assertEqual(self.run_tool(PLAN_PATH), (2, unreadable))
        self.assertEqual(self.lint("# Plan\n\n## Status\n\n| 1 A | — |\n"), (2, unreadable))
        self.assertEqual(self.lint("# Plan\n\n## Order\n\n1.\n"), (2, unreadable))

    def test_a_project_without_a_config_is_an_error(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        code, lines = self.run_tool(PLAN_PATH, project=empty)
        self.assertEqual(code, 2)
        self.assertIn("not found (run /devflow:setup)", lines[0])

    def test_a_step_that_is_not_a_number_is_a_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            plan_lint.main([PLAN_PATH, "x"])
        self.assertEqual(caught.exception.code, 2)

    def test_a_linked_project_reads_the_plan_from_the_store_and_paths_from_the_clone(self):
        clone = self.tmp / "clone"
        clone.mkdir()
        subprocess.run(["git", "init", "-q", str(clone)], check=True, capture_output=True)
        store = self.tmp / "store"
        write(store / ".claude" / "devflow.json", "{}")
        write(store / PLAN_PATH, plan([step(1, files="`src/in_clone.py`, `src/a.py`"), step(2), step(3)]))
        write(store / "src" / "a.py", "")
        write(clone / "src" / "in_clone.py", "")
        write(clone / ".git" / "devflow-store", str(store) + "\n")
        self.assertEqual(self.run_tool(PLAN_PATH, project=clone), (1, [
            "lint: step 1: Files path not found: src/a.py",
            "lint: step 2: Files path not found: src/a.py",
            "lint: step 3: Files path not found: src/a.py",
        ]))

    def test_help_names_the_finding_kinds(self):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream), self.assertRaises(SystemExit) as caught:
            plan_lint.main(["--help"])
        self.assertEqual(caught.exception.code, 0)
        for kind in ("duplicate number", "no step number", "missing row", "row without a heading",
                     "not in Order", "Files path not found", "no Done when", "Needs"):
            with self.subTest(kind=kind):
                self.assertIn(kind, stream.getvalue())

    def test_help_names_the_size_findings(self):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream), self.assertRaises(SystemExit):
            plan_lint.main(["--help"])
        for text in ("Size", "Quick path", "Escalate", "fix-bug", "lint note", "a note may print"):
            with self.subTest(text=text):
                self.assertIn(text, stream.getvalue())


if __name__ == "__main__":
    unittest.main()
