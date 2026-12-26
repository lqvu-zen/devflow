from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXTRACT_PATH = ROOT / "tools" / "session_extract.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


extract = _load("session_extract", EXTRACT_PATH)


def record(kind: str, content, **extra) -> dict:
    base = {"type": kind, "sessionId": "s1", "gitBranch": "main", "isSidechain": False,
            "timestamp": "2026-10-21T10:00:00.000Z"}
    if kind in ("user", "assistant"):
        base["message"] = {"role": kind, "content": content}
    base.update(extra)
    return base


def hook(event="SessionStart", stdout="devflow session start", kind="hook_success") -> dict:
    return record("attachment", None, attachment={"type": kind, "hookEvent": event,
                                                   "hookName": f"{event}:startup", "stdout": stdout})


def write_session(folder: Path, name: str, records: list, raw_lines: list[str] | None = None) -> Path:
    path = folder / f"{name}.jsonl"
    lines = [json.dumps(item) for item in records] + (raw_lines or [])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class SessionCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name) / "sessions"
        self.folder.mkdir()
        self.out = Path(self._tmp.name) / "out"

    def lines_of(self, records: list, raw_lines: list[str] | None = None) -> tuple[str, ...]:
        path = write_session(self.folder, "case", records, raw_lines)
        result = extract.extract_session(path)
        assert result is not None
        return result.lines


class RecordTypes(SessionCase):
    def test_keeps_user_and_assistant_only(self):
        lines = self.lines_of([
            record("user", "hello"),
            record("assistant", [{"type": "text", "text": "hi"}]),
            record("attachment", "x"),
            record("api-request", "x"),
            record("api-request-blob", "x"),
            record("ai-title", "x"),
            record("queue-operation", "x"),
            record("file-history-snapshot", "x"),
        ])
        self.assertEqual(lines, ("U: hello", "A: hi"))

    def test_drops_thinking(self):
        lines = self.lines_of([record("assistant", [
            {"type": "thinking", "thinking": "secret reasoning"},
            {"type": "text", "text": "answer"},
        ])])
        self.assertEqual(lines, ("A: answer",))

    def test_cuts_tool_result(self):
        lines = self.lines_of([record("user", [
            {"type": "tool_result", "tool_use_id": "t", "content": "x" * 5000},
        ])])
        self.assertEqual(len(lines), 1)
        self.assertLessEqual(len(lines[0]), extract.RESULT_LIMIT + 4)
        self.assertTrue(lines[0].endswith("…"))

    def test_tool_result_list_content_and_error_marker(self):
        lines = self.lines_of([record("user", [
            {"type": "tool_result", "content": [{"type": "text", "text": "boom"}], "is_error": True},
        ])])
        self.assertEqual(lines, ("R!: boom",))

    def test_tool_calls_are_one_line_with_key_input(self):
        lines = self.lines_of([record("assistant", [
            {"type": "tool_use", "name": "Bash", "input": {"command": "git status\n--short"}},
            {"type": "tool_use", "name": "Edit", "input": {"file_path": "a/b.py", "old_string": "x"}},
            {"type": "tool_use", "name": "Agent",
             "input": {"subagent_type": "devflow:reviewer", "description": "Review", "prompt": "long"}},
            {"type": "tool_use", "name": "Grep", "input": {"pattern": "foo", "path": "src"}},
        ])])
        self.assertEqual(lines, (
            "T: Bash: git status --short",
            "T: Edit: a/b.py",
            "T: Agent: devflow:reviewer | Review",
            "T: Grep: foo in src",
        ))

    def test_strips_system_reminders(self):
        lines = self.lines_of([record("user", "<system-reminder>noise</system-reminder>do it")])
        self.assertEqual(lines, ("U: do it",))

    def test_a_slash_command_keeps_its_name_and_arguments(self):
        lines = self.lines_of([
            record("user", "<command-message>devflow:next-step</command-message>\n"
                           "<command-name>/devflow:next-step</command-name>\n"
                           "<command-args>decide and commit without my approval</command-args>"),
            record("user", [{"type": "text", "text": "<command-name>/clear</command-name>\n"
                                                     "<command-message>clear</command-message>\n"
                                                     "<command-args></command-args>"}]),
            record("user", "<local-command-stdout>printed</local-command-stdout>"),
        ])
        self.assertEqual(lines, ("U: /devflow:next-step decide and commit without my approval",
                                 "U: /clear"))

    def test_sidechain_records_are_marked(self):
        lines = self.lines_of([
            record("assistant", [{"type": "text", "text": "main"}]),
            record("assistant", [{"type": "text", "text": "sub"}], isSidechain=True),
        ])
        self.assertEqual(lines, ("A: main", "[sub] A: sub"))


class HookOutput(SessionCase):
    def test_session_start_hook_output_is_one_h_line(self):
        stdout = ("devflow session start\nBranch: main\nUncommitted: none.\n"
                  "CI on HEAD abc1234: success.\nNext open step in Order: 35 x")
        lines = self.lines_of([hook(stdout=stdout), record("user", "hello")])
        self.assertEqual(lines, (
            "H: SessionStart: devflow session start Branch: main Uncommitted: none. "
            "CI on HEAD abc1234: success. Next open step in Order: 35 x",
            "U: hello"))

    def test_records_without_hook_output_give_no_line(self):
        bare = record("attachment", None, attachment="text")
        missing = record("attachment", None, attachment={"type": "hook_success",
                                                          "hookEvent": "SessionStart"})
        cases = {
            "empty": hook(stdout=""),
            "blank": hook(stdout="  \n "),
            "missing": missing,
            "not a string": hook(stdout=5),
            "bare attachment": bare,
            "other kind": hook(kind="hook_non_blocking_error"),
            "pre tool use": hook(event="PreToolUse", stdout='{"decision": "allow"}'),
            "prompt submit": hook(event="UserPromptSubmit"),
        }
        for name, item in cases.items():
            with self.subTest(name):
                self.assertEqual(self.lines_of([item, record("user", "hello")]), ("U: hello",))

    def test_cuts_long_hook_output(self):
        lines = self.lines_of([hook(stdout="x" * 5000), record("user", "hello")])
        self.assertLessEqual(len(lines[0]), len("H: SessionStart: ") + extract.HOOK_LIMIT)
        self.assertTrue(lines[0].endswith("…"))

    def test_ci_line_survives_fifteen_uncommitted_files(self):
        files = [f"  M src/some/fairly/long/path/to/module_{n:02d}.py" for n in range(15)]
        stdout = "\n".join(["devflow session start", "Uncommitted:"] + files
                           + ["… and 3 more", "CI on HEAD abc1234: success."])
        lines = self.lines_of([hook(stdout=stdout), record("user", "hello")])
        self.assertIn("CI on HEAD abc1234: success.", lines[0])

    def test_hook_only_session_gives_nothing(self):
        path = write_session(self.folder, "hookonly", [hook()])
        self.assertIsNone(extract.extract_session(path))

    def test_legend_names_h(self):
        path = write_session(self.folder, "case", [hook(), record("user", "hello")])
        text = extract.render(extract.extract_session(path))
        self.assertIn("H hook output", "\n".join(text.splitlines()[:5]))


class Content(SessionCase):
    def test_string_content(self):
        self.assertEqual(self.lines_of([record("user", "plain string")]), ("U: plain string",))

    def test_list_content_with_several_parts(self):
        lines = self.lines_of([record("assistant", [
            {"type": "text", "text": "one"},
            {"type": "tool_use", "name": "Read", "input": {"file_path": "f.md"}},
            {"type": "text", "text": "two"},
        ])])
        self.assertEqual(lines, ("A: one", "T: Read: f.md", "A: two"))

    def test_malformed_lines_are_skipped(self):
        lines = self.lines_of([record("user", "kept")],
                              raw_lines=["{not json", "", "[1, 2]", '{"type": "user"}'])
        self.assertEqual(lines, ("U: kept",))

    def test_session_without_turns_gives_nothing(self):
        path = write_session(self.folder, "empty", [record("attachment", "x")])
        self.assertIsNone(extract.extract_session(path))

    def test_header_has_id_branch_and_time_range(self):
        path = write_session(self.folder, "case", [
            record("user", "a", timestamp="2026-10-21T10:00:00.000Z"),
            record("assistant", [{"type": "text", "text": "b"}], timestamp="2026-10-21T11:30:00.000Z",
                   gitBranch="feature"),
        ])
        text = extract.render(extract.extract_session(path))
        head = text.splitlines()[:3]
        self.assertEqual(head, ["session: s1", "branch: main, feature",
                                "time: 2026-10-21T10:00:00.000Z to 2026-10-21T11:30:00.000Z"])


class Folders(SessionCase):
    def test_folder_name_from_windows_path(self):
        self.assertEqual(extract.folder_names("d:\\Projects\\devflow")[0], "d--Projects-devflow")

    def test_folder_name_from_posix_path(self):
        self.assertEqual(extract.folder_names("/home/me/devflow")[0], "-home-me-devflow")

    def test_trailing_separator_is_ignored(self):
        self.assertEqual(extract.folder_names("d:\\Projects\\devflow\\")[0], "d--Projects-devflow")

    def test_finds_project_folder_with_other_drive_letter_case(self):
        root = Path(self._tmp.name) / "projects"
        (root / "D--Projects-devflow").mkdir(parents=True)
        found = extract.sessions_folder("d:\\Projects\\devflow", root)
        self.assertEqual(found, root / "D--Projects-devflow")

    def test_finds_folder_whose_name_replaces_dots_and_spaces(self):
        root = Path(self._tmp.name) / "projects"
        (root / "-home-me--claude-my-app").mkdir(parents=True)
        found = extract.sessions_folder("/home/me/.claude/my app", root)
        self.assertEqual(found, root / "-home-me--claude-my-app")

    def test_sessions_folder_given_directly(self):
        write_session(self.folder, "a", [record("user", "x")])
        self.assertEqual(extract.sessions_folder(str(self.folder), Path(self._tmp.name) / "none"),
                         self.folder)

    def test_a_relative_project_path_finds_the_same_folder_as_the_absolute_one(self):
        base = Path(self._tmp.name).resolve()
        project = base / "my app"
        (project / "src").mkdir(parents=True)
        name = "".join(c if c.isascii() and c.isalnum() else "-" for c in str(project))
        root = base / "projects"
        (root / name).mkdir(parents=True)
        write_session(root / name, "only", [record("user", "hi")])
        self.addCleanup(os.chdir, os.getcwd())
        for start, source in ((project, "."), (base, "my app"), (project / "src", "..")):
            with self.subTest(source=source):
                os.chdir(start)
                buffer = StringIO()
                with redirect_stdout(buffer):
                    code = extract.main([source, "--out", str(self.out), "--projects-root", str(root)])
                self.assertEqual((code, buffer.getvalue().splitlines()[-1]),
                                 (0, f"wrote 1 files from {root / name}"))

    def test_an_unknown_relative_project_path_gives_none(self):
        base = Path(self._tmp.name).resolve()
        (base / "projects" / "another-project").mkdir(parents=True)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(base)
        self.assertIsNone(extract.sessions_folder(".", base / "projects"))

    def test_unknown_project_gives_none(self):
        self.assertIsNone(extract.sessions_folder("d:\\Nowhere", Path(self._tmp.name)))


class Selection(SessionCase):
    def make_sessions(self, names: list[str]) -> None:
        for index, name in enumerate(names):
            path = write_session(self.folder, name, [record("user", f"from {name}")])
            os.utime(path, (1_000_000 + index, 1_000_000 + index))

    def test_newest_first_and_limited_by_count(self):
        self.make_sessions(["old", "mid", "new"])
        names = [f.stem for f in extract.recent_sessions(self.folder, 2)]
        self.assertEqual(names, ["new", "mid"])

    def test_leaves_out_the_current_session(self):
        self.make_sessions(["old", "mid", "current"])
        names = [f.stem for f in extract.recent_sessions(self.folder, 5, exclude="current")]
        self.assertEqual(names, ["mid", "old"])

    def test_count_applies_after_the_exclusion(self):
        self.make_sessions(["old", "mid", "current"])
        names = [f.stem for f in extract.recent_sessions(self.folder, 1, exclude="current")]
        self.assertEqual(names, ["mid"])

    def test_main_writes_one_file_per_session_and_prints_sizes(self):
        self.make_sessions(["old", "current"])
        buffer = StringIO()
        with redirect_stdout(buffer):
            code = extract.main([str(self.folder), "--count", "5", "--out", str(self.out),
                                 "--exclude", "current"])
        self.assertEqual(code, 0)
        self.assertEqual([p.name for p in self.out.iterdir()], ["old.txt"])
        self.assertIn("old.txt", buffer.getvalue())
        self.assertIn(" bytes", buffer.getvalue())
        self.assertIn("wrote 1 files", buffer.getvalue())

    def test_main_reports_a_missing_folder(self):
        buffer = StringIO()
        with redirect_stdout(buffer):
            code = extract.main(["d:\\Nowhere", "--out", str(self.out),
                                 "--projects-root", str(Path(self._tmp.name) / "none")])
        self.assertEqual(code, 1)
        self.assertIn("no sessions folder", buffer.getvalue())


class LineNumbers(SessionCase):
    def numbered(self, records: list, raw_lines: list[str] | None = None) -> list[str]:
        path = write_session(self.folder, "case", records, raw_lines)
        text = extract.render(extract.extract_session(path), path)
        return text.splitlines()

    def test_numbers_are_source_lines(self):
        path = self.folder / "case.jsonl"
        path.write_text("\n".join([
            json.dumps(record("user", "first")),
            "{not json",
            "",
            json.dumps(record("assistant", [{"type": "text", "text": "one"},
                                            {"type": "tool_use", "name": "Read",
                                             "input": {"file_path": "f.md"}}])),
        ]) + "\n", encoding="utf-8")
        text = extract.render(extract.extract_session(path), path)
        items = [line for line in text.splitlines() if line.startswith("L")]
        self.assertEqual(items, ["L1 U: first", "L4 A: one", "L4 T: Read: f.md"])

    def test_sidechain_number_comes_first(self):
        lines = self.numbered([
            record("user", "main"),
            record("assistant", [{"type": "text", "text": "sub"}], isSidechain=True),
        ])
        self.assertIn("L2 [sub] A: sub", lines)

    def test_hook_line_is_numbered(self):
        lines = self.numbered([hook(), record("user", "hello")])
        self.assertIn("L1 H: SessionStart: devflow session start", lines)
        self.assertIn("L2 U: hello", lines)

    def test_header_names_the_source_and_legend(self):
        lines = self.numbered([record("user", "hello")])
        self.assertEqual(lines[3], f"source: {(self.folder / 'case.jsonl').resolve()}")
        self.assertTrue(lines[4].endswith(", [sub] a subagent; L<n> its line in the source file"))

    def test_without_the_option_output_is_unchanged(self):
        path = write_session(self.folder, "case", [record("user", "hi"),
                                                   record("assistant", [{"type": "text", "text": "yo"}])])
        expected = "\n".join([
            "session: s1",
            "branch: main",
            "time: 2026-10-21T10:00:00.000Z to 2026-10-21T10:00:00.000Z",
            "lines: U user, A assistant, T tool call, R tool result (R! an error), H hook output, [sub] a subagent",
            "",
            "U: hi",
            "A: yo",
        ]) + "\n"
        self.assertEqual(extract.render(extract.extract_session(path)), expected)

    def test_main_line_numbers_flag(self):
        write_session(self.folder, "case", [record("user", "hi"),
                                            record("assistant", [{"type": "text", "text": "yo"}])])
        with redirect_stdout(StringIO()):
            code = extract.main([str(self.folder), "--out", str(self.out), "--line-numbers"])
        self.assertEqual(code, 0)
        text = (self.out / "case.txt").read_text(encoding="utf-8")
        items = text.splitlines()[text.splitlines().index("") + 1:]
        self.assertEqual(items, ["L1 U: hi", "L2 A: yo"])
        self.assertIn("source: ", text)


class OneSession(SessionCase):
    def make_sessions(self, names: list[str]) -> None:
        for index, name in enumerate(names):
            path = write_session(self.folder, name, [record("user", f"from {name}")])
            os.utime(path, (1_000_000 + index, 1_000_000 + index))

    def test_main_session_picks_one(self):
        self.make_sessions(["old", "mid", "new"])
        with redirect_stdout(StringIO()):
            code = extract.main([str(self.folder), "--session", "old", "--count", "1",
                                 "--out", str(self.out)])
        self.assertEqual(code, 0)
        self.assertEqual([p.name for p in self.out.iterdir()], ["old.txt"])

    def test_session_wins_over_exclude(self):
        self.make_sessions(["old", "new"])
        with redirect_stdout(StringIO()):
            code = extract.main([str(self.folder), "--session", "old", "--exclude", "old",
                                 "--out", str(self.out)])
        self.assertEqual(code, 0)
        self.assertEqual([p.name for p in self.out.iterdir()], ["old.txt"])

    def test_main_unknown_session(self):
        self.make_sessions(["old"])
        buffer = StringIO()
        with redirect_stdout(buffer):
            code = extract.main([str(self.folder), "--session", "nope", "--out", str(self.out)])
        self.assertEqual(code, 1)
        self.assertIn("no session nope in", buffer.getvalue())


def git(folder: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)


LEGEND = "lines: U user, A assistant, T tool call, R tool result (R! an error), H hook output, [sub] a subagent"


class Scratchpads(SessionCase):
    def setUp(self):
        super().setUp()
        self.temp = Path(self._tmp.name) / "temp"
        self.temp.mkdir()
        self.default_rules = extract.secret_rules({})

    def pad(self, *parts: str) -> Path:
        path = self.temp.joinpath(*parts)
        path.mkdir(parents=True)
        return path.resolve()

    def put(self, folder: Path, name: str, text: str | bytes) -> Path:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)
        return path

    def context(self, project: Path | None = None, rules=None) -> "extract.ScriptContext":
        return extract.ScriptContext(self.temp, project, rules or self.default_rules,
                                     extract.project_copies(project))

    def attached(self, records: list, context=None) -> str:
        path = write_session(self.folder, "case", records)
        found = extract.extract_session(path)
        return extract.render(found, None, extract.session_scripts(found, context or self.context()))

    def script_lines(self, text: str) -> list[str]:
        return [line for line in text.splitlines() if line.startswith("script: ")]

    def test_older_layout_is_matched_by_the_session_id_in_the_folder_name(self):
        pad = self.pad("hash", "s1", "scratchpad")
        row = self.put(pad, "row.py", 'print("row")')
        text = self.attached([record("user", "hi")])
        self.assertEqual(text, "\n".join([
            "session: s1",
            "branch: main",
            "time: 2026-10-21T10:00:00.000Z to 2026-10-21T10:00:00.000Z",
            f"scratchpad: {pad}",
            LEGEND + "; script: a scratchpad script, its text below",
            "",
            "U: hi",
            "",
            f"script: {row}  (12 bytes)",
            'print("row")',
        ]) + "\n")

    def test_current_layout_is_matched_by_the_path_a_tool_call_names(self):
        pad = self.pad("s", "42", "scratchpad")
        script = self.put(pad, "run40b.sh", "echo run\n")
        calls = {
            "a shell command": {"type": "tool_use", "name": "Bash", "input": {"command": f"bash {script}"}},
            "a written file": {"type": "tool_use", "name": "Write",
                               "input": {"file_path": str(script), "content": "echo run\n"}},
        }
        for name, call in calls.items():
            with self.subTest(name):
                text = self.attached([record("assistant", [call])])
                self.assertIn(f"scratchpad: {pad}", text.splitlines())
                self.assertEqual(self.script_lines(text), [f"script: {script}  (9 bytes)"])
                self.assertEqual(text.splitlines()[-1], "echo run")

    def test_a_subagent_call_naming_the_scratchpad_counts(self):
        pad = self.pad("s", "42", "scratchpad")
        script = self.put(pad, "a.py", "x = 1")
        call = {"type": "tool_use", "name": "Bash", "input": {"command": f"python {script}"}}
        text = self.attached([record("assistant", [call], isSidechain=True)])
        self.assertEqual(self.script_lines(text), [f"script: {script}  (5 bytes)"])

    def test_another_sessions_scratchpad_is_not_attached(self):
        self.put(self.pad("hash", "s2", "scratchpad"), "other.py", "x = 1")
        self.put(self.pad("s", "43", "scratchpad"), "other.sh", "echo")
        text = self.attached([record("user", "hi")])
        self.assertEqual(self.script_lines(text), [])
        self.assertIn(f"scratchpad: none found (none named by this session's tool calls or under "
                      f"{self.temp})", text.splitlines())

    def test_a_scratchpad_folder_inside_the_project_is_not_attached(self):
        project = Path(self._tmp.name) / "proj"
        pad = project / "scratchpad"
        script = self.put(pad, "p.py", "x = 1")
        call = {"type": "tool_use", "name": "Bash", "input": {"command": f"python {script}"}}
        text = self.attached([record("assistant", [call])], self.context(project))
        self.assertEqual(self.script_lines(text), [])
        self.assertIn("scratchpad: none found", text)

    def test_caches_repo_copies_and_project_copies_are_left_out(self):
        project = Path(self._tmp.name) / "proj"
        self.put(project, "tools/foo.py", "print('same')\n")
        git(project, "init", "-q")
        git(project, "add", "-A")
        pad = self.pad("hash", "s1", "scratchpad")
        self.put(pad, "kept.py", "x = 1")
        self.put(pad, "foo.py", "print('same')\n")
        self.put(pad, "node_modules/a.js", "x")
        self.put(pad, "venv/lib/site-packages/b.py", "x")
        self.put(pad, ".git/hooks/c.sh", "x")
        self.put(pad, "__pycache__/d.py", "x")
        self.put(pad, "clone/.git/HEAD", "ref")
        self.put(pad, "clone/tool.py", "x")
        self.put(pad, "wt/.git", "gitdir: /elsewhere")
        self.put(pad, "wt/x.py", "x")
        self.put(pad, "env/pyvenv.cfg", "home")
        self.put(pad, "env/e.py", "x")
        self.put(pad, "notes.txt", "not a script")
        self.put(pad, "blob.py", b"\0\1\2")
        text = self.attached([record("user", "hi")], self.context(project))
        self.assertEqual(self.script_lines(text), [f"script: {pad / 'kept.py'}  (5 bytes)"])

    def test_library_files_are_left_out_and_push_no_script_past_the_newest_thirty(self):
        pad = self.pad("hash", "s1", "scratchpad")
        own = [self.put(pad, name, "x = 1") for name in (
            "build/make.py", "dist/publish.py", "lib/helper.py", "mine.py", "profile/drive.py")]
        for script in own:
            os.utime(script, (1_000_000, 1_000_000))
        self.put(pad, "chrome-data/Local State", "{}")
        self.put(pad, "chrome-data/Default/Extensions/ab/1.0/bg.js", "x")
        self.put(pad, "chrome-data/WasmTtsEngine/1/engine.js", "x")
        self.put(pad, "wheels/CACHEDIR.TAG", "Signature: 8a477f597d28d172789f06886806bc55")
        for number in range(31):
            self.put(pad, f"wheels/archive-v0/x/PySide6/m{number:02d}.py", "x")
        self.put(pad, "app/build/lib/pkg/out.py", "x")
        self.put(pad, "app/build/lib.win-amd64-cpython-312/pkg/out.py", "x")
        self.put(pad, "app/dist/hello/_internal/base_library.zip", b"PK")
        self.put(pad, "app/dist/hello/_internal/PySide6/tool.py", "x")
        text = self.attached([record("user", "hi")])
        self.assertEqual(self.script_lines(text), [f"script: {script}  (5 bytes)" for script in own])
        self.assertNotIn("more left out", text)

    def test_a_script_that_differs_from_the_project_copy_is_kept(self):
        project = Path(self._tmp.name) / "proj"
        self.put(project, "tools/foo.py", "print('same')\n")
        git(project, "init", "-q")
        git(project, "add", "-A")
        pad = self.pad("hash", "s1", "scratchpad")
        self.put(pad, "foo.py", "print('edited')\n")
        text = self.attached([record("user", "hi")], self.context(project))
        self.assertEqual(len(self.script_lines(text)), 1)

    def test_a_long_script_is_cut(self):
        pad = self.pad("hash", "s1", "scratchpad")
        script = self.put(pad, "long.py", "a" * 6500)
        text = self.attached([record("user", "hi")])
        lines = text.splitlines()
        self.assertEqual(self.script_lines(text),
                         [f"script: {script}  (6500 bytes, cut at 6000 characters)"])
        self.assertEqual(len(lines[-1]), 6000)
        self.assertEqual(lines[-1], "a" * 6000)

    def test_only_the_newest_thirty_scripts_are_attached(self):
        pad = self.pad("hash", "s1", "scratchpad")
        for number in range(32):
            script = self.put(pad, f"s{number:02d}.py", "x = 1")
            os.utime(script, (1_000_000 + number, 1_000_000 + number))
        text = self.attached([record("user", "hi")])
        names = [line.split("  ")[0].rsplit(os.sep, 1)[1] for line in self.script_lines(text)]
        self.assertEqual(len(names), 30)
        self.assertEqual(names[0], "s02.py")
        self.assertEqual(text.splitlines()[-1], "scripts: 2 more left out, past the newest 30")

    def test_a_script_naming_a_secret_is_left_out_with_a_line(self):
        pad = self.pad("hash", "s1", "scratchpad")
        deploy = self.put(pad, "deploy.sh", "scp ~/.ssh/deploy.pem host:\n")
        safe = self.put(pad, "safe.sh", "echo ok\n")
        text = self.attached([record("user", "hi")])
        self.assertEqual(self.script_lines(text), [
            f"script: {deploy}  left out: it names a secret (*.pem, *.key, *.p8)",
            f"script: {safe}  (8 bytes)",
        ])
        self.assertNotIn("ssh/deploy.pem", text)

    def test_a_script_in_a_configured_secret_folder_is_left_out(self):
        pad = self.pad("hash", "s1", "scratchpad")
        script = self.put(pad, "vault.sh", "cat /vault/token\n")
        rules = extract.secret_rules({"guard": {"secret_dirs": ["/vault"]}})
        text = self.attached([record("user", "hi")], self.context(rules=rules))
        self.assertEqual(self.script_lines(text), [
            f"script: {script}  left out: it names a secret (/vault, *.pem, *.key, *.p8)"])
        self.assertNotIn("/vault/token", text)

    def test_a_bare_secret_file_name_in_the_text_leaves_the_script_out(self):
        cases = {
            "openssl.sh": "openssl x509 -in server.key -text\n",
            "cat.sh": "cat deploy.pem\n",
            "open.py": 'open("deploy.pem")\n',
        }
        for name, content in cases.items():
            with self.subTest(name):
                pad = self.pad("hash", f"s-{name}", "scratchpad")
                script = self.put(pad, name, content)
                path = write_session(self.folder, "case", [record("user", "hi", sessionId=f"s-{name}")])
                found = extract.extract_session(path)
                text = extract.render(found, None, extract.session_scripts(found, self.context()))
                self.assertEqual(self.script_lines(text), [
                    f"script: {script}  left out: it names a secret (*.pem, *.key, *.p8)"])
                self.assertNotIn(content.strip(), text)

    def test_a_secret_folder_given_as_a_variable_leaves_the_script_out(self):
        pad = self.pad("hash", "s1", "scratchpad")
        script = self.put(pad, "vault.sh", 'cat "$SECRETS/token"\n')
        rules = extract.secret_rules({"guard": {"secret_dirs": ["$SECRETS"]}}, {"SECRETS": "/vault"})
        text = self.attached([record("user", "hi")], self.context(rules=rules))
        self.assertEqual(self.script_lines(text), [
            f"script: {script}  left out: it names a secret ($SECRETS, *.pem, *.key, *.p8)"])
        self.assertNotIn("SECRETS/token", text.replace("($SECRETS", ""))

    def test_a_secret_named_script_is_left_out_by_its_file_name(self):
        pad = self.pad("hash", "s1", "scratchpad")
        script = self.put(pad, "server.key.py", "x = 1")
        self.put(pad, "id.pem.sh", "x")
        rules = extract.secret_rules({"guard": {"secret_extensions": ["py"]}})
        text = self.attached([record("user", "hi")], self.context(rules=rules))
        self.assertIn(f"script: {script}  left out: it names a secret (*.py)", text)

    def run_main(self, *extra: str, source: str | None = None) -> tuple[int, str]:
        buffer = StringIO()
        with redirect_stdout(buffer):
            code = extract.main([source or str(self.folder), "--out", str(self.out), *extra])
        return code, buffer.getvalue()

    def test_no_scratchpad_found_gives_a_line_and_no_error(self):
        write_session(self.folder, "case", [record("user", "hi")])
        code, _ = self.run_main("--scripts", "--temp-root", str(self.temp))
        self.assertEqual(code, 0)
        text = (self.out / "case.txt").read_text(encoding="utf-8")
        self.assertIn(f"scratchpad: none found (none named by this session's tool calls or under "
                      f"{self.temp})", text.splitlines())
        self.assertEqual(self.script_lines(text), [])

    def test_main_attaches_scripts_with_line_numbers_unnumbered(self):
        write_session(self.folder, "case", [record("user", "hi")])
        pad = self.pad("hash", "s1", "scratchpad")
        script = self.put(pad, "row.py", 'print("row")')
        code, _ = self.run_main("--scripts", "--line-numbers", "--temp-root", str(self.temp))
        self.assertEqual(code, 0)
        lines = (self.out / "case.txt").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[-2:], [f"script: {script}  (12 bytes)", 'print("row")'])
        self.assertIn("L1 U: hi", lines)

    def test_without_scripts_there_is_no_scratchpad_line(self):
        write_session(self.folder, "case", [record("user", "hi")])
        self.pad("hash", "s1", "scratchpad")
        code, _ = self.run_main("--temp-root", str(self.temp))
        self.assertEqual(code, 0)
        text = (self.out / "case.txt").read_text(encoding="utf-8")
        self.assertNotIn("scratchpad", text)
        self.assertNotIn("script:", text)

    def test_an_unreadable_config_leaves_every_script_out(self):
        project = Path(self._tmp.name) / "proj"
        self.put(project, ".claude/devflow.json", "{not json")
        root = Path(self._tmp.name) / "projects"
        sessions = root / extract.folder_names(str(project))[0]
        sessions.mkdir(parents=True)
        write_session(sessions, "case", [record("user", "hi")])
        pad = self.pad("hash", "s1", "scratchpad")
        self.put(pad, "row.py", 'print("row")')
        code, _ = self.run_main("--scripts", "--temp-root", str(self.temp),
                                "--projects-root", str(root), source=str(project))
        self.assertEqual(code, 0)
        text = (self.out / "case.txt").read_text(encoding="utf-8")
        self.assertIn("scratchpad: scripts left out: the devflow config cannot be read (",
                      text.splitlines()[3])
        self.assertNotIn('print("row")', text)
        self.assertEqual(self.script_lines(text), [])

    def test_a_project_config_sets_the_secret_names(self):
        project = Path(self._tmp.name) / "proj"
        self.put(project, ".claude/devflow.json", json.dumps({"guard": {"secret_extensions": ["tok"]}}))
        root = Path(self._tmp.name) / "projects"
        sessions = root / extract.folder_names(str(project))[0]
        sessions.mkdir(parents=True)
        write_session(sessions, "case", [record("user", "hi")])
        pad = self.pad("hash", "s1", "scratchpad")
        script = self.put(pad, "use.sh", "cat ~/a.tok\n")
        code, _ = self.run_main("--scripts", "--temp-root", str(self.temp),
                                "--projects-root", str(root), source=str(project))
        self.assertEqual(code, 0)
        text = (self.out / "case.txt").read_text(encoding="utf-8")
        self.assertEqual(self.script_lines(text), [f"script: {script}  left out: it names a secret (*.tok)"])


class Instructions(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.plugin = base / "plugin"
        self.project = base / "project"
        self.out = base / "out"
        self.project.mkdir()
        market = {"plugins": [{"name": "base", "source": "./"}, {"name": "x", "source": "./plugins/x"},
                              {"name": "remote", "source": {"source": "github", "repo": "a/b"}}]}
        self.put(self.plugin / ".claude-plugin" / "marketplace.json", json.dumps(market))
        for name in ("skills/a/SKILL.md", "skills/a/more.md", "agents/b.md", "references/r.md",
                     "references/ui/core.md", "plugins/x/skills/y/SKILL.md",
                     "plugins/x/skills/y/checks/c.md", "plugins/x/agents/t.md"):
            self.put(self.plugin / name, "abc")
        self.put(self.plugin / "plugins/x/skills/y/vendor/v.md", "abc")
        self.put(self.plugin / "templates/t.md", "abc")
        self.put(self.project / ".claude/skills/s/SKILL.md", "abc")

    def put(self, path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def run_main(self, *extra: str) -> tuple[int, list[str]]:
        buffer = StringIO()
        with redirect_stdout(buffer):
            code = extract.main([str(self.project), "--instructions", str(self.plugin),
                                 "--out", str(self.out), *extra])
        return code, buffer.getvalue().splitlines()

    def listed(self, name: str, state: str, size: int = 3) -> str:
        return f"{(self.plugin / name).resolve()}  {size} bytes  {state}"

    def test_the_inventory_lists_every_skill_agent_and_reference_file(self):
        keys = [key for key, _, _ in extract.instruction_files(self.plugin, self.project)]
        self.assertEqual(keys, [
            "base/agents/b.md",
            "base/references/r.md",
            "base/references/ui/core.md",
            "base/skills/a/SKILL.md",
            "base/skills/a/more.md",
            "project/.claude/skills/s/SKILL.md",
            "x/agents/t.md",
            "x/skills/y/SKILL.md",
            "x/skills/y/checks/c.md",
        ])

    def test_without_a_marketplace_the_plugin_is_one_root(self):
        (self.plugin / ".claude-plugin" / "marketplace.json").unlink()
        self.put(self.plugin / ".claude-plugin" / "plugin.json", json.dumps({"name": "solo"}))
        keys = [key for key, _, _ in extract.instruction_files(self.plugin, self.project)]
        self.assertEqual(keys, ["project/.claude/skills/s/SKILL.md", "solo/agents/b.md",
                                "solo/references/r.md", "solo/references/ui/core.md",
                                "solo/skills/a/SKILL.md", "solo/skills/a/more.md"])

    def test_this_repository_inventory_holds_every_instruction_file(self):
        held = {path.resolve() for _, path, _ in extract.instruction_files(ROOT, ROOT)}
        expected = set()
        for pattern in ("skills/*/*.md", "agents/*.md", "references/**/*.md",
                        "plugins/*/skills/*/SKILL.md", "plugins/*/agents/*.md",
                        "plugins/*/references/**/*.md", ".claude/skills/**/*.md"):
            expected.update(path.resolve() for path in ROOT.glob(pattern))
        self.assertTrue(expected)
        self.assertEqual(sorted(expected - held), [])
        for name in ("skills/add-feature/SKILL.md", "agents/implementer.md", "references/parts.md",
                     "plugins/devflow-ui/skills/review-ui/SKILL.md", ".claude/skills/survey/SKILL.md"):
            self.assertIn((ROOT / name).resolve(), held)
        self.assertFalse([path for path in held if "vendor" in path.relative_to(ROOT).parts])

    def test_a_first_review_lists_every_file_and_writes_the_record(self):
        code, lines = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(len(lines), 11)
        self.assertEqual(lines[0], self.listed("agents/b.md", "new"))
        self.assertIn(f"{(self.project / '.claude/skills/s/SKILL.md').resolve()}  3 bytes  new", lines)
        self.assertEqual(lines[-2], "instructions: first review (no record given): all 9 files to read")
        self.assertEqual(lines[-1], f"record: {self.out / 'session-review.json'}")
        record = json.loads((self.out / "session-review.json").read_text(encoding="utf-8"))
        self.assertEqual(len(record["files"]), 9)

    def test_a_missing_record_counts_as_a_first_review(self):
        missing = Path(self._tmp.name) / "none.json"
        _, lines = self.run_main("--since", str(missing))
        self.assertIn(f"instructions: first review (no record at {missing}): all 9 files to read", lines)

    def test_a_later_review_lists_only_new_and_changed_files(self):
        self.run_main()
        kept = Path(self._tmp.name) / "kept.json"
        kept.write_bytes((self.out / "session-review.json").read_bytes())
        self.put(self.plugin / "agents/b.md", "abcd")
        self.put(self.plugin / "references/n.md", "abcdef")
        code, lines = self.run_main("--since", str(kept))
        self.assertEqual(code, 0)
        self.assertEqual(lines, [
            self.listed("agents/b.md", "changed", 4),
            self.listed("references/n.md", "new", 6),
            f"instructions: 2 of 10 files to read, 8 unchanged since {kept}",
            f"record: {self.out / 'session-review.json'}",
        ])

    def test_an_unreadable_record_lists_every_file(self):
        bad = Path(self._tmp.name) / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        _, lines = self.run_main("--since", str(bad))
        self.assertEqual(len(lines), 11)
        self.assertIn(f"instructions: the record {bad} cannot be read: all 9 files to read", lines)

    def test_an_unchanged_review_lists_nothing(self):
        self.run_main()
        kept = Path(self._tmp.name) / "kept.json"
        kept.write_bytes((self.out / "session-review.json").read_bytes())
        _, lines = self.run_main("--since", str(kept))
        self.assertEqual(lines[0], f"instructions: 0 of 9 files to read, 9 unchanged since {kept}")

    def test_a_missing_plugin_root_exits_one(self):
        buffer = StringIO()
        with redirect_stdout(buffer):
            code = extract.main([str(self.project), "--instructions", str(self.plugin / "none"),
                                 "--out", str(self.out)])
        self.assertEqual(code, 1)
        self.assertIn("no plugin folder at", buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
