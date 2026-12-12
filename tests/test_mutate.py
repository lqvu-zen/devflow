from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "mutate.py"
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_checks import GitRepo

CALC = b"def double(n):\r\n    return n * 2\r\ndef spare():\r\n    return 1\r\n"
TEST_CALC = (b"import unittest\r\n\r\nimport calc\r\n\r\n\r\n"
             b"class TestCalc(unittest.TestCase):\r\n"
             b"    def test_doubles_three(self):\r\n"
             b"        self.assertEqual(calc.double(3), 6)\r\n")
UNITTEST = [sys.executable, "-m", "unittest"]


class MutateCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.folder = self.tmp / "repo"
        self.folder.mkdir()
        self.scratch = self.tmp / "temp"
        self.scratch.mkdir()
        self.repo = GitRepo(self.folder)
        self.repo.git("config", "core.autocrlf", "false")

    def write(self, name: str, data: bytes) -> Path:
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def commit(self, files: dict[str, bytes]) -> None:
        for name, data in files.items():
            self.write(name, data)
        self.repo.git("add", "-A")
        self.repo.git("commit", "-q", "-m", "Base")

    def run_tool(self, *options: str, command: list[str] | None = None,
                 dash: bool = True) -> subprocess.CompletedProcess:
        env = dict(self.repo.env, GIT_CEILING_DIRECTORIES=str(self.tmp), TMP=str(self.scratch),
                   TEMP=str(self.scratch), TMPDIR=str(self.scratch))
        tail = (["--", *(command or [*UNITTEST, "test_calc"])]) if dash else []
        return subprocess.run([sys.executable, str(TOOL), *options, *tail], cwd=self.folder,
                              capture_output=True, text=True, encoding="utf-8", env=env)

    def lines(self, done: subprocess.CompletedProcess) -> list[str]:
        return done.stdout.splitlines()

    def mutation_file(self, items: list[dict]) -> Path:
        path = self.tmp / "mutations.json"
        path.write_text(json.dumps(items), encoding="utf-8")
        return path

    def assertNoWorktreeLeft(self):
        listed = self.repo.git("worktree", "list", "--porcelain").splitlines()
        self.assertEqual([line for line in listed if line.startswith("worktree ")],
                         [f"worktree {self.repo.git('rev-parse', '--show-toplevel')}"])
        self.assertEqual(list(self.scratch.iterdir()), [])


class TestMutations(MutateCase):
    def setUp(self):
        super().setUp()
        self.commit({"calc.py": CALC, "test_calc.py": TEST_CALC})

    def test_a_mutation_the_test_catches_prints_red_with_the_failing_test(self):
        done = self.run_tool("--file", "calc.py", "--old", "n * 2", "--new", "n * 3")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        lines = self.lines(done)
        self.assertTrue(lines[0].startswith(
            "red (caught) calc.py:2: FAIL: test_doubles_three (test_calc.TestCalc"), lines)
        self.assertEqual(lines[-1], "mutate.py: 1 red, 0 green")

    def test_a_mutation_the_test_misses_prints_green(self):
        done = self.run_tool("--file", "calc.py", "--old", "return 1", "--new", "return 2")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(self.lines(done), ["green (survived) calc.py:4", "mutate.py: 0 red, 1 green"])

    def test_mutations_from_a_json_file_each_run_alone(self):
        path = self.mutation_file([
            {"file": "calc.py", "old": "    return n * 2\r\ndef spare():",
             "new": "    return n * 3\r\ndef spare():"},
            {"file": "calc.py", "old": "def spare():\r\n    return 1",
             "new": "def spare():\r\n    return 2", "name": "spare returns two"},
        ])
        done = self.run_tool("--mutations", str(path))
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        lines = self.lines(done)
        self.assertEqual(len(lines), 3, lines)
        self.assertTrue(lines[0].startswith("red (caught) calc.py:2: FAIL: test_doubles_three"), lines)
        self.assertEqual(lines[1:], ["green (survived) spare returns two", "mutate.py: 1 red, 1 green"])

    def test_an_old_text_found_twice_is_an_error_and_runs_nothing(self):
        marker = self.tmp / "ran.txt"
        command = [sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"]
        done = self.run_tool("--file", "calc.py", "--old", "return", "--new", "yield",
                             command=command)
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("error calc.py: old text found 2 times in calc.py", done.stdout)
        self.assertNotIn("red", done.stdout)
        self.assertNotIn("green", done.stdout)
        self.assertFalse(marker.exists())
        self.assertNoWorktreeLeft()

    def test_an_old_text_not_found_is_an_error(self):
        done = self.run_tool("--file", "calc.py", "--old", "n * 9", "--new", "n * 3")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("error calc.py: old text found 0 times in calc.py", done.stdout)
        self.assertNotIn("green", done.stdout)

    def test_a_new_text_equal_to_the_old_is_an_error(self):
        done = self.run_tool("--file", "calc.py", "--old", "n * 2", "--new", "n * 2")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("error calc.py: new text is the same as the old text", done.stdout)
        self.assertNotIn("green", done.stdout)

    def test_tests_red_without_a_mutation_are_an_error(self):
        self.write("test_calc.py", TEST_CALC.replace(b"calc.double(3), 6", b"calc.double(3), 7"))
        done = self.run_tool("--file", "calc.py", "--old", "return 1", "--new", "return 2")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("error: the tests fail without any mutation: FAIL: test_doubles_three",
                      done.stdout)
        self.assertNotIn("green", done.stdout)
        self.assertNoWorktreeLeft()

    def test_the_worktree_is_removed_after_a_run(self):
        done = self.run_tool("--file", "calc.py", "--old", "n * 2", "--new", "n * 3")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNoWorktreeLeft()

    def test_the_worktree_is_removed_after_a_command_that_cannot_start(self):
        done = self.run_tool("--file", "calc.py", "--old", "n * 2", "--new", "n * 3",
                             command=[str(self.tmp / "no-such-program")])
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("error: the test command cannot start", done.stdout)
        self.assertNoWorktreeLeft()

    def test_the_checkout_and_index_are_untouched(self):
        self.write("calc.py", CALC + b"def extra():\r\n    return 3\r\n")
        index = self.folder / ".git" / "index"
        before = (self.repo.git("status", "--porcelain", "--untracked-files=all"),
                  (self.folder / "calc.py").read_bytes(), index.read_bytes())
        done = self.run_tool("--file", "calc.py", "--old", "n * 2", "--new", "n * 3")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual((self.repo.git("status", "--porcelain", "--untracked-files=all"),
                          (self.folder / "calc.py").read_bytes(), index.read_bytes()), before)

    def test_a_hang_is_red_timed_out(self):
        done = self.run_tool("--file", "calc.py", "--old", "return n * 2",
                             "--new", "while True: pass", "--timeout", "10")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.lines(done)[0], "red (timed out after 10 s) calc.py:2")
        self.assertNoWorktreeLeft()

    def test_a_hang_under_a_wrapper_command_is_red_timed_out(self):
        wrapper = [sys.executable, "-c",
                   "import subprocess, sys; "
                   "sys.exit(subprocess.run([sys.executable, '-m', 'unittest', 'test_calc']).returncode)"]
        done = self.run_tool("--file", "calc.py", "--old", "return n * 2",
                             "--new", "while True: pass", "--timeout", "10", command=wrapper)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.lines(done)[0], "red (timed out after 10 s) calc.py:2")
        self.assertNoWorktreeLeft()

    def test_overlapping_matches_count_as_more_than_once(self):
        self.commit({"pad.py": b"PAD = 'aaa'\r\n"})
        done = self.run_tool("--file", "pad.py", "--old", "aa", "--new", "bb")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("error pad.py: old text found 2 times in pad.py", done.stdout)
        self.assertNotIn("green", done.stdout)

    def test_the_mutation_applies_to_the_checkouts_uncommitted_bytes(self):
        self.write("calc.py", CALC.replace(b"n * 2", b"n + n"))
        done = self.run_tool("--file", "calc.py", "--old", "n + n", "--new", "n + n + 1")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(self.lines(done)[0].startswith("red (caught) calc.py:2: FAIL: test_doubles_three"),
                        done.stdout)
        self.assertNotIn("FAILED (", self.lines(done)[0])


class TestSessionChanges(MutateCase):
    def test_changed_and_untracked_files_reach_the_worktree(self):
        self.commit({"calc.py": CALC, "expected.py": b"VALUE = 7\r\n"})
        self.write("expected.py", b"VALUE = 6\r\n")
        self.write("test_calc.py", TEST_CALC.replace(b"calc.double(3), 6",
                                                     b"calc.double(3), __import__('expected').VALUE"))
        done = self.run_tool("--file", "calc.py", "--old", "n * 2", "--new", "n * 3")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(self.lines(done)[0].startswith("red (caught) calc.py:2: FAIL: test_doubles_three"),
                        done.stdout)

    def test_deleted_and_renamed_files_are_reflected_in_the_worktree(self):
        self.commit({"calc.py": CALC, "test_calc.py": TEST_CALC, "gone.txt": b"gone\r\n",
                     "staged_gone.txt": b"staged\r\n", "before.txt": b"moved by git\r\n",
                     "old_name.txt": b"moved by hand\r\n"})
        (self.folder / "gone.txt").unlink()
        self.repo.git("rm", "-q", "staged_gone.txt")
        self.repo.git("mv", "before.txt", "after.txt")
        (self.folder / "old_name.txt").rename(self.folder / "new_name.txt")
        self.write("test_files.py", (
            b"import unittest\r\nfrom pathlib import Path\r\n\r\n\r\n"
            b"class TestFiles(unittest.TestCase):\r\n"
            b"    def test_the_session_files(self):\r\n"
            b"        for name in ('gone.txt', 'staged_gone.txt', 'before.txt', 'old_name.txt'):\r\n"
            b"            self.assertFalse(Path(name).exists(), name)\r\n"
            b"        self.assertEqual(Path('after.txt').read_bytes(), b'moved by git\\r\\n')\r\n"
            b"        self.assertEqual(Path('new_name.txt').read_bytes(), b'moved by hand\\r\\n')\r\n"))
        done = self.run_tool("--file", "calc.py", "--old", "n * 2", "--new", "n * 3",
                             command=[*UNITTEST, "test_calc", "test_files"])
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("error", done.stdout)
        self.assertTrue(self.lines(done)[0].startswith("red (caught) calc.py:2: FAIL: test_doubles_three"),
                        done.stdout)


class TestBadInput(MutateCase):
    def setUp(self):
        super().setUp()
        self.commit({"calc.py": CALC, "test_calc.py": TEST_CALC})

    def assertRefusedBeforeAnyWorktree(self, done: subprocess.CompletedProcess, words: str):
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn(words, done.stdout)
        self.assertNoWorktreeLeft()

    def test_a_json_item_missing_old(self):
        path = self.mutation_file([{"file": "calc.py", "new": "n * 3"}])
        self.assertRefusedBeforeAnyWorktree(self.run_tool("--mutations", str(path)),
                                            "needs a string 'old'")

    def test_a_path_outside_the_repository(self):
        (self.tmp / "x").write_bytes(b"n * 2\r\n")
        self.assertRefusedBeforeAnyWorktree(
            self.run_tool("--file", "../x", "--old", "n * 2", "--new", "n * 3"),
            "error ../x: ../x is outside the repository")

    def test_both_input_forms(self):
        path = self.mutation_file([{"file": "calc.py", "old": "n * 2", "new": "n * 3"}])
        self.assertRefusedBeforeAnyWorktree(
            self.run_tool("--mutations", str(path), "--file", "calc.py", "--old", "n * 2",
                          "--new", "n * 3"),
            "error: give --mutations or --file/--old/--new, not both")

    def test_no_test_command(self):
        self.assertRefusedBeforeAnyWorktree(
            self.run_tool("--file", "calc.py", "--old", "n * 2", "--new", "n * 3", dash=False),
            "error: no test command")


if __name__ == "__main__":
    unittest.main()
