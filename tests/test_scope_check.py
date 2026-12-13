from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "scope_check.py"
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_checks import GitRepo

CONFIG = ('{"checks": {"version_files": [{"path": "version.json", '
          '"pattern": "\\"version\\": \\"([^\\"]+)\\""}]}}\n')

PROFILE = """\
# Project

## Edit bounds

- **The implementer may edit:** `src/` (except `src/vendor/`), `tests/`, `docs/BEHAVIOUR.md`, `docs/behaviour/`, `docs/architecture/`, `CHANGELOG.md`.
- **Only when the plan names them:** `.gitignore`.
- **Never edited outside a release commit:** `version.json`.
- **Never staged:** `out/`.

## Escalate

- none
"""

PLAN = """\
# Plan

## Steps

### 7 - A change
**Files:** possibly `src/maybe.py`, `src/a.py`, `tests/test_a.py`, `CHANGELOG.md`

### 8 - Another
**Files:** `.gitignore`

### 9 - Tests
**Files:** `tests/`

### 10 - No files
Nothing named here.
"""

TESTS = """\
import unittest


class T(unittest.TestCase):
    def test_one(self):
        self.assertEqual(1, 1)

    def test_two(self):
        assert 2 == 2

    def test_three(self):
        self.assertTrue(3)

    def test_four(self):
        x = 4
        self.assertTrue(x)
"""

PLAN_PATH = "docs/plans/plan.md"


class TestScopeCheck(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.folder = self.tmp / "repo"
        self.folder.mkdir()
        self.repo = GitRepo(self.folder)
        self.repo.git("config", "core.autocrlf", "false")

    def write(self, name: str, text: str, folder: Path | None = None) -> None:
        path = (folder or self.folder) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def commit(self, **replaced: str | None) -> None:
        files = {".claude/devflow.json": CONFIG, ".claude/devflow.md": PROFILE, PLAN_PATH: PLAN,
                 "tests/test_a.py": TESTS, "tests/app.test.js": "test(1);\n",
                 "src/a.py": "a = 1\n", "version.json": '{"version": "1.0.0"}\n'}
        files.update(replaced)
        for name, text in files.items():
            if text is not None:
                self.write(name, text)
        self.repo.git("add", "-A")
        self.repo.git("commit", "-q", "-m", "Base")

    def run_tool(self, *args: str) -> subprocess.CompletedProcess:
        env = dict(self.repo.env, GIT_CEILING_DIRECTORIES=str(self.tmp))
        return subprocess.run([sys.executable, str(TOOL), *args], cwd=self.folder,
                              capture_output=True, text=True, encoding="utf-8", env=env,
                              timeout=120)

    def check(self, expected: list[str], code: int, step: str | None = "7") -> None:
        args = [] if step is None else ["--step", PLAN_PATH, step]
        done = self.run_tool(*args)
        self.assertEqual(done.stdout.splitlines(), expected, done.stdout + done.stderr)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)

    def test_an_in_scope_change_prints_nothing(self):
        self.commit()
        self.write("src/a.py", "a = 2\n")
        self.write("CHANGELOG.md", "- a\n")
        self.check([], 0)

    def test_a_file_outside_the_files_line_is_named(self):
        self.commit()
        self.write("src/b.py", "b = 1\n")
        self.check(["scope: outside the Files line: src/b.py"], 1)

    def test_a_possibly_file_is_named_but_allowed(self):
        self.commit()
        self.write("src/maybe.py", "m = 1\n")
        self.check(['scope note: "possibly" file touched (allowed): src/maybe.py'], 0)

    def test_the_map_area_docs_and_the_plan_are_allowed(self):
        self.commit()
        for name in ("docs/BEHAVIOUR.md", "docs/behaviour/x.md", "docs/architecture/y.md",
                     "docs/STATUS.md"):
            self.write(name, "changed\n")
        self.write(PLAN_PATH, PLAN + "\nchanged\n")
        self.check([], 0)

    def test_edit_bounds_findings(self):
        self.commit()
        cases = {
            "outside": ("other/x.txt", "scope: outside Edit bounds: other/x.txt"),
            "vendor exclude": ("src/vendor/v.py", "scope: outside Edit bounds: src/vendor/v.py"),
            "never staged": ("out/x.txt", "scope: Edit bounds, never staged: out/x.txt"),
            "release only": ("version.json", "scope: Edit bounds, never edited outside a release "
                                             "commit: version.json"),
            "named only": (".gitignore", "scope: Edit bounds, only when the plan names it: "
                                         ".gitignore"),
        }
        for name, (path, line) in cases.items():
            with self.subTest(name):
                target = self.folder / path
                before = target.read_bytes() if target.exists() else None
                self.write(path, "changed\n")
                done = self.run_tool("--step", PLAN_PATH, "7")
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertEqual(done.stdout.splitlines()[:2],
                                 [line, f"scope: outside the Files line: {path}"], done.stdout)
                if before is None:
                    target.unlink()
                else:
                    target.write_bytes(before)
        with self.subTest("named and listed"):
            self.write(".gitignore", "x\n")
            self.check([], 0, "8")

    def test_a_version_file_touched_names_the_change(self):
        self.commit()
        cases = {'{"version": "1.1.0"}\n': "version 1.0.0 -> 1.1.0",
                 '{"version": "1.0.0", "a": 1}\n': "version unchanged"}
        for text, change in cases.items():
            with self.subTest(change):
                self.write("version.json", text)
                self.check(["scope: Edit bounds, never edited outside a release commit: "
                            "version.json",
                            "scope: outside the Files line: version.json",
                            f"scope: version file touched: version.json ({change})"], 1)

    def test_older_python_tests(self):
        self.commit()
        name = "tests/test_a.py"
        four = "\n    def test_four(self):\n        x = 4\n        self.assertTrue(x)\n"
        cases = {
            "removed": (four, "", f"scope: test removed: {name}::T.test_four"),
            "renamed": ("def test_four", "def test_vier",
                        f"scope: test renamed: {name}::T.test_four -> T.test_vier"),
            "skip decorator": ("    def test_one", "    @unittest.skip('no')\n    def test_one",
                               f"scope: test skipped: {name}::T.test_one"),
            "skipTest": ("self.assertTrue(3)", "self.skipTest('no')\n        self.assertTrue(3)",
                         f"scope: test skipped: {name}::T.test_three"),
            "assertEqual removed": ("self.assertEqual(1, 1)", "pass",
                                    f"scope: assertion removed or changed: {name}::T.test_one (1)"),
            "bare assert changed": ("assert 2 == 2", "assert 2 >= 2",
                                    f"scope: assertion removed or changed: {name}::T.test_two (1)"),
            "other body edit": ("x = 4", "x = 5", f"scope: test edited: {name}::T.test_four"),
        }
        for label, (old, new, line) in cases.items():
            with self.subTest(label):
                self.assertIn(old, TESTS)
                self.write(name, TESTS.replace(old, new))
                self.check([line], 1)

    def test_a_new_test_file_is_not_flagged(self):
        self.commit()
        self.write("tests/test_b.py", "import unittest\n\n\n@unittest.skip('x')\n"
                                      "def test_new():\n    pass\n")
        self.check([], 0, "9")

    def test_a_deleted_test_file_is_named(self):
        self.commit()
        (self.folder / "tests" / "test_a.py").unlink()
        self.check(["scope: test file deleted: tests/test_a.py"], 1)

    def test_another_language_reads_the_file_list_only(self):
        self.commit()
        self.write("tests/app.test.js", "test(2);\n")
        self.check(["scope note: not Python, only the file list was read: tests/app.test.js"],
                   0, "9")

    def test_unreadable_edit_bounds_are_a_note_never_silence(self):
        may = "- **The implementer may edit:** `src/` (except `<generated>/`), `tests/`."
        other = "- **Anything else:** `src/`."
        self.commit(**{".claude/devflow.md": f"## Edit bounds\n\n{may}\n{other}\n"})
        self.write("src/a.py", "a = 2\n")
        self.check([f"scope note: Edit bounds not read: {may}",
                    f"scope note: Edit bounds not read: {other}"], 0)
        with self.subTest("no section"):
            self.write(".claude/devflow.md", "# Project\n")
            done = self.run_tool("--step", PLAN_PATH, "7")
            self.assertIn('scope note: Edit bounds not read: the profile has no "## Edit bounds" '
                          "section", done.stdout.splitlines(), done.stdout)

    def test_a_placeholder_path_is_left_out_and_the_rest_of_its_line_read(self):
        profile = (PROFILE
                   .replace("them:** `.gitignore`.", "them:** `.gitignore`, `plugins/<name>/plugin.json`.")
                   .replace("staged:** `out/`.", "staged:** `out/`, `<data dir>/`.")
                   .replace("commit:** `version.json`.", "commit:** `<version file>`."))
        self.commit(**{".claude/devflow.md": profile})
        notes = ['scope note: Edit bounds not read: `plugins/<name>/plugin.json` in '
                 '"Only when the plan names them"',
                 "scope note: Edit bounds not read: - **Never edited outside a release commit:** "
                 "`<version file>`.",
                 'scope note: Edit bounds not read: `<data dir>/` in "Never staged"']
        with self.subTest("named and listed"):
            self.write(".gitignore", "x\n")
            self.check(notes, 0, "8")
        with self.subTest("never staged still read"):
            self.write("out/x.txt", "x\n")
            self.check(["scope: Edit bounds, never staged: out/x.txt",
                        "scope: outside the Files line: out/x.txt", *notes], 1, "8")

    def test_changes_outside_test_functions_are_a_note(self):
        base = TESTS.replace("class T(unittest.TestCase):\n",
                             "LIMIT = 3\n\n\nclass T(unittest.TestCase):\n"
                             "    def setUp(self):\n        self.n = 1\n\n")
        note = "scope note: changed or removed outside test functions: tests/test_a.py"
        cases = {
            "constant changed": ("LIMIT = 3", "LIMIT = 4", [note]),
            "setUp removed": ("    def setUp(self):\n        self.n = 1\n\n", "", [note]),
            "base class changed": ("(unittest.TestCase)", "(object)", [note]),
            "helper added": ("LIMIT = 3\n", "LIMIT = 3\n\n\ndef helper():\n    return 1\n", []),
            "comment and blank lines": ("LIMIT = 3\n", "LIMIT = 3  # three\n\n\n", []),
        }
        self.commit(**{"tests/test_a.py": base})
        for label, (old, new, expected) in cases.items():
            with self.subTest(label):
                self.assertIn(old, base)
                self.write("tests/test_a.py", base.replace(old, new))
                self.check(expected, 0)

    def test_a_step_with_no_files_line_is_a_note(self):
        self.commit()
        self.write("src/b.py", "b = 1\n")
        self.check(["scope note: step 10 has no **Files:** line, it was not checked"], 0, "10")

    def test_a_missing_profile_is_a_note(self):
        self.commit(**{".claude/devflow.md": None})
        self.write("other/x.txt", "x\n")
        self.check(["scope note: no .claude/devflow.md, Edit bounds not read",
                    "scope note: no step given, the Files line was not checked"], 0, None)

    def test_a_bad_step_key_is_an_error(self):
        self.commit()
        done = self.run_tool("--step", PLAN_PATH, "x7")
        self.assertEqual(done.stdout, "error: x7 is not a step number\n", done.stderr)
        self.assertEqual(done.returncode, 2)

    def test_no_step_notes_the_files_line_unchecked(self):
        self.commit()
        self.write("src/b.py", "b = 1\n")
        self.check(["scope note: no step given, the Files line was not checked"], 0, None)

    def test_a_missing_step_is_an_error(self):
        self.commit()
        done = self.run_tool("--step", PLAN_PATH, "99")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertTrue(done.stdout.startswith("error: "), done.stdout)
        self.assertIn("### 99", done.stdout)

    def test_it_reads_the_plan_and_profile_from_a_linked_store(self):
        store = self.tmp / "store"
        for name, text in {".claude/devflow.json": CONFIG, ".claude/devflow.md": PROFILE,
                           PLAN_PATH: PLAN}.items():
            self.write(name, text, store)
        self.write("src/a.py", "a = 1\n")
        self.repo.git("add", "-A")
        self.repo.git("commit", "-q", "-m", "Base")
        git_dir = Path(self.repo.git("rev-parse", "--absolute-git-dir")).resolve()
        (git_dir / "devflow-store").write_text(str(store) + "\n", encoding="utf-8")
        self.write("other.txt", "x\n")
        self.check(["scope: outside Edit bounds: other.txt",
                    "scope: outside the Files line: other.txt"], 1)

    def test_help_names_the_exit_codes(self):
        done = self.run_tool("--help")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Exit 0: no finding", done.stdout)
        self.assertIn("1: a finding", done.stdout)
        self.assertIn("2: an error", done.stdout)


if __name__ == "__main__":
    unittest.main()
