from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "ci_wait.py"
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_checks import GitRepo, _load

ci_wait = _load("ci_wait", TOOL)

FAKE_GH = """\
import json, sys
from pathlib import Path
script = Path(sys.argv[1])
answers = json.loads(script.read_text(encoding="utf-8"))
counter = script.with_suffix(".count")
seen = int(counter.read_text()) if counter.exists() else 0
counter.write_text(str(seen + 1))
with open(script.with_suffix(".log"), "a", encoding="utf-8") as log:
    log.write(json.dumps(sys.argv[2:]) + "\\n")
answer = answers[min(seen, len(answers) - 1)]
sys.stdout.write(answer.get("out", ""))
sys.stderr.write(answer.get("err", ""))
sys.exit(answer.get("code", 0))
"""


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class CiWaitCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.folder = self.tmp / "repo"
        self.folder.mkdir()
        self.repo = GitRepo(self.folder)
        self.sha = self.repo.commit("Base", {"a.txt": "one\n"})
        self.fake = self.tmp / "fake_gh.py"
        self.fake.write_text(FAKE_GH, encoding="utf-8")
        self.script = self.tmp / "script.json"
        self.clock = FakeClock()
        before = os.getcwd()
        os.chdir(self.folder)
        self.addCleanup(os.chdir, before)

    def entry(self, status="completed", conclusion="success", run_id=111, name="test", sha=None):
        return {"databaseId": run_id, "status": status, "conclusion": conclusion if status == "completed" else "",
                "url": f"https://github.com/o/r/actions/runs/{run_id}", "workflowName": name,
                "headSha": self.sha if sha is None else sha}

    def answers(self, *answers):
        self.script.write_text(json.dumps([
            answer if isinstance(answer, dict) else {"out": json.dumps(answer)} for answer in answers]),
            encoding="utf-8")

    def calls(self):
        log = self.script.with_suffix(".log")
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    def run_tool(self, *args, gh=None):
        out = io.StringIO()
        gh = (sys.executable, str(self.fake), str(self.script)) if gh is None else gh
        with contextlib.redirect_stdout(out):
            code = ci_wait.main(list(args), gh=gh, clock=self.clock, sleep=self.clock.sleep)
        return code, out.getvalue().splitlines()


class TestCiWait(CiWaitCase):
    def test_a_green_run_prints_its_line_and_exits_0(self):
        self.answers([self.entry()])
        code, lines = self.run_tool()
        self.assertEqual(lines, ["test success (run 111): https://github.com/o/r/actions/runs/111",
                                 f"CI on {self.sha[:7]}: green"])
        self.assertEqual(code, 0)

    def test_a_red_run_exits_1(self):
        self.answers([self.entry(conclusion="failure")])
        code, lines = self.run_tool()
        self.assertEqual(lines, ["test failure (run 111): https://github.com/o/r/actions/runs/111",
                                 f"CI on {self.sha[:7]}: red"])
        self.assertEqual(code, 1)

    def test_a_run_still_going_is_waited_for_until_it_finishes(self):
        self.answers([self.entry(status="in_progress")], [self.entry(status="in_progress")], [self.entry()])
        code, lines = self.run_tool("--interval", "15")
        self.assertEqual(code, 0)
        self.assertEqual(lines[-1], f"CI on {self.sha[:7]}: green")
        self.assertEqual(len(self.calls()), 3)
        self.assertEqual(self.clock.now, 30)

    def test_no_run_within_the_wait_is_a_line_and_not_a_pass(self):
        self.answers([])
        code, lines = self.run_tool("--timeout", "30", "--interval", "10")
        self.assertEqual(lines, [f"CI on {self.sha[:7]}: no run after 30 seconds"])
        self.assertEqual(code, 2)
        self.assertEqual(self.clock.now, 30)

    def test_a_run_still_going_at_the_deadline_is_not_a_pass(self):
        self.answers([self.entry(status="in_progress")])
        code, lines = self.run_tool("--timeout", "30", "--interval", "10")
        self.assertEqual(lines, ["test in_progress (run 111): https://github.com/o/r/actions/runs/111",
                                 f"CI on {self.sha[:7]}: still running after 30 seconds"])
        self.assertEqual(code, 2)

    def test_a_failing_gh_ends_the_wait_with_its_error_line(self):
        self.answers({"err": "some context\nHTTP 401: Bad credentials\n", "code": 1})
        code, lines = self.run_tool()
        self.assertEqual(lines, [f"CI on {self.sha[:7]}: unknown (gh failed: HTTP 401: Bad credentials)"])
        self.assertEqual(code, 2)
        self.assertEqual(len(self.calls()), 1)

    def test_a_missing_gh_is_a_line_saying_so(self):
        code, lines = self.run_tool(gh=(str(self.tmp / "no-such-gh-here"),))
        self.assertEqual(lines, [f"CI on {self.sha[:7]}: unknown (gh failed: gh is not installed or not on PATH)"])
        self.assertEqual(code, 2)

    def test_gh_output_that_is_no_json_list_is_a_failure(self):
        self.answers({"out": "not json"})
        code, lines = self.run_tool()
        self.assertEqual(lines, [f"CI on {self.sha[:7]}: unknown (gh failed: gh printed no JSON list)"])
        self.assertEqual(code, 2)

    def test_a_run_on_another_commit_is_left_out(self):
        self.answers([self.entry(sha="f" * 40)])
        code, lines = self.run_tool("--timeout", "30", "--interval", "10")
        self.assertEqual(lines, [f"CI on {self.sha[:7]}: no run after 30 seconds"])
        self.assertEqual(code, 2)

    def test_one_red_run_among_green_ones_is_red(self):
        self.answers([self.entry(), self.entry(conclusion="failure", run_id=222, name="lint")])
        code, lines = self.run_tool()
        self.assertEqual(lines, ["test success (run 111): https://github.com/o/r/actions/runs/111",
                                 "lint failure (run 222): https://github.com/o/r/actions/runs/222",
                                 f"CI on {self.sha[:7]}: red"])
        self.assertEqual(code, 1)

    def test_a_named_commit_is_asked_for_by_its_full_hash(self):
        first = self.sha
        self.sha = self.repo.commit("Second", {"b.txt": "two\n"})
        self.answers([{**self.entry(), "headSha": first}])
        code, lines = self.run_tool(first[:9])
        self.assertEqual(code, 0)
        self.assertEqual(lines[-1], f"CI on {first[:7]}: green")
        command = self.calls()[0]
        self.assertEqual(command[command.index("--commit") + 1], first)

    def test_a_ref_that_is_no_commit_is_an_error_and_gh_is_never_called(self):
        self.answers([self.entry()])
        code, lines = self.run_tool("nosuchref")
        self.assertEqual(lines, ["ci_wait.py: cannot resolve nosuchref to a commit"])
        self.assertEqual(code, 2)
        self.assertEqual(self.calls(), [])

    def test_help_names_the_exit_codes(self):
        done = subprocess.run([sys.executable, str(TOOL), "--help"], capture_output=True, text=True,
                              encoding="utf-8", timeout=60)
        self.assertEqual(done.returncode, 0)
        self.assertIn("Exit 0", done.stdout)


if __name__ == "__main__":
    unittest.main()
