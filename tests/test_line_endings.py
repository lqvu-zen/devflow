from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "line_endings.py"
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_checks import GitRepo

ATTRIBUTES = b"* text=auto eol=crlf\r\n"


class LineEndingsCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.folder = self.tmp / "repo"
        self.folder.mkdir()
        self.repo = GitRepo(self.folder)
        self.repo.git("config", "core.autocrlf", "false")

    def write(self, name: str, data: bytes) -> Path:
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def commit(self, files: dict[str, bytes]) -> None:
        for name, data in files.items():
            self.write(name, data)
        self.repo.git("add", "-A")
        self.repo.git("commit", "-q", "-m", "Base")

    def run_tool(self, folder: Path | None = None) -> subprocess.CompletedProcess:
        env = dict(self.repo.env, GIT_CEILING_DIRECTORIES=str(self.tmp))
        return subprocess.run([sys.executable, str(TOOL)], cwd=folder or self.folder,
                              capture_output=True, text=True, encoding="utf-8", env=env)

    def read(self, name: str) -> bytes:
        return (self.folder / name).read_bytes()


class TestLineEndings(LineEndingsCase):
    def test_a_new_and_a_changed_lf_file_become_crlf_and_each_is_printed(self):
        self.commit({".gitattributes": ATTRIBUTES, "old.md": b"a\r\nb\r\n"})
        self.write("old.md", b"a\nb\nc\n")
        self.write("new.py", b"x = 1\ny = 2\n")
        done = self.run_tool()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.splitlines(),
                         ["new.py: to CRLF", "old.md: to CRLF", "line_endings.py: 2 changed"])
        self.assertEqual(self.read("old.md"), b"a\r\nb\r\nc\r\n")
        self.assertEqual(self.read("new.py"), b"x = 1\r\ny = 2\r\n")

    def test_a_binary_file_and_an_unchanged_file_are_left_alone(self):
        self.commit({".gitattributes": ATTRIBUTES + b"*.bin binary\r\n", "same.md": b"x\ny\n"})
        image = b"\x89PNG\r\n\x1a\n\0\n"
        self.write("image.png", image)
        self.write("data.bin", b"a\nb\n")
        done = self.run_tool()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.splitlines(), ["line_endings.py: 0 changed"])
        self.assertEqual(self.read("same.md"), b"x\ny\n")
        self.assertEqual(self.read("image.png"), image)
        self.assertEqual(self.read("data.bin"), b"a\nb\n")

    def test_a_path_gitattributes_gives_lf_becomes_lf_over_editorconfig(self):
        self.commit({".editorconfig": b"root = true\r\n[*]\r\nend_of_line = crlf\r\n",
                     ".gitattributes": b"*.sh text eol=lf\r\n"})
        self.write("run.sh", b"echo a\r\necho b\r\n")
        done = self.run_tool()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.splitlines(), ["run.sh: to LF", "line_endings.py: 1 changed"])
        self.assertEqual(self.read("run.sh"), b"echo a\necho b\n")

    def test_editorconfig_gives_the_ending_where_gitattributes_gives_none(self):
        self.commit({".editorconfig": b"root = true\r\n[*.{md,py}]\r\nend_of_line = crlf\r\n",
                     "sub/.editorconfig": b"[*]\r\nend_of_line = lf\r\n"})
        self.write("a.md", b"a\n")
        self.write("tool.py", b"x = 1\n")
        self.write("sub/b.md", b"b\r\n")
        self.write("c.txt", b"c\n")
        done = self.run_tool()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.splitlines(),
                         ["a.md: to CRLF", "sub/b.md: to LF", "tool.py: to CRLF",
                          "line_endings.py: 3 changed"])
        self.assertEqual(self.read("a.md"), b"a\r\n")
        self.assertEqual(self.read("tool.py"), b"x = 1\r\n")
        self.assertEqual(self.read("sub/b.md"), b"b\n")
        self.assertEqual(self.read("c.txt"), b"c\n")

    def test_a_deleted_file_is_skipped(self):
        self.commit({".gitattributes": ATTRIBUTES, "a.md": b"a\r\n", "b.md": b"b\r\n"})
        (self.folder / "a.md").unlink()
        done = self.run_tool()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.splitlines(), ["line_endings.py: 0 changed"])

    def test_outside_a_repository_is_an_error(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        done = self.run_tool(plain)
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertTrue(done.stdout.startswith("error:"), done.stdout)


if __name__ == "__main__":
    unittest.main()
