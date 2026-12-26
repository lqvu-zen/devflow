from __future__ import annotations

import os
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "verify.py"
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_checks import GitRepo

FENCE = "```"


def command_line(*parts: str) -> str:
    return shlex.join(parts)


class VerifyCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.folder = self.tmp / "repo"
        self.folder.mkdir()
        self.scripts = self.tmp / "scripts"
        self.scripts.mkdir()
        self.repo = GitRepo(self.folder)
        self.repo.git("config", "core.autocrlf", "false")
        self.count = 0

    def write(self, name: str, text: str, folder: Path | None = None) -> Path:
        path = (folder or self.folder) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def fake(self, out: str = "", err: str = "", code: int = 0, sleep: float = 0,
             touch: str = "") -> str:
        self.count += 1
        body = (f"import sys, time\n"
                f"sys.stdout.write({out!r})\nsys.stderr.write({err!r})\n"
                f"sys.stdout.flush()\nsys.stderr.flush()\n")
        if touch:
            body += f"open({touch!r}, 'w').write('x')\n"
        if sleep:
            body += f"time.sleep({sleep!r})\n"
        body += f"sys.exit({code})\n"
        script = self.write(f"fake{self.count}.py", body, self.scripts)
        return command_line(sys.executable, str(script))

    def profile(self, verify_section: str) -> str:
        return ("# Project\n\n## Architecture rules\n\n- one\n\n" + verify_section
                + "\n## Edit bounds\n\n- all\n")

    def block(self, *commands: str, intro: str = "Run from the repo root.\n") -> str:
        return f"## Verify\n\n{intro}\n{FENCE}bash\n" + "\n".join(commands) + f"\n{FENCE}\n"

    def project(self, verify_section: str, extra: dict[str, str] | None = None) -> None:
        files = {".claude/devflow.json": "{}", ".claude/devflow.md": self.profile(verify_section),
                 "a.txt": "one\n"}
        files.update(extra or {})
        for name, text in files.items():
            self.write(name, text)
        self.repo.git("add", "-A")
        self.repo.git("commit", "-q", "-m", "Base")

    def run_tool(self, *args: str, timeout: float = 120,
                 env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        env = dict(env or self.repo.env, GIT_CEILING_DIRECTORIES=str(self.tmp))
        return subprocess.run([sys.executable, str(TOOL), *args], cwd=self.folder,
                              capture_output=True, text=True, encoding="utf-8", env=env,
                              timeout=timeout)


class TestVerify(VerifyCase):
    def test_it_runs_each_command_of_the_first_block_and_prints_its_counts(self):
        marker = self.folder / "marker.txt"
        first = self.fake(err="Ran 4 tests in 0.010s\n\nOK (skipped=1)\n")
        second = self.fake(out="===== 2 passed, 1 skipped in 0.12s =====\n")
        later = self.fake(touch=str(marker))
        section = (f"## Verify\n\nRun it.\n\n{FENCE}bash\n# note\n{first}\n\n{second}\n{FENCE}\n\n"
                   f"Also, for some changes:\n\n{FENCE}bash\n{later}\n{FENCE}\n")
        self.project(section)
        done = self.run_tool()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn(f"green: {first}", done.stdout)
        self.assertIn(f"green: {second}", done.stdout)
        self.assertIn("  3 passed, 0 failed, 1 skipped; exit 0", done.stdout)
        self.assertIn("  2 passed, 0 failed, 1 skipped; exit 0", done.stdout)
        self.assertIn("verify.py: 2 green, 0 red", done.stdout)
        self.assertFalse(marker.exists())

    def test_a_tool_that_prints_no_counts_says_not_reported(self):
        command = self.fake(out="all clean\n")
        self.project(self.block(command))
        done = self.run_tool()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn(f"green: {command}", done.stdout)
        self.assertIn("  passed: not reported, failed: not reported, skipped: not reported; exit 0",
                      done.stdout)

    def test_a_failing_command_is_red_and_the_later_ones_still_run(self):
        bad = self.fake(err="FAIL: test_x (m.T.test_x)\n\nRan 5 tests in 0.1s\n\n"
                            "FAILED (failures=1, errors=1)\n", code=1)
        good = self.fake(out="fine\n")
        self.project(self.block(bad, good))
        done = self.run_tool()
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn(f"red: {bad}", done.stdout)
        self.assertIn("  3 passed, 2 failed, 0 skipped; exit 1", done.stdout)
        self.assertIn("    FAIL: test_x (m.T.test_x)", done.stdout)
        self.assertIn(f"green: {good}", done.stdout)
        self.assertIn("verify.py: 1 green, 1 red", done.stdout)

    def test_a_run_where_no_test_ran_is_red(self):
        outputs = {"all skipped": "Ran 2 tests in 0.001s\n\nOK (skipped=2)\n",
                   "none ran": "Ran 0 tests in 0.000s\n\nNO TESTS RAN\n"}
        for name, text in outputs.items():
            with self.subTest(name):
                command = self.fake(err=text)
                self.write(".claude/devflow.md", self.profile(self.block(command)))
                done = self.run_tool()
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn(f"red (no test ran): {command}", done.stdout)

    def test_a_hanging_command_is_killed_at_the_timeout(self):
        command = self.fake(sleep=120)
        self.project(self.block(command))
        started = time.monotonic()
        done = self.run_tool("--timeout", "2", timeout=100)
        self.assertLess(time.monotonic() - started, 60)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn(f"red (timed out after 2 s): {command}", done.stdout)
        self.assertIn("; no exit", done.stdout)

    def test_a_posix_prefix_and_a_for_loop_come_out_green_with_their_counts(self):
        script = self.write("probe.py", "import os, sys\n"
                            "ran = os.environ.get('DEVFLOW_PROBE') or sys.argv[1]\n"
                            "print(f'Ran {int(ran)} tests in 0.010s\\n\\nOK')\n", self.scripts)
        probe = command_line(sys.executable, str(script))
        prefix = f"DEVFLOW_PROBE=4 {probe}"
        loop = f"for n in 2 3; do {probe} $n; done"
        self.project(self.block(prefix, loop))
        done = self.run_tool(env=self.env_without_a_shell_on_path())
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn(f"green: {prefix}\n  4 passed, 0 failed, 0 skipped; exit 0\n", done.stdout)
        self.assertIn(f"green: {loop}\n  5 passed, 0 failed, 0 skipped; exit 0\n", done.stdout)

    def test_backslashes_and_quotes_reach_the_command_as_written(self):
        script = self.write("args.py", "import sys\nprint(ascii(sys.argv[1:]))\n"
                            "sys.exit(sys.argv[1:] != [chr(92) * 2, 'a\"b', '$HOME'])\n",
                            self.scripts)
        command = command_line(sys.executable, str(script)) + " '\\\\' 'a\"b' '$HOME'"
        self.project(self.block(command))
        done = self.run_tool()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn(f"green: {command}", done.stdout)

    def test_the_timeout_kills_a_process_two_shells_down(self):
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)
        listener.settimeout(30)
        script = self.write("hang.py", "import socket, sys, time\n"
                            "link = socket.create_connection(('127.0.0.1', int(sys.argv[1])))\n"
                            "time.sleep(60)\n", self.scripts)
        inner = command_line(sys.executable, str(script), str(listener.getsockname()[1]))
        command = f"{command_line('sh', '-c', inner + '; echo inner')}; echo outer"
        self.project(self.block(command))
        done = self.run_tool("--timeout", "10", timeout=100)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn(f"red (timed out after 10 s): {command}", done.stdout)
        link, _ = listener.accept()
        self.addCleanup(link.close)
        link.settimeout(5)
        try:
            left = link.recv(1)
        except ConnectionResetError:
            left = b""
        except TimeoutError:
            self.fail("the command's process outlived the timeout")
        self.assertEqual(left, b"")

    def env_without_a_shell_on_path(self) -> dict[str, str]:
        env = dict(self.repo.env)
        if os.name != "nt":
            return env
        env.pop("CLAUDE_CODE_GIT_BASH_PATH", None)
        decoy = self.tmp / "decoy"
        decoy.mkdir()
        shutil.copy2(Path(os.environ["SystemRoot"]) / "System32" / "where.exe", decoy / "bash.exe")
        kept = [folder for folder in os.environ["PATH"].split(os.pathsep) if folder
                and not (Path(folder) / "bash.exe").exists() and not (Path(folder) / "sh.exe").exists()]
        env["PATH"] = os.pathsep.join([str(decoy), *kept])
        return env

    @unittest.skipUnless(os.name == "nt", "a POSIX system always has /bin/sh")
    def test_with_no_posix_shell_it_says_so_and_runs_nothing(self):
        marker = self.folder / "marker.txt"
        self.project(self.block(self.fake(touch=str(marker))))
        empty = self.tmp / "empty"
        empty.mkdir()
        env = dict(self.env_without_a_shell_on_path(), GIT_EXEC_PATH=str(empty))
        done = self.run_tool(env=env)
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertEqual(len(done.stdout.splitlines()), 1, done.stdout)
        self.assertTrue(done.stdout.startswith("error: "), done.stdout)
        self.assertIn("CLAUDE_CODE_GIT_BASH_PATH", done.stdout)
        self.assertFalse(marker.exists())

    @unittest.skipUnless(os.name == "nt", "the setting is read only on Windows")
    def test_the_shell_claude_code_is_told_to_use_comes_first(self):
        self.project(self.block("x = 6 * 7; print(x)"))
        env = dict(self.repo.env, CLAUDE_CODE_GIT_BASH_PATH=sys.executable)
        done = self.run_tool(env=env)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("green: x = 6 * 7; print(x)", done.stdout)

    def test_it_writes_the_review_diff_and_lists_the_changed_files(self):
        command = self.fake(out="ok\n")
        self.project(self.block(command))
        self.write("a.txt", "two\n")
        self.write("b.txt", "fresh\n")
        done = self.run_tool()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        lines = done.stdout.splitlines()
        diff = Path(next(line for line in lines if line.startswith("diff: "))[len("diff: "):])
        git_dir = Path(self.repo.git("rev-parse", "--absolute-git-dir")).resolve()
        self.assertTrue(diff.is_file())
        self.assertEqual(diff.resolve().parent, (git_dir / "devflow-review").resolve())
        self.assertIn("fresh", diff.read_text(encoding="utf-8"))
        self.assertIn("changed:", lines)
        self.assertIn(" M a.txt", done.stdout)
        self.assertIn("?? b.txt", done.stdout)

    def test_a_verify_section_it_cannot_read_is_an_error_naming_the_heading(self):
        cases = {
            "no heading": "## Edit rules\n\nnothing\n",
            "other heading only": f"## Verifying\n\n{FENCE}\npython -m unittest\n{FENCE}\n",
            "prose and no block": "## Verify\n\nRun the tests by hand.\n",
            "empty block": f"## Verify\n\n{FENCE}bash\n\n# only a note\n{FENCE}\n",
            "placeholder block": self.block("<unit tests>", "<lint>"),
            "unclosed block": f"## Verify\n\n{FENCE}bash\npython -m unittest\n",
        }
        self.write(".claude/devflow.json", "{}")
        self.repo.git("add", "-A")
        self.repo.git("commit", "-q", "-m", "Base")
        for name, section in cases.items():
            with self.subTest(name):
                self.write(".claude/devflow.md", self.profile(section))
                self.assert_error()
        with self.subTest("no profile"):
            (self.folder / ".claude" / "devflow.md").unlink()
            self.assert_error()

    def assert_error(self):
        done = self.run_tool()
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        lines = done.stdout.splitlines()
        self.assertTrue(lines[0].startswith("error: "), done.stdout)
        self.assertIn("## Verify", lines[0])
        for line in lines:
            self.assertFalse(line.startswith(("green", "red", "diff:")), done.stdout)

    def test_it_reads_the_profile_from_a_linked_store(self):
        store = self.tmp / "store"
        command = self.fake(out="fine\n")
        self.write(".claude/devflow.json", "{}", store)
        self.write(".claude/devflow.md", self.profile(self.block(command)), store)
        self.write("a.txt", "one\n")
        self.repo.git("add", "-A")
        self.repo.git("commit", "-q", "-m", "Base")
        git_dir = Path(self.repo.git("rev-parse", "--absolute-git-dir")).resolve()
        (git_dir / "devflow-store").write_text(str(store) + "\n", encoding="utf-8")
        done = self.run_tool()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn(f"green: {command}", done.stdout)

    def scoped_project(self, command: str) -> None:
        section = (self.block(command)
                   + "\n## Edit bounds\n\n- **The implementer may edit:** `a.txt`, `docs/`.\n")
        plan = "# Plan\n\n## Steps\n\n### 3 - Change a\n**Files:** `a.txt`\n"
        self.project(section, {"docs/plans/p.md": plan})

    def test_step_prints_the_scope_lines(self):
        self.scoped_project(self.fake(out="ok\n"))
        self.write("other.txt", "x\n")
        done = self.run_tool("--step", "docs/plans/p.md", "3")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        lines = done.stdout.splitlines()
        self.assertEqual(lines[-3:-1], ["scope: outside Edit bounds: other.txt",
                                        "scope: outside the Files line: other.txt"], done.stdout)
        self.assertLess(lines.index("changed:"), lines.index("scope: outside Edit bounds: other.txt"))
        self.assertEqual(lines[-1], "verify.py: 1 green, 0 red")

    def test_an_in_scope_change_prints_in_scope(self):
        self.scoped_project(self.fake(out="ok\n"))
        self.write("a.txt", "two\n")
        done = self.run_tool("--step", "docs/plans/p.md", "3")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.splitlines()[-2], "scope: in scope", done.stdout)

    def test_a_missing_step_is_an_error_before_any_command(self):
        marker = self.folder / "marker.txt"
        self.scoped_project(self.fake(touch=str(marker)))
        done = self.run_tool("--step", "docs/plans/p.md", "99")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertTrue(done.stdout.startswith("error: "), done.stdout)
        self.assertFalse(marker.exists())

    def test_help_names_the_heading_and_the_exit_codes(self):
        done = self.run_tool("--help")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("## Verify", done.stdout)
        self.assertIn("Exit 0", done.stdout)


if __name__ == "__main__":
    unittest.main()
