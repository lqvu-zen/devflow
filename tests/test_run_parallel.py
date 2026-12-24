from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
RUNNER = TESTS / "run_parallel.py"

spec = importlib.util.spec_from_file_location("run_parallel", RUNNER)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def passing(count):
    methods = "".join(f"    def test_{number}(self):\n        pass\n" for number in range(count))
    return "import unittest\n\n\nclass T(unittest.TestCase):\n" + methods


FAILING = """import unittest


class T(unittest.TestCase):
    def test_fails(self):
        self.fail("the assertion message")
"""

EXITING = """import os
import unittest


class T(unittest.TestCase):
    def test_exits(self):
        os._exit(0)
"""

NON_LATIN = "\u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0430 \u691c\u67fb"

PRINTING = f"""import sys
import unittest


class T(unittest.TestCase):
    def test_fails(self):
        sys.stdout.buffer.write({NON_LATIN.encode("utf-8")!r} + b"\\n")
        sys.stdout.buffer.flush()
        self.fail("boom")
"""


class TestRunParallel(unittest.TestCase):
    def run_on(self, modules, **env):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "cases"
            folder.mkdir()
            for name, source in modules.items():
                (folder / name).write_text(source, encoding="utf-8")
            return subprocess.run(
                [sys.executable, str(RUNNER), "--start", str(folder), "--jobs", "2"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                env={**os.environ, **env},
                timeout=120,
            )

    def test_passing_modules_are_named_and_their_tests_summed(self):
        done = self.run_on({"test_one.py": passing(1), "test_two.py": passing(2)})
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn(b"test_one.py: ok", done.stdout)
        self.assertIn(b"test_two.py: ok", done.stdout)
        self.assertIn(b"2 modules, 3 tests", done.stdout)

    def test_a_failing_module_fails_the_run_and_shows_its_output(self):
        done = self.run_on({"test_bad.py": FAILING, "test_one.py": passing(1), "test_two.py": passing(2)})
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(b"the assertion message", done.stdout)
        self.assertIn(b"test_bad.py: FAILED", done.stdout)
        self.assertIn(b"test_one.py: ok", done.stdout)
        self.assertIn(b"test_two.py: ok", done.stdout)
        self.assertIn(b"failed: test_bad.py", done.stdout)

    def test_a_module_that_cannot_be_imported_fails_the_run(self):
        done = self.run_on({"test_broken.py": "import a_module_that_does_not_exist\n"})
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(b"test_broken.py: FAILED", done.stdout)

    def test_a_module_with_no_tests_fails_the_run(self):
        done = self.run_on({"test_hollow.py": "import unittest\n"})
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(b"test_hollow.py: FAILED", done.stdout)

    def test_a_module_that_ends_without_a_test_count_fails_the_run(self):
        done = self.run_on({"test_gone.py": EXITING})
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(b"test_gone.py: FAILED", done.stdout)

    def test_a_folder_with_no_modules_fails_the_run(self):
        done = self.run_on({})
        self.assertEqual(done.returncode, 1, done.stdout)

    def test_output_the_console_cannot_encode_is_passed_through(self):
        done = self.run_on({"test_print.py": PRINTING}, PYTHONIOENCODING="cp1252")
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(NON_LATIN.encode("utf-8"), done.stdout)
        self.assertEqual(done.stderr, b"")

    def test_every_test_module_of_this_repo_is_run(self):
        self.assertEqual(set(runner.test_modules(TESTS)), set(TESTS.rglob("test*.py")))


if __name__ == "__main__":
    unittest.main()
