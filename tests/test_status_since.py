from __future__ import annotations

import contextlib
import datetime
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "status_since.py"
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_checks import GitRepo, _load

status_since = _load("status_since", TOOL)

FAKE_GH = """\
import json, sys
from pathlib import Path
script = Path(sys.argv[1])
answers = json.loads(script.read_text(encoding="utf-8"))
with open(script.with_suffix(".log"), "a", encoding="utf-8") as log:
    log.write(json.dumps(sys.argv[2:]) + "\\n")
answer = answers[" ".join(sys.argv[2:4])]
sys.stdout.write(answer.get("out", ""))
sys.stderr.write(answer.get("err", ""))
sys.exit(answer.get("code", 0))
"""

PROFILE = "# Profile\n\n## Project\n\n- **Maintainer:** Ann, time zone UTC+7. They decide.\n"
UPDATED = "# Status\n\nLast updated 2026-12-13 23:23 (UTC+7), after step 1.\n"
PLAN = "docs/plans/release.md"
PLAN_ROW = "\n| Release | Plan |\n|---|---|\n| 1.0 (in progress) | `docs/plans/release.md` |\n"
NOW = datetime.datetime(2026, 12, 13, 18, 0, tzinfo=datetime.timezone.utc)
ISSUES = "Issues opened since that the status file doesn't name, and issues closed since"
ROWS = f"Status rows of {PLAN} changed since"
OVERDUE = "Overdue Review by dates (today 2026-12-14, UTC+7)"


def writable_again(remove, path, _):
    os.chmod(path, stat.S_IWRITE)
    remove(path)


def plan(*rows):
    table = "".join(f"| {number} {title} | {state} |\n" for number, title, state in rows)
    return "# Plan\n\n## Status\n\n| Step | State |\n|---|---|\n" + table


def issue(number, title, created, closed=None):
    return {"number": number, "title": title, "state": "CLOSED" if closed else "OPEN",
            "createdAt": created, "closedAt": closed, "url": f"https://github.com/o/r/issues/{number}"}


class StatusSinceCase(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.folder = self.tmp / "repo"
        self.folder.mkdir()
        self.repo = GitRepo(self.folder)
        self.fake = self.tmp / "fake_gh.py"
        self.fake.write_text(FAKE_GH, encoding="utf-8")
        self.script = self.tmp / "script.json"
        self.issues([])
        self.write(".claude/devflow.json", "{}\n")
        self.write(".claude/devflow.md", PROFILE)
        self.write("docs/STATUS.md", UPDATED)
        patch = mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.folder)})
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, name, text, folder=None):
        path = (folder or self.folder) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def commit_at(self, when, title, files=None):
        self.repo.env.update({"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})
        return self.repo.commit(title, files or {})

    def issues(self, issues, release=None):
        release = release or {"code": 1, "err": "release not found\n"}
        self.script.write_text(json.dumps({"issue list": {"out": json.dumps(issues)},
                                           "release view": release}), encoding="utf-8")

    def calls(self):
        log = self.script.with_suffix(".log")
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    def run_tool(self, gh=None, now=NOW):
        out = io.StringIO()
        gh = (sys.executable, str(self.fake), str(self.script)) if gh is None else gh
        with contextlib.redirect_stdout(out):
            code = status_since.main([], gh=gh, now=lambda: now)
        return code, out.getvalue().splitlines()

    def block(self, lines, title):
        for at, line in enumerate(lines):
            if line.startswith(title):
                found = [line]
                for entry in lines[at + 1:]:
                    if not entry.startswith("  "):
                        break
                    found.append(entry)
                return found
        self.fail(f"no line starts with {title}: {lines}")


class TestLastUpdated(StatusSinceCase):
    def test_the_time_and_its_zone_come_from_the_line(self):
        self.write(".claude/devflow.md", "## Project\n\n- time zone UTC+2.\n")
        code, lines = self.run_tool()
        self.assertEqual(lines[0], "Last updated: 2026-12-13 23:23 (UTC+7)")
        self.assertEqual(code, 0)

    def test_a_line_with_no_zone_takes_projects(self):
        self.write("docs/STATUS.md", "Last updated 2026-12-13.\n")
        code, lines = self.run_tool()
        self.assertEqual(lines[0], "Last updated: 2026-12-13 00:00 (UTC+7)")
        self.assertEqual(code, 0)

    def test_zones_are_utc_or_gmt_with_an_offset(self):
        hours = datetime.timedelta(hours=1)
        for text, offset in (("UTC", 0 * hours), ("gmt+2", 2 * hours), ("UTC−3:30", -3.5 * hours)):
            with self.subTest(text=text):
                self.assertEqual(status_since.parse_zone(text).utcoffset(None), offset)
        for text in ("Asia/Ho_Chi_Minh", "UTC+99", "", None):
            with self.subTest(text=text):
                self.assertIsNone(status_since.parse_zone(text))

    def test_no_last_updated_line_is_an_error_naming_the_file(self):
        self.write("docs/STATUS.md", "# Status\n")
        code, lines = self.run_tool()
        self.assertEqual(lines, ['error: docs/STATUS.md has no "Last updated" line'])
        self.assertEqual(code, 2)

    def test_no_zone_anywhere_is_an_error(self):
        self.write("docs/STATUS.md", "Last updated 2026-12-13 23:23.\n")
        self.write(".claude/devflow.md", "## Project\n\n- Ann.\n")
        code, lines = self.run_tool()
        self.assertEqual(lines, ['error: docs/STATUS.md names no time zone on its "Last updated" line, '
                                 "and neither does **Project**"])
        self.assertEqual(code, 2)

    def test_a_missing_status_file_is_an_error_naming_its_path(self):
        (self.folder / "docs" / "STATUS.md").unlink()
        code, lines = self.run_tool()
        self.assertEqual(lines, [f"error: couldn't read the status file {self.folder / 'docs/STATUS.md'}"])
        self.assertEqual(code, 2)


class TestCommits(StatusSinceCase):
    def test_commits_before_the_time_in_its_zone_are_left_out(self):
        self.commit_at("2026-12-13T23:00:00+07:00", "Early", {"a.txt": "1\n"})
        late = self.commit_at("2026-12-13T23:30:00+07:00", "Late", {"a.txt": "2\n"})
        with mock.patch.dict(os.environ, {"TZ": "UTC0"}):
            _, lines = self.run_tool()
        self.assertEqual(self.block(lines, "Commits since"), ["Commits since (1):", f"  {late[:7]} Late"])


class TestIssuesAndRelease(StatusSinceCase):
    def test_issues_opened_and_closed_since_are_listed(self):
        self.write("docs/STATUS.md", UPDATED + "\n- Tracking #8 and #9.\n")
        self.issues([
            issue(5, "New", "2026-12-14T03:02:00Z"),
            issue(6, "Shut", "2026-01-01T00:00:00Z", "2026-12-14T02:00:00Z"),
            issue(7, "Commented", "2026-01-01T00:00:00Z"),
            issue(8, "Known", "2026-12-14T03:00:00Z"),
            issue(9, "Known and shut", "2026-12-14T01:00:00Z", "2026-12-14T02:30:00Z"),
        ])
        _, lines = self.run_tool()
        self.assertEqual(self.block(lines, "Issues"), [
            f"{ISSUES} (3):",
            "  #5 opened 2026-12-14 10:02 (UTC+7): New",
            "  #6 closed 2026-12-14 09:00 (UTC+7): Shut",
            "  #9 closed 2026-12-14 09:30 (UTC+7): Known and shut (named in the status file)",
        ])
        asked = self.calls()[0]
        self.assertEqual(asked[asked.index("--state") + 1], "all")
        self.assertEqual(asked[asked.index("--search") + 1], "updated:>=2026-12-13T23:23:00+07:00")

    def test_the_status_file_names_an_issue_by_number_link_or_table_row(self):
        for text in ("see #12.", "https://github.com/o/r/issues/12",
                     "## Open GitHub issues (checked now)\n\n| # | Title |\n|---|---|\n| 12 | x |\n"):
            with self.subTest(text=text):
                self.assertTrue(status_since.named_in(text, 12))
        for text in ("see #123.", "/issues/120", "| 12 | a step |"):
            with self.subTest(text=text):
                self.assertFalse(status_since.named_in(text, 12))

    def test_the_latest_release_is_printed_in_the_zone(self):
        self.issues([], {"out": json.dumps({"tagName": "v0.3.0", "name": "0.3.0",
                                            "publishedAt": "2026-11-29T20:00:00Z"})})
        _, lines = self.run_tool()
        self.assertIn("Latest release: v0.3.0, published 2026-11-30 (UTC+7)", lines)

    def test_no_release_says_none(self):
        _, lines = self.run_tool()
        self.assertIn("Latest release: none.", lines)
        self.assertIn(f"{ISSUES}: none.", lines)

    def test_a_missing_gh_is_named_and_the_rest_prints(self):
        code, lines = self.run_tool(gh=("no-such-gh-xyz",))
        self.assertIn(f"{ISSUES}: unknown (gh is not installed or not on PATH)", lines)
        self.assertIn("Latest release: unknown (gh is not installed or not on PATH)", lines)
        self.assertEqual(lines[-1], f"{OVERDUE}: none.")
        self.assertEqual(code, 0)

    def test_a_failing_gh_puts_its_error_in_the_line(self):
        failure = {"code": 1, "err": "HTTP 401: Bad credentials\n"}
        self.script.write_text(json.dumps({"issue list": failure, "release view": failure}), encoding="utf-8")
        code, lines = self.run_tool()
        self.assertIn(f"{ISSUES}: unknown (HTTP 401: Bad credentials)", lines)
        self.assertIn("Latest release: unknown (HTTP 401: Bad credentials)", lines)
        self.assertEqual(code, 0)


class TestStatusRows(StatusSinceCase):
    def setUp(self):
        super().setUp()
        self.write("docs/STATUS.md", UPDATED + PLAN_ROW)

    def test_a_committed_plan_lists_the_rows_changed_since(self):
        self.commit_at("2026-12-13T12:00:00+07:00", "Plan",
                       {PLAN: plan((1, "One", "done"), (2, "Two", "—"))})
        now = plan((1, "One", "done"), (2, "Two", "in progress"), (3, "Three", "—"))
        self.commit_at("2026-12-14T09:00:00+07:00", "Claim", {PLAN: now})
        _, lines = self.run_tool()
        self.assertEqual(self.block(lines, ROWS), [
            f"{ROWS} (by git history) (2):", "  2 Two: in progress", "  3 Three: —"])

    def test_a_plan_first_committed_after_the_time_is_all_new(self):
        self.commit_at("2026-12-14T09:00:00+07:00", "Plan", {PLAN: plan((1, "One", "done"))})
        _, lines = self.run_tool()
        self.assertEqual(self.block(lines, ROWS), [f"{ROWS} (by git history) (1):", "  1 One: done"])

    def test_a_gitignored_plan_lists_every_row_with_a_note(self):
        self.commit_at("2026-12-13T12:00:00+07:00", "Ignore", {".gitignore": "docs/plans/\n"})
        self.write(PLAN, plan((1, "One", "done"), (2, "Two", "—"), (3, "Three", "in progress")))
        _, lines = self.run_tool()
        self.assertEqual(self.block(lines, ROWS), [
            f"{ROWS} (not in git: every row not `—`) (2):", "  1 One: done", "  3 Three: in progress"])

    def test_a_long_state_is_cut_but_compared_whole(self):
        state = "done: " + "x" * 300
        self.commit_at("2026-12-13T12:00:00+07:00", "Plan", {PLAN: plan((1, "One", state + " before"))})
        self.commit_at("2026-12-14T09:00:00+07:00", "Note", {PLAN: plan((1, "One", state + " after"))})
        _, lines = self.run_tool()
        self.assertEqual(self.block(lines, ROWS), [
            f"{ROWS} (by git history) (1):", f"  1 One: {state[:200]}"])

    def test_a_failing_git_is_an_unknown_line_and_not_an_untracked_plan(self):
        self.commit_at("2026-12-13T12:00:00+07:00", "Plan", {PLAN: plan((1, "One", "done"))})
        (self.folder / ".git" / "index").write_bytes(b"broken" * 10)
        code, lines = self.run_tool()
        self.assertEqual(self.block(lines, ROWS), [f"{ROWS}: unknown (fatal: index file corrupt)"])
        self.assertEqual(code, 0)

    def test_a_project_in_no_git_repository_lists_its_rows_as_not_in_git(self):
        shutil.rmtree(self.folder / ".git", onexc=writable_again)
        self.write(PLAN, plan((1, "One", "done")))
        _, lines = self.run_tool()
        self.assertEqual(self.block(lines, ROWS), [
            f"{ROWS} (not in git: every row not `—`) (1):", "  1 One: done"])

    def test_no_current_plan_is_a_line(self):
        self.write("docs/STATUS.md", UPDATED)
        _, lines = self.run_tool()
        self.assertIn("Status rows: no current plan (the status file names none).", lines)


class TestOverdueReviews(StatusSinceCase):
    def test_a_date_before_today_in_projects_zone_is_overdue_and_today_is_not(self):
        self.write("docs/STATUS.md", UPDATED + "\n## Parked and dropped\n\n"
                   "- **Parked:** lanes. Review by 2026-12-13\n- **Parked:** hooks. Review by 2026-12-14\n"
                   "\n## Decision log\n\n- 2026-11-29 00:15: **A sweep.**\n  Review by 2026-12-01\n")
        _, lines = self.run_tool()
        self.assertEqual(self.block(lines, "Overdue"), [
            f"{OVERDUE} (2):",
            "  2026-12-01, Decision log: - 2026-11-29 00:15: **A sweep.** Review by 2026-12-01",
            "  2026-12-13, Parked: - **Parked:** lanes. Review by 2026-12-13",
        ])

    def test_undated_entries_and_other_sections_are_ignored(self):
        self.write("docs/STATUS.md", UPDATED + "\n## Where we are\n\n- Review by 2026-01-01\n"
                   "\n## Decision log\n\nReview by 2026-01-01\n\n- no date here\n- Review by next week\n")
        _, lines = self.run_tool()
        self.assertEqual(self.block(lines, "Overdue"), [f"{OVERDUE}: none."])

    def test_a_long_entry_is_cut(self):
        entry = "- Review by 2026-01-01 " + "x" * 300
        self.write("docs/STATUS.md", UPDATED + f"\n## Decision log\n\n{entry}\n")
        _, lines = self.run_tool()
        self.assertEqual(self.block(lines, "Overdue")[1], f"  2026-01-01, Decision log: {entry[:200]}")

    def test_no_zone_in_project_makes_the_list_unknown(self):
        self.write(".claude/devflow.md", "## Project\n\n- Ann.\n")
        code, lines = self.run_tool()
        self.assertEqual(lines[-1], "Overdue Review by dates: unknown (no time zone in **Project**)")
        self.assertIn("Commits since", "\n".join(lines))
        self.assertEqual(code, 0)


class TestLinkedStore(StatusSinceCase):
    def test_the_status_file_and_plan_come_from_the_store(self):
        store = self.tmp / "store"
        self.write(".claude/devflow.json", "{}\n", store)
        self.write(".claude/devflow.md", PROFILE, store)
        self.write("docs/STATUS.md", UPDATED + PLAN_ROW, store)
        self.write(PLAN, plan((1, "Stored", "done")), store)
        (self.folder / ".claude" / "devflow.json").unlink()
        (self.folder / "docs" / "STATUS.md").unlink()
        self.commit_at("2026-12-14T09:00:00+07:00", "Code", {PLAN: plan((1, "Clone", "done"))})
        self.write(".git/devflow-store", str(store) + "\n")
        _, lines = self.run_tool()
        self.assertEqual(self.block(lines, ROWS), [
            f"{ROWS} (not in git: every row not `—`) (1):", "  1 Stored: done"])


class TestCommandLine(unittest.TestCase):
    def test_help_prints_and_exits_0(self):
        done = subprocess.run([sys.executable, str(TOOL), "--help"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Last updated", done.stdout)


if __name__ == "__main__":
    unittest.main()
