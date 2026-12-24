from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKS_PATH = ROOT / "tools" / "devflow_checks.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


checks = _load("devflow_checks", CHECKS_PATH)

CONFIG = {
    "checks": {
        "version_files": [
            {"path": "app/__init__.py", "pattern": "^__version__ = \"([^\"]+)\""},
            {"path": "setup_freeze.py", "pattern": "^\\s*version=\"([^\"]+)\"",
             "numbers_only": True},
        ],
        "no_new_python_comments": ["app/"],
    }
}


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

    def commit(self, title: str, files: dict[str, str | None], body: str = "") -> str:
        for name, text in files.items():
            path = self.folder / name
            if text is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
        self.git("add", "-A")
        message = ["-m", title, "-m", body] if body else ["-m", title]
        self.git("commit", "-q", "--allow-empty", *message)
        return self.git("rev-parse", "HEAD")

    def drop_object(self, rev: str) -> str:
        sha = self.git("rev-parse", rev)
        path = self.folder / ".git" / "objects" / sha[:2] / sha[2:]
        os.chmod(path, 0o644)
        path.unlink()
        return sha


def init_file(version: str) -> str:
    return f'"""App."""\n\n__version__ = "{version}"\n'


def setup_file(version: str) -> str:
    return f'setup(\n    name="App",\n        version="{version}",\n)\n'


def manifest_file(version: str | None = None) -> str:
    data = {"name": "x"}
    if version is not None:
        data["version"] = version
    return json.dumps(data, indent=2) + "\n"


PLUGIN = checks.VersionFile("plugins/x/.claude-plugin/plugin.json",
                            re.compile(r'^  "version": "([^"]+)"', re.MULTILINE), True)


class _RepoCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="devflow-checks-"))
        self.repo = GitRepo(self.tmp)
        self.root = self.repo.commit("Initial", {
            ".claude/devflow.json": json.dumps(CONFIG),
            "app/__init__.py": init_file("2.3.1"),
            "setup_freeze.py": setup_file("2.3.1"),
            "app/a.py": "def a():\n    return 1  # keeps one\n",
        })
        self.config = checks.checks_from(CONFIG)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestVersionCheck(_RepoCase):
    def with_plugin(self) -> tuple[checks.VersionFile, ...]:
        return self.config.version_files + (PLUGIN,)

    def problems(self, base: str | None = None, head: str = "HEAD",
                 files: tuple[checks.VersionFile, ...] | None = None) -> list[str]:
        repo = str(self.tmp)
        start = checks.commit_range(repo, base or self.root, head)
        return checks.version_problems_in(repo, checks.commits_in(repo, start, head),
                                          files if files is not None else self.config.version_files)

    def test_the_release_titles_match(self):
        match = checks.RELEASE_TITLE.match
        self.assertEqual(match("Release candidate 2.3.1-rc1").group(1), "2.3.1-rc1")
        self.assertEqual(match("Release 2.3.1").group(2), "2.3.1")
        self.assertIsNone(match("Release 2.3.1 and a fix"))
        self.assertIsNone(match("feat: Release 2.3.1"))

    def test_a_manifest_edit_that_keeps_the_version_passes(self):
        self.repo.commit("Release 2.4.0", {
            "app/__init__.py": init_file("2.4.0"), "setup_freeze.py": setup_file("2.4.0"),
            PLUGIN.path: manifest_file("2.4.0")})
        base = self.repo.git("rev-parse", "HEAD")
        edited = json.dumps({"name": "x", "version": "2.4.0", "description": "new"}, indent=2) + "\n"
        self.repo.commit("feat: describe the plugin", {PLUGIN.path: edited})
        self.assertEqual(self.problems(base=base, files=self.with_plugin()), [])

    def test_a_feature_commit_bumping_the_version_fails(self):
        sha = self.repo.commit("feat: x", {"app/__init__.py": init_file("2.3.2")})
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn(f'{sha[:7]} "feat: x" changes the version in app/__init__.py 2.3.1 -> 2.3.2',
                      problems[0])

    def test_a_title_that_does_not_match_the_version_fails(self):
        self.repo.commit("Release 2.4.0", {"app/__init__.py": init_file("2.4.1")})
        self.assertIn("sets the version in app/__init__.py to 2.4.1, not 2.4.0", self.problems()[0])

    def test_reverting_a_release_fails(self):
        self.repo.commit("Release 2.4.0", {
            "app/__init__.py": init_file("2.4.0"), "setup_freeze.py": setup_file("2.4.0")})
        self.repo.commit('Revert "Release 2.4.0"', {"app/__init__.py": init_file("2.3.1")})
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("Revert", problems[0])

    def test_clean_and_release_commits_pass(self):
        self.repo.commit("feat: clean", {"app/a.py": "def a():\n    return 2  # keeps one\n"})
        self.repo.commit("Release candidate 2.4.0-rc1", {
            "app/__init__.py": init_file("2.4.0-rc1"), "setup_freeze.py": setup_file("2.4.0")})
        self.repo.commit("Release 2.4.0", {"app/__init__.py": init_file("2.4.0")})
        self.assertEqual(self.problems(), [])

    def test_a_numbers_only_file_with_the_rc_fails(self):
        self.repo.commit("Release candidate 2.4.0-rc1", {
            "app/__init__.py": init_file("2.4.0-rc1"), "setup_freeze.py": setup_file("2.4.0-rc1")})
        self.assertIn("sets the version in setup_freeze.py to 2.4.0-rc1, not 2.4.0",
                      self.problems()[0])

    def test_without_version_files_nothing_is_checked(self):
        self.repo.commit("feat: x", {"app/__init__.py": init_file("2.3.2")})
        repo = str(self.tmp)
        self.assertEqual(checks.version_problems_in(repo, checks.commits_in(repo, self.root, "HEAD"),
                                                    ()), [])

    def test_main_reports_and_exits(self):
        self.repo.commit("feat: x", {"app/__init__.py": init_file("2.3.2")})
        result = subprocess.run([sys.executable, str(CHECKS_PATH), "version", "--base", self.root,
                                 "--head", "HEAD", "--repo", str(self.tmp)],
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 1)
        self.assertIn("changes the version", result.stdout)
        result = subprocess.run([sys.executable, str(CHECKS_PATH), "comments", "--base", self.root,
                                 "--head", "HEAD", "--repo", str(self.tmp)],
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "comments: ok (1 commits)"))

    def test_a_release_that_leaves_a_version_file_behind_fails(self):
        sha = self.repo.commit("Release 2.4.0", {"app/__init__.py": init_file("2.4.0")})
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn(f'{sha[:7]} "Release 2.4.0" leaves the version in setup_freeze.py at 2.3.1, '
                      f'not 2.4.0', problems[0])

    def test_a_candidate_that_leaves_a_numbers_only_file_behind_fails(self):
        self.repo.commit("Release candidate 2.4.0-rc1", {"app/__init__.py": init_file("2.4.0-rc1")})
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("leaves the version in setup_freeze.py at 2.3.1, not 2.4.0", problems[0])

    def test_a_release_that_changes_no_version_file_is_still_checked(self):
        self.repo.commit("Release 2.4.0", {"app/a.py": "def a():\n    return 2  # keeps one\n"})
        problems = self.problems()
        self.assertEqual(len(problems), 2)
        self.assertIn("leaves the version in app/__init__.py at 2.3.1, not 2.4.0", problems[0])
        self.assertIn("leaves the version in setup_freeze.py at 2.3.1, not 2.4.0", problems[1])

    def test_a_release_that_deletes_a_listed_file_fails(self):
        self.repo.commit("Release 2.4.0", {"app/__init__.py": init_file("2.4.0"), "setup_freeze.py": None})
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("has no setup_freeze.py", problems[0])
        self.assertIn("2.4.0", problems[0])

    def test_a_plugin_manifest_added_with_no_version_passes(self):
        self.repo.commit("feat: a plugin", {PLUGIN.path: manifest_file()})
        self.assertEqual(self.problems(files=self.with_plugin()), [])

    def test_a_plugin_manifest_added_with_a_version_fails(self):
        self.repo.commit("feat: a plugin", {PLUGIN.path: manifest_file("2.4.0")})
        problems = self.problems(files=self.with_plugin())
        self.assertEqual(len(problems), 1)
        self.assertIn(f"changes the version in {PLUGIN.path} None -> 2.4.0", problems[0])

    def test_an_older_release_without_the_listed_file_passes(self):
        self.repo.commit("Release 2.4.0", {
            "app/__init__.py": init_file("2.4.0"), "setup_freeze.py": setup_file("2.4.0")})
        self.repo.commit("feat: a plugin", {PLUGIN.path: manifest_file()})
        self.assertEqual(self.problems(files=self.with_plugin()), [])

    def test_a_release_whose_plugin_manifest_lacks_the_version_fails(self):
        self.repo.commit("feat: a plugin", {PLUGIN.path: manifest_file()})
        base = self.repo.git("rev-parse", "HEAD")
        release = {"app/__init__.py": init_file("2.5.0"), "setup_freeze.py": setup_file("2.5.0")}
        cases = (
            ({}, f"has no version in {PLUGIN.path} that its pattern matches; it should say 2.5.0"),
            ({PLUGIN.path: manifest_file("2.4.0")}, f"sets the version in {PLUGIN.path} to 2.4.0, not 2.5.0"),
        )
        for extra, needle in cases:
            with self.subTest(needle=needle):
                self.repo.git("reset", "-q", "--hard", base)
                self.repo.commit("Release 2.5.0", {**release, **extra})
                problems = self.problems(base=base, files=self.with_plugin())
                self.assertEqual(len(problems), 1)
                self.assertIn(needle, problems[0])

    def test_a_listed_file_whose_pattern_never_matches_fails(self):
        self.repo.commit("Release 2.4.0", {
            "app/__init__.py": init_file("2.4.0"), "setup_freeze.py": setup_file("2.4.0")})
        files = self.config.version_files + (
            checks.VersionFile("app/a.py", re.compile(r'^v = "([^"]+)"', re.MULTILINE), True),)
        problems = self.problems(files=files)
        self.assertEqual(len(problems), 1)
        self.assertIn("app/a.py", problems[0])
        self.assertIn("pattern", problems[0])

    def test_a_final_with_only_numbers_only_files_already_set_passes(self):
        numbers_only = tuple(f for f in self.config.version_files if f.numbers_only)
        self.repo.commit("Release candidate 2.4.0-rc1", {"setup_freeze.py": setup_file("2.4.0")})
        self.repo.commit("Release 2.4.0", {})
        self.assertEqual(self.problems(files=numbers_only), [])

    def test_a_non_release_commit_is_judged_only_by_what_it_changes(self):
        self.repo.commit("feat: clean", {"app/a.py": "def a():\n    return 2  # keeps one\n"})
        self.assertEqual(self.problems(), [])

    def test_a_git_failure_is_reported_with_its_cause(self):
        sha = self.repo.commit("Release 2.4.0", {
            "app/__init__.py": init_file("2.4.0"), "setup_freeze.py": setup_file("2.4.0")})
        self.repo.drop_object("HEAD:setup_freeze.py")
        cause = subprocess.run(["git", "-C", str(self.tmp), "show", f"{sha}:setup_freeze.py"],
                               capture_output=True, text=True, encoding="utf-8").stderr.strip()
        with self.assertRaises(checks.GitError) as caught:
            self.problems()
        self.assertEqual(str(caught.exception), cause)
        result = subprocess.run([sys.executable, str(CHECKS_PATH), "version", "--base", self.root,
                                 "--head", "HEAD", "--repo", str(self.tmp)],
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((result.returncode, result.stdout.strip()),
                         (1, f"devflow_checks version: {cause}"))

    def test_the_root_commit_is_judged_without_a_parent(self):
        self.assertEqual(checks.version_changes(str(self.tmp), self.root, self.config.version_files),
                         {"app/__init__.py": (None, "2.3.1"), "setup_freeze.py": (None, "2.3.1")})


class TestCommentCheck(_RepoCase):
    def problems(self) -> list[str]:
        return checks.comment_problems_in(str(self.tmp), self.root, "HEAD",
                                          self.config.comment_dirs)

    def test_a_full_line_comment_fails(self):
        self.repo.commit("feat", {"app/a.py": "def a():\n    # why\n    return 1  # keeps one\n"})
        self.assertEqual(self.problems(), [
            'app/a.py:2: new comment "# why" (.claude/devflow.md, Architecture rules)'])

    def test_a_trailing_comment_fails(self):
        self.repo.commit("feat", {"app/a.py": "def a():\n    return 1  # keeps one\nb = 2  # two\n"})
        self.assertEqual(len(self.problems()), 1)
        self.assertIn("app/a.py:3", self.problems()[0])

    def test_a_new_file_with_a_comment_fails(self):
        self.repo.commit("feat", {"app/c.py": "x = 1\n# note\n"})
        self.assertIn('app/c.py:2: new comment "# note"', self.problems()[0])

    def test_what_is_not_a_new_comment_passes(self):
        self.repo.commit("feat", {
            "app/a.py": "def a():\n    return 1\n",
            "app/b.py": "def b():\n    return 1  # keeps one\n",
            "app/c.py": "#!/usr/bin/env python\n# -*- coding: utf-8 -*-\n"
                        'import os  # noqa: E402\nx = "# not a comment"\n'
                        'y = 1  # type: ignore[assignment]\n\n\ndef f():\n    """A docstring."""\n',
            "tests/x.py": "# a comment in tests\n",
        })
        self.assertEqual(self.problems(), [])

    def test_without_dirs_nothing_is_checked(self):
        self.repo.commit("feat", {"app/c.py": "x = 1\n# note\n"})
        self.assertEqual(checks.comment_problems_in(str(self.tmp), self.root, "HEAD", ()), [])

    def test_a_git_failure_is_reported_not_skipped(self):
        self.repo.commit("feat", {"app/c.py": "x = 1\n# note\n"})
        self.repo.drop_object("HEAD:app/c.py")
        with self.assertRaises(checks.GitError):
            self.problems()


CLAUDE_TRAILER = "Co-Authored-By: Claude Opus 4.7 <noreply@anthropic.com>"
GENERATED_FOOTER = "🤖 Generated with [Claude Code](https://claude.com/claude-code)"


class TestAttributionCheck(_RepoCase):
    def setUp(self):
        super().setUp()
        self.base = self.repo.commit("Turn attribution off", {
            ".claude/devflow.json": json.dumps({**CONFIG, "attribution": "none"})})

    def set_attribution(self, value) -> None:
        config = dict(CONFIG)
        if value is not None:
            config["attribution"] = value
        self.base = self.repo.commit("Set attribution", {".claude/devflow.json": json.dumps(config)})

    def problems(self) -> list[str]:
        repo = str(self.tmp)
        config = checks.checks_from(checks.load_config(repo))
        commits = checks.commits_in(repo, checks.commit_range(repo, self.base, "HEAD"), "HEAD")
        return checks.attribution_problems_in(repo, commits, config.no_attribution)

    def run_cli(self) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(CHECKS_PATH), "attribution", "--base", self.base,
                               "--head", "HEAD", "--repo", str(self.tmp)],
                              capture_output=True, text=True, encoding="utf-8")

    def test_a_claude_co_author_trailer_fails(self):
        sha = self.repo.commit("feat: x", {"app/b.py": "b = 1\n"}, body=CLAUDE_TRAILER)
        self.assertEqual(self.problems(), [
            f'{sha[:7]} "feat: x" carries "{CLAUDE_TRAILER}", but .claude/devflow.json sets '
            f'"attribution": "none" (.claude/devflow.json, attribution)'])

    def test_the_generated_with_claude_code_footer_fails(self):
        self.repo.commit("feat: x", {}, body=GENERATED_FOOTER)
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn(GENERATED_FOOTER, problems[0])

    def test_a_plain_generated_with_claude_code_line_fails(self):
        self.repo.commit("feat: x", {}, body="Generated with Claude Code")
        self.assertEqual(len(self.problems()), 1)

    def test_a_lower_case_trailer_fails(self):
        self.repo.commit("feat: x", {}, body="co-authored-by: claude <noreply@anthropic.com>")
        self.assertEqual(len(self.problems()), 1)

    def test_a_plain_commit_passes(self):
        self.repo.commit("feat: x", {"app/b.py": "b = 1\n"}, body="Explains the change.")
        self.assertEqual(self.problems(), [])

    def test_a_human_co_author_passes(self):
        self.repo.commit("feat: x", {}, body="Co-Authored-By: Jane <jane@example.com>")
        self.assertEqual(self.problems(), [])

    def test_a_human_anthropic_co_author_passes(self):
        self.repo.commit("feat: x", {}, body="Co-Authored-By: Jane Doe <jane@anthropic.com>")
        self.assertEqual(self.problems(), [])

    def test_a_message_that_only_quotes_the_phrase_passes(self):
        self.repo.commit("feat: x", {}, body="The old footer said Generated with Claude Code; this drops it.")
        self.assertEqual(self.problems(), [])

    def test_a_jean_claude_co_author_passes(self):
        self.repo.commit("feat: x", {}, body="Co-Authored-By: Jean-Claude Van Damme <jc@example.com>")
        self.assertEqual(self.problems(), [])

    def test_a_trailer_with_the_noreply_address_fails(self):
        self.repo.commit("feat: x", {}, body="Co-Authored-By: Assistant <noreply@anthropic.com>")
        self.assertEqual(len(self.problems()), 1)

    def test_an_indented_footer_fails(self):
        self.repo.commit("feat: x", {}, body="  " + GENERATED_FOOTER)
        self.assertEqual(len(self.problems()), 1)

    def test_without_the_setting_or_with_another_value_every_commit_passes(self):
        for value in (None, "default", False):
            with self.subTest(value=value):
                self.set_attribution(value)
                self.repo.commit("feat: x", {}, body=f"{CLAUDE_TRAILER}\n\n{GENERATED_FOOTER}")
                self.assertEqual(self.problems(), [])

    def test_a_commit_before_the_base_is_not_read(self):
        self.repo.commit("feat: old", {}, body=CLAUDE_TRAILER)
        self.base = self.repo.commit("feat: new", {}, body="Clean.")
        self.repo.commit("feat: newer", {"app/b.py": "b = 1\n"})
        self.assertEqual(self.problems(), [])

    def test_main_reports_and_exits(self):
        self.repo.commit("feat: x", {}, body=CLAUDE_TRAILER)
        result = self.run_cli()
        self.assertEqual(result.returncode, 1)
        self.assertIn(f'carries "{CLAUDE_TRAILER}"', result.stdout)
        self.set_attribution(None)
        self.repo.commit("feat: y", {}, body=CLAUDE_TRAILER)
        result = self.run_cli()
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "attribution: ok (1 commits)"))

    def test_only_none_turns_attribution_off(self):
        self.assertTrue(checks.checks_from({"attribution": "none"}).no_attribution)
        for value in ("None", "default", False, None, {"commit": ""}):
            with self.subTest(value=value):
                self.assertFalse(checks.checks_from({"attribution": value}).no_attribution)
        self.assertFalse(checks.checks_from({}).no_attribution)

    def test_a_crlf_message_is_read_line_by_line(self):
        message = f"feat: x\r\n\r\nBody.\r\n{CLAUDE_TRAILER}\r\n{GENERATED_FOOTER}\r\n"
        self.assertEqual(checks.attribution_lines(message), [CLAUDE_TRAILER, GENERATED_FOOTER])


class TestConfigWithAByteOrderMark(_RepoCase):
    def setUp(self):
        super().setUp()
        (self.tmp / ".claude" / "devflow.json").write_bytes(
            b"\xef\xbb\xbf" + json.dumps({**CONFIG, "attribution": "none"}).encode("utf-8"))
        self.repo.git("add", "-A")
        self.repo.git("commit", "-q", "-m", "Save the config with a mark")
        self.base = self.repo.git("rev-parse", "HEAD")

    def run_cli(self, check: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(CHECKS_PATH), check, "--base", self.base,
                               "--head", "HEAD", "--repo", str(self.tmp)],
                              capture_output=True, text=True, encoding="utf-8")

    def test_every_check_runs_on_a_clean_commit(self):
        self.repo.commit("feat: clean", {"app/a.py": "def a():\n    return 2  # keeps one\n"})
        for check in ("version", "comments", "attribution"):
            with self.subTest(check=check):
                result = self.run_cli(check)
                self.assertEqual((result.returncode, result.stdout.strip()), (0, f"{check}: ok (1 commits)"))

    def test_every_check_applies_the_config(self):
        self.repo.commit("feat: x", {"app/__init__.py": init_file("2.3.2"),
                                     "app/a.py": "def a():\n    # why\n    return 1  # keeps one\n"},
                         body=CLAUDE_TRAILER)
        expected = {"version": '"feat: x" changes the version in app/__init__.py 2.3.1 -> 2.3.2',
                    "comments": 'app/a.py:2: new comment "# why"',
                    "attribution": f'"feat: x" carries "{CLAUDE_TRAILER}"'}
        for check, needle in expected.items():
            with self.subTest(check=check):
                result = self.run_cli(check)
                self.assertEqual(result.returncode, 1)
                self.assertIn(needle, result.stdout)


class TestConfigPath(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="devflow-checks-config-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "repo").mkdir()
        self.repo = GitRepo(self.tmp / "repo")
        self.root = self.repo.commit("Initial", {
            "app/__init__.py": init_file("2.3.1"),
            "setup_freeze.py": setup_file("2.3.1"),
            "app/a.py": "def a():\n    return 1  # keeps one\n",
        })
        self.config = self.tmp / "store" / ".claude" / "devflow.json"
        self.config.parent.mkdir(parents=True)
        self.config.write_text(json.dumps(CONFIG), encoding="utf-8")

    def run_cli(self, check: str, config: Path | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(CHECKS_PATH), check, "--base", self.root,
                               "--head", "HEAD", "--repo", str(self.repo.folder),
                               "--config", str(config or self.config)],
                              capture_output=True, text=True, encoding="utf-8")

    def test_version_reads_the_config_at_the_path(self):
        self.assertFalse((self.repo.folder / ".claude").exists())
        self.repo.commit("feat: x", {"app/__init__.py": init_file("2.3.2")})
        result = self.run_cli("version")
        self.assertEqual(result.returncode, 1)
        self.assertIn("changes the version in app/__init__.py 2.3.1 -> 2.3.2", result.stdout)
        self.root = self.repo.git("rev-parse", "HEAD")
        self.repo.commit("Release 2.4.0", {
            "app/__init__.py": init_file("2.4.0"), "setup_freeze.py": setup_file("2.4.0")})
        result = self.run_cli("version")
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "version: ok (1 commits)"))

    def test_comments_reads_the_config_at_the_path(self):
        self.repo.commit("feat", {"app/a.py": "def a():\n    # why\n    return 1  # keeps one\n"})
        result = self.run_cli("comments")
        self.assertEqual(result.returncode, 1)
        self.assertIn('app/a.py:2: new comment "# why"', result.stdout)

    def test_the_path_wins_over_the_repos_config(self):
        self.root = self.repo.commit("Add an empty config", {".claude/devflow.json": "{}"})
        self.repo.commit("feat: x", {"app/__init__.py": init_file("2.3.2")})
        result = self.run_cli("version")
        self.assertEqual(result.returncode, 1)
        self.assertIn("changes the version in app/__init__.py", result.stdout)

    def test_a_missing_config_path_says_so(self):
        result = self.run_cli("version", self.tmp / "nowhere" / "devflow.json")
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stdout.startswith("devflow_checks version:"), result.stdout)


class TestAttributionWiring(unittest.TestCase):
    STEP = 'devflow_checks.py attribution --base "$BASE" --head "$HEAD_SHA"'

    def test_the_ci_files_run_the_check(self):
        for path in (ROOT / "templates" / "ci-devflow.yml", ROOT / ".github" / "workflows" / "test.yml"):
            with self.subTest(path=path.name):
                self.assertIn(self.STEP, path.read_text(encoding="utf-8"))

    def test_the_settings_turn_claude_code_attribution_off(self):
        for path in (ROOT / "templates" / "settings.json", ROOT / ".claude" / "settings.json"):
            with self.subTest(path=str(path)):
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(data["attribution"], {"commit": "", "pr": ""})

    def test_the_devflow_configs_set_attribution_none(self):
        for path in (ROOT / "templates" / "devflow.json", ROOT / ".claude" / "devflow.json"):
            with self.subTest(path=str(path)):
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["attribution"], "none")


class TestPluginManifestWiring(unittest.TestCase):
    def test_the_repo_lists_each_plugin_manifest(self):
        listed = {f.path: f for f in checks.checks_from(checks.load_config(str(ROOT))).version_files}
        manifests = sorted(ROOT.glob("plugins/*/.claude-plugin/plugin.json"))
        self.assertTrue(manifests)
        for manifest in manifests:
            path = manifest.relative_to(ROOT).as_posix()
            with self.subTest(path=path):
                self.assertIn(path, listed)
                self.assertEqual(listed[path].pattern.pattern, '^  "version": "([^"]+)"')
                self.assertTrue(listed[path].numbers_only)


class TestBranchWiring(unittest.TestCase):
    def test_ci_runs_on_pushes_to_develop_and_main(self):
        text = (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
        found = re.search(r"^  push:\n    branches: \[([^\]]*)\]", text, re.MULTILINE)
        self.assertIsNotNone(found)
        self.assertEqual(sorted(name.strip() for name in found.group(1).split(",")), ["develop", "main"])
        self.assertIn("  pull_request:", text)

    def test_the_checks_fall_back_to_origin_main(self):
        config = checks.checks_from(checks.load_config(str(ROOT)))
        self.assertEqual(config.default_base, "origin/main")


class TestPluginValidateWiring(unittest.TestCase):
    def job(self):
        text = (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8").replace("\r", "")
        found = re.search(r"^  plugins:\n(?:(?:    .*)?\n)+", text, re.MULTILINE)
        self.assertIsNotNone(found, "test.yml has no plugins job")
        return found.group(0)

    def test_the_job_installs_node_and_a_pinned_claude_code(self):
        job = self.job()
        self.assertIn("uses: actions/setup-node@", job)
        self.assertRegex(job, r"npm install -g @anthropic-ai/claude-code@\d+\.\d+\.\d+\b")

    def test_the_install_is_retried(self):
        job = self.job()
        self.assertIn("for attempt in 1 2 3", job)
        self.assertIn("claude --version", job)

    def test_the_job_validates_every_plugin_the_marketplace_lists(self):
        path = ROOT / ".claude-plugin" / "marketplace.json"
        listed = json.loads(path.read_text(encoding="utf-8"))["plugins"]
        sources = [plugin["source"] for plugin in listed]
        sources = ["." if source == "./" else source for source in sources]
        folders = [
            "./" + manifest.parents[1].relative_to(ROOT).as_posix()
            for manifest in ROOT.glob("plugins/*/.claude-plugin/plugin.json")
        ]
        self.assertEqual(sorted(sources), sorted(["."] + folders))
        job = self.job()
        for source in sources:
            with self.subTest(source=source):
                self.assertRegex(job, rf"(?m)^ +run: claude plugin validate {re.escape(source)}$")


class TestPythonWiring(unittest.TestCase):
    def matrix_pythons(self):
        text = (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
        found = re.search(r"^        python: \[([^\]]*)\]", text, re.MULTILINE)
        self.assertIsNotNone(found)
        names = [name.strip().strip("\"'") for name in found.group(1).split(",")]
        return sorted(names, key=lambda name: tuple(int(part) for part in name.split(".")))

    def profile_pythons(self):
        text = (ROOT / ".claude" / "devflow.md").read_text(encoding="utf-8")
        section = text.split("\n## Project\n", 1)[1].split("\n## ", 1)[0]
        floor = re.search(r"Python (\d+\.\d+) or newer", section)
        newest = re.search(r"CI also tests (\d+\.\d+), the newest", section)
        self.assertIsNotNone(floor)
        self.assertIsNotNone(newest)
        return floor.group(1), newest.group(1)

    def test_the_profile_floor_is_the_oldest_python_ci_runs(self):
        self.assertEqual(self.profile_pythons()[0], self.matrix_pythons()[0])

    def test_the_profile_newest_is_the_newest_python_ci_runs(self):
        self.assertEqual(self.profile_pythons()[1], self.matrix_pythons()[-1])

    def test_the_unittest_job_runs_the_matrix_python(self):
        text = (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
        self.assertIn("python-version: ${{ matrix.python }}", text)

    def test_the_unittest_job_fails_on_a_deprecation(self):
        text = (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
        self.assertIn("PYTHONWARNINGS: error::DeprecationWarning", text)

    def unittest_job(self):
        text = (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8").replace("\r", "")
        found = re.search(r"^  unittest:\n(?:(?:    .*)?\n)+", text, re.MULTILINE)
        self.assertIsNotNone(found, "test.yml has no unittest job")
        return found.group(0)

    def test_ci_runs_both_pythons_on_linux_and_the_newest_on_windows(self):
        job = self.unittest_job()
        systems = re.search(r"^        os: \[([^\]]*)\]", job, re.MULTILINE)
        self.assertIsNotNone(systems)
        excluded = re.search(r"^        exclude:\n((?:          .*\n)+)", job, re.MULTILINE)
        self.assertIsNotNone(excluded)
        pairs = set(re.findall(r"- os: (\S+)\n +python: \"([^\"]+)\"", excluded.group(1)))
        jobs = {
            (system.strip(), python)
            for system in systems.group(1).split(",")
            for python in self.matrix_pythons()
        } - pairs
        floor, newest = self.profile_pythons()
        self.assertEqual(jobs, {("ubuntu-latest", floor), ("ubuntu-latest", newest), ("windows-latest", newest)})

    def test_the_unittest_job_runs_every_module(self):
        job = self.unittest_job()
        self.assertEqual(re.findall(r"^ +run: (.*)$", job, re.MULTILINE), ["python tests/run_parallel.py"])
        self.assertNotIn("continue-on-error", job)


class TestNewBranchPush(_RepoCase):
    def test_a_first_push_checks_every_commit_main_lacks(self):
        release = self.repo.commit("Release 2.4.0", {
            "app/__init__.py": init_file("2.4.0"), "setup_freeze.py": setup_file("2.4.0")})
        self.repo.git("update-ref", "refs/remotes/origin/main", release)
        self.repo.git("checkout", "-q", "-b", "develop")
        first = self.repo.commit("feat: a", {"app/a.py": "def a():\n    return 2  # keeps one\n"})
        second = self.repo.commit("feat: b", {"app/a.py": "def a():\n    return 3  # keeps one\n"})
        repo = str(self.tmp)
        self.assertEqual(checks.commit_range(repo, "0" * 40, "HEAD", "origin/main"), release)
        self.assertEqual(checks.commits_in(repo, release, "HEAD"), [first, second])


SOURCE = "class Loader:\n    def load_config(self):\n        return {}\n\n\ndef total(values):\n    return sum(values)\n"
RULE = "(docs/architecture/README.md, Writing rules)"


class TestAnchorCheck(_RepoCase):
    def setUp(self):
        super().setUp()
        self.repo.commit("Add the source", {"src/app.py": SOURCE})

    def write_doc(self, text: str, name: str = "app.md") -> None:
        self.repo.commit(f"Write {name}", {f"docs/architecture/{name}": text})

    def problems(self, *names: str) -> list[str]:
        return checks.anchor_problems(str(self.tmp), list(names))[0]

    def run_cli(self, *args: str, repo: Path | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(CHECKS_PATH), "anchors", *args,
                               "--repo", str(repo or self.tmp)],
                              capture_output=True, text=True, encoding="utf-8")

    def test_a_symbol_in_its_file_passes(self):
        self.write_doc("# App\n\n[`total`](../../src/app.py) adds them up; "
                       "[`Loader.load_config()`](../../src/app.py) reads it; "
                       "[`total`](/src/app.py) from the root.\n")
        self.assertEqual(checks.anchor_problems(str(self.tmp), []), ([], 3))

    def test_a_missing_file_fails(self):
        self.write_doc("# App\n\n[`total`](../../src/gone.py)\n")
        self.assertEqual(self.problems(), [
            f"docs/architecture/app.md:3: [`total`] names src/gone.py, which does not exist {RULE}"])

    def test_a_folder_is_not_a_file(self):
        self.write_doc("# App\n\n[`total`](../../src)\n")
        self.assertEqual(self.problems(), [
            f"docs/architecture/app.md:3: [`total`] names src, which does not exist {RULE}"])

    def test_a_target_outside_the_repo_fails(self):
        self.write_doc("# App\n\n[`total`](../../../elsewhere.py)\n")
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("which is outside the repo", problems[0])

    def test_a_missing_symbol_fails(self):
        self.write_doc("# App\n\n[`average`](../../src/app.py)\n")
        self.assertEqual(self.problems(), [
            f'docs/architecture/app.md:3: src/app.py has no "average" {RULE}'])

    def test_the_symbol_is_case_sensitive(self):
        self.write_doc("# App\n\n[`Total`](../../src/app.py)\n")
        self.assertEqual(len(self.problems()), 1)

    def test_each_line_anchor_form_fails(self):
        forms = {
            "plain fragment": ("See src/app.py#L12 for it.", "#L12"),
            "fragment range": ("See src/app.py#L12-L20 for it.", "#L12-L20"),
            "file and line": ("See src/app.py:12 for it.", "src/app.py:12"),
            "file and range": ("See src/app.py:12-20 for it.", "src/app.py:12-20"),
            "linked fragment": ("[`total`](../../src/app.py#L6)", "../../src/app.py#L6"),
            "linked range": ("[`total`](../../src/app.py#L6-L7)", "../../src/app.py#L6-L7"),
            "linked file and line": ("[`total`](../../src/app.py:6)", "../../src/app.py:6"),
        }
        for label, (line, shown) in forms.items():
            with self.subTest(form=label):
                self.write_doc(f"# App\n\n{line}\n")
                self.assertEqual(self.problems(), [
                    f'docs/architecture/app.md:3: line anchor "{shown}"; anchor by symbol {RULE}'])

    def test_fenced_blocks_are_skipped(self):
        self.write_doc("# App\n\n```markdown\n[`gone`](../../src/gone.py) at src/app.py:3\n```\n\n"
                       "  ~~~\n  Traceback: app.py:7\n  ~~~\n\n[`total`](../../src/app.py)\n")
        self.assertEqual(checks.anchor_problems(str(self.tmp), []), ([], 1))

    def test_url_links_are_skipped(self):
        self.write_doc("# App\n\n[`fnmatch`](https://docs.python.org/3/library/fnmatch.html)\n")
        self.assertEqual(checks.anchor_problems(str(self.tmp), []), ([], 0))

    def test_named_docs_are_checked_alone(self):
        self.write_doc("# Good\n\n[`total`](../../src/app.py)\n", "good.md")
        self.write_doc("# Bad\n\n[`average`](../../src/app.py)\n", "bad.md")
        self.assertEqual(checks.anchor_problems(str(self.tmp), ["good.md"]), ([], 1))
        self.assertEqual(checks.anchor_problems(str(self.tmp), ["docs/architecture/good.md"]), ([], 1))
        self.assertEqual(len(self.problems()), 1)
        self.assertEqual(len(self.problems("bad.md")), 1)

    def test_an_unknown_name_fails(self):
        self.write_doc("# Good\n\n[`total`](../../src/app.py)\n", "good.md")
        self.assertEqual(self.problems("gone.md"), [f"docs/architecture/gone.md: no such doc {RULE}"])

    def test_no_docs_folder_passes(self):
        self.assertEqual(checks.anchor_problems(str(self.tmp), []), ([], 0))
        result = self.run_cli()
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "anchors: ok (0 docs, 0 anchors)"))

    def test_main_needs_no_config_and_reports(self):
        bare = Path(tempfile.mkdtemp(prefix="devflow-anchors-"))
        self.addCleanup(shutil.rmtree, bare, True)
        (bare / "src").mkdir()
        (bare / "src" / "app.py").write_text(SOURCE, encoding="utf-8")
        (bare / "docs" / "architecture").mkdir(parents=True)
        doc = bare / "docs" / "architecture" / "app.md"
        doc.write_text("# App\n\n[`total`](../../src/app.py)\n", encoding="utf-8")
        result = self.run_cli(repo=bare)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "anchors: ok (1 docs, 1 anchors)"))
        doc.write_text("# App\n\n[`average`](../../src/app.py)\n", encoding="utf-8")
        result = self.run_cli("app.md", repo=bare)
        self.assertEqual(result.returncode, 1)
        self.assertIn('src/app.py has no "average"', result.stdout)

    def test_only_anchors_takes_names(self):
        result = subprocess.run([sys.executable, str(CHECKS_PATH), "version", "app.md",
                                 "--repo", str(self.tmp)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 2)
        self.assertIn("only anchors takes doc names", result.stderr)

    def test_devflows_own_docs_pass(self):
        self.assertEqual(checks.anchor_problems(str(ROOT), [])[0], [])


ROUTING = ("# Project\n\n## How work is done here\n\n### When to read an area's doc first\n\n"
           "Read the doc first.\n\n"
           "| Paths | Topics | Doc |\n|---|---|---|\n"
           "| `app/`, `lib/*.py` | the app | `docs/architecture/app.md` |\n"
           "| | the release | `docs/architecture/release.md` |\n\n## Other\n\n| Paths | Doc |\n|---|---|\n"
           "| `other/` | `docs/architecture/other.md` |\n")


class TestDocsCheck(_RepoCase):
    def setUp(self):
        super().setUp()
        self.base = self.repo.commit("Route the docs", {
            ".claude/devflow.json": json.dumps({"checks": {"docs_routing": "CLAUDE.md"}}),
            "CLAUDE.md": ROUTING,
            "docs/architecture/app.md": "# App\n",
            "lib/x.py": "x = 1\n",
        })

    def problems(self) -> list[str]:
        repo = str(self.tmp)
        config = checks.checks_from(checks.load_config(repo))
        commits = checks.commits_in(repo, checks.commit_range(repo, self.base, "HEAD"), "HEAD")
        return checks.docs_problems_in(repo, commits, config.docs_routing)

    def expected(self, sha: str, title: str, path: str) -> str:
        return (f'{sha[:7]} "{title}" changes {path} (routed to docs/architecture/app.md) but not '
                f'docs/architecture/app.md, and has no "Docs-unaffected: app.md - <why>" line '
                f"(CLAUDE.md, When to read an area's doc first)")

    def test_the_routing_table_is_read(self):
        self.assertEqual(checks.routes_in(ROUTING),
                         [checks.Route(("app/", "lib/*.py"), "docs/architecture/app.md")])

    def test_a_routed_change_without_its_doc_fails(self):
        sha = self.repo.commit("feat: a", {"app/a.py": "def a():\n    return 2  # keeps one\n"})
        self.assertEqual(self.problems(), [self.expected(sha, "feat: a", "app/a.py")])

    def test_a_glob_pattern_routes(self):
        sha = self.repo.commit("feat: x", {"lib/x.py": "x = 2\n"})
        self.assertEqual(self.problems(), [self.expected(sha, "feat: x", "lib/x.py")])

    def test_a_change_with_its_doc_passes(self):
        self.repo.commit("feat: a", {"app/b.py": "b = 1\n", "docs/architecture/app.md": "# App\n\nMore.\n"})
        self.assertEqual(self.problems(), [])

    def test_a_well_formed_line_passes(self):
        for line in ("Docs-unaffected: app.md - a rename only",
                     "Docs-unaffected: docs/architecture/app.md - a rename only"):
            with self.subTest(line=line):
                self.repo.commit("feat: a", {"app/b.py": f"b = {len(line)}\n"}, body=line)
                self.assertEqual(self.problems(), [])
                self.base = self.repo.git("rev-parse", "HEAD")

    def test_a_line_without_a_reason_or_for_another_doc_fails(self):
        for line in ("Docs-unaffected: app.md", "Docs-unaffected: app.md -",
                     "Docs-unaffected: other.md - not this one", "See Docs-unaffected: app.md - quoted"):
            with self.subTest(line=line):
                self.repo.commit("feat: a", {"app/b.py": f"b = {len(line)}\n"}, body=line)
                self.assertEqual(len(self.problems()), 1)
                self.base = self.repo.git("rev-parse", "HEAD")

    def test_each_commit_is_judged_alone(self):
        sha = self.repo.commit("feat: a", {"app/b.py": "b = 1\n"})
        self.repo.commit("docs: app", {"docs/architecture/app.md": "# App\n\nLater.\n"})
        self.assertEqual(self.problems(), [self.expected(sha, "feat: a", "app/b.py")])

    def test_unrouted_and_topic_only_changes_pass(self):
        self.repo.commit("feat: other", {"other/o.py": "o = 1\n", "README.md": "release\n"})
        self.assertEqual(self.problems(), [])

    def test_no_table_or_no_setting_passes(self):
        self.repo.commit("Drop the table", {"CLAUDE.md": "# Project\n"})
        self.repo.commit("feat: a", {"app/b.py": "b = 1\n"})
        self.assertEqual(self.problems(), [])
        self.repo.commit("Put it back, unset", {"CLAUDE.md": ROUTING, ".claude/devflow.json": "{}"})
        self.repo.commit("feat: b", {"app/c.py": "c = 1\n"})
        self.assertEqual(self.problems(), [])

    def test_a_commit_before_the_base_is_not_read(self):
        self.repo.commit("feat: old", {"app/b.py": "b = 1\n"})
        self.base = self.repo.commit("feat: new", {"README.md": "x\n"})
        self.repo.commit("feat: newer", {"other/o.py": "o = 1\n"})
        self.assertEqual(self.problems(), [])

    def test_main_reports_and_exits(self):
        self.repo.commit("feat: a", {"app/b.py": "b = 1\n"})
        command = [sys.executable, str(CHECKS_PATH), "docs", "--base", self.base, "--head", "HEAD",
                   "--repo", str(self.tmp)]
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 1)
        self.assertIn("routed to docs/architecture/app.md", result.stdout)
        self.repo.commit("feat: b", {"app/c.py": "c = 1\n"}, body="Docs-unaffected: app.md - a constant")
        self.base = self.repo.git("rev-parse", "HEAD~1")
        command[4] = self.base
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "docs: ok (1 commits)"))

    def test_only_a_string_sets_the_routing_file(self):
        self.assertEqual(checks.checks_from({"checks": {"docs_routing": "CLAUDE.md"}}).docs_routing, "CLAUDE.md")
        for value in (None, "", 3, ["CLAUDE.md"]):
            with self.subTest(value=value):
                self.assertIsNone(checks.checks_from({"checks": {"docs_routing": value}}).docs_routing)


class TestDocsWiring(unittest.TestCase):
    STEPS = ("uv run --no-project python tools/devflow_checks.py anchors\n",
             'devflow_checks.py docs --base "$BASE" --head "$HEAD_SHA"')

    def test_the_ci_files_run_both_checks(self):
        for path in (ROOT / "templates" / "ci-devflow.yml", ROOT / ".github" / "workflows" / "test.yml"):
            text = path.read_text(encoding="utf-8").replace("\r", "")
            for step in self.STEPS:
                with self.subTest(path=path.name, step=step):
                    self.assertIn(step, text)

    def test_the_devflow_configs_set_the_routing_file(self):
        for path in (ROOT / "templates" / "devflow.json", ROOT / ".claude" / "devflow.json"):
            with self.subTest(path=str(path)):
                config = checks.checks_from(json.loads(path.read_text(encoding="utf-8")))
                self.assertEqual(config.docs_routing, "CLAUDE.md")

    def test_the_template_table_parses(self):
        text = (ROOT / "templates" / "CLAUDE-section.md").read_text(encoding="utf-8")
        self.assertEqual(checks.routes_in(text), [checks.Route(
            ("<folder>/", "<path/file.ext>", "<glob/*.ext>"), "docs/architecture/<area>.md")])

    def test_devflows_own_table_names_docs_and_paths_that_exist(self):
        routes = checks.routes_in((ROOT / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertTrue(routes)
        for route in routes:
            with self.subTest(doc=route.doc):
                self.assertTrue((ROOT / route.doc).is_file())
                for pattern in route.patterns:
                    self.assertTrue(any(ROOT.glob(pattern.rstrip("/"))), pattern)


if __name__ == "__main__":
    unittest.main()
