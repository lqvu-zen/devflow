from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import model_check
import session_extract

_SAVED_ENV: dict[str, str | None] = {}
_USER_CONFIG: list[tempfile.TemporaryDirectory] = []


def setUpModule():
    _USER_CONFIG.append(tempfile.TemporaryDirectory(prefix="devflow-user-config-"))
    names = [name for name in os.environ if name.startswith(model_check.OPTION_PREFIX)] + ["CLAUDE_CONFIG_DIR"]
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

PINS = {
    "designer": "model: opus\r\neffort: medium\r\n",
    "implementer": "model: sonnet\r\neffort: medium\r\n",
    "reviewer": "model: opus\r\neffort: high\r\n",
    "locator": "model: haiku\r\n",
    "planner": "model: opus\r\neffort: high\r\n",
    "tester": "model: sonnet\r\neffort: medium\r\n",
}


def _write_jsonl(path: Path, entries: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        for entry in entries:
            handle.write(json.dumps(entry) + "\n")


def _call(tool_id: str, kind: str, **extra) -> dict:
    params = {"description": f"run {kind}", "subagent_type": f"devflow:{kind}", "prompt": "brief"}
    params.update(extra)
    return {"type": "assistant", "message": {"id": f"main-{tool_id}", "model": "claude-sonnet-5-5",
            "content": [{"type": "tool_use", "id": tool_id, "name": "Agent", "input": params}]}}


def _reply(message_id: str, model: str, effort: str | None = None) -> dict:
    entry = {"type": "assistant", "isSidechain": True,
             "message": {"id": message_id, "model": model, "content": [{"type": "text", "text": "x"}]}}
    if effort is not None:
        entry["effort"] = effort
    return entry


def _subagent(folder: Path, name: str, meta: dict, replies: list[dict]) -> None:
    _write_jsonl(folder / f"agent-{name}.jsonl", replies)
    (folder / f"agent-{name}.meta.json").write_text(json.dumps(meta), encoding="utf-8")


def make_agents(base: Path) -> Path:
    agents = base / "agents"
    agents.mkdir(parents=True, exist_ok=True)
    for role, fields in PINS.items():
        (agents / f"{role}.md").write_text(f"---\r\nname: {role}\r\n{fields}---\r\n\r\nBody.\r\n", encoding="utf-8")
    return agents


def make_session(folder: Path, session_id: str = "s1") -> Path:
    main = folder / f"{session_id}.jsonl"
    _write_jsonl(main, [
        {"type": "user", "message": {"role": "user", "content": "go"}},
        _call("t1", "designer"),
        _call("t2", "implementer", model="opus", effort="medium"),
        _call("t3", "reviewer"),
        _call("t4", "locator"),
        {"type": "assistant", "message": "not a dict"},
        {"type": "assistant", "message": {"content": "not a list"}},
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "bad", "name": "Agent",
                                                        "input": "not a dict"}]}},
        {"type": "assistant", "message": {"id": "main-t5", "content": [
            {"type": "tool_use", "id": "t5", "name": "Agent",
             "input": {"description": "look around", "subagent_type": "general-purpose", "model": "sonnet"}}]}},
    ])
    subagents = folder / session_id / "subagents"
    _subagent(subagents, "a1", {"agentType": "devflow:designer", "toolUseId": "t1",
                                "launchedWithDefaults": True, "finished": True}, [
        _reply("m1", "claude-opus-5-5", "medium"),
        _reply("m1", "claude-opus-5-5", "medium"),
        _reply("m2", "claude-opus-5-5[1m]", "medium"),
        _reply("m3", "<synthetic>"),
    ])
    _subagent(subagents, "a2", {"agentType": "devflow:implementer", "toolUseId": "t2",
                                "model": "opus", "effort": "medium", "finished": True}, [
        _reply("m4", "claude-opus-5-5"),
    ])
    _subagent(subagents, "a3", {"agentType": "devflow:reviewer", "toolUseId": "t3",
                                "launchedWithDefaults": True, "finished": True}, [
        _reply("m5", "claude-sonnet-5-5", "high"),
    ])
    _subagent(subagents, "a5", {"agentType": "general-purpose", "toolUseId": "t5", "model": "sonnet"}, [
        _reply("m6", "claude-sonnet-5-5", "medium"),
    ])
    return main


def run(argv: list[str]) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = model_check.main(argv)
    return code, out.getvalue()


def rows(output: str) -> dict[str, list[str]]:
    found = {}
    for line in output.splitlines():
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) == 6 and cells[0] != "role":
            found[cells[0]] = cells
    return found


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.agents = make_agents(self.base)
        self.session = make_session(self.base / "sessions")

    def tearDown(self):
        self.temp.cleanup()

    def check(self, *extra: str) -> tuple[int, str]:
        return run([str(self.session), "--agents", str(self.agents), *extra])


class TestModelCheck(Fixture):
    def test_names_each_model_and_marks_the_mismatch(self):
        code, output = self.check("--model", "implementer: Opus, medium; the guard")
        found = rows(output)
        self.assertEqual(code, 1)
        self.assertEqual(found["reviewer"][5], "MISMATCH")
        self.assertIn("claude-sonnet-5-5 (1)", found["reviewer"][2])
        self.assertEqual(found["designer"][5], "ok")
        self.assertIn("claude-opus-5-5 (1)", found["designer"][2])
        self.assertIn("claude-opus-5-5[1m] (1)", found["designer"][2])
        self.assertNotIn("synthetic", found["designer"][2])
        self.assertEqual(found["designer"][1], "nothing")
        self.assertEqual(found["designer"][4], "opus, medium (pin)")
        self.assertIn("mismatches: 1", output)

    def test_says_what_it_could_not_read(self):
        code, output = self.check()
        found = rows(output)
        not_read = next(line for line in output.splitlines() if line.startswith("not read: "))
        self.assertIn("implementer (call 2): effort not recorded", not_read)
        self.assertIn("locator (call 4): no transcript", not_read)
        self.assertEqual(found["implementer"][3], "not recorded")
        self.assertEqual(found["locator"][2], "-")
        self.assertEqual(found["locator"][5], "not read")
        self.assertIn("general-purpose (call 5): not finished", not_read)
        self.assertIn("general-purpose (call 5): role not known", not_read)
        self.assertEqual(found["general-purpose"][5], "no pin")
        self.assertIn("mismatches: 2", output)
        self.assertEqual(len(found), 5)
        self.assertIn(model_check.CLOSING, output)

    def test_model_line_moves_only_its_role(self):
        code, before = self.check()
        self.assertEqual(rows(before)["implementer"][5], "MISMATCH")
        code, after = self.check("--model", "implementer: Opus, medium; the guard")
        moved = rows(after)
        self.assertEqual(moved["implementer"][5], "ok")
        self.assertEqual(moved["implementer"][4], "opus, medium (Model line)")
        for role in ("designer", "reviewer", "locator"):
            self.assertEqual(moved[role], rows(before)[role])
        code, prefixed = self.check("--model", "**Model:** implementer: Opus, medium; the guard")
        self.assertEqual(rows(prefixed)["implementer"][5], "ok")
        role, expect = model_check.parse_model_line("**Model:** designer: Sonnet, medium; a one-line fix")
        self.assertEqual((role, expect.model, expect.effort), ("designer", "sonnet", "medium"))

    def test_a_line_that_moves_the_reviewer_or_locator_down_is_refused(self):
        for line in ("reviewer: Sonnet, high", "reviewer: Opus, medium"):
            with self.subTest(line):
                code, output = self.check("--model", line)
                self.assertEqual(code, 2)
                self.assertIn("refused", output)
        code, output = self.check("--model", "designer: Sonnet, medium")
        self.assertNotEqual(code, 2)
        self.assertEqual(rows(output)["designer"][4], "sonnet, medium (Model line)")
        pins = model_check.load_pins(self.agents)
        self.assertIsNone(model_check.refusal("locator", model_check.Expect("haiku", "low", "Model line"), pins))
        self.assertIsNone(model_check.refusal("reviewer", model_check.Expect("opus", "max", "Model line"), pins))

    def test_two_lines_for_one_role_are_refused(self):
        code, output = self.check("--model", "designer: Opus, high", "--model", "designer: Sonnet, medium")
        self.assertEqual(code, 2)
        self.assertIn("a second --model line for designer", output)

    def test_a_bad_line_is_refused(self):
        for line in ("designer: Opus", "designer: Gpt, high", "builder: Opus, high"):
            with self.subTest(line):
                code, output = self.check("--model", line)
                self.assertEqual(code, 2)
                self.assertTrue(output.startswith("model_check: "), output)


PARTS = ("implementer: Sonnet, medium; the core", "implementer: Opus, medium; the parser",
         "implementer: Sonnet, medium; the map")


def make_parts_session(folder: Path) -> Path:
    main = folder / "parts.jsonl"
    _write_jsonl(main, [
        {"type": "user", "message": {"role": "user", "content": "go"}},
        _call("p1", "designer"),
        _call("p2", "implementer", model="sonnet", effort="medium"),
        _call("p3", "implementer", model="opus", effort="medium"),
        _call("p4", "implementer", model="sonnet", effort="medium"),
        _call("p5", "reviewer"),
    ])
    subagents = folder / "parts" / "subagents"
    runs = (("p1", "designer", "claude-opus-5-5", "medium"), ("p2", "implementer", "claude-sonnet-5-5", "medium"),
            ("p3", "implementer", "claude-opus-5-5", "medium"), ("p4", "implementer", "claude-sonnet-5-5", "medium"),
            ("p5", "reviewer", "claude-opus-5-5", "high"))
    for tool_id, kind, model, effort in runs:
        _subagent(subagents, tool_id, {"agentType": f"devflow:{kind}", "toolUseId": tool_id, "finished": True},
                  [_reply(f"r-{tool_id}", model, effort)])
    return main


def make_roles_session(folder: Path) -> Path:
    main = folder / "roles.jsonl"
    runs = (("q1", "locator", "claude-haiku-5", "low"), ("q2", "locator", "claude-sonnet-5-5", "medium"),
            ("q3", "designer", "claude-opus-5-5", "medium"), ("q4", "implementer", "claude-sonnet-5-5", "medium"),
            ("q5", "reviewer", "claude-opus-5-5", "high"), ("q6", "reviewer", "claude-opus-5-5", "xhigh"),
            ("q7", "reviewer", "claude-opus-5-5", "high"))
    _write_jsonl(main, [{"type": "user", "message": {"role": "user", "content": "go"}}]
                 + [_call(tool_id, kind) for tool_id, kind, _model, _effort in runs])
    subagents = folder / "roles" / "subagents"
    for tool_id, kind, model, effort in runs:
        _subagent(subagents, tool_id, {"agentType": f"devflow:{kind}", "toolUseId": tool_id, "finished": True},
                  [_reply(f"r-{tool_id}", model, effort)])
    return main


def role_rows(output: str, role: str) -> list[list[str]]:
    found = []
    for line in output.splitlines():
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) == 6 and cells[0] == role:
            found.append(cells)
    return found


def implementer_rows(output: str) -> list[list[str]]:
    return role_rows(output, "implementer")


class TestParts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.agents = make_agents(self.base)
        self.session = make_parts_session(self.base / "sessions")

    def tearDown(self):
        self.temp.cleanup()

    def check(self, *lines: str, option: str = "--part") -> tuple[int, str]:
        extra = [item for line in lines for item in (option, line)]
        return run([str(self.session), "--agents", str(self.agents), *extra])

    def test_parts_match_in_order(self):
        code, output = self.check(*PARTS)
        found = implementer_rows(output)
        self.assertEqual(code, 0, output)
        self.assertEqual([row[5] for row in found], ["ok", "ok", "ok"])
        self.assertEqual([row[4] for row in found], ["sonnet, medium (part 1 of 3)", "opus, medium (part 2 of 3)",
                                                     "sonnet, medium (part 3 of 3)"])
        self.assertIn("mismatches: 0", output)
        self.assertIn("not read: nothing", output)

    def test_without_parts_the_split_mismatches(self):
        code, output = self.check()
        self.assertEqual(code, 1)
        self.assertEqual([row[5] for row in implementer_rows(output)], ["ok", "MISMATCH", "ok"])
        code, output = self.check("implementer: Opus, medium; the guard", option="--model")
        self.assertEqual(code, 1)
        self.assertEqual([row[5] for row in implementer_rows(output)], ["MISMATCH", "ok", "MISMATCH"])

    def test_parts_out_of_order_mismatch(self):
        code, output = self.check(PARTS[1], PARTS[0], PARTS[2])
        self.assertEqual(code, 1)
        self.assertEqual([row[5] for row in implementer_rows(output)], ["MISMATCH", "MISMATCH", "ok"])
        self.assertIn("mismatches: 2", output)

    def test_a_part_not_run_is_named_and_not_counted(self):
        code, output = self.check(*PARTS, "implementer: Opus, high; the release notes")
        not_read = next(line for line in output.splitlines() if line.startswith("not read: "))
        self.assertEqual(code, 0, output)
        self.assertIn("part 4 of 4 (opus, high): no implementer call", not_read)
        self.assertIn("mismatches: 0", output)

    def test_a_call_beyond_the_parts_is_judged_against_the_pin(self):
        code, output = self.check(PARTS[0], PARTS[1])
        found = implementer_rows(output)
        self.assertEqual(code, 0, output)
        self.assertEqual(found[2][4], "sonnet, medium (pin, beyond the 2 parts)")
        self.assertEqual(found[2][5], "ok")

    def test_bad_parts_are_refused(self):
        for lines, option in ((("planner: Opus, medium; a part",), "--part"),
                              (("implementer: Opus",), "--part")):
            with self.subTest(lines):
                code, output = self.check(*lines, option=option)
                self.assertEqual(code, 2)
                self.assertTrue(output.startswith("model_check: "), output)
        code, output = run([str(self.session), "--agents", str(self.agents),
                            "--model", "implementer: Opus, medium; the guard", "--part", PARTS[0]])
        self.assertEqual(code, 2)
        self.assertTrue(output.startswith("model_check: "), output)
        self.assertIn("one or the other", output)
        code, output = self.check("planner: Opus, medium")
        self.assertIn("a part is a locator, designer, implementer, reviewer or tester line", output)

    def test_parts_for_each_role_match_in_order(self):
        session = make_roles_session(self.base / "sessions")
        lines = ("locator: Haiku, low; a", "locator: Sonnet, medium; b", "reviewer: Opus, high; code",
                 "reviewer: Opus, xhigh; docs")
        extra = [item for line in lines for item in ("--part", line)]
        code, output = run([str(session), "--agents", str(self.agents), *extra])
        self.assertEqual(code, 0, output)
        self.assertEqual([row[4] for row in role_rows(output, "locator")],
                         ["haiku, low (part 1 of 2)", "sonnet, medium (part 2 of 2)"])
        self.assertEqual([row[4] for row in role_rows(output, "reviewer")],
                         ["opus, high (part 1 of 2)", "opus, xhigh (part 2 of 2)",
                          "opus, high (pin, beyond the 2 parts)"])
        for role in ("locator", "designer", "implementer", "reviewer"):
            self.assertEqual({row[5] for row in role_rows(output, role)}, {"ok"}, role)
        self.assertIn("mismatches: 0", output)

    def test_a_part_below_its_floor_is_refused(self):
        for line, reason in (("reviewer: Sonnet, high", "below its pin's model (opus)"),
                             ("reviewer: Opus, medium", "below its pin's effort (high)")):
            with self.subTest(line):
                code, output = self.check(line)
                self.assertEqual(code, 2)
                self.assertIn(reason, output)
        code, output = run([str(self.session), "--agents", str(self.agents), "--diagnosis",
                            "--part", "designer: Sonnet, medium"])
        self.assertEqual(code, 2)
        self.assertIn("fix-bug's diagnosis may not move below opus, medium", output)
        code, output = self.check("designer: Sonnet, medium")
        self.assertNotEqual(code, 2, output)
        board = ["--board", str(self.base), "--agents", str(self.agents), "--config", str(self.base / "none.json"),
                 "--projects-root", str(self.base / "projects")]
        code, output = run([*board, "--part", "reviewer: Sonnet, high"])
        self.assertIn("not followed: 'reviewer: Sonnet, high': reviewer may not move below", output)
        self.assertNotIn("reviewer part", output)
        code, output = run([*board, "--diagnosis", "--part", "designer: Sonnet, medium"])
        self.assertIn("not followed: 'designer: Sonnet, medium': fix-bug's diagnosis may not move below", output)
        self.assertNotIn("designer part", output)

    def test_a_part_takes_the_place_of_its_roles_model_line(self):
        code, output = run([str(self.session), "--agents", str(self.agents),
                            "--model", "reviewer: Opus, high", "--part", "reviewer: Opus, high"])
        self.assertEqual(code, 2)
        self.assertIn("one or the other", output)
        code, output = run([str(self.session), "--agents", str(self.agents),
                            "--model", "implementer: Opus, medium", "--part", "reviewer: Opus, high"])
        self.assertNotEqual(code, 2, output)

    def test_a_part_not_run_names_its_role(self):
        code, output = self.check("reviewer: Opus, high; code", "reviewer: Opus, high; tests",
                                  "reviewer: Opus, xhigh; docs")
        not_read = next(line for line in output.splitlines() if line.startswith("not read: "))
        self.assertIn("part 3 of 3 (opus, xhigh): no reviewer call", not_read)
        self.assertNotIn("part 1 of 3", not_read)


class TestFindsTheSession(unittest.TestCase):
    def test_finds_the_session(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            agents = make_agents(base)
            workspace = base / "claude-eval-1"
            make_session(workspace / "config" / "projects" / "-tmp-project", "w1")
            code, output = run([str(workspace), "--agents", str(agents)])
            self.assertIn("session w1 (", output)
            self.assertEqual(code, 1)

            project = base / "my-project"
            project.mkdir()
            root = base / "projects"
            folder = root / session_extract.folder_names(str(project.resolve()))[0]
            old = make_session(folder, "old")
            new = make_session(folder, "new")
            now = time.time()
            os.utime(old, (now - 100, now - 100))
            os.utime(new, (now, now))
            code, output = run([str(project), "--projects-root", str(root), "--agents", str(agents)])
            self.assertIn("session new (", output)
            self.assertNotIn("session old (", output)
            code, output = run([str(project), "--projects-root", str(root), "--agents", str(agents),
                                "--count", "2", "--exclude", "new"])
            self.assertIn("session old (", output)
            self.assertNotIn("session new (", output)

            code, output = run([str(base / "nowhere"), "--projects-root", str(root), "--agents", str(agents)])
            self.assertEqual(code, 2)
            self.assertIn("no sessions folder", output)


BOARD = {
    "orchestrator": "Opus",
    "locator": "default",
    "designer": "Sonnet, medium",
    "designer.diagnosis": "default",
    "implementer.escalate": "Opus, high",
    "reviewer": "Sonnet, medium",
    "tester": "sonnet",
    "builder": "Opus, high",
    "planner": "claude-opus-4-1",
}

STEP_PLAN = """# Release 1.0\r
\r
## Steps\r
\r
### 11 — Done already\r
\r
**Model:** designer: Opus, high; done\r
\r
### 12 — The parser\r
\r
**Files:** parser.py\r
**Model:** implementer: Opus, medium; the parser is subtle\r
\r
### 13 — No Model line\r
\r
## Order\r
\r
11, 12, 13\r
\r
## Status\r
\r
| Step | State |\r
| --- | --- |\r
| 11 Done already | done |\r
| 12 The parser | — |\r
| 13 No Model line | — |\r
"""

STEP_STATUS = "| **1.0** (in progress) | parser | `docs/plans/release-1.0.md` |\r\n"


def board_cells(output: str) -> dict[str, dict[str, str]]:
    found, header = {}, None
    for line in output.splitlines():
        cells = [cell.strip() for cell in line.split("|")]
        if cells[0] == "key":
            header = cells
        elif header and len(cells) == len(header):
            found[cells[0]] = dict(zip(header, cells))
    return found


def board_table(output: str) -> dict[str, list[str]]:
    return {key: [cells[name] for name in ("key", "model", "effort", "from", "pass")]
            for key, cells in board_cells(output).items()}


class BoardFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.agents = make_agents(self.base)
        self.project = self.base / "project"
        (self.project / ".claude").mkdir(parents=True)
        (self.project / "docs" / "plans").mkdir(parents=True)
        (self.project / "docs" / "STATUS.md").write_text(STEP_STATUS, encoding="utf-8")
        (self.project / "docs" / "plans" / "release-1.0.md").write_text(STEP_PLAN, encoding="utf-8")
        self.root = self.base / "projects"
        self.root.mkdir()
        self.write_board(BOARD)

    def tearDown(self):
        self.temp.cleanup()

    def write_board(self, board) -> None:
        config = {"name": "Fixture", "checks": {}}
        if board is not None:
            config["models"] = board
        (self.project / ".claude" / "devflow.json").write_text(json.dumps(config, indent=2), encoding="utf-8")

    def board(self, *extra: str) -> tuple[int, str]:
        return run(["--board", str(self.project), "--agents", str(self.agents),
                    "--projects-root", str(self.root), *extra])


class TestBoard(BoardFixture):
    def test_every_key_with_its_value_and_source(self):
        code, output = self.board()
        table = board_table(output)
        self.assertEqual(code, 0, output)
        self.assertEqual(list(table), list(model_check.BOARD_KEYS))
        expected = {
            "orchestrator": ["opus", "-", "board"],
            "locator": ["haiku", "-", "pin"],
            "designer": ["sonnet", "medium", "board"],
            "designer.diagnosis": ["opus", "medium", "default"],
            "implementer": ["sonnet", "medium", "pin"],
            "implementer.escalate": ["opus", "high", "board"],
            "reviewer": ["opus", "high", "floor (board said sonnet, medium)"],
            "planner": ["opus", "high", "pin"],
            "tester": ["sonnet", "medium", "board"],
            "manage-project.readers": ["sonnet", "-", "default"],
            "brainstorm.voices": ["opus", "medium", "default"],
        }
        for key, cells in expected.items():
            self.assertEqual(table[key][1:4], cells, key)
        self.assertIn(f'model board: {(self.project / ".claude" / "devflow.json").resolve()} "models"', output)

    def test_a_part_equal_to_the_pin_passes_nothing(self):
        table = board_table(self.board("--part", "implementer: Sonnet, medium; a", "--part", "implementer: Opus, medium; b")[1])
        self.assertEqual(table["implementer part 1 of 2"][1:5], ["sonnet", "medium", "part 1 of 2", "nothing"])
        self.assertEqual(table["implementer part 2 of 2"][4], 'model: "opus", effort: "medium"')

    def test_parts_of_two_roles_get_their_own_rows(self):
        code, output = self.board("--part", "reviewer: Opus, high; code", "--part", "locator: Sonnet, medium; a",
                                  "--part", "reviewer: Opus, xhigh; docs")
        table = board_table(output)
        self.assertEqual(code, 0, output)
        self.assertEqual(list(table)[len(model_check.BOARD_KEYS):],
                         ["locator part 1 of 1", "reviewer part 1 of 2", "reviewer part 2 of 2"])
        self.assertEqual(table["locator part 1 of 1"][1:5],
                         ["sonnet", "medium", "part 1 of 1", 'model: "sonnet", effort: "medium"'])
        self.assertEqual(table["reviewer part 1 of 2"][1:5], ["opus", "high", "part 1 of 2", "nothing"])
        self.assertEqual(table["reviewer part 2 of 2"][4], 'model: "opus", effort: "xhigh"')

    def test_the_pass_rule(self):
        table = board_table(self.board()[1])
        self.assertEqual(table["designer"][4], 'model: "sonnet", effort: "medium"')
        self.assertEqual(table["designer.diagnosis"][4], "nothing")
        self.assertEqual(table["implementer.escalate"][4], 'model: "opus", effort: "high"')
        self.assertEqual(table["manage-project.readers"][4], 'model: "sonnet"')
        self.assertEqual(table["brainstorm.voices"][4], 'model: "opus", effort: "medium"')
        for key in ("locator", "implementer", "reviewer", "planner", "tester"):
            self.assertEqual(table[key][4], "nothing", key)
        self.assertEqual(table["orchestrator"][4], "session model, set with /model; this session's model was not read")

    def test_the_old_secretary_readers_key_is_ignored(self):
        self.write_board({"secretary.readers": "Haiku"})
        code, output = self.board()
        self.assertEqual(code, 0, output)
        self.assertIn("ignored: secretary.readers: unknown key", output)
        self.assertEqual(board_table(output)["manage-project.readers"][1:4], ["sonnet", "-", "default"])

    def test_a_board_moves_the_voices(self):
        self.write_board({"brainstorm.voices": "Sonnet"})
        code, output = self.board()
        table = board_table(output)
        self.assertEqual(code, 0, output)
        self.assertEqual(table["brainstorm.voices"][1:4], ["sonnet", "medium", "board"])
        self.assertEqual(table["brainstorm.voices"][4], 'model: "sonnet", effort: "medium"')

    def test_the_voices_row_ignores_a_bad_value(self):
        self.write_board({"brainstorm.voices": "Opus, huge"})
        code, output = self.board()
        self.assertEqual(code, 0, output)
        self.assertTrue(any(line.startswith("ignored: brainstorm.voices: ") and "unknown effort" in line
                            for line in output.splitlines()), output)
        self.assertEqual(board_table(output)["brainstorm.voices"][1:4], ["opus", "medium", "default"])

    def test_the_orchestrator_names_the_session_model(self):
        folder = self.root / session_extract.folder_names(str(self.project.resolve()))[0]
        _write_jsonl(folder / "s.jsonl", [
            {"type": "assistant", "message": {"id": "a", "model": "claude-sonnet-5-5", "content": []}},
            {"type": "assistant", "isSidechain": True, "message": {"id": "b", "model": "claude-haiku-5", "content": []}},
            "not json",
        ])
        (folder / "s.jsonl").write_text((folder / "s.jsonl").read_text(encoding="utf-8") + "{broken\n",
                                        encoding="utf-8")
        table = board_table(self.board()[1])
        self.assertEqual(table["orchestrator"][4], "session model, set with /model; this session ran on sonnet, not opus")

    def test_ignored_entries_are_named(self):
        output = self.board()[1]
        ignored = [line for line in output.splitlines() if line.startswith("ignored: ")]
        self.assertEqual(len(ignored), 2, output)
        self.assertTrue(any(line.startswith("ignored: builder: unknown key") for line in ignored))
        self.assertTrue(any(line.startswith("ignored: planner: ") and "full id" in line for line in ignored))
        for board, reason in (({"designer": 3}, "not a string"), ({"designer": "Opus, huge"}, "unknown effort"),
                              ({"designer": "Gpt, high"}, "unknown model"),
                              ({"orchestrator": "Opus, high"}, "model only"), ("Opus", "not an object")):
            with self.subTest(board):
                self.write_board(board)
                code, output = self.board()
                self.assertEqual(code, 0)
                self.assertIn(reason, output)
                self.assertNotIn("ignored: nothing", output)

    def test_a_model_line_goes_over_the_board(self):
        code, output = self.board("--model", "designer: Opus, high; a hard one", "--model", "reviewer: Sonnet, high")
        table = board_table(output)
        self.assertEqual(code, 0, output)
        self.assertEqual(table["designer"][1:5], ["opus", "high", "Model line", 'model: "opus", effort: "high"'])
        self.assertEqual(table["designer.diagnosis"][1:4], ["opus", "high", "Model line"])
        self.assertIn("not followed: 'reviewer: Sonnet, high': reviewer may not move below", output)
        code, output = self.board("--model", "designer: Sonnet, low")
        table = board_table(output)
        self.assertEqual(table["designer"][1:4], ["sonnet", "low", "Model line"])
        self.assertEqual(table["designer.diagnosis"][1:4], ["opus", "medium", "default"])
        self.assertIn("for designer.diagnosis: fix-bug's diagnosis may not move below opus, medium", output)
        code, output = self.board("--model", "implementer: Opus, medium; x")
        table = board_table(output)
        self.assertEqual(table["implementer"][3], "Model line")
        self.assertEqual(table["implementer.escalate"][1:4], ["opus", "medium", "Model line"])

    def test_parts_go_over_the_board(self):
        code, output = self.board("--part", "implementer: Sonnet, low; a", "--part", "implementer: Opus, high; b")
        table = board_table(output)
        self.assertEqual(table["implementer part 1 of 2"][1:5], ["sonnet", "low", "part 1 of 2",
                                                                 'model: "sonnet", effort: "low"'])
        self.assertEqual(table["implementer part 2 of 2"][1:4], ["opus", "high", "part 2 of 2"])

    def test_no_board_gives_every_row_its_pin(self):
        self.write_board(None)
        code, output = self.board()
        table = board_table(output)
        self.assertIn('(no "models"; the plugin\'s pins)', output)
        for key in ("locator", "designer", "implementer", "reviewer", "planner", "tester"):
            self.assertEqual(table[key][3:5], ["pin", "nothing"], key)
        self.assertEqual(table["designer.diagnosis"][3], "default")
        self.assertIn("ignored: nothing", output)

    def test_editing_the_board_or_a_pin_changes_the_view(self):
        self.write_board({"designer": "Opus, high"})
        self.assertEqual(board_table(self.board()[1])["designer"][1:4], ["opus", "high", "board"])
        self.write_board({"designer": "default"})
        self.assertEqual(board_table(self.board()[1])["designer"][1:5], ["opus", "medium", "pin", "nothing"])
        (self.agents / "designer.md").write_text("---\r\nname: designer\r\nmodel: sonnet\r\neffort: high\r\n---\r\n",
                                                 encoding="utf-8")
        self.assertEqual(board_table(self.board()[1])["designer"][1:5], ["sonnet", "high", "pin", "nothing"])

    def test_the_open_steps_model_lines_are_listed(self):
        output = self.board()[1]
        self.assertIn("  step 12 (open): implementer: Opus, medium; the parser is subtle", output)
        self.assertNotIn("step 11", output)
        self.assertEqual(model_check.step_model_lines(STEP_PLAN),
                         {11: ["designer: Opus, high; done"], 12: ["implementer: Opus, medium; the parser is subtle"]})

    def test_the_summary_line(self):
        pins = model_check.load_pins(self.agents)
        line = model_check.board_summary({"models": BOARD}, pins, 12, ["implementer: Opus, medium; x"], "v.py")
        self.assertEqual(line, "Models: board moves orchestrator to opus and designer to sonnet, medium and "
                               "implementer.escalate to opus, high; reviewer kept on opus, high (floor); "
                               "step 12's Model line moves implementer; 2 entries ignored. "
                               "Full view: python v.py --board")
        self.assertEqual(model_check.board_summary({}, pins, None, [], "v.py"),
                         "Models: the plugin's pins (no board in .claude/devflow.json). Full view: python v.py --board")
        self.assertEqual(model_check.board_summary({"models": {"designer": "default"}}, pins, None, [], "v.py"),
                         "Models: board, every role on its default. Full view: python v.py --board")

    def test_the_summary_warns_on_another_session_model(self):
        pins = model_check.load_pins(self.agents)
        warning = "This session runs on opus; the board's orchestrator is sonnet (/model switches it). "
        board = {"models": {"designer": "default"}}
        self.assertEqual(model_check.board_summary(board, pins, None, [], "v.py", "opus"),
                         "Models: board, every role on its default. " + warning + "Full view: python v.py --board")
        plain = model_check.board_summary(board, pins, None, [], "v.py")
        for session in ("sonnet", None, "default"):
            self.assertEqual(model_check.board_summary(board, pins, None, [], "v.py", session), plain)
        moved = {"models": {"orchestrator": "Opus"}}
        self.assertNotIn("This session runs on",
                         model_check.board_summary(moved, pins, None, [], "v.py", "opus"))


def make_board_session(folder: Path) -> Path:
    main = folder / "board.jsonl"
    _write_jsonl(main, [
        {"type": "user", "message": {"role": "user", "content": "go"}},
        _call("b1", "designer", model="sonnet", effort="medium"),
        _call("b2", "implementer", model="opus", effort="high"),
        _call("b3", "reviewer"),
    ])
    subagents = folder / "board" / "subagents"
    runs = (("b1", "designer", "claude-sonnet-5-5", "medium"), ("b2", "implementer", "claude-opus-5-5", "high"),
            ("b3", "reviewer", "claude-opus-5-5", "high"))
    for tool_id, kind, model, effort in runs:
        _subagent(subagents, tool_id, {"agentType": f"devflow:{kind}", "toolUseId": tool_id, "finished": True},
                  [_reply(f"r-{tool_id}", model, effort)])
    return main


class TestCheckAgainstBoard(BoardFixture):
    def setUp(self):
        super().setUp()
        self.session = make_board_session(self.base / "sessions")

    def check(self, *extra: str) -> tuple[int, str]:
        return run([str(self.session), "--agents", str(self.agents),
                    "--config", str(self.project / ".claude" / "devflow.json"), *extra])

    def test_the_board_moved_designer_is_ok(self):
        code, output = self.check("--escalated")
        found = rows(output)
        self.assertEqual(code, 0, output)
        self.assertEqual(found["designer"][4:], ["sonnet, medium (board)", "ok"])
        self.assertEqual(found["implementer"][4:], ["opus, high (board)", "ok"])
        self.assertEqual(found["reviewer"][4:], ["opus, high (floor (board said sonnet, medium))", "ok"])
        self.assertIn("model_check: ignored: builder: unknown key", output)

    def test_escalated_and_diagnosis_pick_their_rows(self):
        code, output = self.check()
        self.assertEqual(code, 1)
        self.assertEqual(rows(output)["implementer"][4:], ["sonnet, medium (pin)", "MISMATCH"])
        code, output = self.check("--escalated", "--diagnosis")
        self.assertEqual(code, 1)
        self.assertEqual(rows(output)["designer"][4:], ["opus, medium (default)", "MISMATCH"])

    def test_a_refused_model_line_still_exits_2(self):
        code, output = self.check("--model", "reviewer: Sonnet, high")
        self.assertEqual(code, 2)
        self.assertTrue(output.startswith("model_check: refused"), output)

    def test_run_appends_the_check(self):
        code, output = self.board("--run", str(self.session), "--escalated")
        self.assertEqual(code, 0, output)
        self.assertIn("key | job | model | effort | can go lower | from | pass", output)
        self.assertIn(f"session board ({self.session})", output)
        self.assertEqual(rows(output)["designer"][5], "ok")
        code, output = self.board("--run", str(self.session))
        self.assertEqual(code, 1)
        code, output = self.board("--run", str(self.base / "nowhere"))
        self.assertEqual(code, 2)

    def test_a_board_that_moves_the_diagnosis_moves_what_the_call_passes(self):
        self.write_board({"designer.diagnosis": "Opus, max"})
        self.assertEqual(board_table(self.board()[1])["designer.diagnosis"][1:5],
                         ["opus", "max", "board", 'model: "opus", effort: "max"'])
        code, output = self.check("--diagnosis")
        self.assertEqual(rows(output)["designer"][4], "opus, max (board)")


ENV = model_check.USER_MODELS_ENV


class TestUserDefaults(BoardFixture):
    def setUp(self):
        super().setUp()
        self.write_board(None)
        self.settings_dir = self.base / "user-config"
        self.settings_dir.mkdir()

    def user(self, text: str):
        return mock.patch.dict(os.environ, {ENV: text})

    def settings(self, data, encoding: str = "utf-8") -> Path:
        path = self.settings_dir / "settings.json"
        text = data if isinstance(data, str) else json.dumps(data)
        path.write_text(text, encoding=encoding)
        return path

    def test_the_test_run_never_reads_the_real_settings(self):
        self.assertEqual(model_check.default_user_settings(), Path(_USER_CONFIG[0].name) / "settings.json")
        self.assertNotIn(ENV, os.environ)

    def test_a_user_default_moves_a_role(self):
        with self.user("implementer: Opus, high; tester: haiku"):
            code, output = self.board()
        table = board_table(output)
        self.assertEqual(code, 0, output)
        self.assertEqual(table["implementer"][1:5], ["opus", "high", "user", 'model: "opus", effort: "high"'])
        self.assertEqual(table["tester"][1:5], ["haiku", "medium", "user", 'model: "haiku", effort: "medium"'])
        self.assertEqual(table["designer"][3], "pin")
        lines = output.splitlines()
        self.assertTrue(lines[0].startswith("model board: "), output)
        self.assertEqual(lines[1], f'user defaults: {ENV} "implementer: Opus, high; tester: haiku"')

    def test_the_board_wins_and_a_board_default_falls_through(self):
        with self.user("implementer: Opus, high; designer: sonnet, low"):
            self.write_board({"implementer": "Sonnet, low", "designer": "default"})
            table = board_table(self.board()[1])
        self.assertEqual(table["implementer"][1:4], ["sonnet", "low", "board"])
        self.assertEqual(table["designer"][1:4], ["sonnet", "low", "user"])

    def test_a_model_line_goes_over_a_user_default(self):
        with self.user("implementer: Opus, high"):
            table = board_table(self.board("--model", "implementer: Sonnet, low; small")[1])
        self.assertEqual(table["implementer"][1:4], ["sonnet", "low", "Model line"])

    def test_the_floors_hold_user_defaults(self):
        with self.user("reviewer: sonnet, medium; designer.diagnosis: sonnet, low; planner: opus, low"):
            table = board_table(self.board()[1])
        self.assertEqual(table["reviewer"][1:4], ["opus", "high", "floor (your default said sonnet, medium)"])
        self.assertEqual(table["designer.diagnosis"][1:4], ["opus", "medium", "floor (your default said sonnet, low)"])
        self.assertEqual(table["planner"][1:4], ["opus", "high", "floor (your default said opus, low)"])

    def test_check_mode_judges_against_the_user_row(self):
        session = make_board_session(self.base / "sessions")
        with self.user("designer: sonnet, medium; implementer: opus, high"):
            code, output = run([str(session), "--agents", str(self.agents),
                                "--config", str(self.project / ".claude" / "devflow.json")])
        found = rows(output)
        self.assertEqual(code, 0, output)
        self.assertIn(f'model_check: user defaults: {ENV} "designer: sonnet, medium; implementer: opus, high"', output)
        self.assertEqual(found["designer"][4:], ["sonnet, medium (user)", "ok"])
        self.assertEqual(found["implementer"][4:], ["opus, high (user)", "ok"])

    def test_bad_entries_are_ignored(self):
        text = "builder: opus; designer: gpt; orchestrator: opus, high; nonsense; implementer: default; tester: x, y"
        with self.user(text):
            output = self.board()[1]
        table = board_table(output)
        ignored = [line for line in output.splitlines() if line.startswith("ignored: ")]
        self.assertEqual(len(ignored), 5, output)
        for start in ("ignored: your default builder: unknown key", "ignored: your default designer: unknown model",
                      "ignored: your default orchestrator: 'opus, high': the orchestrator takes a model only",
                      "ignored: your default 'nonsense': not",
                      "ignored: your default tester: "):
            self.assertTrue(any(line.startswith(start) for line in ignored), start)
        for key in ("designer", "implementer", "tester"):
            self.assertEqual(table[key][3], "pin", key)
        self.assertEqual(table["orchestrator"][3], "default")

    def test_a_placeholder_or_empty_text_sets_nothing(self):
        for text in ("${user_config.default_models}", "", "   "):
            with self.subTest(text=text), self.user(text):
                output = self.board()[1]
                self.assertIn(f"user defaults: none set ({ENV})", output)
                self.assertIn("ignored: nothing", output)
                self.assertNotIn("| user |", output)
        self.assertEqual(model_check.parse_user_defaults("${user_config.default_models}"), ({}, []))
        self.assertEqual(model_check.parse_user_defaults(None), ({}, []))

    def test_the_settings_file(self):
        options = {"options": {"default_models": "tester: haiku"}}
        path = self.settings({"pluginConfigs": {"devflow@devflow": options}}, encoding="utf-8-sig")
        self.assertEqual(model_check.read_user_defaults({}, path),
                         ("tester: haiku", f"{path} pluginConfigs devflow@devflow", []))
        self.settings("{not json")
        raw, where, notes = model_check.read_user_defaults({}, path)
        self.assertEqual((raw, where), (None, str(path)))
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith("not JSON"))
        self.settings({"pluginConfigs": {"other@devflow": options}, "enabledPlugins": {"other@devflow": True}})
        raw, where, notes = model_check.read_user_defaults({}, path)
        self.assertEqual((raw, len(notes)), (None, 1))
        for data in ([1], {"pluginConfigs": []}, {"pluginConfigs": {"devflow@devflow": {"options": "x"}}}):
            self.settings(data)
            self.assertEqual(model_check.read_user_defaults({}, path)[0], None, data)
        self.settings({"pluginConfigs": {"devflow@devflow": {"options": {"default_models": 3}}}})
        self.assertEqual(len(model_check.read_user_defaults({}, path)[2]), 1)
        self.assertEqual(model_check.read_user_defaults({}, self.settings_dir / "missing.json")[:2],
                         (None, str(self.settings_dir / "missing.json")))

    def test_two_marketplaces_take_the_enabled_one(self):
        configs = {"devflow@a": {"options": {"default_models": "tester: haiku"}},
                   "devflow@b": {"options": {"default_models": "tester: opus"}}}
        path = self.settings({"pluginConfigs": configs, "enabledPlugins": {"devflow@a": False, "devflow@b": True}})
        self.assertEqual(model_check.read_user_defaults({}, path)[:2], ("tester: opus", f"{path} pluginConfigs devflow@b"))
        path = self.settings({"pluginConfigs": configs})
        self.assertEqual(model_check.read_user_defaults({}, path)[0], "tester: haiku")

    def test_the_env_var_wins_over_the_file(self):
        path = self.settings({"pluginConfigs": {"devflow@devflow": {"options": {"default_models": "tester: opus"}}}})
        self.assertEqual(model_check.read_user_defaults({ENV: "tester: haiku"}, path), ("tester: haiku", ENV, []))

    def test_board_reads_the_settings_file_without_the_env_var(self):
        self.settings({"pluginConfigs": {"devflow@devflow": {"options": {"default_models": "tester: haiku"}}}})
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.settings_dir)}):
            output = self.board()[1]
        self.assertIn(f'user defaults: {self.settings_dir / "settings.json"} pluginConfigs devflow@devflow '
                      f'"tester: haiku"', output)
        self.assertEqual(board_table(output)["tester"][1:4], ["haiku", "medium", "user"])
        output = self.board()[1]
        self.assertIn(f"user defaults: none set ({Path(_USER_CONFIG[0].name) / 'settings.json'}; no file)", output)

    def test_the_summary_names_user_defaults(self):
        pins = model_check.load_pins(self.agents)
        user = model_check.parse_user_defaults("implementer: Opus, high; reviewer: sonnet, medium")
        self.assertEqual(model_check.board_summary({}, pins, None, [], "v.py", user=user),
                         "Models: the plugin's pins (no board in .claude/devflow.json); your defaults move "
                         "implementer to opus, high; reviewer kept on opus, high (floor). Full view: python v.py --board")
        self.assertEqual(model_check.board_summary({"models": {"implementer": "Sonnet, low"}}, pins, None, [], "v.py",
                                                   user=user),
                         "Models: board moves implementer to sonnet, low; reviewer kept on opus, high (floor). "
                         "Full view: python v.py --board")
        self.assertEqual(model_check.board_summary({}, pins, None, [], "v.py"),
                         model_check.board_summary({}, pins, None, [], "v.py", user=({}, [])))

    def test_the_summary_warns_on_a_user_orchestrator(self):
        pins = model_check.load_pins(self.agents)
        user = model_check.parse_user_defaults("orchestrator: opus")
        line = model_check.board_summary({}, pins, None, [], "v.py", "sonnet", user=user)
        self.assertIn("This session runs on sonnet; your default orchestrator is opus (/model switches it).", line)
        self.assertIn("your defaults move orchestrator to opus", line)

    def test_a_quiet_summary_only_warns(self):
        pins = model_check.load_pins(self.agents)
        moved = model_check.parse_user_defaults("implementer: opus, high")
        self.assertIsNone(model_check.board_summary({}, pins, None, [], "v.py", user=moved, quiet=True))
        self.assertIsNone(model_check.board_summary({"models": {"designer": "Sonnet, low"}}, pins, 12,
                                                    ["implementer: Opus, medium; x"], "v.py", quiet=True))
        for config, user, session, step_lines in (
                ({}, model_check.parse_user_defaults("reviewer: sonnet"), None, []),
                ({}, model_check.parse_user_defaults("builder: opus"), None, []),
                ({"models": {"builder": "opus"}}, None, None, []),
                ({}, None, "opus", []),
                ({}, None, None, ["reviewer: Sonnet, low; x"])):
            with self.subTest(config=config, user=user, session=session, step_lines=step_lines):
                line = model_check.board_summary(config, pins, 12, step_lines, "v.py", session, user=user, quiet=True)
                self.assertEqual(line, model_check.board_summary(config, pins, 12, step_lines, "v.py", session,
                                                                 user=user))


FIELD_CASES = (
    ("design_model", "designer", "haiku, high"),
    ("code_model", "implementer", "haiku, low"),
    ("review_model", "reviewer", "opus, max"),
    ("plan_model", "planner", "opus, xhigh"),
    ("test_model", "tester", "haiku, xhigh"),
)
FIELD_ROLES = ("designer", "implementer", "reviewer", "planner", "tester")


def option(name: str) -> str:
    return "CLAUDE_PLUGIN_OPTION_" + name.upper()


class TestUserFields(BoardFixture):
    def setUp(self):
        super().setUp()
        self.write_board(None)
        self.settings_dir = self.base / "user-config"
        self.settings_dir.mkdir()
        self.path = self.settings_dir / "settings.json"
        patcher = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.settings_dir)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def settings(self, options: dict) -> None:
        self.path.write_text(json.dumps({"pluginConfigs": {"devflow@devflow": {"options": options}}}),
                             encoding="utf-8")

    def output(self, env: dict | None = None, saved: dict | None = None) -> str:
        self.settings(saved or {})
        with mock.patch.dict(os.environ, {option(name): value for name, value in (env or {}).items()}):
            code, output = self.board()
        self.assertEqual(code, 0, output)
        return output

    def above_the_table(self, output: str) -> list[str]:
        lines = output.splitlines()
        header = next(number for number, line in enumerate(lines) if line.startswith("key | "))
        return lines[:header]

    def test_each_field_moves_its_role_on_the_board_and_in_check_mode(self):
        session = self.base / "sessions" / "fields.jsonl"
        _write_jsonl(session, [_call(f"f-{role}", role) for role in FIELD_ROLES])
        config = str(self.project / ".claude" / "devflow.json")
        for name, role, value in FIELD_CASES:
            for source in ("variable", "file"):
                with self.subTest(name=name, source=source):
                    env = {option(name): value} if source == "variable" else {}
                    self.settings({name: value} if source == "file" else {})
                    with mock.patch.dict(os.environ, env):
                        board = board_table(self.board()[1])
                        checked = rows(run([str(session), "--agents", str(self.agents), "--config", config])[1])
                    self.assertEqual(board[role][1:4], value.split(", ") + ["user"])
                    self.assertEqual([key for key, cells in board.items() if cells[3] == "user"], [role])
                    self.assertEqual(checked[role][4], f"{value} (user)")
                    self.assertEqual([key for key in FIELD_ROLES if checked[key][4].endswith("(user)")], [role])

    def test_an_unset_field_leaves_the_pin(self):
        for text in ("", "   ", "${user_config.code_model}", "default", " Default "):
            for source in ("variable", "file"):
                with self.subTest(text=text, source=source):
                    given = {"code_model": text}
                    output = self.output(env=given) if source == "variable" else self.output(saved=given)
                    self.assertEqual(board_table(output)["implementer"][1:4], ["sonnet", "medium", "pin"])
                    self.assertIn("ignored: nothing", output)
                    self.assertIn("user defaults: none set (", output)

    def test_a_field_beats_default_models_for_its_role_only(self):
        listed = "implementer: opus, high; tester: haiku"
        output = self.output(env={"default_models": listed, "code_model": "sonnet, low"})
        table = board_table(output)
        self.assertEqual(table["implementer"][1:4], ["sonnet", "low", "user"])
        self.assertEqual(table["tester"][1:4], ["haiku", "medium", "user"])
        self.assertEqual(output.splitlines()[1], f'user defaults: {option("code_model")} "sonnet, low"; '
                                                 f'{option("default_models")} "{listed}"')
        output = self.output(env={"default_models": listed, "code_model": ""})
        self.assertEqual(board_table(output)["implementer"][1:4], ["opus", "high", "user"])

    def test_each_option_is_read_on_its_own(self):
        output = self.output(env={"code_model": "haiku, low"},
                             saved={"code_model": "opus, max", "review_model": "opus, xhigh"})
        table = board_table(output)
        self.assertEqual(table["implementer"][1:4], ["haiku", "low", "user"])
        self.assertEqual(table["reviewer"][1:4], ["opus", "xhigh", "user"])
        self.assertEqual(output.splitlines()[1],
                         f'user defaults: {option("code_model")} "haiku, low"; '
                         f'{self.path} pluginConfigs devflow@devflow review_model "opus, xhigh"')

    def test_a_bad_field_is_named_and_leaves_the_role_on_its_pin(self):
        listed = "implementer: opus, high"
        for value, reason in (("sonet", "unknown model 'sonet'"), (3, "not a string (int)"),
                              ("opus; tester: haiku", "'opus; tester: haiku' is not")):
            with self.subTest(value=value):
                output = self.output(saved={"code_model": value, "default_models": listed})
                table = board_table(output)
                start = f"ignored: your default implementer (code_model): {reason}"
                self.assertTrue(any(line.startswith(start) for line in self.above_the_table(output)), output)
                self.assertEqual(table["implementer"][1:4], ["sonnet", "medium", "pin"])
                self.assertEqual(table["tester"][1:4], ["sonnet", "medium", "pin"])

    def test_a_rejected_default_models_is_still_named_beside_a_field(self):
        output = self.output(saved={"code_model": "opus, high", "default_models": 3})
        where = f"{self.path} pluginConfigs devflow@devflow"
        self.assertIn(f'user defaults: {where} code_model "opus, high"; none set ({where}; default_models is not a '
                      f'string (int))', self.above_the_table(output))
        self.assertEqual(board_table(output)["implementer"][1:4], ["opus", "high", "user"])

    def test_a_floor_is_said_above_the_table(self):
        output = self.output(env={"review_model": "sonnet, low"})
        self.assertIn("floor: reviewer: your default said sonnet, low; kept on opus, high, the lowest allowed",
                      self.above_the_table(output))
        self.write_board({"planner": "Haiku"})
        self.assertIn("floor: planner: board said haiku, high; kept on opus, high, the lowest allowed",
                      self.above_the_table(self.output()))

    def test_every_key_says_its_job_and_whether_it_can_go_lower(self):
        expected = {
            "orchestrator": ("run the session", "yes, to haiku"),
            "locator": ("find the code", "no"),
            "designer": ("design a change", "yes, to haiku, low"),
            "designer.diagnosis": ("find a bug's cause", "no"),
            "implementer": ("write code", "yes, to haiku, low"),
            "implementer.escalate": ("write risky code", "yes, to haiku, low"),
            "reviewer": ("review a change", "no"),
            "planner": ("plan a release", "no"),
            "tester": ("test a release", "yes, to haiku, low"),
            "manage-project.readers": ("read past sessions", "yes, to haiku, low"),
            "brainstorm.voices": ("argue an idea", "yes, to haiku, low"),
        }
        table = board_cells(self.output())
        self.assertEqual({key: (cells["job"], cells["can go lower"]) for key, cells in table.items()}, expected)
        self.write_board({"reviewer": "Opus, max", "designer.diagnosis": "Opus, max"})
        (self.agents / "tester.md").unlink()
        table = board_cells(self.board("--part", "implementer: Opus, high; a")[1])
        self.assertEqual(table["reviewer"]["can go lower"], "yes, to opus, high")
        self.assertEqual(table["designer.diagnosis"]["can go lower"], "yes, to opus, medium")
        self.assertEqual(table["tester"]["can go lower"], "-")
        self.assertEqual(table["implementer part 1 of 1"]["can go lower"], "-")
        self.assertEqual(table["implementer part 1 of 1"]["job"], "write code")


class TestBoardFileEncoding(BoardFixture):
    def config(self) -> Path:
        return self.project / ".claude" / "devflow.json"

    def test_a_board_with_a_byte_order_mark_loads(self):
        self.config().write_text(json.dumps({"models": {"designer": "Sonnet, low"}}), encoding="utf-8-sig")
        config, label = model_check.load_board_config(self.config())
        self.assertEqual(config, {"models": {"designer": "Sonnet, low"}})
        self.assertTrue(label.endswith('"models"'), label)
        self.assertEqual(board_table(self.board()[1])["designer"][1:4], ["sonnet", "low", "board"])

    def test_bad_json_or_bad_bytes_give_one_line(self):
        session = make_board_session(self.base / "sessions")
        for content, reason in ((b"{bad", "not JSON"), (b'{"models": "\xff"}', "not UTF-8")):
            with self.subTest(reason):
                self.config().write_bytes(content)
                code, output = self.board()
                self.assertEqual(code, 0, output)
                header = output.splitlines()[0]
                self.assertTrue(header.startswith("model board: "), header)
                self.assertIn(reason, header)
                self.assertIn("the plugin's pins", header)
                code, output = run([str(session), "--agents", str(self.agents), "--config", str(self.config())])
                first = output.splitlines()[0]
                self.assertTrue(first.startswith("model_check: board: "), first)
                self.assertIn(reason, first)

    def test_status_and_plan_files_with_a_mark_or_bad_bytes(self):
        status = self.project / "docs" / "STATUS.md"
        status.write_text(STEP_STATUS, encoding="utf-8-sig")
        self.assertIn("  step 12 (open): ", self.board()[1])
        status.write_bytes(b"\xff\xfe\x00")
        code, output = self.board()
        self.assertEqual(code, 0, output)
        self.assertIn("open steps with a Model line: none", output)


class TestAgentsOffTheBoard(BoardFixture):
    def setUp(self):
        super().setUp()
        (self.agents / "auditor.md").write_text("---\r\nname: auditor\r\nmodel: sonnet\r\neffort: low\r\n---\r\n",
                                                encoding="utf-8")
        folder = self.base / "sessions"
        self.session = folder / "audit.jsonl"
        _write_jsonl(self.session, [_call("x1", "auditor")])
        _subagent(folder / "audit" / "subagents", "x1",
                  {"agentType": "devflow:auditor", "toolUseId": "x1", "finished": True},
                  [_reply("r-x1", "claude-sonnet-5-5", "low")])

    def check(self, *extra: str) -> tuple[int, str]:
        return run([str(self.session), "--agents", str(self.agents),
                    "--config", str(self.project / ".claude" / "devflow.json"), *extra])

    def test_an_agent_the_board_does_not_list_is_judged_against_its_pin(self):
        code, output = self.check()
        self.assertEqual(rows(output)["auditor"][4:], ["sonnet, low (pin)", "ok"])
        self.assertEqual(code, 0, output)
        self.assertEqual(board_table(self.board()[1])["auditor"][1:5], ["sonnet", "low", "pin", "nothing"])

    def test_a_model_line_moves_an_agent_the_board_does_not_list(self):
        code, output = self.check("--model", "auditor: Opus, high; x")
        self.assertEqual(rows(output)["auditor"][4:], ["opus, high (Model line)", "MISMATCH"])
        self.assertEqual(code, 1, output)


class TestDomainPins(BoardFixture):
    def setUp(self):
        super().setUp()
        self.domain = self.base / "devflow-release" / "agents"
        self.domain.mkdir(parents=True)
        (self.agents / "tester.md").replace(self.domain / "tester.md")
        (self.domain / "reviewer.md").write_text("---\r\nname: reviewer\r\nmodel: haiku\r\n---\r\n", encoding="utf-8")
        folder = self.base / "sessions"
        self.session = folder / "rc.jsonl"
        _write_jsonl(self.session, [_call("y1", "tester")])
        _subagent(folder / "rc" / "subagents", "y1",
                  {"agentType": "devflow-release:tester", "toolUseId": "y1", "finished": True},
                  [_reply("r-y1", "claude-haiku-5-5", "low")])

    def test_the_domain_folder_gives_the_tester_its_pin(self):
        self.write_board({"reviewer": "Sonnet, low"})
        code, output = self.board("--extra-agents", str(self.domain))
        table = board_table(output)
        self.assertEqual(code, 0, output)
        self.assertEqual(table["tester"][1:5], ["sonnet", "medium", "pin", "nothing"])
        self.assertEqual(table["reviewer"][1:4], ["opus", "high", "floor (board said sonnet, low)"])

    def test_without_the_folder_the_tester_is_not_installed(self):
        self.write_board({"tester": "Haiku", "reviewer": "Sonnet, low"})
        code, output = self.board()
        table = board_table(output)
        self.assertEqual(code, 0, output)
        self.assertEqual(table["tester"][1:5], ["-", "-", "not installed", "nothing"])
        self.assertEqual(table["reviewer"][1:4], ["opus", "high", "floor (board said sonnet, low)"])
        self.assertIn("ignored: nothing", output)
        self.assertNotIn("tester:", output)

    def test_the_base_pin_wins_over_a_domain_pin_of_the_same_name(self):
        self.write_board(None)
        table = board_table(self.board("--extra-agents", str(self.domain))[1])
        self.assertEqual(table["reviewer"][1:4], ["opus", "high", "pin"])
        missing = self.base / "nowhere" / "agents"
        table = board_table(self.board("--extra-agents", str(missing), "--extra-agents", str(self.domain))[1])
        self.assertEqual(table["tester"][1:4], ["sonnet", "medium", "pin"])

    def test_a_call_to_an_agent_not_installed_is_not_a_mismatch(self):
        config = str(self.project / ".claude" / "devflow.json")
        code, output = run([str(self.session), "--agents", str(self.agents), "--config", config])
        self.assertEqual(rows(output)["tester"][4:], ["not installed", "not installed"])
        self.assertIn("mismatches: 0", output)
        self.assertEqual(code, 0, output)
        code, output = run([str(self.session), "--agents", str(self.agents), "--config", config,
                            "--extra-agents", str(self.domain)])
        self.assertEqual(rows(output)["tester"][4:], ["sonnet, medium (board)", "MISMATCH"])
        self.assertEqual(code, 1, output)


class TestPluginOff(BoardFixture):
    def setUp(self):
        super().setUp()
        self.domain = self.base / "devflow-release" / "agents"
        self.domain.mkdir(parents=True)
        (self.agents / "tester.md").replace(self.domain / "tester.md")
        self.user = self.base / "user"
        self.user.mkdir()
        patcher = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.user)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.write_board(None)

    def settings(self, path: Path, enabled: dict) -> None:
        path.write_text(json.dumps({"enabledPlugins": enabled}), encoding="utf-8")

    def project_settings(self, enabled: dict, name: str = "settings.json") -> None:
        self.settings(self.project / ".claude" / name, enabled)

    def table(self, *extra: str) -> dict[str, list[str]]:
        code, output = self.board(*extra)
        self.assertEqual(code, 0, output)
        return board_table(output)

    def test_a_switched_off_plugin_shows_its_agent_off(self):
        self.project_settings({"devflow-release@devflow": False})
        for extra in ((), ("--extra-agents", str(self.domain))):
            table = self.table(*extra)
            self.assertEqual(table["tester"][1:5], ["-", "-", "off", "nothing"])
            self.assertEqual(table["designer"][1:5], ["opus", "medium", "pin", "nothing"])

    def test_local_on_beats_project_off(self):
        self.project_settings({"devflow-release@devflow": False})
        self.project_settings({"devflow-release@devflow": True}, "settings.local.json")
        table = self.table("--extra-agents", str(self.domain))
        self.assertEqual(table["tester"][1:5], ["sonnet", "medium", "pin", "nothing"])
        self.assertEqual(self.table()["tester"][1:5], ["-", "-", "not installed", "nothing"])

    def test_another_plugin_switched_off_leaves_the_tester(self):
        self.project_settings({"devflow-ui@devflow": False})
        self.assertEqual(self.table()["tester"][1:5], ["-", "-", "not installed", "nothing"])

    def test_the_user_settings_count(self):
        self.settings(self.user / "settings.json", {"devflow-release@devflow": False})
        self.assertEqual(self.table()["tester"][1:5], ["-", "-", "off", "nothing"])

    def test_unreadable_settings_switch_nothing_off(self):
        (self.project / ".claude" / "settings.json").write_text("not json", encoding="utf-8")
        self.assertEqual(self.table()["tester"][1:5], ["-", "-", "not installed", "nothing"])


class TestEscalatedWithoutABoard(Fixture):
    def test_an_escalated_implementer_on_the_default_is_ok(self):
        missing = str(self.base / "no-config.json")
        code, output = self.check("--config", missing)
        self.assertEqual(rows(output)["implementer"][4:], ["sonnet, medium (pin)", "MISMATCH"])
        code, output = self.check("--config", missing, "--escalated")
        self.assertEqual(rows(output)["implementer"][4:], ["opus, medium (default)", "ok"])


RELEASE_PLUGIN = ROOT / "plugins" / "devflow-release"
RELEASE_SKILL = RELEASE_PLUGIN / "skills" / "release" / "SKILL.md"
RELEASE_BOARD = re.compile(r"`python <base>/tools/model_check\.py (--board[^`]*)`")


def real_pins() -> dict:
    return model_check.load_all_pins(model_check.PINS_DIR, sorted(ROOT.glob("plugins/*/agents")))


class TestReleaseBoard(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.project = self.base / "project"
        (self.project / ".claude").mkdir(parents=True)
        shutil.copyfile(ROOT / ".claude" / "devflow.json", self.project / ".claude" / "devflow.json")
        self.root = self.base / "projects"
        self.root.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def skills_command(self) -> list[str]:
        match = RELEASE_BOARD.search(RELEASE_SKILL.read_text(encoding="utf-8"))
        self.assertIsNotNone(match)
        return [part.replace("<plugin>", str(RELEASE_PLUGIN)) for part in shlex.split(match.group(1))]

    def board(self, argv: list[str]) -> dict[str, list[str]]:
        code, output = run([*argv, str(self.project), "--projects-root", str(self.root)])
        self.assertEqual(code, 0, output)
        return board_table(output)

    def test_the_skills_command_shows_the_testers_pin(self):
        table = self.board(self.skills_command())
        self.assertEqual(table["tester"][1:5], ["sonnet", "medium", "pin", "nothing"])

    def test_base_only_the_tester_is_not_installed(self):
        table = self.board(["--board"])
        self.assertEqual(table["tester"][1:5], ["-", "-", "not installed", "nothing"])


class TestRealPins(unittest.TestCase):
    def test_reads_the_real_pins(self):
        pins = real_pins()
        self.assertEqual((pins["designer"].model, pins["designer"].effort), ("opus", "medium"))
        self.assertEqual((pins["reviewer"].model, pins["reviewer"].effort), ("opus", "medium"))
        self.assertEqual((pins["planner"].model, pins["planner"].effort), ("opus", "medium"))
        self.assertEqual((pins["locator"].model, pins["locator"].effort), ("haiku", None))
        self.assertEqual((pins["tester"].model, pins["tester"].effort), ("sonnet", "medium"))

    def test_the_shipped_boards_are_all_default_and_parse_clean(self):
        pins = real_pins()
        for path in (ROOT / "templates" / "devflow.json", ROOT / ".claude" / "devflow.json"):
            with self.subTest(path.name):
                config = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(list(config["models"]), list(model_check.BOARD_KEYS))
                self.assertEqual(set(config["models"].values()), {model_check.DEFAULT_WORD})
                self.assertEqual(list(config).index("models"), list(config).index("checks") + 1)
                found, notes = model_check.board_rows(config, pins)
                self.assertEqual(notes, [])
                for row in found:
                    if row.agent in pins and row.key == row.agent:
                        self.assertEqual(row.expect, pins[row.agent], row.key)
                        self.assertEqual(row.passes, "nothing", row.key)

    def test_no_default_is_above_opus_medium(self):
        pins = real_pins()
        items = [(f"pin {role}", expect) for role, expect in pins.items()]
        items += [(f"phase {key}", expect) for key, (_, expect) in model_check.PHASES.items()]
        items += [(f"general {key}", expect) for key, expect in model_check.GENERAL.items()]
        items.append(("diagnosis floor", model_check.DIAGNOSIS_FLOOR))
        items += [(f"board default {key}", expect) for key, expect in model_check.board_defaults(pins).items()]
        cap = model_check.EFFORTS.index("medium")
        for name, expect in items:
            with self.subTest(name):
                self.assertIsNotNone(expect)
                self.assertIn(expect.model, model_check.MODELS)
                self.assertLessEqual(model_check.MODELS.index(expect.model), model_check.MODELS.index("opus"))
                if expect.effort is not None:
                    self.assertLessEqual(model_check.EFFORTS.index(expect.effort), cap)


STEP_LINES_PLAN = """# Release 1.0

## Steps

### 1 - Opus row

**Files:** `src/app.py`

### 2 - Escalate area

**Files:** `hooks/guard.py`, `tests/test_guard.py`

### 3 - Escalate line

**Files:** `src/app.py`
**Escalate:** the rule the skills share.

### 4 - Plain

**Files:** `src/app.py`

### 5 - Model lines

**Files:** `hooks/guard.py`
**Model:** implementer: Haiku, low; a wording fix
**Model:** designer: Sonnet, medium; small

### 6 - Two parts

**Files:** `src/app.py`
**Parts:** implementer: Opus, medium; the core
**Parts:** implementer: Sonnet, medium; the docs

### 7 - Model line and a part

**Files:** `src/app.py`
**Model:** implementer: Haiku, low; x
**Parts:** implementer: Opus, medium; the core

### 8 - Floors

**Files:** `src/app.py`
**Model:** planner: Haiku, low; x
**Parts:** reviewer: Haiku, medium; y
**Parts:** designer: Sonnet, medium; z

### 9 - Design parts

**Files:** `src/app.py`
**Parts:** implementer: Haiku, low; the step's own

## Who does what

| Step | Who | How |
| --- | --- | --- |
| 1 Opus row | coding session, Opus implementer | `/devflow:add-feature` |
| 2 Escalate area | coding session | `/devflow:add-feature` |
| 3 Escalate line | coding session | `/devflow:add-feature` |
| 4 Plain | coding session | `/devflow:add-feature` |
| 5 Model lines | coding session | `/devflow:add-feature` |
| 6 Two parts | coding session | `/devflow:add-feature` |
| 7 Model line and a part | coding session | `/devflow:add-feature` |
| 8 Floors | coding session | `/devflow:add-feature` |
| 9 Design parts | coding session | `/devflow:add-feature` |
""".replace("\n", "\r\n")

STEP_LINES_PROFILE = """# devflow

## Escalate

The implementer runs on the board's `implementer.escalate` model for the guard (`hooks/guard.py`).

## See it working

Nothing.
""".replace("\n", "\r\n")

STEP_LINES_DESIGN = """# Design

## Parts

1. implementer: Opus, medium. the guard slice
""".replace("\n", "\r\n")

STEP_PLAN_PATH = "docs/plans/release-1.0.md"

NOT_ESCALATED_PLAN = """# Release 1.1

## Steps

### 1 - Escalate none

**Files:** `src/app.py`
**Escalate:** none now.

### 2 - Conditional row

**Files:** `src/app.py`

### 3 - Plain Opus row

**Files:** `src/app.py`

### 4 - Saved design forms

**Files:** `src/app.py`

### 5 - Conditional escalate line

**Files:** `src/app.py`
**Escalate:** if the change reaches a rule the skills share.

## Who does what

| Step | Who | How |
| --- | --- | --- |
| 1 Escalate none | coding session | `/devflow:add-feature` |
| 2 Conditional row | coding session, Opus implementer if it touches shared rules | `/devflow:add-feature` |
| 3 Plain Opus row | coding session, Opus implementer | `/devflow:add-feature` |
| 4 Saved design forms | coding session | `/devflow:add-feature` |
| 5 Conditional escalate line | coding session | `/devflow:add-feature` |
""".replace("\n", "\r\n")

NOT_ESCALATED_PLAN_PATH = "docs/plans/release-1.1.md"

SAVED_DESIGN_FORMS = """# Design

## Parts

1. **implementer: Opus, medium (`implementer.escalate`).** Covers the hook and its tests.
2. **implementer: Sonnet, medium.** Covers the tools.
""".replace("\n", "\r\n")


class TestStepLines(Fixture):
    def setUp(self):
        super().setUp()
        self.project = self.base / "project"
        (self.project / ".claude").mkdir(parents=True)
        (self.project / "docs" / "plans" / "designs").mkdir(parents=True)
        self.config = self.project / ".claude" / "devflow.json"
        self.config.write_text("{}", encoding="utf-8")
        (self.project / ".claude" / "devflow.md").write_bytes(STEP_LINES_PROFILE.encode("utf-8"))
        (self.project / STEP_PLAN_PATH).write_bytes(STEP_LINES_PLAN.encode("utf-8"))
        (self.project / "docs" / "plans" / "designs" / "release-1.0-step-9.md").write_bytes(
            STEP_LINES_DESIGN.encode("utf-8"))

    def step_check(self, number: str, *extra: str, plan: str = STEP_PLAN_PATH) -> tuple[int, str]:
        return self.check("--config", str(self.config), "--step", plan, number, *extra)

    def implementer(self, output: str) -> list[str]:
        return implementer_rows(output)[0]

    def test_an_opus_implementer_in_the_who_row_is_ok(self):
        code, output = self.step_check("1")
        found = self.implementer(output)
        self.assertEqual(found[4], "opus, medium (default)")
        self.assertEqual(found[5], "ok")
        self.assertIn("implementer escalated (its Who does what row)", output)
        _code, plain = self.check("--config", str(self.config))
        self.assertEqual(self.implementer(plain)[4], "sonnet, medium (pin)")
        self.assertEqual(self.implementer(plain)[5], "MISMATCH")

    def test_files_in_an_escalate_area_are_ok(self):
        _code, output = self.step_check("2")
        found = self.implementer(output)
        self.assertEqual((found[4], found[5]), ("opus, medium (default)", "ok"))
        self.assertIn("an **Escalate** area", output)

    def test_a_step_escalate_line_is_ok(self):
        _code, output = self.step_check("3")
        found = self.implementer(output)
        self.assertEqual((found[4], found[5]), ("opus, medium (default)", "ok"))
        self.assertIn("implementer escalated (its **Escalate:** line)", output)

    def test_a_step_with_none_is_judged_by_the_board(self):
        _code, output = self.step_check("4")
        found = self.implementer(output)
        self.assertEqual((found[4], found[5]), ("sonnet, medium (pin)", "MISMATCH"))
        self.assertIn("implementer not escalated", output)

    def test_a_model_line_judges_its_role_over_escalation(self):
        _code, output = self.step_check("5")
        implementer = self.implementer(output)
        designer = role_rows(output, "designer")[0]
        self.assertEqual((implementer[4], implementer[5]), ("haiku, low (Model line)", "MISMATCH"))
        self.assertEqual((designer[4], designer[5]), ("sonnet, medium (Model line)", "MISMATCH"))

    def test_parts_lines_judge_their_role_in_order(self):
        _code, output = self.step_check("6")
        found = self.implementer(output)
        self.assertEqual((found[4], found[5]), ("opus, medium (part 1 of 2)", "ok"))
        self.assertIn("part 2 of 2 (sonnet, medium): no implementer call", output)

    def test_a_model_line_beside_parts_of_its_role_gives_way(self):
        code, output = self.step_check("7")
        self.assertNotEqual(code, 2, output)
        self.assertEqual(self.implementer(output)[4], "opus, medium (part 1 of 1)")
        self.assertNotIn("not followed", output)

    def test_the_floors_hold(self):
        code, output = self.step_check("8", "--diagnosis")
        self.assertNotEqual(code, 2, output)
        self.assertIn("not followed", output)
        self.assertEqual(len([line for line in output.splitlines() if "not followed" in line]), 3)
        self.assertEqual(role_rows(output, "reviewer")[0][4], "opus, high (pin)")
        self.assertNotIn("part 1 of 1", role_rows(output, "designer")[0][4])

    def test_a_saved_designs_parts_replace_the_steps(self):
        _code, output = self.step_check("9")
        found = self.implementer(output)
        self.assertEqual((found[4], found[5]), ("opus, medium (part 1 of 1)", "ok"))
        self.assertIn("release-1.0-step-9.md", output)

    def test_an_explicit_flag_replaces_the_step_for_its_role(self):
        _code, output = self.step_check("6", "--part", "implementer: Sonnet, medium; y")
        found = self.implementer(output)
        self.assertEqual((found[4], found[5]), ("sonnet, medium (part 1 of 1)", "MISMATCH"))
        _code, output = self.step_check("5", "--model", "designer: Opus, medium; z")
        designer = role_rows(output, "designer")[0]
        self.assertEqual((designer[4], designer[5]), ("opus, medium (Model line)", "ok"))
        self.assertEqual(self.implementer(output)[4], "haiku, low (Model line)")

    def test_escalated_still_works_beside_a_plain_step(self):
        _code, output = self.step_check("4", "--escalated")
        found = self.implementer(output)
        self.assertEqual((found[4], found[5]), ("opus, medium (default)", "ok"))

    def test_a_missing_step_plan_or_number_stops(self):
        code, output = self.step_check("99")
        self.assertEqual(code, 2)
        self.assertIn(f"model_check: step 99: not in {STEP_PLAN_PATH} (no ### 99 heading)", output)
        code, output = self.step_check("4", plan="docs/plans/none.md")
        self.assertEqual(code, 2)
        self.assertIn("model_check: step 4: can't read docs/plans/none.md", output)
        code, output = self.step_check("x7")
        self.assertEqual(code, 2)
        self.assertIn("model_check: step x7: not a step number (like 7 or 7b)", output)
        code, _output = run(["--board", str(self.project), "--agents", str(self.agents), "--step",
                             STEP_PLAN_PATH, "99"])
        self.assertEqual(code, 2)

    def test_the_board_view_shows_the_steps_parts_and_summary(self):
        projects = self.base / "projects"
        projects.mkdir()
        code, output = run(["--board", str(self.project), "--agents", str(self.agents),
                            "--projects-root", str(projects), "--step", STEP_PLAN_PATH, "6"])
        self.assertEqual(code, 0, output)
        self.assertIn("implementer part 1 of 2", board_table(output))
        self.assertIn(f"step: step 6 of {STEP_PLAN_PATH}: 0 Model lines, 2 parts (no saved design); "
                      "implementer not escalated", output)

    def write_not_escalated_plan(self) -> None:
        (self.project / NOT_ESCALATED_PLAN_PATH).write_bytes(NOT_ESCALATED_PLAN.encode("utf-8"))
        (self.project / "docs" / "plans" / "designs" / "release-1.1-step-4.md").write_bytes(
            SAVED_DESIGN_FORMS.encode("utf-8"))

    def test_an_escalate_line_saying_none_does_not_escalate(self):
        self.write_not_escalated_plan()
        _code, output = self.step_check("1", plan=NOT_ESCALATED_PLAN_PATH)
        found = self.implementer(output)
        self.assertEqual((found[4], found[5]), ("sonnet, medium (pin)", "MISMATCH"))
        self.assertIn("implementer not escalated", output)
        for text in ("None now.", "no hook is added", "n/a"):
            with self.subTest(text):
                self.assertIsNotNone(model_check.ESCALATE_NONE.match(text))
        self.assertIsNone(model_check.ESCALATE_NONE.match("the rule the skills share."))

    def test_a_conditional_who_row_does_not_escalate(self):
        self.write_not_escalated_plan()
        _code, output = self.step_check("2", plan=NOT_ESCALATED_PLAN_PATH)
        found = self.implementer(output)
        self.assertEqual((found[4], found[5]), ("sonnet, medium (pin)", "MISMATCH"))
        self.assertIn("implementer not escalated", output)

    def test_a_conditional_escalate_line_does_not_escalate(self):
        self.write_not_escalated_plan()
        _code, output = self.step_check("5", plan=NOT_ESCALATED_PLAN_PATH)
        found = self.implementer(output)
        self.assertEqual((found[4], found[5]), ("sonnet, medium (pin)", "MISMATCH"))
        self.assertIn("implementer not escalated", output)

    def test_a_design_part_with_a_colon_after_the_effort_is_read(self):
        md = "## Parts\n\n1. `implementer: Sonnet, medium`: covers the tools\n" \
             "2. `implementer: Opus, medium (implementer.escalate)`: skills, map\n"
        self.assertEqual(model_check.design_parts(md), [
            "implementer: Sonnet, medium; covers the tools",
            "implementer: Opus, medium; skills, map",
        ])

    def test_a_plain_opus_who_row_still_escalates(self):
        self.write_not_escalated_plan()
        _code, output = self.step_check("3", plan=NOT_ESCALATED_PLAN_PATH)
        found = self.implementer(output)
        self.assertEqual((found[4], found[5]), ("opus, medium (default)", "ok"))
        self.assertIn("implementer escalated (its Who does what row)", output)

    def test_saved_design_parts_in_bold_and_backticks_are_read(self):
        self.write_not_escalated_plan()
        _code, output = self.step_check("4", plan=NOT_ESCALATED_PLAN_PATH)
        found = self.implementer(output)
        self.assertEqual((found[4], found[5]), ("opus, medium (part 1 of 2)", "ok"))
        self.assertIn("part 2 of 2 (sonnet, medium)", output)
        md = "## Parts\n\n1. **implementer: Opus, medium (`implementer.escalate`).** Covers a.\n" \
             "2. **implementer: Sonnet, medium.** Covers b.\n" \
             "3. `implementer: Opus, medium (implementer.escalate)` — skills, map\n"
        self.assertEqual(model_check.design_parts(md), [
            "implementer: Opus, medium; Covers a.",
            "implementer: Sonnet, medium; Covers b.",
            "implementer: Opus, medium; skills, map",
        ])


if __name__ == "__main__":
    unittest.main()
