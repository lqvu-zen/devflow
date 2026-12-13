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
TOOL = ROOT / "tools" / "brief.py"

spec = importlib.util.spec_from_file_location("brief", TOOL)
brief = importlib.util.module_from_spec(spec)
spec.loader.exec_module(brief)

PROFILE = (
    "# demo\r\n\r\n"
    "## Architecture rules\r\n\r\n"
    "- A rule.\r\n  more\r\n\r\n### Sub\r\n- x\r\n\r\n"
    "## Edit bounds\r\n\r\n"
    "## Project skills\r\n\r\n"
    "- **Locate:** none\r\n"
    "- **Design:** `a-skill`: for the design\r\n"
)

PLAN = (
    "# Plan\r\n\r\n"
    "### 11 — A\r\n**Files:** a.py\r\n\r\n"
    "### 111 — B\r\nBody.\r\n**Files:** b.py, c.py\r\n**Tried:** once\r\n\r\n\r\n"
    "### 112 — C\r\nNo files here.\r\n"
)

INDEX = "| ID | Behaviour |\r\n|---|---|\r\n| **WF-01** | one |\r\n"
AREA = "| ID | Behaviour |\r\n|---|---|\r\n| **WF-02** | two |\r\n"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


class BriefCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.repo = self.tmp / "repo"
        write(self.repo / ".claude" / "devflow.json", "{}")
        write(self.repo / ".claude" / "devflow.md", PROFILE)
        write(self.repo / "docs" / "plans" / "p.md", PLAN)
        write(self.repo / "docs" / "BEHAVIOUR.md", INDEX)
        write(self.repo / "docs" / "behaviour" / "area.md", AREA)

    def run_tool(self, *argv: str, project: Path | None = None) -> tuple[int, bytes]:
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="utf-8", newline="\r\n")
        with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(project or self.repo)}):
            with contextlib.redirect_stdout(stream):
                code = brief.main(list(argv))
        stream.flush()
        return code, raw.getvalue()

    def test_a_section_is_printed_byte_for_byte_with_crlf(self):
        code, out = self.run_tool("--section", "Architecture rules")
        self.assertEqual(code, 0)
        self.assertEqual(out, b"===== Architecture rules =====\n"
                              b"- A rule.\r\n  more\r\n\r\n### Sub\r\n- x\r\n"
                              b"===== end =====\n")

    def test_comment_and_heading_lines_inside_a_fenced_block_stay_in_the_section(self):
        body = ("Run these:\r\n\r\n```\r\n# comment\r\npython -m unittest\r\n## x\r\n```\r\n"
                "\r\nAfter the block.\r\n")
        write(self.repo / ".claude" / "devflow.md", f"## Verify\r\n\r\n{body}\r\n## Edit bounds\r\nx\r\n")
        code, out = self.run_tool("--section", "Verify")
        self.assertEqual(code, 0)
        self.assertEqual(out, b"===== Verify =====\n" + body.encode("utf-8") + b"===== end =====\n")

    def test_a_heading_is_matched_ignoring_case_and_outer_spaces(self):
        code, out = self.run_tool("--section", "  architecture RULES ")
        self.assertEqual(code, 0)
        self.assertEqual(out, b"=====   architecture RULES  =====\n"
                              b"- A rule.\r\n  more\r\n\r\n### Sub\r\n- x\r\n"
                              b"===== end =====\n")

    def test_crlf_is_not_doubled_on_a_translating_stdout(self):
        _, out = self.run_tool("--section", "Architecture rules")
        self.assertIn(b"- A rule.\r\n", out)
        self.assertNotIn(b"\r\r", out)

    def test_the_step_runs_from_its_heading_to_the_next_with_its_tried_line(self):
        code, out = self.run_tool("--step", "docs/plans/p.md", "111")
        self.assertEqual(code, 0)
        self.assertEqual(out, b"===== Step 111 (docs/plans/p.md) =====\n"
                              b"### 111 \xe2\x80\x94 B\r\nBody.\r\n**Files:** b.py, c.py\r\n"
                              b"**Tried:** once\r\n"
                              b"===== end =====\n")

    def test_files_line_rows_and_skills_line(self):
        code, out = self.run_tool("--step", "docs/plans/p.md", "111", "--files",
                                  "--rows", "WF-02,WF-01", "--skills", "Design")
        self.assertEqual(code, 0)
        self.assertIn(b"===== Files line =====\n**Files:** b.py, c.py\r\n"
                      b"===== Map rows WF-02,WF-01 =====\n"
                      b"| **WF-02** | two |\r\n| **WF-01** | one |\r\n"
                      b"===== Project skills: Design =====\n"
                      b"- **Design:** `a-skill`: for the design\r\n"
                      b"===== end =====\n", out)

    def test_a_none_or_missing_skills_line_prints_no_part(self):
        for phase in ("Locate", "Review"):
            with self.subTest(phase=phase):
                self.assertEqual(self.run_tool("--skills", phase), (0, b"===== end =====\n"))

    def test_every_problem_is_named_and_no_part_printed(self):
        profile = self.repo / ".claude" / "devflow.md"
        code, out = self.run_tool("--section", "Architecture rules", "--section", "Verify",
                                  "--section", "Edit bounds", "--step", "docs/plans/p.md", "999",
                                  "--files", "--rows", "WF-01,WF-99")
        self.assertEqual(code, 2)
        self.assertEqual(out.decode("utf-8"),
                         f"error: {profile} has no \"## Verify\" section\n"
                         f"error: {profile}: \"## Edit bounds\" is empty\n"
                         "error: docs/plans/p.md has no \"### 999\" step\n"
                         "error: no map row WF-99 in docs/BEHAVIOUR.md or docs/behaviour/\n")
        self.assertEqual(self.run_tool("--step", "docs/plans/p.md", "112", "--files"),
                         (2, b"error: step 112 has no **Files:** line\n"))
        self.assertEqual(self.run_tool("--step", "docs/plans/no.md", "1"),
                         (2, b"error: docs/plans/no.md not found\n"))

    def test_a_missing_config_says_to_run_setup(self):
        bare = self.tmp / "bare"
        bare.mkdir()
        code, out = self.run_tool("--section", "Verify", project=bare)
        self.assertEqual(code, 2)
        self.assertEqual(out.decode("utf-8"),
                         f"error: {bare / '.claude' / 'devflow.json'} not found "
                         "(run /devflow:setup)\n")

    def test_a_linked_clone_reads_the_store(self):
        clone = self.tmp / "clone"
        clone.mkdir()
        subprocess.run(["git", "init", "-q", str(clone)], check=True, capture_output=True)
        store = self.tmp / "store"
        write(store / ".claude" / "devflow.json", "{}")
        write(store / ".claude" / "devflow.md", "## Verify\r\nfrom the store\r\n")
        write(clone / ".git" / "devflow-store", str(store) + "\n")
        self.assertEqual(self.run_tool("--section", "Verify", project=clone),
                         (0, b"===== Verify =====\nfrom the store\r\n===== end =====\n"))

    def test_a_usage_error_exits_2(self):
        for argv in ([], ["--files"], ["--step", "docs/plans/p.md", "x"]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    brief.main(argv)
                self.assertEqual(caught.exception.code, 2)

    def test_help(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit) as caught:
                brief.main(["--help"])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("--section", out.getvalue())


if __name__ == "__main__":
    unittest.main()
