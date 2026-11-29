from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "evals" / "micro" / "micro_test.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


micro = _load("micro_test", SCRIPT_PATH)

FAKE_CLAUDE = r'''
import json
import os
import sys

log = os.environ["FAKE_LOG"]
with open(os.environ["FAKE_SCRIPT"], encoding="utf-8") as handle:
    replies = json.load(handle)
try:
    with open(log, encoding="utf-8") as handle:
        index = sum(1 for _ in handle)
except FileNotFoundError:
    index = 0
spec = replies[index] if index < len(replies) else {}
record = {"argv": sys.argv[1:], "cwd": os.getcwd(), "files": os.listdir("."),
          "claudecode": os.environ.get("CLAUDECODE"),
          "waiver": os.environ.get("DEVFLOW_COMMIT_WITHOUT_ASKING")}
with open(log, "a", encoding="utf-8") as handle:
    handle.write(json.dumps(record) + "\n")
result = {"type": "result", "subtype": spec.get("subtype", "success"), "is_error": spec.get("error", False),
          "result": spec.get("reply", "no"), "modelUsage": {"fake-model-1": {}}}
if spec.get("cost", 0.01) is not None:
    result["total_cost_usd"] = spec.get("cost", 0.01)
print(json.dumps(result))
'''

LIMIT = "You've hit your session limit · resets 2:10am (Asia/Bangkok)"
BRIEF = "End with a verdict.\nOne line only.\n"
SCENARIO = "Is the change ready?\n"


class MicroCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="devflow-micro-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.fake = self.tmp / "fake_claude.py"
        self.fake.write_text(FAKE_CLAUDE, encoding="utf-8")
        self.log = self.tmp / "log.jsonl"
        self.script = self.tmp / "script.json"
        self.brief = self.tmp / "brief.md"
        self.brief.write_text(BRIEF, encoding="utf-8", newline="\n")
        self.scenario = self.tmp / "scenario.md"
        self.scenario.write_text(SCENARIO, encoding="utf-8", newline="\n")
        self.env = mock.patch.dict(os.environ, {"FAKE_LOG": str(self.log), "FAKE_SCRIPT": str(self.script),
                                                "CLAUDECODE": "1", "DEVFLOW_COMMIT_WITHOUT_ASKING": "0" * 32})
        self.env.start()
        self.addCleanup(self.env.stop)

    def replies(self, specs):
        self.script.write_text(json.dumps(specs), encoding="utf-8")

    def records(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def options(self, **changes) -> list[str]:
        values = {"brief": str(self.brief), "scenario": str(self.scenario), "marker": "^VERDICT: PASS",
                  "model": "m", "dollars": "1", "runs": "2"}
        values.update(changes)
        return [part for key, value in values.items() if value is not None for part in (f"--{key}", value)]

    def main(self, **changes):
        out, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errors):
            code = micro.main(self.options(**changes), claude=[sys.executable, str(self.fake)])
        return code, out.getvalue().splitlines()


class TestMicroTest(MicroCase):
    def test_the_arms_alternate_and_only_the_wording_carries_the_brief(self):
        self.replies([])
        code, out = self.main()
        calls = [record["argv"] for record in self.records()]
        self.assertEqual(0, code, out)
        self.assertEqual([True, False, True, False], ["--append-system-prompt" in argv for argv in calls])
        for argv in calls:
            self.assertEqual(["-p", SCENARIO], argv[:2])
            self.assertIn("--safe-mode", argv)
            self.assertIn("--no-session-persistence", argv)
            self.assertEqual("", argv[argv.index("--tools") + 1])
            self.assertEqual("m", argv[argv.index("--model") + 1])
            self.assertEqual("json", argv[argv.index("--output-format") + 1])
            self.assertNotIn("--effort", argv)
        for argv in calls[::2]:
            self.assertEqual(BRIEF, argv[argv.index("--append-system-prompt") + 1])
        self.assertEqual(["wording 1: not marked ($0.0100)", "control 1: not marked ($0.0100)",
                          "wording 2: not marked ($0.0100)", "control 2: not marked ($0.0100)"], out[:4])
        self.assertIn("Cost: $0.0400 (4 samples)", out)
        self.assertIn("Models: fake-model-1", out)

    def test_an_effort_is_passed_only_when_given(self):
        self.replies([])
        self.main(runs="1", effort="low")
        for record in self.records():
            self.assertEqual("low", record["argv"][record["argv"].index("--effort") + 1])

    def test_five_samples_an_arm_by_default(self):
        self.replies([])
        self.main(runs=None)
        self.assertEqual(10, len(self.records()))

    def test_counts_marked_replies_per_arm(self):
        self.replies([{"reply": "Not ready.\nVERDICT: PASS"}, {"reply": "no"}, {"reply": "no"}, {"reply": "no"}])
        code, out = self.main()
        self.assertEqual(0, code, out)
        self.assertEqual("wording 1: marked ($0.0100)", out[0])
        self.assertIn("wording: 1 of 2 marked, 0 errors", out)
        self.assertIn("control: 0 of 2 marked, 0 errors", out)

    def test_an_error_is_counted_as_an_error_not_unmarked(self):
        self.replies([{"error": True, "subtype": "error_during_execution", "reply": "VERDICT: PASS"}, {},
                      {"reply": "VERDICT: PASS"}, {}])
        code, out = self.main()
        self.assertEqual(1, code, out)
        self.assertEqual("wording 1: error (error_during_execution) ($0.0100)", out[0])
        self.assertIn("wording: 1 of 1 marked, 1 errors", out)
        self.assertIn("control: 0 of 2 marked, 0 errors", out)
        self.assertEqual(4, len(self.records()))

    def test_the_cap_passes_what_is_left_and_stops_before_the_dearest_sample_would_overrun(self):
        self.replies([{"cost": 0.10}] * 4)
        code, out = self.main(dollars="0.25")
        budgets = [record["argv"][record["argv"].index("--max-budget-usd") + 1] for record in self.records()]
        self.assertEqual(["0.25", "0.15"], budgets)
        self.assertEqual(1, code, out)
        self.assertEqual("Stopped: the dollar cap ($0.25): $0.2000 spent, too little left for another sample.",
                         out[-1])

    def test_a_sample_that_costs_exactly_what_is_left_still_runs(self):
        self.replies([{"cost": 0.10}] * 4)
        code, out = self.main(dollars="0.30")
        budgets = [record["argv"][record["argv"].index("--max-budget-usd") + 1] for record in self.records()]
        self.assertEqual(["0.30", "0.20", "0.10"], budgets)

    def test_an_unread_cost_stops_the_run(self):
        self.replies([{"cost": None}])
        code, out = self.main()
        self.assertEqual(1, code, out)
        self.assertEqual(1, len(self.records()))
        self.assertEqual("wording 1: not marked (cost not read)", out[0])
        self.assertIn("Cost: $0.0000 (1 samples), cost not read for 1", out)
        self.assertEqual("Stopped: a sample's cost was not read, so the dollar cap can't be kept.", out[-1])

    def test_the_usage_limit_stops_the_run_and_names_it(self):
        for runs, specs in (("2", [{"error": True, "reply": LIMIT}]),
                            ("1", [{}, {"error": True, "reply": LIMIT}])):
            with self.subTest(runs=runs):
                self.log.unlink(missing_ok=True)
                self.replies(specs)
                code, out = self.main(runs=runs)
                self.assertEqual(1, code, out)
                self.assertEqual(len(specs), len(self.records()))
                self.assertEqual(f"Stopped: the usage limit: {LIMIT}.", out[-1])

    def test_each_sample_runs_in_an_empty_folder_outside_the_repo_and_it_is_removed(self):
        self.replies([])
        self.main()
        folders = [Path(record["cwd"]).resolve() for record in self.records()]
        self.assertEqual(4, len(set(folders)))
        for record, folder in zip(self.records(), folders):
            self.assertEqual([], record["files"])
            self.assertFalse(folder.is_relative_to(ROOT), folder)
            self.assertFalse(folder.exists(), folder)
            self.assertIsNone(record["claudecode"])
            self.assertIsNone(record["waiver"])

    def test_out_writes_each_reply(self):
        self.replies([{"reply": "one"}, {"reply": "two"}, {"reply": "three"}, {"reply": "four"}])
        folder = self.tmp / "replies"
        self.main(out=str(folder))
        self.assertEqual({"wording-1.txt": "one", "control-1.txt": "two", "wording-2.txt": "three",
                          "control-2.txt": "four"},
                         {path.name: path.read_text(encoding="utf-8") for path in folder.iterdir()})

    def test_a_marker_that_does_not_compile_runs_nothing(self):
        self.replies([])
        code, _ = self.main(marker="(unclosed")
        self.assertEqual(2, code)
        self.assertEqual([], self.records())

    def test_an_unreadable_file_runs_nothing(self):
        self.replies([])
        for key in ("brief", "scenario"):
            with self.subTest(key):
                code, _ = self.main(**{key: str(self.tmp / "missing.md")})
                self.assertEqual(2, code)
        self.assertEqual([], self.records())

    def test_model_and_dollars_are_required(self):
        self.replies([])
        for key in ("model", "dollars"):
            with self.subTest(key):
                code, _ = self.main(**{key: None})
                self.assertEqual(2, code)
        self.assertEqual([], self.records())

    def test_a_run_count_or_cap_of_nothing_runs_nothing(self):
        self.replies([])
        for changes in ({"runs": "0"}, {"dollars": "0"}):
            with self.subTest(**changes):
                code, _ = self.main(**changes)
                self.assertEqual(2, code)
        self.assertEqual([], self.records())


if __name__ == "__main__":
    unittest.main()
