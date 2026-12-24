from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "review_diff.py"
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_checks import GitRepo, _load

review_diff = _load("review_diff", TOOL)

LEFT_OUT = "content left out, named like a secret"


class RepoCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.folder = self.tmp / "repo"
        self.folder.mkdir()
        self.repo = GitRepo(self.folder)
        self.repo.git("config", "core.autocrlf", "false")

    def write(self, name: str, data: bytes, folder: Path | None = None) -> Path:
        path = (folder or self.folder) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def commit(self, files: dict[str, bytes]) -> None:
        for name, data in files.items():
            self.write(name, data)
        self.repo.git("add", "-A")
        self.repo.git("commit", "-q", "--allow-empty", "-m", "Base")

    def run_tool(self, cwd: Path | None = None) -> subprocess.CompletedProcess:
        env = dict(self.repo.env, GIT_CEILING_DIRECTORIES=str(self.tmp))
        return subprocess.run([sys.executable, str(TOOL)], cwd=cwd or self.folder,
                              capture_output=True, env=env)

    def diff(self, cwd: Path | None = None) -> tuple[Path, bytes, str]:
        done = self.run_tool(cwd)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        first, _, stat = done.stdout.decode("utf-8").partition("\n")
        path = Path(first.strip())
        return path, path.read_bytes(), stat

    def git_dir(self, folder: Path | None = None) -> Path:
        return Path(self.repo.git("-C", str(folder or self.folder), "rev-parse",
                                  "--absolute-git-dir")).resolve()


class TestDiffFile(RepoCase):
    def test_a_new_untracked_file_is_in_the_diff_with_its_content(self):
        self.commit({"app.py": b"a = 1\n"})
        self.write("new_test.py", b"def test_new():\n    assert True\n")
        _, data, stat = self.diff()
        self.assertIn(b"+++ b/new_test.py", data)
        self.assertIn(b"+def test_new():", data)
        self.assertIn(b"+    assert True", data)
        self.assertIn("new_test.py", stat)

    def test_the_file_holds_every_kind_of_change(self):
        moved = b"".join(b"line %d\n" % n for n in range(30))
        self.commit({"edit.txt": b"old\r\n", "gone.txt": b"bye\n", "before.txt": moved,
                     ".gitignore": b"ignored.txt\n"})
        self.write("edit.txt", b"fresh\r\n")
        self.repo.git("rm", "-q", "gone.txt")
        (self.folder / "before.txt").rename(self.folder / "after.txt")
        self.write("sub/ünï.md", b"hello\n")
        self.write("blob.bin", b"\x00\x01\x02\x00")
        self.write("ignored.txt", b"never shown\n")
        _, data, stat = self.diff()
        self.assertIn(b"-old\r\n+fresh\r\n", data)
        self.assertIn(b"deleted file mode", data)
        self.assertIn(b"-bye", data)
        self.assertIn(b"rename from before.txt", data)
        self.assertIn(b"rename to after.txt", data)
        self.assertIn("+++ b/sub/ünï.md".encode("utf-8"), data)
        self.assertIn("ünï.md", stat)
        self.assertIn(b"Binary files /dev/null and b/blob.bin differ", data)
        self.assertNotIn(b"ignored.txt\n+", data)
        self.assertNotIn(b"never shown", data)
        self.assertNotIn(b"b/ignored.txt", data)

    def test_the_file_is_in_the_git_dir_and_the_work_tree_never_lists_it(self):
        self.commit({"app.py": b"a = 1\n"})
        self.write("app.py", b"a = 2\n")
        before = self.repo.git("status", "--porcelain", "--untracked-files=all")
        path, _, _ = self.diff()
        self.assertEqual(path.parent.resolve(), self.git_dir() / "devflow-review")
        self.assertEqual(path.suffix, ".diff")
        self.assertEqual(self.repo.git("status", "--porcelain", "--untracked-files=all"), before)

    def test_the_real_index_is_untouched_and_no_temp_index_is_left(self):
        self.commit({"app.py": b"a = 1\n"})
        self.write("app.py", b"a = 2\n")
        self.write("new.py", b"b = 1\n")
        index = self.folder / ".git" / "index"
        before = index.read_bytes()
        path, _, _ = self.diff()
        self.assertEqual(index.read_bytes(), before)
        self.assertEqual(list(path.parent.glob("*.index")), [])

    def test_a_second_run_writes_a_new_file(self):
        self.commit({"app.py": b"a = 1\n"})
        self.write("app.py", b"a = 2\n")
        first, _, _ = self.diff()
        second, _, _ = self.diff()
        self.assertNotEqual(first, second)
        self.assertTrue(first.is_file())

    def test_a_run_from_a_subfolder_covers_the_whole_tree(self):
        self.commit({"sub/app.py": b"a = 1\n"})
        self.write("top.py", b"b = 1\n")
        self.write("sub/app.py", b"a = 2\n")
        _, data, _ = self.diff(self.folder / "sub")
        self.assertIn(b"+++ b/top.py", data)
        self.assertIn(b"+a = 2", data)

    def test_a_repo_with_no_commits_shows_staged_and_untracked_files(self):
        self.write("staged.py", b"s = 1\n")
        self.repo.git("add", "staged.py")
        self.write("loose.py", b"l = 1\n")
        _, data, _ = self.diff()
        self.assertIn(b"+s = 1", data)
        self.assertIn(b"+l = 1", data)

    def test_a_repo_with_no_commits_and_no_index_works(self):
        self.write("loose.py", b"l = 1\n")
        _, data, _ = self.diff()
        self.assertIn(b"+l = 1", data)
        self.assertFalse((self.folder / ".git" / "index").exists())

    def test_a_linked_worktree_writes_under_its_own_git_dir(self):
        self.commit({"app.py": b"a = 1\n"})
        tree = self.tmp / "wt"
        self.repo.git("worktree", "add", "-q", "-b", "side", str(tree))
        self.write("only_here.py", b"w = 1\n", tree)
        path, data, _ = self.diff(tree)
        self.assertEqual(path.parent.resolve(), self.git_dir(tree) / "devflow-review")
        self.assertNotEqual(self.git_dir(tree), self.git_dir())
        self.assertIn(b"+w = 1", data)

    def test_a_same_size_edit_in_the_index_timestamp_is_still_seen(self):
        self.repo.git("config", "core.trustctime", "false")
        self.repo.git("config", "core.checkStat", "minimal")
        moment = (1_600_000_000, 1_600_000_000)
        path = self.write("same.txt", b"aaaa\n")
        os.utime(path, moment)
        self.repo.git("add", "same.txt")
        self.repo.git("commit", "-q", "-m", "Base")
        path.write_bytes(b"bbbb\n")
        os.utime(path, moment)
        os.utime(self.folder / ".git" / "index", moment)
        _, data, _ = self.diff()
        self.assertIn(b"+bbbb", data)

    def test_a_new_name_that_reads_as_a_pathspec_is_taken_literally(self):
        self.commit({"app.py": b"a = 1\n", ".gitignore": b"i.txt\n"})
        self.write("[id].txt", b"bracket\n")
        self.write("i.txt", b"never shown\n")
        _, data, _ = self.diff()
        self.assertIn(b"+bracket", data)
        self.assertNotIn(b"never shown", data)

    def test_a_nested_repository_is_named_and_does_not_stop_the_run(self):
        self.commit({"app.py": b"a = 1\n"})
        nested = self.folder / "inner"
        nested.mkdir()
        self.repo.git("init", "-q", str(nested))
        self.write("inside.txt", b"inner content\n", nested)
        self.write("new.py", b"n = 1\n")
        _, data, _ = self.diff()
        self.assertIn(b"+n = 1", data)
        self.assertIn(b"new folder inner/: its own git repository, content left out", data)
        self.assertNotIn(b"inner content", data)

    def test_a_new_path_that_is_a_device_is_named_and_does_not_stop_the_run(self):
        self.commit({"app.py": b"a = 1\n"})
        self.write("app.py", b"a = 2\n")
        self.write("new.py", b"b = 1\n")
        self.write("masked", b"never shown\n")
        real = os.lstat

        def lstat(path, *args, **kwargs):
            found = real(path, *args, **kwargs)
            if Path(path).name != "masked":
                return found
            return os.stat_result((stat.S_IFCHR | 0o666, *found[1:]))

        with mock.patch.object(os, "lstat", lstat):
            out, _ = review_diff.build(self.folder, self.git_dir(), ([], []))
        data = out.read_bytes()
        self.assertIn(b"+a = 2", data)
        self.assertIn(b"+b = 1", data)
        self.assertIn(b"new file masked: not a regular file, content left out\n", data)
        self.assertNotIn(b"never shown", data)

    def test_outside_a_repository_it_fails_with_its_own_message(self):
        outside = self.tmp / "plain"
        outside.mkdir()
        done = self.run_tool(outside)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(b"review_diff.py: git rev-parse failed: ", done.stderr)
        self.assertEqual(done.stdout, b"")


class TestSecrets(RepoCase):
    def config(self, guard: dict) -> None:
        self.write(".claude/devflow.json", json.dumps({"guard": guard}).encode("utf-8"))

    def test_a_new_file_named_like_a_secret_shows_only_its_left_out_line(self):
        self.commit({"app.py": b"a = 1\n"})
        for extension in review_diff.guard.DEFAULT_SECRET_EXTENSIONS:
            self.write(f"certs/new.{extension.upper()}", b"TOPSECRET\n")
        _, data, stat = self.diff()
        self.assertNotIn(b"TOPSECRET", data)
        self.assertNotIn("certs/", stat)
        for extension in review_diff.guard.DEFAULT_SECRET_EXTENSIONS:
            name = f"certs/new.{extension.upper()}"
            self.assertEqual([line for line in data.splitlines() if name.encode() in line],
                             [f"new file {name}: {LEFT_OUT}".encode()])

    def test_a_tracked_file_named_like_a_secret_is_left_out_in_any_case(self):
        extension = review_diff.guard.DEFAULT_SECRET_EXTENSIONS[0]
        upper = f"TOP.{extension.upper()}"
        lower = f"deep/low.{extension}"
        self.commit({upper: b"one\n", lower: b"one\n", "app.py": b"a = 1\n"})
        self.write(upper, b"TOPSECRET\n")
        self.write(lower, b"TOPSECRET\n")
        self.write("app.py", b"a = 2\n")
        _, data, stat = self.diff()
        self.assertIn(b"+a = 2", data)
        self.assertNotIn(b"TOPSECRET", data)
        self.assertNotIn(upper, stat)
        self.assertNotIn("low.", stat)

    def test_the_project_config_names_the_extensions(self):
        self.config({"secret_extensions": [".vault"]})
        self.commit({"old.vault": b"one\n"})
        self.write("old.vault", b"TRACKEDSECRET\n")
        self.write("new.vault", b"NEWSECRET\n")
        _, data, _ = self.diff()
        self.assertNotIn(b"TRACKEDSECRET", data)
        self.assertNotIn(b"NEWSECRET", data)
        self.assertIn(f"new file new.vault: {LEFT_OUT}".encode(), data)

    def test_the_project_config_names_the_secret_folders(self):
        self.config({"secret_dirs": [(self.folder / "Vault").as_posix()]})
        self.commit({"Vault/old.txt": b"one\n", "app.py": b"a = 1\n"})
        self.write("Vault/old.txt", b"TRACKEDSECRET\n")
        self.write("Vault/new.txt", b"NEWSECRET\n")
        self.write("app.py", b"a = 2\n")
        _, data, stat = self.diff()
        self.assertIn(b"+a = 2", data)
        self.assertNotIn(b"TRACKEDSECRET", data)
        self.assertNotIn(b"NEWSECRET", data)
        self.assertNotIn("old.txt", stat)
        self.assertIn(f"new file Vault/new.txt: {LEFT_OUT}".encode(), data)

    def test_a_linked_store_config_is_read(self):
        store = self.tmp / "store"
        self.write(".claude/devflow.json",
                   json.dumps({"guard": {"secret_extensions": ["vault"]}}).encode("utf-8"), store)
        self.commit({"app.py": b"a = 1\n"})
        (self.folder / ".git" / "devflow-store").write_text(str(store), encoding="utf-8")
        self.write("new.vault", b"NEWSECRET\n")
        _, data, _ = self.diff()
        self.assertNotIn(b"NEWSECRET", data)

    def test_a_config_that_cannot_be_read_stops_the_run(self):
        self.commit({"app.py": b"a = 1\n"})
        self.write(".claude/devflow.json", b"{ not json")
        done = self.run_tool()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(b"review_diff.py: the devflow config cannot be read", done.stderr)
        self.assertEqual(done.stdout, b"")

    def test_without_a_config_the_guard_defaults_apply(self):
        extensions, folders = review_diff.secret_parts({})
        self.assertEqual(extensions, list(review_diff.guard.DEFAULT_SECRET_EXTENSIONS))
        self.assertEqual(folders, ())


class TestPrune(unittest.TestCase):
    def test_only_its_own_diff_files_older_than_seven_days_are_removed(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            old = time.time() - 8 * 24 * 60 * 60
            recent = time.time() - 6 * 24 * 60 * 60
            ages = {"20200101-000000-1.diff": old, "20200101-000000-2.diff": recent,
                    "mine.diff": old, "20200101-000000-3.txt": old}
            for name, moment in ages.items():
                (folder / name).write_bytes(b"x")
                os.utime(folder / name, (moment, moment))
            review_diff.prune(folder)
            self.assertEqual(sorted(p.name for p in folder.iterdir()),
                             ["20200101-000000-2.diff", "20200101-000000-3.txt", "mine.diff"])


if __name__ == "__main__":
    unittest.main()
