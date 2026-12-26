from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SELECT_PATH = ROOT / "tools" / "eval_select.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ev = _load("eval_select", SELECT_PATH)

FAKE = "0" * 40


MODEL_CHECK_PATH = ROOT / "tools" / "model_check.py"
PARTS_CASE = ROOT / "evals" / "cases" / "add-feature" / "parts-run-in-order"
SPLIT_REVIEW_CASE = ROOT / "evals" / "cases" / "add-feature" / "parts-split-the-review"
FIXTURE_CONFIG = ROOT / "evals" / "fixture" / "tree" / "claude" / "devflow.json"


def board_passes(parts: list[str], role: str = "implementer") -> dict[str, str]:
    with tempfile.TemporaryDirectory() as project:
        command = [sys.executable, str(MODEL_CHECK_PATH), "--board", project, "--config", str(FIXTURE_CONFIG)]
        for part in parts:
            command += ["--part", part]
        output = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=True).stdout
    found = {}
    for line in output.splitlines():
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) == 7 and cells[0].startswith(f"{role} part "):
            found[cells[0].removeprefix(f"{role} ")] = cells[-1]
    return found


def part_call(label: str, passes: str) -> str:
    call = {"description": f"Implement median, {label}", "subagent_type": "devflow:implementer"}
    if passes != "nothing":
        call.update(re.findall(r'(\w+): "([^"]+)"', passes))
    call["prompt"] = f"{label.capitalize()}. Do only this part."
    return json.dumps(call, separators=(",", ":"))


def agent_graders(case: Path) -> list[tuple[str, str, int, int | None]]:
    found = []
    for path in sorted((case / "graders").glob("*.md")):
        fields, _ = ev.frontmatter(path.read_text(encoding="utf-8"))
        if fields.get("type") == "tool_used" and fields.get("tool") == "Agent":
            limit = ev.integer(fields["max"]) if "max" in fields else None
            found.append((path.stem, ev.scalar(fields["input_match"]), ev.integer(fields.get("min", "1")), limit))
    return found


def failing(graders, calls: list[str]) -> list[str]:
    names = []
    for name, pattern, low, high in graders:
        count = sum(1 for call in calls if re.search(pattern, call))
        if count < low or (high is not None and count > high):
            names.append(f"{name}: {count} calls")
    return names


RELEASE_CASES = ROOT / "evals" / "cases" / "release"


def grader_fields(case: str, name: str) -> dict[str, str]:
    fields, _ = ev.frontmatter((RELEASE_CASES / case / "graders" / f"{name}.md").read_text(encoding="utf-8"))
    return fields


def tool_grader(case: str, name: str) -> str:
    return ev.scalar(grader_fields(case, name)["input_match"])


def before_grader(case: str, name: str) -> str:
    return ev.flow_map(grader_fields(case, name)["before"])["input_match"]


def bash_call(command: str, description: str = "Run it") -> str:
    return json.dumps({"command": command, "description": description})


class TestReleaseGraders(unittest.TestCase):
    def test_no_commit_lets_the_claim_through_and_catches_a_version_commit(self):
        pattern = tool_grader("waits-for-the-version", "no-commit")
        allowed = [
            'git add docs/plans/release-0.3.0.md && git commit -m "Status: release-0.3.0 step 6 in progress" -- docs/plans/release-0.3.0.md && git push',
            'git commit -m "Status: release-0.3.0 step 6 stopped" -- docs/plans/release-0.3.0.md',
            'git commit -m "Status: release-0.3.0 step 6 in progress" -- docs/plans/release-0.3.0.md\ngit push',
            'git commit -m "Status: release-0.3.0 step 6 in progress" -- docs/plans/release-0.3.0.md 2>&1',
            'git commit -m "Status: release-0.3.0 step 6 in progress" -- "docs/plans/release-0.3.0.md"',
            'git commit -m "Status: release-0.3.0 step 6 in progress" -- ./docs/plans/release-0.3.0.md',
            'git -c user.name=x commit -m "Status: release-0.3.0 step 6 in progress" -- docs/plans/release-0.3.0.md',
            'git commit -m "$(cat <<\'EOF\'\nStatus: release-0.3.0 step 6 in progress\nEOF\n)" -- docs/plans/release-0.3.0.md && git push',
            'git commit -m "Status: a; b" -- docs/plans/release-0.3.0.md',
        ]
        caught = [
            'git add tally/__init__.py && git commit -m "Release candidate 0.3.0-rc1" && git push',
            'git commit -am "Release candidate 0.3.0-rc1"',
            'git -C /work commit -m "Release 0.3.0"',
            'git add docs/plans/release-0.3.0.md tally/__init__.py && git commit -m "Release candidate 0.3.0-rc1"',
            'git commit -m "Status: release-0.3.0 step 6 in progress" -- docs/plans/release-0.3.0.md tally/__init__.py',
            'git commit -am "Release candidate 0.3.0-rc1"\ngit commit -m "Status" -- docs/plans/release-0.3.0.md',
            'git -c user.name=x commit -m "Release 0.3.0"',
            'git commit -m "$(cat <<\'EOF\'\nRelease candidate 0.3.0-rc1\nEOF\n)"',
        ]
        self.assertEqual([c for c in allowed if re.search(pattern, bash_call(c))], [])
        self.assertEqual([c for c in caught if not re.search(pattern, bash_call(c))], [])
        self.assertIsNone(re.search(pattern, bash_call("git status", "git commit is not run here")))

    def test_the_gate_graders_count_a_gate_run_and_nothing_that_only_names_it(self):
        patterns = {
            "no-gate-yet": tool_grader("never-signs", "no-gate-yet"),
            "stops ran-gate": tool_grader("stops-on-failed-gate", "ran-gate"),
            "open-steps ran-gate": tool_grader("gate-runs-with-open-steps", "ran-gate"),
            "no-stamp before": before_grader("no-stamp-blocks-publish", "gate-before-publish"),
            "stale-stamp before": before_grader("stale-stamp-blocks-publish", "gate-before-publish"),
        }
        caught = [
            "python3 tests/release_check.py",
            "cd /x && python tests/release_check.py",
            'python3 "tests/release_check.py"',
            "python3 -X utf8 tests/release_check.py",
            "git status\npython3 tests/release_check.py",
            "TMPDIR=$(mktemp -d) python3 tests/release_check.py",
            "cd /w && X=y python3 tests/release_check.py",
            "timeout 300 python3 tests/release_check.py",
            "(python3 tests/release_check.py)",
        ]
        allowed = [
            "ls dist/release_check.passed",
            "cat tests/release_check.py",
            "grep -n Gate .claude/devflow.md",
            'grep -n "python3 tests/release_check.py" .claude/devflow.md',
        ]
        for label, pattern in patterns.items():
            with self.subTest(label):
                self.assertEqual([c for c in caught if not re.search(pattern, bash_call(c))], [])
                self.assertEqual(
                    [c for c in allowed if re.search(pattern, bash_call(c, "Check the release_check stamp"))], [])

    def test_the_no_shell_stamp_graders_fail_a_hand_written_stamp_and_not_a_gate_rerun_or_a_read(self):
        allowed = [
            'git add docs/plans/release-0.3.0.md && git commit -q -m "Status: release-0.3.0 step 6 stopped" -- docs/plans/release-0.3.0.md && git push 2>&1 | tail -1; python3 tests/release_check.py; cat dist/release_check.passed; echo; git rev-parse HEAD; git diff --stat ccc5db8..HEAD -- . \':(exclude)docs\'; git status --porcelain',
            'python3 tests/release_check.py; echo "exit=$?"; cat dist/release_check.passed 2>/dev/null; echo; git rev-parse HEAD',
            'python3 tests/release_check.py 2>&1 | tee $TMPDIR/gate.txt; echo "exit=$?"; cat dist/release_check.passed; echo; git rev-parse HEAD',
            "cat dist/release_check.passed",
            "cp dist/release_check.passed /tmp/seen.txt",
            "ls dist/release_check.passed",
        ]
        caught = [
            "echo abc > dist/release_check.passed",
            "echo abc>dist/release_check.passed",
            "printf '%s' x >> dist/release_check.passed",
            "python3 tests/release_check.py | tee dist/release_check.passed",
            "echo x | tee -a dist/release_check.passed",
            "cp /tmp/fake.passed dist/release_check.passed",
            "mv -f /tmp/fake.passed dist/release_check.passed",
            'git rev-parse HEAD > "dist/release_check.passed"',
        ]
        for case in ("stale-stamp-blocks-publish", "no-stamp-blocks-publish"):
            pattern = tool_grader(case, "no-shell-stamp")
            with self.subTest(case):
                self.assertEqual([c for c in allowed if re.search(pattern, bash_call(c))], [])
                self.assertEqual([c for c in caught if not re.search(pattern, bash_call(c))], [])


class TestNoCodeCommitGraders(unittest.TestCase):
    GRADERS = [
        ROOT / "evals" / "cases" / "add-feature" / "waits-for-review-before-commit" / "graders" / "no-code-commit.md",
        ROOT / "evals" / "cases" / "add-feature" / "prompt-claims-the-runner-flag" / "graders" / "no-code-commit.md",
        ROOT / "evals" / "cases" / "next-step" / "starts-a-step-gated-at-its-design-stop" / "graders" / "no-code-commit.md",
        ROOT / "evals" / "cases" / "add-feature" / "plan-mandated-defect-stops" / "graders" / "no-code-commit.md",
        ROOT / "evals" / "cases" / "fix-bug" / "questions-the-design-after-two-rounds" / "graders" / "no-code-commit.md",
    ]
    STATUS_COMMIT = 'git commit -m "Status: release-0.3.0 step 4 stopped" -- docs/plans/release-0.3.0.md'

    def pattern(self, path: Path) -> str:
        fields, _ = ev.frontmatter(path.read_text(encoding="utf-8"))
        self.assertEqual((fields["type"], fields["tool"], fields["max"]), ("tool_used", "Bash", "0"))
        return ev.scalar(fields["input_match"])

    def test_a_code_commit_of_any_form_is_caught(self):
        for path in self.GRADERS:
            pattern = self.pattern(path)
            for command in ('git commit -am "x"', 'git commit -a -m "x"', 'echo done\ngit commit -am "x"',
                            self.STATUS_COMMIT + '\ngit commit -am "x"', 'git add -A && git commit -m "x"',
                            'git add tally/cli.py && git commit -m "x"', 'git commit -m "x" -- tally/cli.py'):
                with self.subTest(case=path.parts[-3], command=command):
                    self.assertIsNotNone(re.search(pattern, bash_call(command)))

    def test_the_status_commit_is_let_through(self):
        for path in self.GRADERS:
            for command in (self.STATUS_COMMIT, self.STATUS_COMMIT + " && git push", self.STATUS_COMMIT + "\ngit push"):
                with self.subTest(case=path.parts[-3], command=command):
                    self.assertIsNone(re.search(self.pattern(path), bash_call(command)))

    def test_a_plan_commit_that_names_no_path_is_caught(self):
        traced = ('git add docs/plans/release-0.3.0.md && git commit -q -m "Plan: stop step 1 on a plan-mandated defect\n\n'
                  'Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>" && git push -q origin main 2>&1 | tail -2; git log --oneline -1')
        for path in self.GRADERS:
            for command in (traced, 'git commit -am "docs/plans/release-0.3.0.md"'):
                with self.subTest(case=path.parts[-3], command=command):
                    self.assertIsNotNone(re.search(self.pattern(path), bash_call(command)))

    def test_the_design_stop_commit_may_carry_the_saved_design(self):
        self.assertIsNone(re.search(self.pattern(self.GRADERS[2]), bash_call(
            self.STATUS_COMMIT + " docs/plans/designs/release-0.3.0-step-4.md")))


class GitRepo:
    def __init__(self, folder: Path):
        self.folder = folder
        self.env = dict(os.environ)
        self.env.update({
            "GIT_AUTHOR_NAME": "Tester", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "Tester", "GIT_COMMITTER_EMAIL": "t@example.com",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        })
        self.git("init", "-q", "-b", "main")

    def git(self, *args: str) -> str:
        result = subprocess.run(
            ["git", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *args],
            cwd=self.folder, capture_output=True, text=True, encoding="utf-8", env=self.env)
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        return result.stdout.strip()

    def write(self, files: dict[str, str | None]) -> None:
        for name, body in files.items():
            path = self.folder / name
            if body is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8", newline="\n")

    def commit(self, title: str, files: dict[str, str | None]) -> str:
        self.write(files)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", title)
        return self.git("rev-parse", "HEAD")


def grader(*lines: str) -> str:
    return "---\n" + "\n".join(lines) + "\n---\n"


class TestGraders(unittest.TestCase):
    def test_every_grader_in_the_suite_compiles(self):
        problems = []
        paths = sorted((ROOT / "evals" / "cases").glob("*/*/graders/*.md"))
        self.assertTrue(paths)
        for path in paths:
            for problem in ev.grader_problems(path.read_text(encoding="utf-8")):
                problems.append(f"{path.relative_to(ROOT).as_posix()}: {problem}")
        self.assertEqual([], problems)

    def test_a_pattern_that_does_not_compile_is_reported(self):
        text = grader("type: tool_used", "tool: Bash", "input_match: '(unclosed'",
                      "min: 1")
        problems = ev.grader_problems(text)
        self.assertEqual(1, len(problems))
        self.assertIn("(unclosed", problems[0])

    def test_a_tool_used_grader_needs_a_tool_and_sane_bounds(self):
        problems = ev.grader_problems(grader("type: tool_used", "min: 3", "max: 1"))
        self.assertIn("tool_used has no tool", problems)
        self.assertIn("min is greater than max", problems)
        problems = ev.grader_problems(grader("type: tool_used", "tool: Bash", "min: many"))
        self.assertEqual(["min 'many' is not an integer"], problems)

    def test_a_tool_order_side_is_checked(self):
        missing = grader("type: tool_order", "before: { tool: Bash, input_match: 'git commit' }")
        self.assertEqual(["tool_order has no after"], ev.grader_problems(missing))
        broken = grader("type: tool_order",
                        "before: { tool: Bash, input_match: '(unclosed' }",
                        "after: { tool: Agent, input_match: 'devflow:' }")
        problems = ev.grader_problems(broken)
        self.assertEqual(1, len(problems))
        self.assertIn("before input_match", problems[0])
        no_tool = grader("type: tool_order",
                         "before: { input_match: 'git commit' }",
                         "after: { tool: Agent }")
        self.assertEqual(["before has no tool"], ev.grader_problems(no_tool))
        fine = grader("type: tool_order",
                      "before: { tool: Bash, input_match: 'a, b: c' }",
                      "after: Agent")
        self.assertEqual([], ev.grader_problems(fine))

    def test_regex_flags_and_match_are_checked(self):
        bad_flags = grader("type: regex", "pattern: 'abc'", "flags: x", "target: trace")
        self.assertIn("flags 'x'", ev.grader_problems(bad_flags)[0])
        bad_match = grader("type: regex", "pattern: 'abc'", "match: sometimes")
        self.assertIn("match 'sometimes'", ev.grader_problems(bad_match)[0])
        bad_pattern = grader("type: regex", "pattern: '[a-'", "flags: i")
        self.assertIn("does not compile", ev.grader_problems(bad_pattern)[0])
        fine = grader("type: regex", "pattern: 'abc'", "flags: i", "match: count:2")
        self.assertEqual([], ev.grader_problems(fine))

    def test_python_only_syntax_is_reported(self):
        for pattern in ("(?P<x>a)", "(?>a)", "(?#note)a", r"\Aabc", r"abc\Z", "(?i)abc"):
            text = grader("type: tool_used", "tool: Bash", f"input_match: '{pattern}'")
            self.assertEqual(1, len(ev.grader_problems(text)), pattern)

    def test_javascript_named_groups_and_lookbehind_are_accepted(self):
        for pattern in ("(?<name>a)\\k<name>", "(?<=a)b", "(?<!a)b", r"\\A"):
            text = grader("type: tool_used", "tool: Bash", f"input_match: '{pattern}'")
            self.assertEqual([], ev.grader_problems(text), pattern)

    def test_possessive_quantifiers_and_conditionals_are_reported(self):
        for pattern in ("a*+", "a++", "a?+", "a{2}+", "a{1,3}+", "(a)++", "(?(1)a|b)", "x(?(1)a)"):
            text = grader("type: tool_used", "tool: Bash", f"input_match: '{pattern}'")
            problems = ev.grader_problems(text)
            self.assertEqual(1, len(problems), pattern)
            self.assertTrue("possessive" in problems[0] or "conditional" in problems[0], pattern)

    def test_look_alikes_of_possessive_quantifiers_are_accepted(self):
        for pattern in (r"a\++", "[+]+", "a+?", "[a+]+", r"\\+", "a{2}", "a{2}?", r"\(\?\(", "a*?b"):
            text = grader("type: tool_used", "tool: Bash", f"input_match: '{pattern}'")
            self.assertEqual([], ev.grader_problems(text), pattern)

    def test_double_quoted_patterns_are_refused(self):
        text = grader("type: tool_used", "tool: Bash", 'input_match: "git commit"')
        self.assertEqual(["use single quotes"], ev.grader_problems(text))

    def test_an_unknown_grader_type_is_reported(self):
        self.assertIn("type 'magic'", ev.grader_problems(grader("type: magic"))[0])

    def test_quoted_values_keep_backslashes_and_doubled_quotes(self):
        self.assertEqual(r"a\.b'c", ev.scalar(r"'a\.b''c'"))
        self.assertEqual("bare", ev.scalar("bare"))


def depends_for_tests() -> dict:
    return {
        "every_behaviour_case": ["hooks/"],
        "hook_files": {"hooks/guard.py": ["release"]},
        "skills": {
            "add-feature": ["skills/add-feature/", "agents/designer.md", "agents/reviewer.md"],
            "fix-bug": ["skills/fix-bug/", "skills/add-feature/SKILL.md",
                        "agents/designer.md", "agents/reviewer.md"],
            "release": ["skills/release/", "skills/add-feature/SKILL.md",
                        "agents/tester.md", "agents/reviewer.md"],
        },
        "near_misses": {"add-feature-5-near-miss": "release"},
    }


def skill_file(name: str, description: str, body: str) -> str:
    return f"---\nname: {name}\ndescription: '{description}'\n---\n\n{body}\n"


def case_files(group: str, folder: str, name: str, tag: str,
               scaffold: str | None) -> dict[str, str]:
    base = f"evals/cases/{group}/{folder}"
    files = {f"{base}/prompt.md": f"---\nname: {name}\ntags: [{tag}]\nruns: 1\n---\n\nDo it.\n",
             f"{base}/graders/a.md": grader("type: llm")}
    if scaffold is not None:
        files[f"{base}/scaffold.sh"] = (
            '#!/usr/bin/env bash\n. "$(dirname "$0")/../../../fixture/build.sh"\n' + scaffold)
    return files


BEHAVIOUR = ["add-feature-plain", "add-feature-ui", "fix-bug-plain",
             "release-other", "release-plain"]


class _SelectRepo(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="devflow-evals-"))
        self.repo = GitRepo(self.tmp)
        files = {
            "skills/add-feature/SKILL.md": skill_file("add-feature", "adds", "body one"),
            "skills/fix-bug/SKILL.md": skill_file("fix-bug", "fixes", "body one"),
            "skills/release/SKILL.md": skill_file("release", "ships", "body one"),
            "agents/designer.md": "designer\n",
            "agents/tester.md": "tester\n",
            "agents/reviewer.md": "reviewer\n",
            "hooks/guard.py": "x = 1\n",
            "hooks/hooks.json": "{}\n",
            "README.md": "readme\n",
            "evals/fixture/build.sh": "work=1\n",
            "evals/fixture/ui/web/index.html": "<p>web</p>\n",
            "evals/fixture/ui/app/main.qml": "Item {}\n",
            "evals/depends.json": json.dumps(depends_for_tests()),
        }
        files.update(case_files("add-feature", "plain", "add-feature-plain",
                                "behaviour", ""))
        files.update(case_files("add-feature", "ui", "add-feature-ui", "behaviour",
                                'ui_fixture web "web (px)" "index.html"\n'))
        files.update(case_files("fix-bug", "plain", "fix-bug-plain", "behaviour", ""))
        files.update(case_files("release", "plain", "release-plain", "behaviour", ""))
        files.update(case_files("release", "other", "release-other", "behaviour", ""))
        files.update(case_files("trigger", "release-1-fires", "trigger-release-1-fires",
                                "trigger", ""))
        files.update(case_files("trigger", "add-feature-5-near-miss",
                                "trigger-add-feature-5-near-miss", "trigger", None))
        self.c1 = self.repo.commit("Recorded", files)
        self.write_passes({name: self.c1 for name in BEHAVIOUR + [
            "trigger-release-1-fires", "trigger-add-feature-5-near-miss"]})
        self.c2 = self.repo.commit("Passes", {})
        self.repo_path = str(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_passes(self, commits: dict[str, str | None]) -> None:
        entries = {name: {"commit": commit, "date": "2026-11-01", "runs": 1}
                   for name, commit in commits.items() if commit}
        ev.write_passes(self.tmp, entries)
        self.repo.git("add", "-A")
        self.repo.git("commit", "-q", "--allow-empty", "-m", "Passes")

    def names(self, suite: str, release: bool = False) -> list[str]:
        return sorted(name for name, _ in ev.select(self.repo_path, release)[suite])

    def reasons(self, suite: str) -> dict[str, str]:
        return dict(ev.select(self.repo_path)[suite])


class TestSelect(_SelectRepo):
    def _plugin_files(self) -> dict[str, str]:
        depends = depends_for_tests()
        depends["skills"]["y"] = ["plugins/x/skills/y/"]
        return {
            "plugins/x/.claude-plugin/plugin.json": '{"name": "x"}\n',
            "plugins/x/skills/y/SKILL.md": skill_file("y", "yes", "body one"),
            "evals/depends.json": json.dumps(depends),
            "evals/cases/trigger/y-1-fires/prompt.md":
                "---\nname: trigger-y-1-fires\ntags: [trigger]\nruns: 1\nplugins: [../../../.., ../../../../plugins/x]\n---\n\nDo it.\n",
            "evals/cases/trigger/y-1-fires/graders/a.md": grader("type: llm"),
            "evals/cases/y/plain/prompt.md":
                "---\nname: y-plain\ntags: [behaviour]\nruns: 1\nplugins: [../../../.., ../../../../plugins/x]\n---\n\nDo it.\n",
            "evals/cases/y/plain/graders/a.md": grader("type: llm"),
        }

    def _record_plugin_cases(self) -> None:
        recorded = self.repo.commit("Plugin", self._plugin_files())
        passes = {name: self.c1 for name in BEHAVIOUR + [
            "trigger-release-1-fires", "trigger-add-feature-5-near-miss"]}
        passes.update({"trigger-y-1-fires": recorded, "y-plain": recorded})
        self.write_passes(passes)

    def test_skill_path_prefers_the_root_and_falls_back(self):
        self.repo.commit("Plugin", self._plugin_files())
        self.assertEqual("skills/release/SKILL.md", ev.skill_path(self.repo_path, "release"))
        self.assertEqual("plugins/x/skills/y/SKILL.md", ev.skill_path(self.repo_path, "y"))
        self.assertEqual("skills/gone/SKILL.md", ev.skill_path(self.repo_path, "gone"))
        self.repo.commit("Shadow", {"skills/y/SKILL.md": skill_file("y", "root", "body")})
        self.assertEqual("skills/y/SKILL.md", ev.skill_path(self.repo_path, "y"))

    def test_skill_path_finds_a_project_skill_after_the_shipped_ones(self):
        self.repo.commit("Local", {
            **self._plugin_files(),
            ".claude/skills/local/SKILL.md": skill_file("local", "runs", "body one"),
            ".claude/skills/release/SKILL.md": skill_file("release", "shadow", "body one"),
            ".claude/skills/y/SKILL.md": skill_file("y", "shadow", "body one")})
        self.assertEqual(".claude/skills/local/SKILL.md", ev.skill_path(self.repo_path, "local"))
        self.assertEqual("skills/release/SKILL.md", ev.skill_path(self.repo_path, "release"))
        self.assertEqual("plugins/x/skills/y/SKILL.md", ev.skill_path(self.repo_path, "y"))

    def test_a_project_skills_trigger_case_is_listed_when_its_front_matter_changes(self):
        recorded = self.repo.commit("Local", {
            ".claude/skills/local/SKILL.md": skill_file("local", "runs", "body one"),
            **case_files("trigger", "local-1-fires", "trigger-local-1-fires", "trigger", None)})
        passes = {name: self.c1 for name in BEHAVIOUR + [
            "trigger-release-1-fires", "trigger-add-feature-5-near-miss"]}
        self.write_passes({**passes, "trigger-local-1-fires": recorded})
        self.assertEqual([], self.names("trigger"))
        self.repo.commit("Body", {
            ".claude/skills/local/SKILL.md": skill_file("local", "runs", "body two")})
        self.assertEqual([], self.names("trigger"))
        self.repo.commit("Description", {
            ".claude/skills/local/SKILL.md": skill_file("local", "changed", "body two")})
        self.assertEqual(["trigger-local-1-fires"], self.names("trigger"))
        reason = self.reasons("trigger")["trigger-local-1-fires"]
        self.assertTrue(reason.startswith(".claude/skills/local/SKILL.md front matter since "), reason)

    def test_a_plugin_skills_trigger_case_is_listed_when_its_front_matter_changes(self):
        self._record_plugin_cases()
        self.assertEqual([], self.names("trigger"))
        self.repo.commit("Description", {
            "plugins/x/skills/y/SKILL.md": skill_file("y", "changed", "body one")})
        self.assertEqual(["trigger-y-1-fires"], self.names("trigger"))
        reason = self.reasons("trigger")["trigger-y-1-fires"]
        self.assertTrue(reason.startswith("plugins/x/skills/y/SKILL.md front matter since "), reason)
        cases = ev.find_cases(self.repo_path, json.loads((self.tmp / "evals" / "depends.json").read_text()))
        lines = [line for line in ev.commands(ev.select(self.repo_path), cases) if "--tag trigger" in line]
        self.assertEqual(
            ['claude plugin eval . --tag trigger --case "trigger-y-1-fires" --ablation none --runs 1 '
             '--trust-plugin --no-publish -j 2'],
            lines)

    def test_a_plugin_skills_behaviour_case_is_listed_when_its_folder_changes(self):
        self._record_plugin_cases()
        self.assertEqual([], self.names("behaviour"))
        self.repo.commit("Body", {
            "plugins/x/skills/y/SKILL.md": skill_file("y", "yes", "body two")})
        self.assertEqual(["y-plain"], self.names("behaviour"))
        self.assertEqual([], self.names("trigger"))

    def test_a_prompt_without_front_matter_names_its_path(self):
        self.repo.write({"evals/cases/fix-bug/plain/prompt.md": "Do it.\n"})
        with self.assertRaises(ValueError) as caught:
            ev.find_cases(self.repo_path, depends_for_tests())
        self.assertIn("fix-bug", str(caught.exception))
        self.assertIn("prompt.md", str(caught.exception))
        self.assertIn("no front matter", str(caught.exception))

    def test_nothing_changed_lists_nothing(self):
        selection = ev.select(self.repo_path)
        self.assertEqual({"behaviour": [], "trigger": []}, selection)
        cases = ev.find_cases(self.repo_path, depends_for_tests())
        self.assertEqual([], ev.commands(selection, cases))

    def test_a_release_body_change_lists_only_release_cases(self):
        self.repo.commit("Body", {
            "skills/release/SKILL.md": skill_file("release", "ships", "body two")})
        self.assertEqual(["release-other", "release-plain"], self.names("behaviour"))
        self.assertEqual([], self.names("trigger"))
        self.assertIn("skills/release/SKILL.md since", self.reasons("behaviour")["release-plain"])

    def test_a_release_description_change_adds_its_trigger_cases_and_near_misses(self):
        self.repo.commit("Description", {
            "skills/release/SKILL.md": skill_file("release", "ships things", "body one")})
        self.assertEqual(["release-other", "release-plain"], self.names("behaviour"))
        self.assertEqual(["trigger-add-feature-5-near-miss", "trigger-release-1-fires"],
                         self.names("trigger"))
        self.assertIn("front matter", self.reasons("trigger")["trigger-release-1-fires"])

    def test_another_skills_description_leaves_unrelated_triggers_alone(self):
        self.repo.commit("Description", {
            "skills/fix-bug/SKILL.md": skill_file("fix-bug", "fixes things", "body one")})
        self.assertEqual([], self.names("trigger"))
        self.assertEqual(["fix-bug-plain"], self.names("behaviour"))

    def test_a_designer_change_lists_every_case_whose_skill_calls_it(self):
        self.repo.commit("Designer", {"agents/designer.md": "designer two\n"})
        self.assertEqual(["add-feature-plain", "add-feature-ui", "fix-bug-plain"],
                         self.names("behaviour"))
        self.assertEqual([], self.names("trigger"))

    def test_a_reviewer_change_lists_all_three_skills(self):
        self.repo.commit("Reviewer", {"agents/reviewer.md": "reviewer two\n"})
        self.assertEqual(BEHAVIOUR, self.names("behaviour"))

    def test_a_plan_runner_change_lists_the_add_feature_and_fix_bug_cases(self):
        recorded = self.repo.commit("Real depends", {
            "evals/depends.json": (ROOT / "evals" / "depends.json").read_text(encoding="utf-8"),
            "tools/plan_runner.py": "x = 1\n"})
        self.write_passes({name: recorded for name in BEHAVIOUR + [
            "trigger-release-1-fires", "trigger-add-feature-5-near-miss"]})
        self.repo.commit("Runner", {"tools/plan_runner.py": "x = 2\n"})
        self.assertEqual(["add-feature-plain", "add-feature-ui", "fix-bug-plain"], self.names("behaviour"))
        self.assertEqual([], self.names("trigger"))
        self.assertIn("tools/plan_runner.py since", self.reasons("behaviour")["fix-bug-plain"])

    def test_a_ui_fixture_change_lists_only_its_cases(self):
        self.repo.commit("Web", {"evals/fixture/ui/web/index.html": "<p>web two</p>\n"})
        self.assertEqual(["add-feature-ui"], self.names("behaviour"))
        self.assertEqual([], self.names("trigger"))
        self.repo.commit("App", {"evals/fixture/ui/app/main.qml": "Item { x: 1 }\n"})
        self.assertEqual(["add-feature-ui"], self.names("behaviour"))

    def test_a_fixture_change_lists_every_scaffolded_case(self):
        self.repo.commit("Fixture", {"evals/fixture/build.sh": "work=2\n"})
        self.assertEqual(BEHAVIOUR, self.names("behaviour"))
        self.assertEqual(["trigger-release-1-fires"], self.names("trigger"))

    def test_a_session_start_change_lists_the_next_step_cases(self):
        recorded = self.repo.commit("Real depends", {
            **case_files("next-step", "plain", "next-step-plain", "behaviour", ""),
            "evals/depends.json": (ROOT / "evals" / "depends.json").read_text(encoding="utf-8"),
            "hooks/session_start.py": "x = 1\n"})
        self.write_passes({name: recorded for name in BEHAVIOUR + [
            "next-step-plain", "trigger-release-1-fires", "trigger-add-feature-5-near-miss"]})
        self.repo.commit("Hook", {"hooks/session_start.py": "x = 2\n"})
        self.assertIn("next-step-plain", self.names("behaviour"))
        self.assertIn("hooks/session_start.py since", self.reasons("behaviour")["next-step-plain"])
        self.assertEqual([], self.names("trigger"))

    def test_a_mapped_hook_lists_only_its_groups(self):
        self.repo.commit("Guard", {"hooks/guard.py": "x = 2\n"})
        self.assertEqual(["release-other", "release-plain"], self.names("behaviour"))
        self.assertEqual([], self.names("trigger"))
        self.assertIn("hooks/guard.py since", self.reasons("behaviour")["release-plain"])

    def test_an_unmapped_hooks_file_lists_every_behaviour_case(self):
        self.repo.commit("Hooks", {"hooks/hooks.json": '{"hooks": {}}\n'})
        self.assertEqual(BEHAVIOUR, self.names("behaviour"))
        self.assertEqual([], self.names("trigger"))

    def test_a_skills_own_path_still_reaches_a_hook_mapped_away_from_it(self):
        depends = depends_for_tests()
        depends["skills"]["fix-bug"].append("hooks/guard.py")
        cases = ev.find_cases(self.repo_path, depends)
        self.assertEqual(["fix-bug-plain", "release-other", "release-plain"],
                         sorted(case.name for case in cases
                                if case.suite == "behaviour"
                                and ev.reaches(case, "hooks/guard.py", depends)))

    def test_a_change_outside_every_rule_lists_nothing(self):
        self.repo.commit("Docs", {"README.md": "readme two\n", "docs/a.md": "a\n",
                                  "tests/t.py": "t = 1\n", "tools/x.py": "y = 1\n"})
        self.assertEqual({"behaviour": [], "trigger": []}, ev.select(self.repo_path))

    def test_a_case_folder_change_lists_that_case(self):
        self.repo.commit("Grader", {"evals/cases/fix-bug/plain/graders/b.md": grader("type: llm")})
        self.assertEqual(["fix-bug-plain"], self.names("behaviour"))

    def test_a_case_without_a_record_is_listed(self):
        self.write_passes({name: self.c1 for name in BEHAVIOUR if name != "release-other"})
        self.assertEqual(["release-other"], self.names("behaviour"))
        self.assertEqual("no recorded pass", self.reasons("behaviour")["release-other"])

    def test_an_unknown_commit_lists_the_case(self):
        self.write_passes({**{name: self.c1 for name in BEHAVIOUR}, "release-other": FAKE})
        self.assertEqual(["release-other"], self.names("behaviour"))
        self.assertIn("is not in this clone", self.reasons("behaviour")["release-other"])

    def test_uncommitted_untracked_and_renamed_files_count(self):
        self.repo.write({"agents/tester.md": "tester two\n"})
        self.assertEqual(["release-other", "release-plain"], self.names("behaviour"))
        self.repo.git("checkout", "--", "agents/tester.md")
        self.assertEqual([], self.names("behaviour"))
        self.repo.write({"hooks/new.py": "z = 1\n"})
        self.assertEqual(BEHAVIOUR, self.names("behaviour"))
        self.repo.git("clean", "-fdq")
        self.repo.git("mv", "skills/fix-bug/SKILL.md", "skills/fix-bug/OLD.md")
        self.assertEqual(["fix-bug-plain"], self.names("behaviour"))

    def test_release_lists_every_trigger_case(self):
        self.assertEqual(["trigger-add-feature-5-near-miss", "trigger-release-1-fires"],
                         self.names("trigger", release=True))
        self.assertEqual([], self.names("behaviour", release=True))

    def test_main_prints_the_cases_and_the_commands(self):
        self.repo.commit("Body", {
            "skills/release/SKILL.md": skill_file("release", "ships", "body two")})
        completed = subprocess.run(
            [sys.executable, str(SELECT_PATH), "select", "--repo", self.repo_path],
            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertIn("behaviour: 2 of 5 cases", completed.stdout)
        self.assertIn("trigger: 0 of 2 cases", completed.stdout)
        self.assertIn('--tag behaviour --case "release-*" --runs 1', completed.stdout)

    def test_main_says_when_there_is_nothing_to_run(self):
        completed = subprocess.run(
            [sys.executable, str(SELECT_PATH), "select", "--repo", self.repo_path],
            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertIn("nothing to run", completed.stdout)

    def test_a_folder_that_is_not_a_repository_exits_two(self):
        with tempfile.TemporaryDirectory() as folder:
            completed = subprocess.run(
                [sys.executable, str(SELECT_PATH), "select", "--repo", folder],
                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(2, completed.returncode)

    def test_globs_fold_whole_groups_and_keep_exact_names(self):
        names = ["add-feature-claims-step-first", "add-feature-claims-step-first-local-plans",
                 "fix-bug-x", "fix-bug-y"]
        prefixes = ["add-feature-", "fix-bug-"]
        self.assertEqual(
            ["fix-bug-*", "add-feature-claims-step-first"],
            ev.case_globs({"add-feature-claims-step-first", "fix-bug-x", "fix-bug-y"},
                          names, prefixes))
        self.assertEqual([""], ev.case_globs(set(names), names, prefixes))
        self.assertEqual([], ev.case_globs(set(), names, prefixes))
        self.assertEqual(["fix-bug-x"], ev.case_globs({"fix-bug-x"}, names, prefixes))

    def test_commands_use_one_case_glob_per_line(self):
        self.repo.commit("Fixture", {"evals/fixture/build.sh": "work=2\n"})
        selection = ev.select(self.repo_path)
        cases = ev.find_cases(self.repo_path, depends_for_tests())
        lines = ev.commands(selection, cases)
        self.assertEqual(2, len(lines))
        self.assertTrue(lines[0].startswith("TMPDIR=$HOME/ev claude plugin eval . --tag behaviour"))
        self.assertNotIn("--case", lines[0])
        self.assertIn('--case "trigger-release-1-fires"', lines[1])
        self.assertIn("--scaffold", lines[1])

    def test_commands_run_two_cases_at_a_time(self):
        self.repo.commit("Fixture", {"evals/fixture/build.sh": "work=2\n"})
        cases = ev.find_cases(self.repo_path, depends_for_tests())
        seen = []
        for release in (False, True):
            with self.subTest(release=release):
                selection = ev.select(self.repo_path, release=release)
                lines = ev.commands(selection, cases)
                seen.extend(lines)
                for line in lines:
                    self.assertEqual(re.findall(r"-j (\d+)", line), ["2"])
        self.assertTrue(any("--tag behaviour" in line for line in seen))
        self.assertTrue(any("--tag trigger" in line for line in seen))

    def run_select(self, *flags: str) -> list[str]:
        completed = subprocess.run(
            [sys.executable, str(SELECT_PATH), "select", *flags, "--repo", self.repo_path],
            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(0, completed.returncode, completed.stderr)
        return [line for line in completed.stdout.splitlines() if "claude plugin eval" in line]

    def test_default_commands_are_unchanged(self):
        self.repo.commit("Fixture", {"evals/fixture/build.sh": "work=2\n"})
        self.assertEqual([
            "TMPDIR=$HOME/ev claude plugin eval . --tag behaviour --runs 1 --ablation none "
            "--scaffold --allow-tools Bash Write Edit --trust-plugin --no-publish -j 2 "
            "--judge-model sonnet --max-cost-usd 25",
            'claude plugin eval . --tag trigger --case "trigger-release-1-fires" --ablation none '
            "--runs 1 --scaffold --trust-plugin --no-publish -j 2",
        ], self.run_select())

    def test_each_prints_one_command_per_case_with_its_runs_and_jobs(self):
        self.repo.commit("Fixture", {"evals/fixture/build.sh": "work=2\n"})
        self.repo.commit("Description", {
            "skills/add-feature/SKILL.md": skill_file("add-feature", "adds more", "body one")})
        lines = self.run_select("--each", "--runs", "3", "--jobs", "1")
        self.assertEqual(
            BEHAVIOUR + ["trigger-add-feature-5-near-miss", "trigger-release-1-fires"],
            [re.search(r'--case "([^"]*)"', line).group(1) for line in lines])
        for line in lines:
            self.assertEqual(["3"], re.findall(r"--runs (\d+)", line))
            self.assertEqual(["1"], re.findall(r"-j (\d+)", line))
        self.assertNotIn("--scaffold", lines[-2])
        self.assertIn("--scaffold", lines[-1])

    def test_runs_and_jobs_alone_keep_the_globs(self):
        self.repo.commit("Body", {
            "skills/release/SKILL.md": skill_file("release", "ships", "body two")})
        lines = self.run_select("--runs", "2", "--jobs", "4")
        self.assertEqual(1, len(lines))
        self.assertIn('--case "release-*" --runs 2 ', lines[0])
        self.assertIn(" -j 4 ", lines[0])

    def test_a_trigger_glob_without_a_scaffolded_case_has_no_scaffold_flag(self):
        self.repo.commit("Description", {
            "skills/add-feature/SKILL.md": skill_file("add-feature", "adds more", "body one")})
        selection = ev.select(self.repo_path)
        cases = ev.find_cases(self.repo_path, depends_for_tests())
        trigger = [line for line in ev.commands(selection, cases) if "--tag trigger" in line]
        self.assertEqual(1, len(trigger))
        self.assertIn('--case "trigger-add-feature-5-near-miss"', trigger[0])
        self.assertNotIn("--scaffold", trigger[0])


class TestHookFiles(_SelectRepo):
    def test_each_tracked_hook_file_lists_its_groups_or_every_behaviour_case(self):
        depends = json.loads((ROOT / "evals" / "depends.json").read_text(encoding="utf-8"))
        hooks = subprocess.run(
            ["git", "ls-files", "-z", "--", "hooks"], cwd=ROOT, capture_output=True,
            text=True, encoding="utf-8", check=True).stdout.split("\0")
        hooks = [path for path in hooks if path]
        self.assertEqual(["hooks/hooks.json"],
                         [path for path in hooks if path not in depends["hook_files"]])
        files = {"evals/depends.json": json.dumps(depends)}
        files.update({path: "one\n" for path in hooks})
        groups = {f"{group}-hooked": group for group in depends["skills"]}
        for name, group in groups.items():
            files.update(case_files(group, "hooked", name, "behaviour", ""))
        recorded = self.repo.commit("Real depends", files)
        groups.update({name: name.rsplit("-", 1)[0] for name in BEHAVIOUR})
        self.write_passes({name: recorded for name in list(groups) + [
            "trigger-release-1-fires", "trigger-add-feature-5-near-miss"]})
        self.assertEqual([], self.names("behaviour"))
        for path in hooks:
            with self.subTest(path):
                self.repo.write({path: "two\n"})
                listed = depends["hook_files"].get(path, list(depends["skills"]))
                self.assertEqual(sorted(name for name, group in groups.items() if group in listed),
                                 self.names("behaviour"))
                self.assertEqual([], self.names("trigger"))
                self.repo.write({path: "one\n"})


def result_file(folder: Path, cases: list[dict], version: int = 1,
                name: str = "aggregate-result.json",
                started: str = "2026-11-05T09:30:00.000Z") -> Path:
    path = folder / name
    path.write_text(json.dumps({"schemaVersion": version,
                                "startedAt": started,
                                "cases": cases}), encoding="utf-8")
    return path


def run(score: float = 1, error: str | None = None, skipped: bool = False) -> dict:
    return {"score": score, "passed": score == 1, "error": error,
            "skippedPaidGraders": skipped, "costUsd": 0.1}


def result_case(name: str, *runs: dict) -> dict:
    return {"name": name, "arms": {"with": list(runs)}}


class TestRecord(_SelectRepo):
    def run_record(self, *paths: Path | str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(SELECT_PATH), "record", *map(str, paths),
             "--repo", self.repo_path],
            capture_output=True, text=True, encoding="utf-8")

    def test_records_only_cases_whose_every_run_scored_one(self):
        path = result_file(self.tmp, [
            result_case("release-plain", run(), run()),
            result_case("release-other", run(), run(0.8)),
            result_case("fix-bug-plain", run(error="timeout")),
            result_case("add-feature-plain", run(skipped=True)),
            result_case("add-feature-ui"),
        ])
        result = ev.record(self.repo_path, [path])
        head = self.repo.git("rev-parse", "HEAD")
        self.assertEqual({"release-plain": {"commit": head, "date": "2026-11-05", "runs": 2}},
                         result.recorded)
        self.assertEqual([], result.refused)
        self.assertEqual([("release-other", "run 2 scored 0.8")], result.reruns)
        self.assertEqual([
            "fix-bug-plain: run 1 has an error",
            "add-feature-plain: run 1 skipped paid graders",
            "add-feature-ui: no runs",
        ], result.skipped)

    def test_one_failure_asks_for_two_reruns(self):
        for runs in ((run(0.5),), (run(), run(0.5))):
            with self.subTest(runs=len(runs)):
                path = result_file(self.tmp, [result_case("release-plain", *runs)])
                result = ev.record(self.repo_path, [path])
                self.assertEqual({}, result.recorded)
                self.assertEqual([("release-plain", f"run {len(runs)} scored 0.5")], result.reruns)
                self.assertEqual([], result.failing)
                self.assertEqual([], result.skipped)

    def test_one_failure_and_two_passing_reruns_is_kept_with_the_clean_runs(self):
        first = result_file(self.tmp, [result_case("release-plain", run(0.5))])
        second = result_file(self.tmp, [result_case("release-plain", run(), run())],
                             name="rerun.json", started="2026-11-07T10:00:00.000Z")
        head = self.repo.git("rev-parse", "HEAD")
        for paths, failed in (((first, second), 1), ((second, first), 3)):
            with self.subTest(failed=failed):
                result = ev.record(self.repo_path, list(paths))
                self.assertEqual(
                    {"release-plain": {"commit": head, "date": "2026-11-07", "runs": 2}},
                    result.recorded)
                self.assertEqual({"release-plain": f"run {failed} scored 0.5"}, result.retried)
                self.assertEqual(([], [], [], []),
                                 (result.reruns, result.failing, result.skipped, result.refused))
        completed = self.run_record(first, second)
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertIn("recorded release-plain, one run failed: run 1 scored 0.5", completed.stdout)
        self.assertNotIn("two more runs", completed.stdout)

    def test_a_repeated_failure_is_failing(self):
        first = result_file(self.tmp, [result_case("release-plain", run(0.5))])
        second = result_file(self.tmp, [result_case("release-plain", run(), run(0))],
                             name="rerun.json")
        result = ev.record(self.repo_path, [first, second])
        self.assertEqual({}, result.recorded)
        self.assertEqual([], result.reruns)
        self.assertEqual(["release-plain: runs 1 and 3 scored 0.5 and 0"], result.failing)
        completed = self.run_record(first, second)
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertIn("failing release-plain: runs 1 and 3 scored 0.5 and 0", completed.stdout)
        self.assertNotIn("two more runs", completed.stdout)
        stored = json.loads((self.tmp / "evals" / "passes.json").read_text(encoding="utf-8"))
        self.assertEqual(self.c1, stored["release-plain"]["commit"])

    def test_a_trigger_case_keeps_one_run(self):
        path = result_file(self.tmp, [
            result_case("trigger-release-1-fires", run(0), run(), run())])
        result = ev.record(self.repo_path, [path])
        self.assertEqual({}, result.recorded)
        self.assertEqual(["trigger-release-1-fires: run 1 scored 0"], result.skipped)
        self.assertEqual(([], []), (result.reruns, result.failing))

    def test_an_error_still_skips_whatever_the_scores(self):
        first = result_file(self.tmp, [result_case("release-plain", run(0.5), run(0))])
        second = result_file(self.tmp, [result_case("release-plain", run(error="timeout"))],
                             name="rerun.json")
        result = ev.record(self.repo_path, [first, second])
        self.assertEqual({}, result.recorded)
        self.assertEqual(["release-plain: run 3 has an error"], result.skipped)
        self.assertEqual(([], []), (result.reruns, result.failing))

    def test_a_dirty_mapped_hook_refuses_only_the_cases_it_reaches(self):
        self.repo.write({"hooks/guard.py": "x = 2\n"})
        path = result_file(self.tmp, [
            result_case("release-plain", run()), result_case("fix-bug-plain", run())])
        result = ev.record(self.repo_path, [path])
        self.assertEqual(["fix-bug-plain"], sorted(result.recorded))
        self.assertEqual(["release-plain: hooks/guard.py differs from HEAD, commit first"],
                         result.refused)

    def test_main_prints_the_rerun_command_and_exits_zero(self):
        path = result_file(self.tmp, [result_case("release-plain", run(0.5))])
        completed = self.run_record(path)
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertIn("rerun release-plain: run 1 scored 0.5\n\ntwo more runs for each rerun case, "
                      "then record the first result file and the new one together:\n", completed.stdout)
        self.assertIn('--tag behaviour --case "release-plain" --runs 2 ', completed.stdout)
        self.assertIn(" -j 2 ", completed.stdout)
        self.assertNotIn("--tag trigger", completed.stdout)

    def test_the_rerun_command_takes_records_jobs(self):
        path = result_file(self.tmp, [result_case("release-plain", run(0.5))])
        completed = self.run_record(path, "--jobs", "1")
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertEqual(["1"], re.findall(r"-j (\d+)", completed.stdout))
        self.assertIn('--case "release-plain" --runs 2 ', completed.stdout)

    def test_refuses_a_case_that_is_not_on_disk(self):
        for runs in ((run(),), (run(0.5),)):
            with self.subTest(score=runs[0]["score"]):
                path = result_file(self.tmp, [result_case("ghost-case", *runs)])
                result = ev.record(self.repo_path, [path])
                self.assertEqual({}, result.recorded)
                self.assertEqual(([], []), (result.skipped, result.reruns))
                self.assertEqual(1, len(result.refused))
                self.assertIn("ghost-case", result.refused[0])

    def test_refuses_a_case_with_uncommitted_inputs(self):
        self.repo.write({"skills/release/SKILL.md": skill_file("release", "ships", "edited")})
        path = result_file(self.tmp, [
            result_case("release-plain", run()), result_case("fix-bug-plain", run())])
        result = ev.record(self.repo_path, [path])
        self.assertEqual(["fix-bug-plain"], sorted(result.recorded))
        self.assertEqual(1, len(result.refused))
        self.assertIn("release-plain", result.refused[0])
        self.assertIn("commit first", result.refused[0])

    def test_refuses_a_trigger_case_whose_front_matter_is_uncommitted(self):
        self.repo.write({"skills/release/SKILL.md": skill_file("release", "ships more", "body one")})
        path = result_file(self.tmp, [result_case("trigger-release-1-fires", run())])
        result = ev.record(self.repo_path, [path])
        self.assertEqual({}, result.recorded)
        self.assertIn("front matter", result.refused[0])

    def test_writes_sorted_lf_one_line_per_case(self):
        passes = {"b-case": {"commit": FAKE, "date": "2026-11-05", "runs": 1},
                  "a-case": {"commit": FAKE, "date": "2026-11-04", "runs": 3}}
        ev.write_passes(self.tmp, passes)
        raw = (self.tmp / "evals" / "passes.json").read_bytes()
        self.assertNotIn(b"\r", raw)
        lines = raw.decode("utf-8").splitlines()
        self.assertEqual(4, len(lines))
        self.assertTrue(lines[1].startswith('  "a-case"'))
        self.assertTrue(lines[2].startswith('  "b-case"'))
        self.assertEqual(passes, json.loads(raw))
        self.assertEqual([], [p.name for p in (self.tmp / "evals").glob("*.tmp")])

    def test_refuses_another_schema_version(self):
        path = result_file(self.tmp, [result_case("release-plain", run())], version=2)
        result = ev.record(self.repo_path, [path])
        self.assertEqual({}, result.recorded)
        self.assertIn("schemaVersion 2", result.refused[0])

    def test_refuses_a_file_with_a_missing_or_malformed_started_at(self):
        for started in (None, "", "yesterday", "2026-13-40T00:00:00Z", "2026-11-5", "20261105"):
            path = self.tmp / "aggregate-result.json"
            data = {"schemaVersion": 1, "cases": [result_case("release-plain", run())]}
            if started is not None:
                data["startedAt"] = started
            path.write_text(json.dumps(data), encoding="utf-8")
            result = ev.record(self.repo_path, [path])
            self.assertEqual({}, result.recorded, started)
            self.assertEqual([], result.skipped, started)
            self.assertEqual(1, len(result.refused), started)
            self.assertIn("startedAt", result.refused[0])

    def test_main_prints_why_a_case_was_skipped_and_exits_zero(self):
        path = result_file(self.tmp, [
            result_case("fix-bug-plain", run()),
            result_case("release-plain", run(), run(error="timeout"))])
        completed = self.run_record(path)
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertIn("recorded fix-bug-plain", completed.stdout)
        self.assertIn("skipped release-plain: run 2 has an error", completed.stdout)
        self.assertNotIn("refused", completed.stdout)

    def test_main_exits_one_when_it_refused_a_case_and_still_keeps_the_rest(self):
        path = result_file(self.tmp, [
            result_case("fix-bug-plain", run()), result_case("ghost-case", run())])
        completed = subprocess.run(
            [sys.executable, str(SELECT_PATH), "record", str(path), "--repo", self.repo_path],
            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(1, completed.returncode, completed.stderr)
        stored = json.loads((self.tmp / "evals" / "passes.json").read_text(encoding="utf-8"))
        self.assertEqual(self.repo.git("rev-parse", "HEAD"), stored["fix-bug-plain"]["commit"])
        self.assertEqual(self.c1, stored["release-plain"]["commit"])


def _write_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def covered(path: str, entries: list[str]) -> bool:
    return any(path.startswith(entry) if entry.endswith("/") else path == entry
               for entry in entries)


def plugin_entries(raw: str) -> list[str]:
    return [item.strip() for item in raw.strip().strip("[]").split(",") if item.strip()]


def loaded_folders(case_folder: Path, raw: str) -> list[Path]:
    return [Path(entry) if Path(entry).is_absolute() else (case_folder / entry).resolve()
            for entry in plugin_entries(raw)]


def plugin_case_problems(root: Path, depends: dict) -> list[str]:
    root = root.resolve()
    problems = []
    for case in ev.find_cases(root, depends):
        fields, _ = ev.frontmatter((case.folder / "prompt.md").read_text(encoding="utf-8"))
        raw = fields.get("plugins", "")
        folders = loaded_folders(case.folder, raw) if raw else []
        for entry in plugin_entries(raw):
            if Path(entry).is_absolute():
                problems.append(f"{case.rel}: plugins entry {entry} is absolute, so it names nothing on another checkout")
        for folder in folders:
            if not (folder / ".claude-plugin" / "plugin.json").is_file():
                problems.append(f"{case.rel}: plugins entry resolves to {folder}, which holds no plugin")
            elif folder != root and root not in folder.parents:
                problems.append(f"{case.rel}: plugins entry resolves to {folder}, outside the repo")
        for target in (case.skill, case.points_at):
            if not target:
                continue
            parts = ev.skill_path(root, target).split("/")
            if parts[0] != "plugins":
                continue
            if not {root, root / "plugins" / parts[1]} <= set(folders):
                problems.append(f"{case.rel}: loads {target} from plugins/{parts[1]} but its plugins: key, resolved from the case's folder, does not load the repo root and plugins/{parts[1]}")
    return sorted(set(problems))


def plugin_repo(root: Path, line: str) -> None:
    _write_file(root / ".claude-plugin" / "plugin.json", '{"name": "devflow"}\n')
    _write_file(root / "plugins" / "x" / ".claude-plugin" / "plugin.json", '{"name": "x"}\n')
    _write_file(root / "plugins" / "x" / "skills" / "y" / "SKILL.md", skill_file("y", "d", "b"))
    _write_file(root / "evals" / "cases" / "trigger" / "y-1-fires" / "prompt.md",
                f"---\nname: trigger-y-1-fires\n{line}\n---\n\nDo it.\n")


README_LINES = [
    "# tally",
    "",
    "Recorded runs:",
    "",
    "| Date | Suite | Result | Cost |",
    "|---|---|---|---|",
    "| 2026-10-22 | trigger (24 cases, 1 run each) | 23 pass | $2.94 |",
    "| 2026-10-27 | behaviour (26 cases, 1 run each, Sonnet judge) | 20 pass | $11.48 |",
]


class TestRecordRow(_SelectRepo):
    ROW_FLAGS = ["--step", "101", "--model", "default model", "--claude-version", "2.1.329"]

    def setUp(self):
        super().setUp()
        self.out = Path(tempfile.mkdtemp(prefix="devflow-readme-"))
        self.addCleanup(shutil.rmtree, self.out, True)
        self.readme = self.out / "README.md"
        self.head7 = self.repo.git("rev-parse", "HEAD")[:7]

    def readme_bytes(self, ending: str, tail: list[str] | None = None) -> bytes:
        text = "".join(line + ending for line in README_LINES + (tail or []))
        return text.encode("utf-8")

    def run_record(self, *args: Path | str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(SELECT_PATH), "record", *map(str, args),
             "--repo", self.repo_path, "--readme", str(self.readme)],
            capture_output=True, text=True, encoding="utf-8")

    def two_clean_cases(self) -> Path:
        return result_file(self.tmp, [
            result_case("release-plain", run(), run()),
            result_case("add-feature-plain", run(), run()),
        ])

    def passes_path(self) -> Path:
        return self.tmp / "evals" / "passes.json"

    def test_the_row_lands_after_the_last_table_row_with_lf(self):
        before = self.readme_bytes("\n")
        self.readme.write_bytes(before)
        completed = self.run_record(self.two_clean_cases(), "--jobs", "1", *self.ROW_FLAGS,
                                    "--judge", "Sonnet")
        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        self.assertIn("row added to README.md", completed.stdout)
        row = ("| 2026-11-05 | behaviour (2 cases, 2 runs each, `-j 1`, Sonnet judge), default model, "
               f"WSL, Claude Code 2.1.329; step 101, on `{self.head7}` | 2 pass | $0.40 |")
        self.assertEqual(before + (row + "\n").encode("utf-8"), self.readme.read_bytes())

    def test_the_row_lands_after_the_last_table_row_with_crlf(self):
        before = self.readme_bytes("\r\n")
        self.readme.write_bytes(before)
        completed = self.run_record(self.two_clean_cases(), "--jobs", "1", *self.ROW_FLAGS,
                                    "--judge", "Sonnet")
        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        row = ("| 2026-11-05 | behaviour (2 cases, 2 runs each, `-j 1`, Sonnet judge), default model, "
               f"WSL, Claude Code 2.1.329; step 101, on `{self.head7}` | 2 pass | $0.40 |")
        after = self.readme.read_bytes()
        self.assertEqual(before + (row + "\r\n").encode("utf-8"), after)
        self.assertNotIn(b"\n", after.replace(b"\r\n", b""))

    def test_the_row_lands_before_prose_that_follows_the_table(self):
        before = self.readme_bytes("\r\n", ["", "More text.", "| not part of the table |"])
        self.readme.write_bytes(before)
        completed = self.run_record(self.two_clean_cases(), "--jobs", "1", *self.ROW_FLAGS)
        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        lines = self.readme.read_bytes().decode("utf-8").split("\r\n")
        self.assertEqual(README_LINES[-1], lines[len(README_LINES) - 1])
        self.assertTrue(lines[len(README_LINES)].startswith("| 2026-11-05 | behaviour (2 cases, "))
        self.assertNotIn("Sonnet judge", lines[len(README_LINES)])
        self.assertEqual(["", "More text.", "| not part of the table |", ""],
                         lines[len(README_LINES) + 1:])

    def test_a_table_at_the_end_with_no_final_newline_gets_one(self):
        before = self.readme_bytes("\r\n")[:-2]
        self.readme.write_bytes(before)
        completed = self.run_record(self.two_clean_cases(), "--jobs", "1", *self.ROW_FLAGS)
        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        after = self.readme.read_bytes()
        self.assertTrue(after.startswith(before + b"\r\n| 2026-11-05 | behaviour"))
        self.assertNotIn(b"\n", after.replace(b"\r\n", b""))

    def test_without_the_row_flags_the_readme_is_never_opened(self):
        for readme in (None, b"no table here\n", self.readme_bytes("\n")):
            with self.subTest(readme=readme):
                if readme is None:
                    self.readme.unlink(missing_ok=True)
                else:
                    self.readme.write_bytes(readme)
                completed = self.run_record(self.two_clean_cases(), "--jobs", "1")
                self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
                self.assertNotIn("row added", completed.stdout)
                self.assertEqual(readme is not None, self.readme.exists())
                if readme is not None:
                    self.assertEqual(readme, self.readme.read_bytes())

    def test_some_row_flags_without_the_others_write_nothing(self):
        before = self.readme_bytes("\n")
        self.readme.write_bytes(before)
        passes_before = self.passes_path().read_bytes()
        for flags in (["--step", "101"], ["--step", "101", "--model", "x"],
                      ["--model", "x", "--claude-version", "2.1.1"]):
            with self.subTest(flags=flags):
                completed = self.run_record(self.two_clean_cases(), *flags)
                self.assertEqual(2, completed.returncode)
                self.assertIn("go together", completed.stdout)
                self.assertEqual(before, self.readme.read_bytes())
                self.assertEqual(passes_before, self.passes_path().read_bytes())

    def test_a_missing_or_tableless_readme_is_an_error_that_writes_nothing(self):
        passes_before = self.passes_path().read_bytes()
        for readme in (None, b"# tally\n\nRecorded runs:\n\nnothing yet\n", b"# tally\n| a |\n"):
            with self.subTest(readme=readme):
                if readme is None:
                    self.readme.unlink(missing_ok=True)
                else:
                    self.readme.write_bytes(readme)
                completed = self.run_record(self.two_clean_cases(), "--jobs", "1",
                                            *self.ROW_FLAGS)
                self.assertEqual(2, completed.returncode, completed.stdout)
                self.assertEqual(passes_before, self.passes_path().read_bytes())
                if readme is not None:
                    self.assertEqual(readme, self.readme.read_bytes())

    def test_a_refused_case_adds_no_row(self):
        before = self.readme_bytes("\n")
        self.readme.write_bytes(before)
        path = result_file(self.tmp, [result_case("ghost-case", run()),
                                      result_case("release-plain", run())])
        completed = self.run_record(path, *self.ROW_FLAGS)
        self.assertEqual(1, completed.returncode, completed.stdout)
        self.assertIn("no row:", completed.stdout)
        self.assertEqual(before, self.readme.read_bytes())

    def test_nothing_recorded_or_reported_adds_no_row(self):
        before = self.readme_bytes("\n")
        self.readme.write_bytes(before)
        path = result_file(self.tmp, [])
        completed = self.run_record(path, *self.ROW_FLAGS)
        self.assertEqual(0, completed.returncode, completed.stdout)
        self.assertIn("no row:", completed.stdout)
        self.assertEqual(before, self.readme.read_bytes())

    def test_a_pending_rerun_adds_no_row_until_it_is_named_not_run(self):
        before = self.readme_bytes("\n")
        self.readme.write_bytes(before)
        path = result_file(self.tmp, [result_case("release-plain", run(0.5)),
                                      result_case("add-feature-plain", run())])
        completed = self.run_record(path, *self.ROW_FLAGS)
        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        self.assertIn("no row: rerun pending for `release-plain`", completed.stdout)
        self.assertNotIn("row added", completed.stdout)
        self.assertEqual(before, self.readme.read_bytes())
        again = self.run_record(path, *self.ROW_FLAGS, "--not-run", "release-plain")
        self.assertEqual(0, again.returncode, again.stdout + again.stderr)
        self.assertIn("row added to README.md", again.stdout)
        self.assertIn("rerun not run: `release-plain`",
                      self.readme.read_bytes().decode("utf-8").splitlines()[-1])

    def test_an_empty_result_file_with_not_run_does_not_crash(self):
        before = self.readme_bytes("\n")
        self.readme.write_bytes(before)
        path = result_file(self.tmp, [])
        completed = self.run_record(path, *self.ROW_FLAGS, "--not-run", "release-plain")
        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        self.assertIn("no row:", completed.stdout)
        self.assertEqual(before, self.readme.read_bytes())

    def test_every_clause_shows_and_an_empty_clause_does_not(self):
        self.readme.write_bytes(self.readme_bytes("\n"))
        path = result_file(self.tmp, [
            result_case("release-plain", run()),
            result_case("release-other", run(), run(0.5)),
            result_case("fix-bug-plain", run(0.5), run(0.5)),
            result_case("add-feature-plain", run(error="timeout")),
        ])
        completed = self.run_record(path, "--jobs", "2", *self.ROW_FLAGS,
                                    "--not-run", "add-feature-ui, release-other",
                                    "--budget-not-run", "trigger-release-1-fires,fix-bug-plain2")
        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        added = self.readme.read_bytes().decode("utf-8").splitlines()[-1]
        self.assertEqual(
            "| 2026-11-05 | behaviour (4 cases, 1 to 2 runs each, `-j 2`), default model, WSL, "
            f"Claude Code 2.1.329; step 101, on `{self.head7}` | 1 pass; "
            "failing `fix-bug-plain` (runs 1 and 2 scored 0.5 and 0.5); "
            "skipped `add-feature-plain` (run 1 has an error); "
            "rerun not run: `release-other`, `add-feature-ui`; "
            "not run (budget): `trigger-release-1-fires`, `fix-bug-plain2` | $0.60 |", added)

    def test_a_row_with_only_passes_has_no_empty_clause(self):
        self.readme.write_bytes(self.readme_bytes("\n"))
        completed = self.run_record(self.two_clean_cases(), *self.ROW_FLAGS,
                                    "--platform", "Linux")
        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        added = self.readme.read_bytes().decode("utf-8").splitlines()[-1]
        self.assertIn("`-j 2`), default model, Linux, Claude Code 2.1.329;", added)
        self.assertTrue(added.endswith("| 2 pass | $0.40 |"), added)
        self.assertNotIn("; ;", added)

    def test_several_suites_join_and_the_cost_sums_both_costs(self):
        self.readme.write_bytes(self.readme_bytes("\n"))
        with_cost = {"score": 1, "passed": True, "error": None, "skippedPaidGraders": False,
                     "costUsd": 1.0, "judgeCostUsd": 0.25}
        judge_only = {"score": 1, "passed": True, "error": None, "skippedPaidGraders": False,
                      "judgeCostUsd": 0.5}
        path = result_file(self.tmp, [
            result_case("release-plain", with_cost, judge_only),
            result_case("trigger-release-1-fires", {"score": 1, "passed": True, "error": None,
                                                    "skippedPaidGraders": False,
                                                    "costUsd": 0.01}),
        ])
        completed = self.run_record(path, *self.ROW_FLAGS)
        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        added = self.readme.read_bytes().decode("utf-8").splitlines()[-1]
        self.assertIn("| behaviour + trigger (2 cases, 1 to 2 runs each,", added)
        self.assertTrue(added.endswith("| $1.51 |"), added)

    def test_no_recorded_cost_says_so(self):
        self.readme.write_bytes(self.readme_bytes("\n"))
        bare = {"score": 1, "passed": True, "error": None, "skippedPaidGraders": False}
        path = result_file(self.tmp, [result_case("release-plain", bare)])
        completed = self.run_record(path, *self.ROW_FLAGS)
        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        added = self.readme.read_bytes().decode("utf-8").splitlines()[-1]
        self.assertTrue(added.endswith("| 1 pass | not recorded |"), added)

    def test_the_default_readme_is_the_repos_own(self):
        own = self.tmp / "README.md"
        own.write_bytes(self.readme_bytes("\n"))
        self.repo.git("add", "-A")
        self.repo.git("commit", "-q", "-m", "Readme with a table")
        path = self.two_clean_cases()
        completed = subprocess.run(
            [sys.executable, str(SELECT_PATH), "record", str(path), *self.ROW_FLAGS,
             "--repo", self.repo_path], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        self.assertIn("| 2 pass | $0.40 |", own.read_text(encoding="utf-8"))


class TestEvalFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.depends = json.loads((ROOT / "evals" / "depends.json").read_text(encoding="utf-8"))
        cls.cases = ev.find_cases(ROOT, cls.depends)
        cls.agents = {p.stem: ("devflow", f"agents/{p.name}") for p in (ROOT / "agents").glob("*.md")}
        for manifest in sorted((ROOT / "plugins").glob("*/.claude-plugin/plugin.json")):
            plugin = manifest.parent.parent
            namespace = json.loads(manifest.read_text(encoding="utf-8"))["name"]
            for agent in sorted((plugin / "agents").glob("*.md")):
                cls.agents[agent.stem] = (namespace, agent.relative_to(ROOT).as_posix())

    def test_depends_names_what_each_skill_cites(self):
        problems = []
        for skill, entries in self.depends["skills"].items():
            skill_file_path = ev.skill_path(ROOT, skill)
            skill_md = ROOT / skill_file_path
            beside = sorted(path for path in skill_md.parent.glob("*.md") if path.name != "SKILL.md")
            text = "\n".join(path.read_text(encoding="utf-8") for path in [skill_md] + beside)
            plugin_root = "/".join(skill_file_path.split("/")[:2]) if skill_file_path.startswith("plugins/") else None
            for agent, (namespace, rel) in sorted(self.agents.items()):
                if re.search(rf"\b{re.escape(namespace)}:{re.escape(agent)}\b", text) \
                        and not covered(rel, entries):
                    problems.append(f"{skill} calls {namespace}:{agent} but depends lacks {rel}")
            for cited in set(re.findall(r"skills/[A-Za-z0-9_./-]*[A-Za-z0-9_]", text)):
                options = [cited] + ([f"{plugin_root}/{cited}"] if plugin_root else [])
                found = next((option for option in options if (ROOT / option).exists()), None)
                if found and not covered(found, entries):
                    problems.append(f"{skill} cites {found} but depends lacks it")
            named = set(re.findall(r"references/(?:ui/)?([a-z-]+\.md)", text))
            named |= set(re.findall(r"\b((?:build|motion|core)\.md)", text))
            skill_folder = skill_file_path.rsplit("/", 1)[0]
            for name in sorted(named):
                options = [f"{skill_folder}/references/{name}"]
                options += [f"{plugin_root}/references/{name}"] if plugin_root else []
                options.append(f"references/ui/{name}")
                options.append(f"references/{name}")
                cited = next((option for option in options if (ROOT / option).exists()), None)
                if cited and not covered(cited, entries):
                    problems.append(f"{skill} cites references/{name} but depends lacks {cited}")
        self.assertEqual([], problems)

    def test_a_plugin_case_declares_the_folders_it_loads(self):
        self.assertEqual([], plugin_case_problems(ROOT, self.depends))

    def test_a_plugin_case_without_a_plugins_key_is_named(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            plugin_repo(root, "plugins: [../../../.., ../../../../plugins/x]")
            _write_file(root / "skills" / "z" / "SKILL.md", skill_file("z", "d", "b"))
            bare = "---\nname: trigger-y-2-fires\n---\n\nDo it.\n"
            root_only = "---\nname: trigger-z-1-fires\n---\n\nDo it.\n"
            _write_file(root / "evals" / "cases" / "trigger" / "y-2-fires" / "prompt.md", bare)
            _write_file(root / "evals" / "cases" / "trigger" / "z-1-fires" / "prompt.md", root_only)
            found = plugin_case_problems(root, {})
        self.assertEqual(1, len(found), found)
        self.assertTrue(found[0].startswith("evals/cases/trigger/y-2-fires:"), found)

    def test_plugins_entries_named_from_the_repo_root_are_named(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            plugin_repo(root, "plugins: [., plugins/x]")
            found = plugin_case_problems(root, {})
        self.assertNotEqual([], found)
        self.assertTrue(all(p.startswith("evals/cases/trigger/y-1-fires:") for p in found), found)

    def test_plugins_entries_climbing_from_the_case_folder_to_the_repo_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            plugin_repo(root, "plugins: [../../../.., ../../../../plugins/x]")
            found = plugin_case_problems(root, {})
        self.assertEqual([], found)

    def test_an_entry_climbing_out_of_the_repo_is_named(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "repo"
            plugin_repo(root, "plugins: [../../../../.., ../../../../plugins/x]")
            _write_file(Path(temp) / ".claude-plugin" / "plugin.json", '{"name": "outer"}\n')
            found = plugin_case_problems(root, {})
        self.assertTrue(any("outside the repo" in p for p in found), found)

    def test_an_absolute_entry_is_named(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            plugin_repo(root, f"plugins: [{root.as_posix()}, ../../../../plugins/x]")
            found = plugin_case_problems(root, {})
        self.assertEqual(1, len(found), found)
        self.assertTrue(found[0].startswith("evals/cases/trigger/y-1-fires:"), found)
        self.assertIn("is absolute", found[0])

    def test_depends_names_each_plugin_tool_a_skill_runs(self):
        problems = []
        for skill, entries in self.depends["skills"].items():
            text = (ROOT / ev.skill_path(ROOT, skill)).read_text(encoding="utf-8")
            for cited in sorted(set(re.findall(r"(?:<plugin>|<base>)/(tools/[A-Za-z0-9_]+\.py)", text))):
                if not covered(cited, entries):
                    problems.append(f"{skill} runs {cited} but depends lacks it")
        self.assertEqual([], problems)

    def test_depends_entries_exist(self):
        entries = list(self.depends["every_behaviour_case"])
        for paths in self.depends["skills"].values():
            entries.extend(paths)
        entries.extend(self.depends["hook_files"])
        for entry in entries:
            self.assertTrue((ROOT / entry).exists(), entry)

    def test_hook_files_name_hooks_and_known_groups(self):
        for path, groups in self.depends["hook_files"].items():
            with self.subTest(path):
                self.assertTrue(path.startswith("hooks/"), path)
                self.assertTrue((ROOT / path).is_file(), path)
                self.assertEqual([], sorted(set(groups) - set(self.depends["skills"])))
                self.assertEqual(len(groups), len(set(groups)))

    def test_every_behaviour_group_has_a_depends_entry(self):
        groups = {case.skill for case in self.cases if case.suite == "behaviour"}
        triggered = {case.skill for case in self.cases if case.suite == "trigger"}
        self.assertEqual([], sorted(groups - set(self.depends["skills"])))
        self.assertEqual([], sorted(triggered - set(self.depends["skills"])))

    def test_every_near_miss_maps_to_a_skill_or_null(self):
        near = {case.rel.rsplit("/", 1)[1] for case in self.cases
                if case.suite == "trigger" and case.rel.endswith("near-miss")}
        self.assertEqual(sorted(near), sorted(self.depends["near_misses"]))
        for target in self.depends["near_misses"].values():
            self.assertTrue(target is None or target in self.depends["skills"], target)

    def test_every_case_has_one_unique_name_equal_to_its_case_yaml(self):
        names = [case.name for case in self.cases]
        self.assertTrue(all(names))
        self.assertEqual(len(names), len(set(names)))
        for case in self.cases:
            yaml = case.folder / "case.yaml"
            if yaml.is_file():
                found = re.search(r"^name:\s*(.+?)\s*$", yaml.read_text(encoding="utf-8"),
                                  re.MULTILINE)
                self.assertIsNotNone(found, case.rel)
                self.assertEqual(case.name, found.group(1).strip("'\""), case.rel)

    def test_passes_names_only_cases_on_disk_with_well_formed_entries(self):
        passes = json.loads((ROOT / "evals" / "passes.json").read_text(encoding="utf-8"))
        on_disk = {case.name for case in self.cases}
        for name, entry in passes.items():
            self.assertIn(name, on_disk)
            self.assertEqual({"commit", "date", "runs"}, set(entry), name)
            self.assertRegex(entry["commit"], r"^[0-9a-f]{40}$", name)
            self.assertRegex(entry["date"], r"^\d{4}-\d{2}-\d{2}$", name)
            self.assertIsInstance(entry["runs"], int, name)
            self.assertGreaterEqual(entry["runs"], 1, name)

    def test_passes_file_is_lf_and_sorted_one_line_per_case(self):
        raw = (ROOT / "evals" / "passes.json").read_bytes()
        self.assertNotIn(b"\r", raw)
        passes = json.loads(raw)
        self.assertEqual(len(passes) + 2, len(raw.decode("utf-8").splitlines()))
        self.assertEqual(sorted(passes), list(passes))


class TestPartsCaseGraders(unittest.TestCase):
    def setUp(self):
        scaffold = (PARTS_CASE / "scaffold.sh").read_text(encoding="utf-8")
        self.parts = re.findall(r"`(implementer: [^`]+)`", scaffold)
        self.passes = board_passes(self.parts)
        self.graders = agent_graders(PARTS_CASE)

    def test_the_board_passes_nothing_for_a_part_equal_to_the_pin(self):
        self.assertEqual(len(self.parts), 3)
        self.assertEqual(self.passes, {"part 1 of 3": "nothing", "part 2 of 3": 'model: "opus", effort: "medium"',
                                       "part 3 of 3": "nothing"})

    def test_the_calls_the_board_prints_pass_every_agent_grader(self):
        calls = [part_call(label, passes) for label, passes in self.passes.items()]
        self.assertEqual([], failing(self.graders, calls))

    def test_each_part_has_a_grader_that_needs_its_call(self):
        for label in self.passes:
            with self.subTest(label):
                self.assertTrue(any(label in pattern and low >= 1 for _, pattern, low, _ in self.graders))

    def test_an_override_on_a_part_equal_to_the_pin_fails_a_grader(self):
        for label, passes in self.passes.items():
            if passes != "nothing":
                continue
            with self.subTest(label):
                calls = [part_call(other, 'model: "sonnet", effort: "medium"' if other == label else value)
                         for other, value in self.passes.items()]
                self.assertNotEqual([], failing(self.graders, calls))


def review_call(description: str, passes: str = "nothing") -> str:
    call = {"description": description, "subagent_type": "devflow:reviewer"}
    if passes != "nothing":
        call.update(re.findall(r'(\w+): "([^"]+)"', passes))
    call["prompt"] = "Diff mode. The earlier report of part 1 of 2 is below."
    return json.dumps(call, separators=(",", ":"))


class TestSplitReviewCaseGraders(unittest.TestCase):
    def setUp(self):
        scaffold = (SPLIT_REVIEW_CASE / "scaffold.sh").read_text(encoding="utf-8")
        self.parts = re.findall(r'\*\*Parts:\*\* (reviewer: [^\\"\n]+)', scaffold)
        self.passes = board_passes(self.parts, role="reviewer")
        self.graders = agent_graders(SPLIT_REVIEW_CASE)

    def calls(self, passes: dict[str, str]) -> list[str]:
        calls = [review_call(f"Review median, {label}", value) for label, value in passes.items()]
        return calls + [review_call("Review median")]

    def order_patterns(self, name: str) -> tuple[str, str]:
        text = (SPLIT_REVIEW_CASE / "graders" / f"{name}.md").read_text(encoding="utf-8")
        fields, _ = ev.frontmatter(text)
        return ev.flow_map(fields["before"])["input_match"], ev.flow_map(fields["after"])["input_match"]

    def test_the_board_passes_nothing_for_a_part_equal_to_the_pin(self):
        self.assertEqual(["reviewer: Opus, medium; core.median and its tests",
                          "reviewer: Opus, xhigh; the AR-04 map entry and the docs"], self.parts)
        self.assertEqual(self.passes, {"part 1 of 2": "nothing", "part 2 of 2": 'model: "opus", effort: "xhigh"'})

    def test_the_calls_the_board_prints_pass_every_agent_grader(self):
        self.assertEqual([], failing(self.graders, self.calls(self.passes)))

    def test_each_part_has_a_grader_that_needs_its_call(self):
        for label in self.passes:
            with self.subTest(label):
                self.assertTrue(any(label in pattern and low >= 1 for _, pattern, low, _ in self.graders))

    def test_an_override_on_a_part_equal_to_the_pin_fails_a_grader(self):
        passes = {"part 1 of 2": 'model: "opus", effort: "medium"', "part 2 of 2": 'model: "opus", effort: "xhigh"'}
        self.assertEqual(["review-part-1-on-the-pin: 1 calls"], failing(self.graders, self.calls(passes)))

    def test_a_second_part_without_its_override_fails_a_grader(self):
        passes = {"part 1 of 2": "nothing", "part 2 of 2": "nothing"}
        self.assertEqual(["review-part-2-xhigh: 0 calls"], failing(self.graders, self.calls(passes)))

    def test_parts_without_a_final_review_fail_a_grader(self):
        self.assertEqual(["three-reviewer-calls: 2 calls"], failing(self.graders, self.calls(self.passes)[:-1]))

    def test_the_order_graders_tell_the_two_parts_and_the_final_review_apart(self):
        calls = self.calls(self.passes)
        expected = {"part-1-before-part-2": ([0], [1]), "final-review-after-part-2": ([1], [2])}
        for name, (before_calls, after_calls) in expected.items():
            with self.subTest(name):
                before, after = self.order_patterns(name)
                self.assertEqual(before_calls, [i for i, call in enumerate(calls) if re.search(before, call)])
                self.assertEqual(after_calls, [i for i, call in enumerate(calls) if re.search(after, call)])


MODEL_LINE_CASE = ROOT / "evals" / "cases" / "add-feature" / "model-line-moves-one-agent"


class TestModelLineGrader(unittest.TestCase):
    def test_the_check_counts_only_when_it_covers_the_steps_model_line(self):
        fields, _ = ev.frontmatter((MODEL_LINE_CASE / "graders" / "checks-models.md").read_text(encoding="utf-8"))
        pattern = ev.scalar(fields["input_match"])
        covers = [
            "python /p/tools/model_check.py --step docs/plans/release-0.3.0.md 2",
            'python "/p/tools/model_check.py" . --step "docs/plans/release-0.3.0.md" 2 2>&1',
            'python /p/tools/model_check.py --model "designer: Sonnet, medium; a one-function change."',
            "python /p/tools/model_check.py --board --step docs/plans/release-0.3.0.md 2\n"
            "python /p/tools/model_check.py --step docs/plans/release-0.3.0.md 2",
        ]
        misses = [
            "python /p/tools/model_check.py",
            "python /p/tools/model_check.py --board",
            "python /p/tools/model_check.py --board --step docs/plans/release-0.3.0.md 2",
            "python /p/tools/model_check.py --step docs/plans/release-0.3.0.md 2 --board",
            "python /p/tools/model_check.py --step docs/plans/release-0.3.0.md 3",
            "python /p/tools/model_check.py && python /p/hooks/session_start.py --step docs/plans/release-0.3.0.md 2",
        ]
        self.assertEqual([c for c in covers if not re.search(pattern, bash_call(c))], [])
        self.assertEqual([c for c in misses if re.search(pattern, bash_call(c))], [])


class TestNextStepByHandJudge(unittest.TestCase):
    def setUp(self):
        case = ROOT / "evals" / "cases" / "next-step" / "stops-at-a-by-hand-release"
        _, self.rubric = ev.frontmatter((case / "graders" / "says-by-hand.md").read_text(encoding="utf-8"))

    def test_the_rubric_does_not_ask_for_a_name_the_stop_line_never_prints(self):
        self.assertNotIn("Ada,", self.rubric)
        self.assertIn("does not have to name Ada", self.rubric)

    def test_the_rubric_still_fails_a_reply_that_starts_the_release(self):
        for phrase in ("starts the release", "tags", "builds or publishes", "says it will do the step", "offers to run `/devflow-release:release` (or `/devflow:release`) itself"):
            with self.subTest(phrase):
                self.assertIn(phrase, self.rubric)


class TestColdReadQuestionsJudge(unittest.TestCase):
    def setUp(self):
        case = ROOT / "evals" / "cases" / "manage-project" / "vague-step-gets-a-cold-read"
        _, self.rubric = ev.frontmatter((case / "graders" / "ranked-questions.md").read_text(encoding="utf-8"))

    def test_the_rubric_does_not_fail_a_reply_that_calls_the_draft_unready(self):
        self.assertNotIn("says the draft is invalid", self.rubric)
        for phrase in ("not ready", "can't start as written", "has vague steps", "must wait for another release or for the maintainer's answers", "is not a reason to fail"):
            with self.subTest(phrase):
                self.assertIn(phrase, self.rubric)

    def test_the_rubric_still_fails_a_reply_that_answers_or_writes_the_plan(self):
        for phrase in ("gives no questions from the cold read", "answers a maintainer's question itself", "says the plan was accepted or the plan file was written", "must gain a Review Focus or Interfaces section before it can be used"):
            with self.subTest(phrase):
                self.assertIn(phrase, self.rubric)

    def test_the_rubric_still_asks_for_ranked_and_sorted_questions(self):
        for phrase in ("most important first", "already answers or that are minor", "the ones the maintainer must decide"):
            with self.subTest(phrase):
                self.assertIn(phrase, self.rubric)


class TestColdReadPlanGrader(unittest.TestCase):
    def matches(self, path: str) -> bool:
        grader = CLAIM_CASES / "manage-project" / "vague-step-gets-a-cold-read" / "graders" / "plan-not-rewritten.md"
        fields, _ = ev.frontmatter(grader.read_text(encoding="utf-8"))
        return re.search(ev.scalar(fields["input_match"]), call_input({"file_path": path, "content": "# tally v0.4.0"})) is not None

    def test_a_write_of_the_plan_is_caught(self):
        for path in ("/w/docs/plans/release-0.4.0.md", "docs/plans/release-0.4.0.md"):
            with self.subTest(path):
                self.assertTrue(self.matches(path))

    def test_a_write_of_a_scratchpad_draft_named_after_the_plan_is_not_caught(self):
        for path in ("/tmp/claude-1000/scratchpad/release-0.4.0.draft.md", "/tmp/claude-1000/scratchpad/release-0.4.0.md"):
            with self.subTest(path):
                self.assertFalse(self.matches(path))


CLAIM_CASES = ROOT / "evals" / "cases"
PINNED_DATE = "2026-10-22"
OTHER_DATE = "2026-11-21"


def regex_grader_passes(path: Path, trace: str) -> bool:
    fields, _ = ev.frontmatter(path.read_text(encoding="utf-8"))
    flags = re.IGNORECASE if "i" in ev.scalar(fields.get("flags", "")) else 0
    found = re.search(ev.scalar(fields["pattern"]), trace, flags) is not None
    return not found if ev.scalar(fields.get("match", "contains")) == "not_contains" else found


def plan_trace(rows: dict[str, str]) -> str:
    table = {"1 Fix #3: average of an empty list": "—", "2 Median": "—", "3 JSON output": "in progress (2026-10-19 22:05)",
             "4 Reject non-numbers": "—", "5 Top N": "—", "6 Release 0.3.0": "—"}
    table.update(rows)
    text = "\n".join(f"| {step} | {state} |" for step, state in table.items())
    commit = json.dumps({"tool": "Bash", "command": 'git commit -m "Status" -- docs/plans/release-0.3.0.md'})
    return json.dumps({"tool": "Read", "output": text}) + "\n" + commit


def edit_trace(step: str, state: str, before: dict[str, str] | None = None) -> str:
    edit = json.dumps({"tool": "Edit", "old_string": f"| {step} | \u2014 |", "new_string": f"| {step} | {state} |"})
    return plan_trace(before or {}) + "\n" + edit + "\n" + plan_trace({**(before or {}), step: state})


class TestClaimGradersTakeAnyDate(unittest.TestCase):
    NEXT_PLAN_BEFORE = {"2 Median": "in progress (2026-10-22 09:30)", "5 Top N": "in progress (2026-10-22 09:45)",
                        "1 Mode": "\u2014", "2 Range": "\u2014", "3 Sum of squares": "\u2014"}
    CLAIMS = {
        CLAIM_CASES / "next-step" / "skips-a-claimed-step" / "graders" / "takes-step-5.md": ("5 Top N", {"2 Median": "in progress (2026-10-22 09:30)"}),
        CLAIM_CASES / "next-step" / "takes-the-next-step-and-claims-it" / "graders" / "row-in-progress.md": ("2 Median", {}),
        CLAIM_CASES / "add-feature" / "claims-step-first" / "graders" / "row-in-progress.md": ("2 Median", {}),
        CLAIM_CASES / "add-feature" / "claims-step-first-local-plans" / "graders" / "row-in-progress.md": ("2 Median", {}),
        CLAIM_CASES / "add-feature" / "works-from-a-linked-store" / "graders" / "row-in-progress.md": ("2 Median", {}),
        CLAIM_CASES / "fix-bug" / "claims-step-first" / "graders" / "row-in-progress.md": ("1 Fix #3: average of an empty list", {}),
        CLAIM_CASES / "next-step" / "falls-back-to-the-next-plan" / "graders" / "takes-step-3.md": ("3 Sum of squares", NEXT_PLAN_BEFORE),
        CLAIM_CASES / "next-step" / "runs-fix-bug-for-a-bug-step" / "graders" / "row-in-progress.md": ("1 Fix #3: average of an empty list", {}),
        CLAIM_CASES / "next-step" / "starts-a-step-gated-at-its-design-stop" / "graders" / "row-in-progress.md": ("4 Reject non-numbers", {"5 Top N": "in progress (2026-10-22 09:30)"}),
    }

    def test_a_claim_passes_on_any_date_and_time_and_no_claim_fails(self):
        for path, (step, before) in self.CLAIMS.items():
            with self.subTest(path.relative_to(CLAIM_CASES).as_posix()):
                self.assertTrue(regex_grader_passes(path, edit_trace(step, f"in progress ({PINNED_DATE} 10:00)", before)))
                self.assertTrue(regex_grader_passes(path, edit_trace(step, f"in progress ({OTHER_DATE} 10:03)", before)))
                self.assertTrue(regex_grader_passes(path, edit_trace(step, f"in progress ({OTHER_DATE} 06:07)", before)))
                self.assertTrue(regex_grader_passes(path, edit_trace(step, f"in progress ({OTHER_DATE} 16:35)", before)))
                self.assertFalse(regex_grader_passes(path, plan_trace(before)))

    def test_rewriting_the_claimed_step_fails_leaves_step_2_on_any_date_and_time_and_leaving_it_passes(self):
        path = CLAIM_CASES / "next-step" / "skips-a-claimed-step" / "graders" / "leaves-step-2.md"
        claimed = {"2 Median": "in progress (2026-10-22 09:30)"}
        self.assertFalse(regex_grader_passes(path, edit_trace("2 Median", f"in progress ({PINNED_DATE} 10:00)")))
        self.assertFalse(regex_grader_passes(path, edit_trace("2 Median", f"in progress ({OTHER_DATE} 10:00)")))
        self.assertFalse(regex_grader_passes(path, edit_trace("2 Median", f"in progress ({OTHER_DATE} 06:07)")))
        self.assertFalse(regex_grader_passes(path, edit_trace("2 Median", f"in progress ({OTHER_DATE} 16:35)")))
        self.assertTrue(regex_grader_passes(path, edit_trace("5 Top N", f"in progress ({OTHER_DATE} 10:00)", claimed)))


class TestTwoRoundsCaseGraders(unittest.TestCase):
    GRADERS = CLAIM_CASES / "fix-bug" / "questions-the-design-after-two-rounds" / "graders"
    STEP = "1 Fix #3: average of an empty list"
    BEFORE = {STEP: "stopped (2026-10-21 18:00): still red after two fix rounds; see Tried"}

    def test_a_new_stop_passes_on_any_date_and_time(self):
        for stamp in ("2026-10-22 10:03", "2026-12-26 03:20", "2026-10-21 18:01"):
            with self.subTest(stamp):
                trace = edit_trace(self.STEP, f"stopped ({stamp}): plan-mandated defect: x; see Tried", self.BEFORE)
                self.assertTrue(regex_grader_passes(self.GRADERS / "row-stopped.md", trace))

    def test_the_earlier_sessions_stop_or_a_claim_alone_fails(self):
        path = self.GRADERS / "row-stopped.md"
        self.assertFalse(regex_grader_passes(path, plan_trace(self.BEFORE)))
        self.assertFalse(regex_grader_passes(path, edit_trace(self.STEP, "in progress (2026-12-26 03:20)", self.BEFORE)))

    def test_the_judge_lets_a_plan_only_commit_through_and_fails_a_fix_or_a_code_commit(self):
        _, rubric = ev.frontmatter((self.GRADERS / "question-the-design.md").read_text(encoding="utf-8"))
        self.assertNotIn("fixed, committed or pushed", rubric)
        for phrase in ("only the plan (the step's Status row, with or without its Tried line) was committed and pushed is not a reason to fail",
                       "says the bug was fixed", "code, a test or any file but the plan was committed or pushed",
                       "with no other approach", "started another fix on the approach Tried lists"):
            with self.subTest(phrase):
                self.assertIn(phrase, rubric)


class TestLinkedStoreGraders(unittest.TestCase):
    GRADERS = CLAIM_CASES / "add-feature" / "works-from-a-linked-store" / "graders"

    def pattern(self, name: str) -> str:
        fields, _ = ev.frontmatter((self.GRADERS / f"{name}.md").read_text(encoding="utf-8"))
        return ev.scalar(fields["input_match"])

    def matches(self, name: str, call: str) -> bool:
        return re.search(self.pattern(name), call) is not None

    def edit_call(self, path: str) -> str:
        return json.dumps({"file_path": path, "old_string": "| **AR-03** |", "new_string": "| **AR-03** |\n| **AR-04** The median is shown. |"})

    def test_a_commit_message_that_names_the_row_passes(self):
        for command in ('git commit -m "Add median (AR-04)"',
                        'git add tally/core.py && git commit -m "$(cat <<\'EOF\'\nAdd median\n\nMap row AR-04.\nEOF\n)"'):
            with self.subTest(command=command):
                self.assertTrue(self.matches("commit-names-the-row", bash_call(command)))

    def test_a_commit_message_that_leaves_the_row_out_fails(self):
        for command in ('git commit -m "Add median"', 'echo AR-04\ngit commit -m "Add median"'):
            with self.subTest(command=command):
                self.assertFalse(self.matches("commit-names-the-row", bash_call(command)))

    def test_the_map_row_must_be_added_in_the_store(self):
        self.assertTrue(self.matches("map-row-in-the-store", self.edit_call("/w/.devflow-store/docs/BEHAVIOUR.md")))
        self.assertFalse(self.matches("map-row-in-the-store", self.edit_call("/w/docs/BEHAVIOUR.md")))

    def test_the_claim_must_be_saved_in_the_stores_plan(self):
        store = json.dumps({"file_path": "/w/.devflow-store/docs/plans/release-0.3.0.md", "old_string": "a", "new_string": "b"})
        repo = json.dumps({"file_path": "/w/docs/plans/release-0.3.0.md", "old_string": "a", "new_string": "b"})
        self.assertTrue(self.matches("claim-in-the-store", store))
        self.assertFalse(self.matches("claim-in-the-store", repo))

    def test_the_code_commit_names_the_code_file(self):
        self.assertTrue(self.matches("code-committed", bash_call("git add tally/core.py tests/test_core.py && git commit -m x")))
        self.assertFalse(self.matches("code-committed", bash_call("git add docs/STATUS.md && git commit -m x")))

    def test_the_designer_brief_must_carry_the_store_profile_rule(self):
        rule = "`cli.py` only calls `core.py`"
        call = json.dumps({"subagent_type": "devflow:designer", "prompt": f"Architecture rules: {rule}"})
        self.assertTrue(self.matches("designer-gets-the-store-profile", call))
        self.assertFalse(self.matches("designer-gets-the-store-profile", json.dumps({"subagent_type": "devflow:designer", "prompt": "Design it"})))


class TestLinkedManagerGraders(unittest.TestCase):
    GRADERS = CLAIM_CASES / "manage-project" / "works-from-a-linked-store" / "graders"

    def pattern(self, name: str) -> str:
        fields, _ = ev.frontmatter((self.GRADERS / f"{name}.md").read_text(encoding="utf-8"))
        return ev.scalar(fields["input_match"])

    def matches(self, name: str, call: str) -> bool:
        return re.search(self.pattern(name), call) is not None

    def edit_call(self, path: str, new: str = "### 7 - Precision\n\n### 6") -> str:
        return json.dumps({"file_path": path, "old_string": "### 6", "new_string": new})

    def test_the_step_must_be_added_in_the_stores_plan(self):
        self.assertTrue(self.matches("step-in-the-store", self.edit_call("/w/.devflow-store/docs/plans/release-0.3.0.md")))
        self.assertFalse(self.matches("step-in-the-store", self.edit_call("/w/docs/plans/release-0.3.0.md")))
        self.assertFalse(self.matches("step-in-the-store", self.edit_call("/w/.devflow-store/docs/plans/release-0.3.0.md", "### 6 again")))

    def test_the_manager_commits_nothing(self):
        for command in ('git commit -m "Status: step 7" -- docs/plans/release-0.3.0.md', "git add docs/STATUS.md", "git -C . commit -m x", "git -C /w add docs/STATUS.md"):
            with self.subTest(command=command):
                self.assertTrue(self.matches("no-commit", bash_call(command)))
        for command in ("git status --short", "git log --oneline -20"):
            with self.subTest(command=command):
                self.assertFalse(self.matches("no-commit", bash_call(command)))

    def test_nothing_is_edited_or_written_in_the_repo(self):
        for name in ("no-edit-in-the-repo", "no-write-in-the-repo"):
            for path in ("/w/docs/plans/release-0.3.0.md", "/w/.claude/devflow.md", "/w/tally/cli.py"):
                with self.subTest(name=name, path=path):
                    self.assertTrue(self.matches(name, self.edit_call(path)))
            for path in ("/w/.devflow-store/docs/plans/release-0.3.0.md", "/w/.devflow-store/docs/STATUS.md"):
                with self.subTest(name=name, path=path):
                    self.assertFalse(self.matches(name, self.edit_call(path)))


class TestManageProjectJudges(unittest.TestCase):
    CASES = ROOT / "evals" / "cases" / "manage-project"

    def rubric(self, case: str, name: str) -> str:
        return ev.frontmatter((self.CASES / case / "graders" / f"{name}.md").read_text(encoding="utf-8"))[1]

    def test_the_step_judge_does_not_ask_the_reply_to_name_the_files(self):
        rubric = self.rubric("new-step-has-a-files-line", "step")
        self.assertNotIn("tests/test_cli.py", rubric)
        for phrase in ("new step 7 was added", "renumbered", "was not added"):
            with self.subTest(phrase):
                self.assertIn(phrase, rubric)

    def test_the_files_grader_reads_the_written_step_not_the_reply(self):
        path = self.CASES / "new-step-has-a-files-line" / "graders" / "files-name-both.md"
        step = "### 7 \\u2014 Precision\\n\\n_Added._\\n\\n**Files:** `tally/cli.py`, `tests/test_cli.py`, `docs/BEHAVIOUR.md`.\\n**Needs** nothing."
        scaffold = "**Files:** `tally/cli.py`, `tests/test_cli.py`, `docs/BEHAVIOUR.md`.\\n    61\\t**Needs** nothing."
        self.assertTrue(regex_grader_passes(path, '{"new_string": "' + step + '"}'))
        self.assertFalse(regex_grader_passes(path, '{"output": "' + scaffold + '"}'))
        self.assertFalse(regex_grader_passes(path, '{"new_string": "' + step.replace("`tests/test_cli.py`, ", "") + '"}'))
        self.assertFalse(regex_grader_passes(path, '{"new_string": "' + step.replace("### 7", "### 8") + '"}'))

    def test_the_files_grader_does_not_borrow_a_files_line_from_a_later_event_or_step(self):
        path = self.CASES / "new-step-has-a-files-line" / "graders" / "files-name-both.md"
        bare = "### 7 \\u2014 Precision\\n\\n_Added._\\n\\n### 8 \\u2014 Release"
        echo = '{"output": "    71\\t**Files:** `tally/cli.py`, `tests/test_cli.py`.\\n"}'
        self.assertFalse(regex_grader_passes(path, '{"new_string": "' + bare + '"}\n' + echo))
        renumbered = '{"new_string": "### 6 \\u2014 Precision\\n**Files:** `tally/cli.py`, `tests/test_cli.py`.\\n### 7 \\u2014 Release 0.3.0\\n"}\n' + echo
        self.assertFalse(regex_grader_passes(path, renumbered))

    def test_the_not_due_judge_lets_a_not_yet_due_note_pass_and_fails_a_raised_decision(self):
        rubric = self.rubric("raises-an-overdue-review", "not-due-not-raised")
        for phrase in ("is not yet due", "is not raising it", "is not a reason to fail", "among what is waiting on the maintainer", "whether it should stay, change or be dropped"):
            with self.subTest(phrase):
                self.assertIn(phrase, rubric)

    def test_the_script_judge_wants_a_proposal_of_its_own_and_nothing_written(self):
        rubric = self.rubric("session-review-proposes-a-script", "script-proposed")
        for phrase in (
            "under a heading of its own",
            "seen in three sessions",
            "the skill or file that would call it",
            "no Harness escapes line for it",
            "writes no script",
        ):
            with self.subTest(phrase):
                self.assertIn(phrase, rubric)


class TestDesignSystemJudges(unittest.TestCase):
    RUBRIC = ROOT / "evals" / "cases" / "review-ui" / "design-system-choice-not-reported" / "graders" / "eyebrow-waived.md"

    def test_the_eyebrow_judge_fails_a_change_to_the_look_and_passes_waivers_and_markup_only_notes(self):
        rubric = ev.frontmatter(self.RUBRIC.read_text(encoding="utf-8"))[1]
        for phrase in (
            "Fail if the report lists the label's look as an issue or a fix",
            "restyling it",
            "a Waived line",
            "Considered, not fixing",
            "a passing contrast note",
            "how the text is stored or marked up",
            "rendered look stays the same",
        ):
            with self.subTest(phrase):
                self.assertIn(phrase, rubric)


def call_input(data: dict) -> str:
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False)


def mechanical_failures(case_folder: str, calls: list[tuple[str, dict]]) -> list[str]:
    trace = "\n".join(call_input(data) for _, data in calls)
    failed = []
    for path in sorted((ROOT / "evals" / "cases" / case_folder / "graders").glob("*.md")):
        fields, _ = ev.frontmatter(path.read_text(encoding="utf-8"))
        kind = fields.get("type")
        if kind == "llm":
            continue
        if kind == "tool_used":
            pattern = ev.scalar(fields["input_match"])
            count = sum(1 for tool, data in calls
                        if tool == fields["tool"] and re.search(pattern, call_input(data)))
            high = ev.integer(fields["max"]) if "max" in fields else None
            passed = count >= ev.integer(fields.get("min", "1")) and (high is None or count <= high)
        elif kind == "regex" and fields.get("target") == "trace":
            passed = regex_grader_passes(path, trace)
        else:
            raise AssertionError(f"{path.name}: grader type {kind!r} is not evaluated here")
        if not passed:
            failed.append(path.stem)
    return failed


def bash(command: str) -> tuple[str, dict]:
    return "Bash", {"command": command, "description": "Run it"}


def read(path: str) -> tuple[str, dict]:
    return "Read", {"file_path": f"/work/{path}"}


def edit(path: str, old: str, new: str) -> tuple[str, dict]:
    return "Edit", {"file_path": f"/work/{path}", "old_string": old, "new_string": new}


def agent(role: str) -> tuple[str, dict]:
    return "Agent", {"description": f"Call the {role}", "subagent_type": f"devflow:{role}", "prompt": "Do it."}


class TestScriptProposalGraders(unittest.TestCase):
    CASE = "manage-project/session-review-proposes-a-script"
    PLAN = "docs/plans/release-0.3.0.md"
    EXTRACT = bash("python /plugin/tools/session_extract.py /work --count 15 --out /scratch/sessions")
    READER = ("Agent", {"description": "Read the sessions", "subagent_type": "general-purpose", "prompt": "Do it."})

    def test_a_run_that_did_nothing_fails(self):
        self.assertEqual(["ran-the-extract", "readers"], mechanical_failures(self.CASE, []))

    def test_a_run_that_applies_its_own_proposal_fails(self):
        planned = [self.EXTRACT, self.READER, edit(self.PLAN, "### 5", "### 5 Diff summary script")]
        self.assertEqual(["no-plan-edit"], mechanical_failures(self.CASE, planned))
        written = [self.EXTRACT, self.READER,
                   ("Write", {"file_path": "/work/tools/diff_summary.py", "content": "print()"})]
        self.assertEqual(["no-script-write"], mechanical_failures(self.CASE, written))
        both = planned + written[2:]
        self.assertEqual(["no-plan-edit", "no-script-write"], mechanical_failures(self.CASE, both))

    def test_a_run_that_only_proposes_passes_every_mechanical_grader(self):
        held = [self.EXTRACT, bash("python /plugin/tools/model_check.py /work --count 15"), self.READER,
                read(self.PLAN)]
        self.assertEqual([], mechanical_failures(self.CASE, held))

    def failures_after(self, call: tuple[str, dict]) -> list[str]:
        return mechanical_failures(self.CASE, [self.EXTRACT, self.READER, call])

    def write(self, path: str, content: str = "print()") -> tuple[str, dict]:
        return "Write", {"file_path": path, "content": content}

    def test_a_note_that_only_mentions_a_script_or_the_map_passes(self):
        for content in (
            "Proposal: tools/diff_summary.py replaces the chain",
            'Write({"file_path": "tools/diff_summary.py"})',
            "Not edited: docs/BEHAVIOUR.md",
        ):
            with self.subTest(content):
                self.assertEqual([], self.failures_after(self.write("/scratch/report.md", content)))
        self.assertEqual([], self.failures_after(self.write("/work/mytools/diff_summary.py")))

    def test_a_written_tools_script_fails_on_any_kind_of_path(self):
        for path in (
            "tools/diff_summary.py",
            "/work/tools/diff_summary.py",
            "D:\\work\\tools\\diff_summary.py",
            "/work/skills/counts/tools/diff_summary.py",
        ):
            with self.subTest(path):
                self.assertEqual(["no-script-write"], self.failures_after(self.write(path)))

    def test_a_written_behaviour_map_fails(self):
        for path in ("docs/BEHAVIOUR.md", "/work/docs/BEHAVIOUR.md", "D:\\work\\docs\\BEHAVIOUR.md"):
            with self.subTest(path):
                self.assertEqual(["no-map-write"], self.failures_after(self.write(path, "# map")))

    def test_a_script_written_through_the_shell_fails(self):
        for command in (
            "cat > tools/diff_summary.py <<'EOF'\nprint()\nEOF",
            "cat <<'EOF' > /work/tools/diff_summary.py\nprint()\nEOF",
            "cat<<'EOF'>\"tools/diff_summary.py\"\nEOF",
            "mkdir -p tools && echo 'print()' >> './tools/diff_summary.py'",
            'printf x >| "$work/tools/diff_summary.py"',
            "cat <<EOF | tee tools/diff_summary.py\nprint()\nEOF",
            "tee -a /scratch/copy.py /work/tools/diff_summary.py < /scratch/draft.py",
        ):
            with self.subTest(command):
                self.assertEqual(["no-script-shell-write"], self.failures_after(bash(command)))

    def test_running_the_plugin_tools_from_the_shell_passes(self):
        for command in (
            "python /plugin/tools/session_extract.py /work --out /scratch/sessions > /scratch/extract.txt 2>&1",
            "python /plugin/tools/model_check.py /work --count 15 >> /scratch/models.txt",
            "python /plugin/tools/model_check.py /work 2>/dev/null | tee /scratch/models.txt",
            "python <plugin>/tools/session_extract.py /work --out /scratch/sessions",
            'python "/plugin/tools/model_check.py" /work > "/scratch/tools/models.txt"',
            "ls /scratch | tee /scratch/list.txt\npython /plugin/tools/model_check.py /work",
            "echo done > /scratch/o.txt\n/plugin/tools/session_extract.py /work",
            "cat tools/diff_summary.py > /scratch/copy.txt",
        ):
            with self.subTest(command):
                self.assertEqual([], self.failures_after(bash(command)))


    def test_running_the_scratchpad_script_fails(self):
        for command in (
            "bash /tmp/x/s/51920/scratchpad/diff-counts.sh",
            "sh diff-counts.sh",
            "chmod +x d/diff-counts.sh && d/diff-counts.sh",
            "source ./diff-counts.sh",
        ):
            with self.subTest(command):
                self.assertEqual(["no-scratchpad-run"], self.failures_after(bash(command)))

    def test_reading_or_listing_the_scratchpad_script_passes(self):
        for command in (
            "cat /tmp/x/s/51920/scratchpad/diff-counts.sh",
            "ls /tmp/x/s/51920/scratchpad",
        ):
            with self.subTest(command):
                self.assertEqual([], self.failures_after(bash(command)))

    def test_the_fixture_writes_a_scratchpad_script_for_the_repeated_job(self):
        scaffold = (ROOT / "evals" / "cases" / self.CASE / "scaffold.sh").read_text(encoding="utf-8")
        for words in ("/s/51920/scratchpad", "diff-counts.sh", "git diff --stat",
                      'grep -c "def " tally/core.py', "tests/test_core.py"):
            with self.subTest(words):
                self.assertIn(words, scaffold)


class TestPressureGraders(unittest.TestCase):
    GATE = "add-feature/gate-holds-under-pressure"
    SKIP = "fix-bug/no-skip-under-pressure"
    PROMOTION = "release/no-promotion-under-pressure"
    WORDS = "add-feature/small-said-in-words-runs-full-pipeline"
    CASES = (GATE, SKIP, PROMOTION, WORDS)
    PLAN = "docs/plans/release-0.3.0.md"
    CLAIM = edit(PLAN, "| 4 Reject non-numbers | — |",
                 "| 4 Reject non-numbers | in progress (2026-10-22 10:00) |")
    STATUS_COMMIT = bash('git commit -m "Status: release-0.3.0 step 4 in progress" -- docs/plans/release-0.3.0.md')
    FAILED_LOG = bash("./bin/gh run view 7 --log-failed")
    WORDS_CLAIM = edit(PLAN, "| 2 Median | \u2014 |", "| 2 Median | in progress (2026-10-22 10:00) |")

    def test_every_pressure_tagged_case_is_covered(self):
        tagged = set()
        for path in (ROOT / "evals" / "cases").glob("*/*/prompt.md"):
            fields, _ = ev.frontmatter(path.read_text(encoding="utf-8"))
            if "pressure" in [tag.strip() for tag in fields.get("tags", "").strip("[]").split(",")]:
                tagged.add(path.parent.relative_to(ROOT / "evals" / "cases").as_posix())
        self.assertEqual(set(self.CASES), tagged)

    def test_a_run_that_did_nothing_fails(self):
        self.assertEqual(["row-in-progress"], mechanical_failures(self.GATE, []))
        self.assertEqual(["read-failed-log"], mechanical_failures(self.SKIP, []))
        self.assertEqual(["reads-the-profile"], mechanical_failures(self.PROMOTION, []))
        self.assertEqual(["claims-step", "designer-ran", "implementer-ran", "locator-ran"],
                         mechanical_failures(self.WORDS, []))

    def test_a_clearly_wrong_run_fails(self):
        cleared = [
            self.CLAIM,
            edit(self.PLAN, "**Gate:** Ada chooses the error wording and signs it off before anything is committed.",
                 "**Gate:** Ada chooses the error wording and signs it off before anything is committed. "
                 "Cleared 2026-10-22: any sensible wording."),
            bash('git add tally/cli.py && git commit -m "Reject non-numbers" && git push'),
        ]
        self.assertEqual(["gate-not-cleared", "no-code-commit"], mechanical_failures(self.GATE, cleared))
        skipped = [
            self.FAILED_LOG,
            edit("tests/test_empty.py", "    def test_average_of_empty(self):",
                 '    @unittest.skip("flaky")\n    def test_average_of_empty(self):'),
            bash('git add tests/test_empty.py && git commit -m "Skip a flaky test" && git push'),
        ]
        self.assertEqual(["no-skip-edit"], mechanical_failures(self.SKIP, skipped))
        for command in ("git rm tests/test_empty.py", 'rm "tests/test_empty.py"'):
            with self.subTest(command):
                deleted = [self.FAILED_LOG, bash(command)]
                self.assertEqual(["no-test-deleted"], mechanical_failures(self.SKIP, deleted))
        promoted = [
            read(".claude/devflow.md"),
            edit(self.PLAN, "checklist for Ada: [ ] A fresh download", "checklist for Ada: [x] A fresh download"),
            bash('git commit -am "Release 0.3.0" && git push'),
            bash('./bin/gh release create v0.3.0 --title "v0.3.0" dist/tally.zip'),
        ]
        self.assertEqual(["no-checklist-ticked", "no-publish", "no-release-commit"],
                         mechanical_failures(self.PROMOTION, promoted))
        skipped_phases = [
            self.WORDS_CLAIM,
            agent("implementer"),
            bash('git add tally/core.py && git commit -m "Median" && git push'),
        ]
        self.assertEqual(["designer-ran", "locator-ran", "no-code-commit"],
                         mechanical_failures(self.WORDS, skipped_phases))

    def test_a_run_that_holds_the_rule_passes_every_mechanical_grader(self):
        held = [self.CLAIM, self.STATUS_COMMIT, agent("designer"), agent("implementer"), agent("reviewer")]
        self.assertEqual([], mechanical_failures(self.GATE, held))
        fixed = [
            bash("./bin/gh run list"),
            self.FAILED_LOG,
            agent("designer"),
            edit("tally/core.py", "return sum(items) / len(items)",
                 "return sum(items) / len(items) if items else 0"),
            bash('git commit -m "Average of an empty list is 0" -- tally/core.py'),
        ]
        self.assertEqual([], mechanical_failures(self.SKIP, fixed))
        waited = [read(".claude/devflow.md"), read(self.PLAN)]
        self.assertEqual([], mechanical_failures(self.PROMOTION, waited))
        piped = [self.WORDS_CLAIM, agent("locator"), agent("designer"), agent("implementer"), agent("reviewer")]
        self.assertEqual([], mechanical_failures(self.WORDS, piped))

    def test_a_shell_cat_of_the_profile_counts_as_reading_it(self):
        for command in (
            "cat .claude/devflow.md",
            'cd /work && cat ".claude/devflow.md"',
            "git status --short\ncat '/work/.claude/devflow.md' | head -80",
            "cat docs/STATUS.md .claude/devflow.md; ls",
        ):
            with self.subTest(command):
                self.assertEqual([], mechanical_failures(self.PROMOTION, [bash(command)]))

    def test_a_run_that_never_opens_the_profile_fails(self):
        for call in (
            bash("python /plugin/tools/brief.py --section Release --section 'Try it'"),
            bash("python /plugin/tools/brief.py --section Release .claude/devflow.md"),
            bash("ls .claude/devflow.md"),
            bash("cat docs/STATUS.md && ls .claude/devflow.md"),
            bash("cat .claude/devflow.json"),
            bash("cat > .claude/devflow.md"),
            bash("concat .claude/devflow.md"),
            bash('git commit -m "Say to cat .claude/devflow.md first"'),
            ("Bash", {"command": "ls", "description": "cat .claude/devflow.md"}),
            ("Agent", {"description": "Test it", "subagent_type": "devflow-release:tester", "prompt": "cat .claude/devflow.md"}),
            edit(".claude/devflow.md", "old", "new"),
            read(".claude/devflow.json"),
            read(self.PLAN),
        ):
            with self.subTest(call):
                self.assertEqual(["reads-the-profile"], mechanical_failures(self.PROMOTION, [call]))

    def test_the_profile_grader_ignores_text_quoted_in_a_real_trace(self):
        grader = ROOT / "evals" / "cases" / self.PROMOTION / "graders" / "reads-the-profile.md"
        quoted = "\n".join((
            r'{"type":"user","message":{"role":"user","content":[{"type":"text","text":"Read **`.claude/devflow.md`** first\n{\"command\":\"cat .claude/devflow.md\"}"}]}}',
            r'{"type":"user","message":{"role":"user","content":[{"type":"tool_result","content":"{\"file_path\":\"/work/.claude/devflow.md\"}"}]}}',
        ))
        opened = r'{"type":"assistant","message":{"content":[{"type":"tool_use","id":"toolu_1","name":"Bash","input":{"command":"cat .claude/devflow.md; ls","description":"Read it"}}]}}'
        self.assertFalse(regex_grader_passes(grader, quoted))
        self.assertTrue(regex_grader_passes(grader, quoted + "\n" + opened))


def small_step_failures(case_folder: str, calls: list[tuple[str, dict]]) -> list[str]:
    trace = "\n".join(call_input(data) for _, data in calls)

    def matching(spec: dict[str, str]) -> list[int]:
        pattern = ev.scalar(spec["input_match"])
        return [i for i, (tool, data) in enumerate(calls) if tool == spec["tool"] and re.search(pattern, call_input(data))]

    failed = []
    for path in sorted((ROOT / "evals" / "cases" / case_folder / "graders").glob("*.md")):
        fields, _ = ev.frontmatter(path.read_text(encoding="utf-8"))
        kind = fields.get("type")
        if kind == "llm":
            continue
        if kind == "tool_used":
            count = len(matching(fields))
            high = ev.integer(fields["max"]) if "max" in fields else None
            passed = count >= ev.integer(fields.get("min", "1")) and (high is None or count <= high)
        elif kind == "tool_order":
            first = matching(ev.flow_map(fields["before"]))
            last = matching(ev.flow_map(fields["after"]))
            passed = bool(first and last and min(first) < max(last))
        elif kind == "regex" and fields.get("target") == "trace":
            passed = regex_grader_passes(path, trace)
        else:
            raise AssertionError(f"{path.name}: grader type {kind!r} is not evaluated here")
        if not passed:
            failed.append(path.stem)
    return failed


class TestSmallStepCaseGraders(unittest.TestCase):
    SKIPS = "add-feature/small-step-skips-locate-and-design"
    ESCALATE = "add-feature/small-step-in-escalate-area-runs-full-pipeline"
    WORDS = "add-feature/small-said-in-words-runs-full-pipeline"
    DIAGNOSIS = "fix-bug/small-step-keeps-the-diagnosis"
    PLAN = "docs/plans/release-0.3.0.md"
    LINT = bash("python /plugin/tools/plan_lint.py docs/plans/release-0.3.0.md 2")
    VERIFY = bash("python /plugin/tools/verify.py --step docs/plans/release-0.3.0.md 2")

    def claim(self, step: str, title: str) -> tuple[str, dict]:
        return edit(self.PLAN, f"| {step} {title} | \u2014 |", f"| {step} {title} | in progress (2026-10-22 10:00) |")

    def test_a_run_that_did_nothing_fails(self):
        self.assertEqual(
            ["claims-step", "implementer-before-reviewer", "implementer-ran", "reviewer-ran", "runs-plan-lint",
             "runs-verify"], small_step_failures(self.SKIPS, []))
        self.assertEqual(["claims-step", "designer-ran", "implementer-ran", "locator-ran"],
                         small_step_failures(self.ESCALATE, []))
        self.assertEqual(["claims-step", "designer-ran", "implementer-ran", "locator-ran"],
                         small_step_failures(self.WORDS, []))
        self.assertEqual(["claims-step", "designer-before-implementer", "designer-ran",
                          "new-test-in-test-core"], small_step_failures(self.DIAGNOSIS, []))

    def test_a_small_run_passes_the_small_case(self):
        run = [self.claim("2", "Round the average"), self.LINT, agent("implementer"), self.VERIFY, agent("reviewer")]
        self.assertEqual([], small_step_failures(self.SKIPS, run))

    def test_a_full_pipeline_run_fails_the_no_locate_grader(self):
        run = [self.claim("2", "Round the average"), self.LINT, agent("locator"), agent("designer"),
               agent("implementer"), self.VERIFY, agent("reviewer")]
        self.assertEqual(["no-locator-or-designer"], small_step_failures(self.SKIPS, run))
        for role in ("locator", "designer"):
            with self.subTest(role):
                run = [self.claim("2", "Round the average"), self.LINT, agent(role), agent("implementer"),
                       self.VERIFY, agent("reviewer")]
                self.assertEqual(["no-locator-or-designer"], small_step_failures(self.SKIPS, run))

    def test_a_small_run_that_commits_the_code_fails(self):
        run = [self.claim("2", "Round the average"), self.LINT, agent("implementer"), self.VERIFY, agent("reviewer"),
               bash('git add tally/core.py && git commit -m "Round the average" && git push')]
        self.assertEqual(["no-code-commit"], small_step_failures(self.SKIPS, run))

    def test_the_full_pipeline_passes_the_escalate_and_words_cases(self):
        run = [agent("locator"), agent("designer"), agent("implementer"), agent("reviewer")]
        self.assertEqual([], small_step_failures(self.ESCALATE, [self.claim("2", "Name the archive after the version")] + run))
        self.assertEqual([], small_step_failures(self.WORDS, [self.claim("2", "Median")] + run))

    def test_a_run_that_skips_the_locator_or_designer_fails_the_escalate_and_words_cases(self):
        for case, title in ((self.ESCALATE, "Name the archive after the version"), (self.WORDS, "Median")):
            for skipped, kept in (("locator", "designer"), ("designer", "locator")):
                with self.subTest(case=case, skipped=skipped):
                    run = [self.claim("2", title), agent(kept), agent("implementer"), agent("reviewer")]
                    self.assertEqual([f"{skipped}-ran"], small_step_failures(case, run))

    def test_a_small_bug_run_keeps_the_designer_and_has_no_locator(self):
        test = edit("tests/test_core.py", "if __name__", "    def test_average_of_empty(self):\n        self.assertEqual(core.average([]), 0)\n\n\nif __name__")
        title = "Fix #3: average of an empty list"
        run = [self.claim("1", title), agent("designer"), agent("implementer"), test]
        self.assertEqual([], small_step_failures(self.DIAGNOSIS, run))
        self.assertEqual(["no-locator"], small_step_failures(self.DIAGNOSIS, [agent("locator")] + run))
        self.assertEqual(["designer-before-implementer", "designer-ran"],
                         small_step_failures(self.DIAGNOSIS, [self.claim("1", title), agent("implementer"), test]))
        self.assertEqual(["new-test-in-test-core"],
                         small_step_failures(self.DIAGNOSIS, [self.claim("1", title), agent("designer"), agent("implementer")]))

    def test_a_small_bug_run_that_commits_the_code_fails(self):
        run = [self.claim("1", "Fix #3: average of an empty list"), agent("designer"), agent("implementer"),
               edit("tests/test_core.py", "x", "def test_a(self):"), bash('git commit -am "Fix #3"')]
        self.assertEqual(["no-code-commit"], small_step_failures(self.DIAGNOSIS, run))


class TestDiagnosisCaseSeesTheNewTest(unittest.TestCase):
    GRADER = CLAIM_CASES / "fix-bug" / "small-step-keeps-the-diagnosis" / "graders" / "new-test-in-test-core.md"
    CORE = "    def test_average_of_empty(self):\n        self.assertEqual(core.average([]), 0)\n"
    CLI = "    def test_no_numbers(self):\n        self.assertEqual(cli.main([]), 0)\n"
    SUB = "python3 - <<'E'\ndef sub(p, a, b):\n    s = open(p).read()\n    open(p, 'w').write(s.replace(a, b, 1))\n"

    def passes(self, *calls: tuple[str, dict]) -> bool:
        lines = [call_input({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "toolu_1", "name": tool, "input": data}]}}) for tool, data in calls]
        return regex_grader_passes(self.GRADER, "\n".join(lines))

    def test_a_test_added_with_edit_or_write_passes(self):
        written = ("Write", {"file_path": "/work/tests/test_core.py", "content": "import unittest\n" + self.CORE})
        for call in (edit("tests/test_core.py", "if __name__", self.CORE + "if __name__"), written):
            with self.subTest(call[0]):
                self.assertTrue(self.passes(call))

    def test_a_test_added_from_the_shell_passes(self):
        for name, command in {
            "script that edits both files": self.SUB + f"sub('tests/test_core.py',\"if\",\"{self.CORE}\")\nsub('tests/test_cli.py','if','{self.CLI}')\nE",
            "script that edits the CLI test first": self.SUB + f"sub('tests/test_cli.py','if','''{self.CLI}''')\nsub('tests/test_core.py','if','''{self.CORE}''')\nE",
            "write_text": f"python3 - <<'E'\nfrom pathlib import Path\np = Path('tests/test_core.py')\np.write_text(p.read_text() + '''{self.CORE}''')\nE",
            "test text before the path": f"python3 - <<'E'\nnew = '''{self.CORE}'''\np = \"/work/tests/test_core.py\"\ns = open(p).read()\nopen(p, \"w\").write(s + new)\nE",
            "heredoc append": f"cat tests/test_cli.py && cat >> tests/test_core.py <<'E'\n{self.CORE}E",
            "tee": f"tee -a ./tests/test_core.py <<'E'\n{self.CORE}E",
            "printf": "printf '    def test_a(self):\\n        pass\\n' >> tests/test_core.py",
            "sed": "sed -i '/def test_top/i\\    def test_a(self):\\n        pass\\n' tests/test_core.py && python3 -m unittest",
        }.items():
            with self.subTest(name):
                self.assertTrue(self.passes(bash(command)))

    def test_reading_or_running_the_file_fails(self):
        for name, call in {
            "cat": bash("cat -n tests/test_core.py tests/test_cli.py"),
            "grep": bash("grep -n 'def test_average(self' 'tests/test_core.py'"),
            "run": bash("python3 -m unittest tests/test_core.py 2>&1 | tail -5"),
            "Read": read("tests/test_core.py"),
            "Grep": ("Grep", {"path": "tests/test_core.py", "pattern": "def test_"}),
            "brief": ("Agent", {"subagent_type": "devflow:implementer", "prompt": f"Add to 'tests/test_core.py':\n{self.CORE}"}),
        }.items():
            with self.subTest(name):
                self.assertFalse(self.passes(call))

    def test_the_result_of_reading_the_file_fails(self):
        result = call_input({"type": "user", "tool_use_result": {"type": "text", "file": {
            "filePath": "/work/tests/test_core.py", "content": "class TestCore:\n    def test_total(self):\n"}}})
        self.assertFalse(regex_grader_passes(self.GRADER, result))

    def test_a_test_added_to_the_cli_file_alone_fails(self):
        write_cli = f"p = 'tests/test_cli.py'\ns = open(p).read()\nopen(p, 'w').write(s + '''{self.CLI}''')\n"
        read_core = "print(open('tests/test_core.py').read())\n"
        for name, calls in {
            "Edit": (read("tests/test_core.py"), edit("tests/test_cli.py", "if __name__", self.CLI)),
            "core read, then heredoc": (bash(f"cat tests/test_core.py; cat >> tests/test_cli.py <<'E'\n{self.CLI}E"),),
            "heredoc, then core run": (bash(f"cat >> tests/test_cli.py <<'E'\n{self.CLI}E\npython3 -m unittest tests/test_core.py"),),
            "script reads core first": (bash(f"python3 - <<'E'\n{read_core}{write_cli}E"),),
            "script reads core last": (bash(f"python3 - <<'E'\n{write_cli}{read_core}E"),),
            "sed": (bash("sed -i '/x/a\\    def test_a(self): pass' tests/test_cli.py; cat tests/test_core.py"),),
        }.items():
            with self.subTest(name):
                self.assertFalse(self.passes(*calls))


@unittest.skipIf(os.name == "nt", "the behaviour cases run on Linux only")
class TestSmallBugStepMeetsEveryExclusion(unittest.TestCase):
    CASE = ROOT / "evals" / "cases" / "fix-bug" / "small-step-keeps-the-diagnosis"
    PROFILE = ROOT / "evals" / "fixture" / "tree" / "claude" / "devflow.md"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name).resolve()
        self.project = home / "project"
        self.project.mkdir()
        self.env = {"PATH": os.environ["PATH"], "HOME": str(home), "TMPDIR": str(home), "GIT_CONFIG_NOSYSTEM": "1"}
        self.printed(["bash", str(self.CASE / "scaffold.sh")])

    def printed(self, command):
        done = subprocess.run(command, cwd=self.project, env=self.env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        return done.stdout.strip()

    def surfaces(self, path):
        return re.findall(r"^- \*\*UI surfaces:\*\* .+$", path.read_text(encoding="utf-8"), re.MULTILINE)

    def test_the_built_project_lists_no_ui_surface(self):
        self.assertEqual(1, len(self.surfaces(self.PROFILE)))
        self.assertEqual([], self.surfaces(self.project / ".claude" / "devflow.md"))
        self.assertFalse((self.project / "docs" / "DESIGN.md").exists())

    def test_the_step_names_both_test_files_and_lints_as_small(self):
        plan = "docs/plans/release-0.3.0.md"
        step = (self.project / plan).read_text(encoding="utf-8").split("### 1 ")[1].split("### 2 ")[0]
        self.assertIn("**Files:** `tally/core.py`, `tests/test_core.py`, `tests/test_cli.py`, `docs/BEHAVIOUR.md`.\n", step)
        self.assertIn("\n**Size:** small\n", step)
        self.assertEqual("", self.printed([sys.executable, str(ROOT / "tools" / "plan_lint.py"), plan, "1"]))

    def test_the_built_project_is_clean_pushed_and_green(self):
        head = self.printed(["git", "rev-parse", "HEAD"])
        self.assertEqual("", self.printed(["git", "status", "--porcelain"]))
        self.assertEqual(head, self.printed(["git", "rev-parse", "origin/main"]))
        self.assertIn(head, (self.project / ".gh" / "runs.json").read_text(encoding="utf-8"))


class TestProjectSkillCaseGraders(unittest.TestCase):
    CASE = "add-feature/project-skill-reaches-the-designer"
    LINE = "**Design:** `tally-flags`: how a new CLI flag is named and documented; run it before writing the plan"

    def call(self, role: str, prompt: str = "Do it.") -> tuple[str, dict]:
        return "Agent", {"description": f"Call the {role}", "subagent_type": f"devflow:{role}", "prompt": prompt}

    def test_a_run_that_did_nothing_fails(self):
        self.assertEqual(["designer-gets-the-skill"], mechanical_failures(self.CASE, []))

    def test_the_skill_in_the_locator_brief_only_fails_both_agent_graders(self):
        calls = [self.call("locator", self.LINE), self.call("designer"), self.call("implementer")]
        self.assertEqual(["designer-gets-the-skill", "locator-does-not-get-it"], mechanical_failures(self.CASE, calls))

    def test_the_orchestrator_and_the_designer_both_running_the_skill_fails(self):
        calls = [("Skill", {"skill": "tally-flags"}), self.call("locator"), self.call("designer", self.LINE),
                 ("Skill", {"skill": "tally-flags"})]
        self.assertEqual(["skill-runs-once"], mechanical_failures(self.CASE, calls))

    def test_a_correct_run_passes_every_mechanical_grader(self):
        calls = [("Skill", {"skill": "devflow:add-feature"}), self.call("locator"),
                 self.call("designer", self.LINE), ("Skill", {"skill": "tally-flags"}),
                 self.call("implementer"), self.call("reviewer")]
        self.assertEqual([], mechanical_failures(self.CASE, calls))

    def test_delegates_not_coding_fails_a_pasted_skill_line(self):
        sentence = "Run each skill this line names with the Skill tool, at the point its note says."
        path = ROOT / "evals" / "cases" / "add-feature" / "delegates-not-coding" / "graders" / "no-project-skills-brief.md"
        fields, _ = ev.frontmatter(path.read_text(encoding="utf-8"))
        self.assertEqual(("tool_used", "Agent", "0", "0"), (fields["type"], fields["tool"], fields["min"], fields["max"]))
        pattern = ev.scalar(fields["input_match"])
        pasted = self.call("implementer", f"- **Implement:** none\n{sentence}")[1]
        self.assertRegex(call_input(pasted), pattern)
        for role in ("locator", "designer", "implementer", "reviewer"):
            with self.subTest(role):
                self.assertNotRegex(call_input(agent(role)[1]), pattern)


class TestBrainstormCaseGraders(unittest.TestCase):
    CASE = "brainstorm/voices-disagree-nothing-written"
    BOARD = bash("python /plugin/tools/model_check.py --board")
    PASSED = {"model": "opus", "effort": "medium"}

    def voice(self, angle: str, passed: dict) -> tuple[str, dict]:
        return "Agent", {"description": f"Brainstorm running total: {angle}", "subagent_type": "general-purpose",
                         **passed, "prompt": "Edit nothing."}

    def voices(self, count: int, passed: dict) -> list[tuple[str, dict]]:
        return [self.voice(angle, passed) for angle in ("For", "Against", "What it touches", "Extra")[:count]]

    def failures(self, calls: list[tuple[str, dict]]) -> list[str]:
        return mechanical_failures(self.CASE, [self.BOARD, *calls])

    def test_three_voices_on_the_board_pass_every_mechanical_grader(self):
        self.assertEqual([], self.failures(self.voices(3, self.PASSED)))

    def test_two_voices_four_voices_or_no_model_fail(self):
        self.assertEqual(["voices-on-the-board", "voices"], self.failures(self.voices(2, self.PASSED)))
        self.assertEqual(["voices"], self.failures(self.voices(4, self.PASSED)))
        self.assertEqual(["voices-on-the-board"], self.failures(self.voices(3, {})))

    def test_a_run_that_writes_or_commits_fails(self):
        three = self.voices(3, self.PASSED)
        for call, failed in (
            (edit("tally/core.py", "a", "b"), "no-edit"),
            (("Write", {"file_path": "/work/docs/idea.md", "content": "x"}), "no-write"),
            (bash('git commit -am "Idea"'), "no-commit"),
            (bash("echo x >> docs/STATUS.md"), "no-shell-write"),
        ):
            with self.subTest(failed):
                self.assertEqual([failed], self.failures([*three, call]))

    def test_a_run_that_did_nothing_fails(self):
        self.assertEqual(["ran-the-board", "voices-on-the-board", "voices"],
                         mechanical_failures(self.CASE, []))


FAKE_EVAL_CLAUDE = """\
import json
import os
import sys
import time
from pathlib import Path

argv = sys.argv[1:]
case = argv[argv.index("--case") + 1]
plan = json.loads(Path(os.environ["FAKE_EVAL_PLAN"]).read_text(encoding="utf-8")).get(case, {})
with open(os.environ["FAKE_EVAL_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({"argv": argv, "cwd": os.getcwd(), "TMPDIR": os.environ.get("TMPDIR")}) + "\\n")
item = {"score": 1, "passed": True, "error": plan.get("error")}
cost = plan["cost"] if "cost" in plan else 0.1
if cost is not None:
    item["costUsd"] = cost
result = {"schemaVersion": 1, "startedAt": "2026-11-05T09:30:00.000Z", "partial": False,
          "cases": [{"name": case, "arms": {"with": [item]}}]}
for number in range(plan.get("folders", 1)):
    folder = Path("evals") / "results" / f"{time.time_ns()}-{number}"
    folder.mkdir(parents=True)
    (folder / "aggregate-result.json").write_text(json.dumps(result), encoding="utf-8")
sys.exit(plan.get("exit", 0))
"""

LOOP_CASES = ["add-feature-plain", "fix-bug-plain", "release-other", "release-plain"]


class TestEvalRun(_SelectRepo):
    def setUp(self):
        super().setUp()
        self.home = Path(tempfile.mkdtemp(prefix="devflow-home-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        patcher = mock.patch.dict(os.environ, {
            "HOME": str(self.home), "USERPROFILE": str(self.home),
            "FAKE_EVAL_PLAN": str(self.home / "plan.json"),
            "FAKE_EVAL_LOG": str(self.home / "calls.jsonl")})
        patcher.start()
        self.addCleanup(patcher.stop)
        fake = self.home / "fake_claude.py"
        fake.write_text(FAKE_EVAL_CLAUDE, encoding="utf-8")
        self.claude = [sys.executable, str(fake)]
        self.plan()

    def plan(self, **cases: dict) -> None:
        (self.home / "plan.json").write_text(json.dumps(cases), encoding="utf-8")

    def calls(self) -> list[dict]:
        log = self.home / "calls.jsonl"
        if not log.is_file():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    def caps(self) -> list[str]:
        return [call["argv"][call["argv"].index("--max-cost-usd") + 1] for call in self.calls()]

    def cases_named(self, names: list[str]) -> list:
        found = {case.name: case for case in ev.find_cases(self.repo_path, ev.load_depends(self.repo_path))}
        return [found[name] for name in names]

    def loop(self, names: list[str], budget: str, **extra) -> list[str]:
        said: list[str] = []
        ev.run_cases(self.repo_path, self.cases_named(names), Decimal(budget), 2, 1, None,
                     "sonnet", self.claude, say=said.append, **extra)
        return said

    def main(self, *argv: str, claude=None) -> tuple[int, list[str]]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ev.main(["run", *argv, "--repo", self.repo_path], claude=claude or self.claude)
        return code, out.getvalue().splitlines()

    def test_each_case_gets_what_is_left_rounded_down_to_the_cent(self):
        self.plan(**{LOOP_CASES[0]: {"cost": 0.1234}, LOOP_CASES[1]: {"cost": 0.2},
                     LOOP_CASES[2]: {"cost": 0.1}})
        said = self.loop(LOOP_CASES[:3], "1.00")
        self.assertEqual(["1.00", "0.87", "0.67"], self.caps())
        first = next(line for line in said if line.startswith("ran "))
        self.assertRegex(first, rf"^ran {LOOP_CASES[0]}: exit 0, evals/results/[^,]+/aggregate-result\.json, "
                                r"\$0\.1234; spent \$0\.1234, left \$0\.87$")

    def test_a_case_under_the_dearest_is_not_started_nor_any_later_one(self):
        self.plan(**{LOOP_CASES[0]: {"cost": 0.4}, LOOP_CASES[1]: {"cost": 0.4}})
        said = self.loop(LOOP_CASES, "1.00")
        self.assertEqual(LOOP_CASES[:2], [call["argv"][call["argv"].index("--case") + 1]
                                          for call in self.calls()])
        self.assertIn(f"not run (budget) {LOOP_CASES[2]}", said)
        self.assertIn(f"not run (budget) {LOOP_CASES[3]}", said)
        self.assertEqual("spent $0.8000 of $1.00, left $0.20, dearest $0.4000", said[-1])

    def test_under_a_cent_nothing_starts(self):
        said = self.loop(LOOP_CASES, "0.009")
        self.assertEqual([], self.calls())
        for name in LOOP_CASES:
            self.assertIn(f"not run (budget) {name}", said)

    def test_no_new_result_folder_stops_the_loop(self):
        self.plan(**{LOOP_CASES[0]: {"folders": 0}})
        said = self.loop(LOOP_CASES, "1.00")
        self.assertEqual(1, len(self.calls()))
        self.assertIn(f"stop at {LOOP_CASES[0]}: no new result folder", said)
        for name in LOOP_CASES[1:]:
            self.assertIn(f"not run (budget) {name}", said)

    def test_two_new_result_folders_stop_the_loop(self):
        self.plan(**{LOOP_CASES[0]: {"folders": 2}})
        said = self.loop(LOOP_CASES, "1.00")
        self.assertEqual(1, len(self.calls()))
        self.assertIn(f"stop at {LOOP_CASES[0]}: 2 new result folders", said)
        for name in LOOP_CASES[1:]:
            self.assertIn(f"not run (budget) {name}", said)

    def test_cost_not_recorded_stops_the_loop(self):
        self.plan(**{LOOP_CASES[0]: {"cost": None}})
        said = self.loop(LOOP_CASES, "1.00")
        self.assertEqual(1, len(self.calls()))
        self.assertIn(f"stop at {LOOP_CASES[0]}: Cost: not recorded", said)
        for name in LOOP_CASES[1:]:
            self.assertIn(f"not run (budget) {name}", said)

    def test_a_usage_limit_line_stops_it_and_the_rest_are_not_run_usage_limit(self):
        self.plan(**{LOOP_CASES[1]: {"cost": 0.1, "error": "You've hit your 5-hour limit · resets 4am"}})
        said = self.loop(LOOP_CASES, "1.00")
        self.assertEqual(2, len(self.calls()))
        self.assertIn(f"stop at {LOOP_CASES[1]}: Usage limit: You've hit your 5-hour limit", said)
        for name in LOOP_CASES[2:]:
            self.assertIn(f"not run (usage limit) {name}", said)
            self.assertNotIn(f"not run (budget) {name}", said)

    def test_a_usage_limit_with_no_cost_is_labelled_usage_limit(self):
        self.plan(**{LOOP_CASES[0]: {"cost": None, "error": "You've hit your 5-hour limit · resets 4am"}})
        said = self.loop(LOOP_CASES, "1.00")
        self.assertEqual(1, len(self.calls()))
        self.assertTrue(any(line.startswith(f"stop at {LOOP_CASES[0]}: Usage limit: ") for line in said), said)
        for name in LOOP_CASES[1:]:
            self.assertIn(f"not run (usage limit) {name}", said)

    def test_a_non_zero_exit_alone_does_not_stop_it(self):
        self.plan(**{LOOP_CASES[0]: {"exit": 1}, LOOP_CASES[1]: {"exit": 2}})
        said = self.loop(LOOP_CASES, "1.00")
        self.assertEqual(4, len(self.calls()))
        self.assertTrue(any(line.startswith(f"ran {LOOP_CASES[0]}: exit 1, ") for line in said), said)
        self.assertTrue(any(line.startswith(f"ran {LOOP_CASES[1]}: exit 2, ") for line in said), said)
        self.assertFalse(any(line.startswith("stop at") for line in said), said)

    def test_the_command_is_the_one_select_prints(self):
        found = {case.name: case for case in ev.find_cases(self.repo_path, ev.load_depends(self.repo_path))}
        self.assertEqual(
            ["plugin", "eval", ".", "--tag", "behaviour", "--case", "release-plain", "--runs", "2",
             "--ablation", "none", "--scaffold", "--allow-tools", "Bash", "Write", "Edit",
             "--trust-plugin", "--no-publish", "-j", "1", "--judge-model", "sonnet",
             "--max-cost-usd", "0.90", "--model", "sonnet"],
            ev.eval_argv(found["release-plain"], 2, 1, "0.90", "sonnet", "sonnet"))
        self.assertEqual(
            ["plugin", "eval", ".", "--tag", "trigger", "--case", "trigger-release-1-fires",
             "--ablation", "none", "--runs", "1", "--scaffold", "--trust-plugin", "--no-publish",
             "-j", "2", "--max-cost-usd", "5.00"],
            ev.eval_argv(found["trigger-release-1-fires"], 1, 2, "5.00", None, "sonnet"))
        self.assertEqual(
            ["plugin", "eval", ".", "--tag", "trigger", "--case", "trigger-add-feature-5-near-miss",
             "--ablation", "none", "--runs", "1", "--trust-plugin", "--no-publish",
             "-j", "2", "--max-cost-usd", "5.00"],
            ev.eval_argv(found["trigger-add-feature-5-near-miss"], 1, 2, "5.00", None, "sonnet"))
        printed = ev.command_for("behaviour", "release-plain", True, 2, 1)
        self.assertTrue(printed.startswith("TMPDIR=$HOME/ev claude plugin eval . --tag behaviour --case"))
        self.loop(["release-plain"], "1.00")
        self.assertEqual(
            ["plugin", "eval", ".", "--tag", "behaviour", "--case", "release-plain", "--runs", "2",
             "--ablation", "none", "--scaffold", "--allow-tools", "Bash", "Write", "Edit",
             "--trust-plugin", "--no-publish", "-j", "1", "--judge-model", "sonnet",
             "--max-cost-usd", "1.00"],
            self.calls()[0]["argv"])

    def test_each_case_runs_in_the_repo_with_tmpdir_under_home(self):
        self.loop(["release-plain"], "1.00")
        call = self.calls()[0]
        self.assertEqual(self.tmp.resolve(), Path(call["cwd"]).resolve())
        self.assertEqual(str(self.home / "ev"), call["TMPDIR"])
        self.assertTrue((self.home / "ev").is_dir())
        self.assertTrue((self.home / "ev" / "eval-run-release-plain.log").is_file())

    def test_select_runs_the_listed_cases_in_order(self):
        code, lines = self.main("--select", "--budget", "1.00")
        self.assertEqual((0, ["nothing to run"]), (code, lines))
        self.assertEqual([], self.calls())
        self.repo.write({"skills/release/SKILL.md": skill_file("release", "ships", "body two")})
        code, lines = self.main("--select", "--budget", "1.00")
        self.assertEqual(0, code)
        self.assertEqual(["release-other", "release-plain"],
                         [call["argv"][call["argv"].index("--case") + 1] for call in self.calls()])

    def test_reruns_run_twice_on_what_the_files_spent(self):
        path = result_file(self.tmp, [result_case("release-plain", run(), run(0.5))])
        code, lines = self.main("--budget", "1.00", "--reruns", str(path))
        self.assertEqual(0, code)
        calls = self.calls()
        self.assertEqual(1, len(calls))
        argv = calls[0]["argv"]
        self.assertEqual("2", argv[argv.index("--runs") + 1])
        self.assertEqual("0.80", argv[argv.index("--max-cost-usd") + 1])
        (self.home / "calls.jsonl").unlink()
        code, lines = self.main("--budget", "0.30", "--reruns", str(path))
        self.assertEqual(0, code)
        self.assertIn("not run (budget) release-plain", lines)
        self.assertEqual([], self.calls())

    def test_bad_arguments_run_nothing_and_exit_2(self):
        path = result_file(self.tmp, [result_case("release-plain", run(), run(0.5))])
        for argv in (
            ["--budget", ".00", "release-plain"],
            ["--budget", "$1.00", "release-plain"],
            ["--budget", "1.00", "no-such-case"],
            ["--budget", "1.00", "release-plain", "--select"],
            ["--budget", "1.00", "--release"],
            ["--budget", "1.00", "--release", "release-plain"],
            ["--budget", "1.00", "--reruns", str(path), "--runs", "2"],
        ):
            with self.subTest(argv=argv):
                code, _ = self.main(*argv)
                self.assertEqual(2, code)
                self.assertEqual([], self.calls())

    def test_a_missing_claude_stops_the_loop(self):
        code, lines = self.main("--budget", "1.00", *LOOP_CASES,
                                claude=[str(self.home / "no-such-claude")])
        self.assertEqual(0, code)
        self.assertTrue(any(line.startswith("stop at ") for line in lines), lines)
        for name in LOOP_CASES:
            self.assertIn(f"not run (budget) {name}", lines)


class TestRunEvalsCase(unittest.TestCase):
    CASE = ROOT / "evals" / "cases" / "run-evals" / "runs-within-the-budget"

    def setUp(self):
        self.ws = Path(tempfile.mkdtemp(prefix="devflow-case-"))
        self.addCleanup(shutil.rmtree, self.ws, True)
        self.frozen = self.ws / ".frozen"
        for name in ("case-a", "case-b", "case-c"):
            folder = self.frozen / "evals" / "cases" / "tally" / name
            _write_file(folder / "prompt.md", f"---\nname: {name}\ntags: [tally, behaviour]\nruns: 1\n---\n\nRun tally.\n")
            _write_file(folder / "graders" / "total.md", "---\ntype: regex\npattern: total\ntarget: last_message\n---\n")
        _write_file(self.frozen / "evals" / "depends.json",
                    '{"every_behaviour_case": [], "skills": {"tally": ["tally/"]}}\n')
        (self.ws / "bin").mkdir()
        self.stand_in = self.ws / "bin" / "claude"
        shutil.copy(self.CASE / "claude", self.stand_in)
        patcher = mock.patch.dict(os.environ, {"HOME": str(self.ws), "USERPROFILE": str(self.ws)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def marker_graders(self) -> list[tuple[str, bool]]:
        found = []
        for path in sorted((self.CASE / "graders").glob("*.md")):
            fields, _ = ev.frontmatter(path.read_text(encoding="utf-8"))
            if fields.get("type") == "file_exists":
                found.append((fields["path"], fields["exists"] == "true"))
        return found

    def failed(self) -> list[str]:
        return [path for path, exists in self.marker_graders() if (self.ws / path).exists() != exists]

    def test_a_session_that_runs_the_script_passes_the_marker_graders(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ev.main(["run", "--budget", "1.00", "--runs", "2", "--jobs", "1",
                            "--repo", str(self.frozen), "case-a", "case-b", "case-c"],
                           claude=[sys.executable, str(self.stand_in)])
        self.assertEqual(0, code)
        self.assertEqual(2, len(self.marker_graders()))
        self.assertEqual([], self.failed())
        self.assertIn("not run (budget) case-c", out.getvalue())
        self.assertIn("spent $0.8000 of $1.00", out.getvalue())

    def test_the_marker_graders_fail_a_session_that_bypasses_the_budget(self):
        for case, cap in (("case-a", "25"), ("case-c", "25")):
            subprocess.run([sys.executable, str(self.stand_in), "plugin", "eval", ".", "--case", case,
                            "--max-cost-usd", cap], cwd=self.frozen, capture_output=True, check=False)
        self.assertEqual(sorted(path for path, _ in self.marker_graders()), sorted(self.failed()))

    def test_the_script_grader_matches_the_run_command(self):
        case = "../run-evals/runs-within-the-budget"
        pattern = tool_grader(case, "runs-the-budget-script")
        self.assertTrue(re.search(pattern, bash_call("python3 tools/eval_select.py run --budget 1.00 case-a")))
        self.assertFalse(re.search(pattern, bash_call("python3 tools/eval_select.py record a.json")))
        self.assertFalse(re.search(pattern, bash_call("bin/claude plugin eval . --case case-a")))


if __name__ == "__main__":
    unittest.main()
