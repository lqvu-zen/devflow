from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARD_PATH = ROOT / "hooks" / "guard.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


guard = _load("devflow_guard", GUARD_PATH)

ENV = {
    "APPDATA": r"C:\Users\Tester\AppData\Roaming",
    "LOCALAPPDATA": r"C:\Users\Tester\AppData\Local",
    "USERPROFILE": r"C:\Users\Tester",
}
SCRATCH = r"C:\Users\Tester\AppData\Local\Temp\claude\proj\session\scratchpad"

RYOS = {
    "name": "RYOS",
    "maintainer": "Vũ",
    "status_file": "docs/STATUS.md",
    "plans_dir": "docs/plans",
    "guard": {
        "real_data": ["%APPDATA%/RYOS", "%LOCALAPPDATA%/RYOS"],
        "secret_dirs": ["~/ryos-keys"],
        "secret_extensions": ["pem", "key", "p8"],
        "self_guarding_scripts": ["tests/real_data_smoke.py", "tests/release_check.py",
                                  "tests/launch_smoke.py", "tests/session_smoke.py"],
        "maintainer_only": [{"script": "tools/sign_release.py", "subcommands": ["sign", "new"]}],
        "app": {
            "commands": ["ryos", "ryos-cli", "run.bat"],
            "modules": ["ryos"],
            "harmless": [["--version"], ["-v"], ["--help"], ["-h"], ["verify", "*"]],
            "isolate_env": ["APPDATA"],
            "data_folder": "RYOS",
        },
    },
}

LINUX_ENV = {"HOME": "/home/tester"}
NOTES = {
    "name": "Notes",
    "maintainer": "Sam",
    "status_file": "STATUS.md",
    "plans_dir": "plans",
    "guard": {
        "real_data": ["~/.local/share/notes"],
        "secret_dirs": ["~/.notes-keys"],
        "secret_extensions": ["gpg"],
        "maintainer_only": [{"script": "scripts/publish.sh"}],
        "app": {"commands": ["notes"], "isolate_env": ["XDG_DATA_HOME"], "data_folder": "notes"},
        "ask_release": False,
    },
}


def clean() -> list[str]:
    return []


def dirty() -> list[str]:
    return ["docs/STATUS.md", "docs/plans/release-2.4.0.md"]


def verdict(command: str, tool: str = "Bash", managed=clean, config=RYOS, env=ENV):
    return guard.decide(tool, {"command": command}, env, managed, config)


def file_verdict(path: str, tool: str = "Write", config=RYOS, env=ENV):
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    return guard.decide(tool, {key: path, "content": "x"}, env, clean, config)


STORE_ENV = {**ENV, "DEVFLOW_HOME": r"C:\Users\Tester\.devflow"}
STORE = r"C:\Users\Tester\.devflow\projects\ryos"
LINUX_STORE = "/home/tester/.devflow/projects/notes"


def linked(command: str, tool: str = "Bash", managed=clean, config=RYOS, env=STORE_ENV,
           store=STORE):
    return guard.decide(tool, {"command": command}, env, managed, config, store=store)


def linked_file(path: str, tool: str = "Edit", env=STORE_ENV, store=STORE):
    key = "path" if tool in ("Grep", "Glob") else "file_path"
    return guard.decide(tool, {key: path, "content": "x", "pattern": "x"}, env, clean, RYOS,
                        store=store)


class TestGuardRefuses(unittest.TestCase):
    def assertRefused(self, command: str, tool: str = "Bash", managed=clean) -> str:
        result = verdict(command, tool, managed)
        self.assertEqual(result.kind, "deny", f"{tool}: {command!r} was {result}")
        self.assertTrue(result.reason)
        return result.reason

    def test_writes_into_the_real_data_folder(self):
        self.assertRefused('echo x > "$APPDATA/RYOS/settings.json"')
        self.assertRefused(r"Remove-Item -Recurse $env:APPDATA\RYOS", "PowerShell")
        self.assertRefused("rm -rf /c/Users/Tester/AppData/Roaming/RYOS/logs")
        self.assertRefused('$p = "$env:APPDATA\\RYOS"; Remove-Item $p', "PowerShell")
        self.assertRefused(r'sqlite3 %APPDATA%\RYOS\scripts.db "delete from scripts"')
        self.assertRefused(r'sqlite3 %APPDATA%\RYOS\scripts.db "delete from scripts"', "PowerShell")
        self.assertRefused("cp x.db ~/AppData/Roaming/RYOS/")
        self.assertRefused(
            "uv run python -c \"open(r'C:\\Users\\Tester\\AppData\\Roaming\\RYOS\\x','w')\"")

    def test_the_local_data_folder_counts_as_real_data(self):
        self.assertRefused(r"Remove-Item -Recurse $env:LOCALAPPDATA\RYOS\updates", "PowerShell")
        self.assertRefused("rm -rf ~/AppData/Local/RYOS/updates")

    def test_a_read_feeding_a_write(self):
        self.assertRefused(r"Get-ChildItem $env:APPDATA\RYOS | Remove-Item", "PowerShell")
        self.assertRefused("ls /c/Users/Tester/AppData/Roaming/RYOS | xargs rm")

    def test_a_wrapped_write(self):
        self.assertRefused('powershell -Command "Remove-Item -Recurse $env:APPDATA\\RYOS"')
        self.assertRefused(r'cmd /c "del /q %APPDATA%\RYOS\scripts.db"')
        self.assertRefused('bash -c "rm -rf $APPDATA/RYOS"')
        self.assertRefused('echo $(rm -rf "$APPDATA/RYOS")')

    def test_a_heredoc_script_naming_the_real_folder(self):
        self.assertRefused("uv run python - <<'EOF'\n"
                           "open(r'C:\\Users\\Tester\\AppData\\Roaming\\RYOS\\x', 'w')\nEOF")

    def test_write_tools_into_the_real_folder(self):
        for tool in ("Write", "Edit", "MultiEdit"):
            result = file_verdict(r"C:\Users\Tester\AppData\Roaming\RYOS\settings.json", tool)
            self.assertEqual(result.kind, "deny", tool)
        self.assertEqual(file_verdict("/c/Users/Tester/AppData/Local/RYOS/x.ipynb",
                                      "NotebookEdit").kind, "deny")

    def test_starting_the_app_without_a_throwaway_data_folder(self):
        self.assertRefused("uv run ryos list")
        self.assertRefused("uv run --extra mcp ryos mcp")
        self.assertRefused("dist/cxfreeze/ryos-cli.exe run hello")
        self.assertRefused("uv run python -m ryos")
        self.assertRefused(r"& .\dist\cxfreeze\RYOS.exe", "PowerShell")
        self.assertRefused("timeout 30 uv run ryos")
        self.assertRefused('APPDATA="$APPDATA" uv run ryos list')
        self.assertRefused("start RYOS.exe")
        self.assertRefused("cmd //c start dist/cxfreeze/RYOS.exe")
        self.assertRefused('cmd /c start "" dist/cxfreeze/RYOS.exe')
        self.assertRefused("Invoke-Item dist/cxfreeze/RYOS.exe", "PowerShell")
        self.assertRefused("ii ./RYOS.exe", "PowerShell")
        self.assertRefused("uvx --from . ryos list")
        self.assertRefused("uv tool run ryos list")

    def test_mentioning_a_harness_does_not_exempt_a_write(self):
        self.assertRefused("rm -rf ~/AppData/Roaming/RYOS tests/launch_smoke.py")
        self.assertRefused("cp tests/session_smoke.py ~/AppData/Roaming/RYOS/")

    def test_a_relative_write_after_cd(self):
        self.assertRefused('cd "$APPDATA" && rm -rf RYOS')
        self.assertRefused("cd ~/AppData/Roaming/RYOS && rm -rf logs")
        self.assertRefused("Set-Location $env:LOCALAPPDATA; Remove-Item -Recurse RYOS", "PowerShell")
        self.assertRefused("cd ~/ryos-keys")

    def test_set_outside_cmd_sets_nothing(self):
        reason = self.assertRefused(r"set APPDATA=C:\tmp\x; uv run ryos list", "PowerShell")
        self.assertIn("In PowerShell this sets no environment variable", reason)
        self.assertIn("$env:APPDATA", reason)
        self.assertRefused(r"set APPDATA=C:\tmp\x")
        self.assertRefused(r"set LOCALAPPDATA=C:\tmp\x")

    def test_the_secrets(self):
        self.assertRefused("cat ~/ryos-keys/ryos-release.pem")
        self.assertRefused(r"Get-ChildItem $env:USERPROFILE\ryos-keys", "PowerShell")
        self.assertRefused("ls /c/Users/Tester/ryos-keys")
        self.assertRefused(r"type %USERPROFILE%\ryos-keys\notes.txt")
        self.assertRefused("cat x.pem")
        self.assertRefused("cat ./ryos-release.pem")
        self.assertRefused("cp ryos-release.pem /tmp/")
        self.assertRefused("echo x > signing.key")
        self.assertRefused(r"Get-Content .\ryos-release.pem", "PowerShell")
        self.assertEqual(file_verdict("x.pem").kind, "deny")
        self.assertEqual(file_verdict(r"C:\Users\Tester\ryos-keys\notes.txt", "Edit").kind, "deny")

    def test_a_substitution_that_builds_a_path_into_real_data(self):
        self.assertRefused('rm -rf "$(echo $APPDATA)/RYOS"')
        self.assertRefused("rm -rf `echo $LOCALAPPDATA`/RYOS/updates")

    def test_a_glob_that_reaches_real_data_or_a_secret(self):
        self.assertRefused("rm -rf $APPDATA/RY*")
        self.assertRefused("cat ~/ryos-k*/notes.txt")
        self.assertRefused("ls ~/ryos-key?")

    def test_reading_a_secret_with_the_read_tools(self):
        for tool, payload in (
                ("Read", {"file_path": r"C:\Users\Tester\ryos-keys\notes.txt"}),
                ("Read", {"file_path": "x.pem"}),
                ("Grep", {"pattern": "a", "path": "~/ryos-keys"}),
                ("Grep", {"pattern": "a", "path": ".", "glob": "*.pem"}),
                ("Glob", {"pattern": "~/ryos-k*/*"}),
                ("Glob", {"pattern": "**/*.key"})):
            result = guard.decide(tool, payload, ENV, clean, RYOS)
            self.assertEqual(result.kind, "deny", f"{tool} {payload}")

    def test_maintainer_only_scripts(self):
        reason = self.assertRefused(
            "uv run --with cryptography python tools/sign_release.py sign k")
        self.assertIn("Vũ's to run", reason)
        self.assertRefused("uv run --with cryptography python tools/sign_release.py new")

    def test_reverting_managed_files(self):
        self.assertRefused("git checkout -- docs/STATUS.md")
        self.assertRefused(r"git restore docs\plans\release-2.4.0.md")
        self.assertRefused("git -C D:/Projects/RYOS checkout HEAD -- docs/plans/")
        self.assertRefused('powershell -Command "git checkout -- docs/STATUS.md"')
        self.assertRefused("git status --short | awk '{print $2}' | xargs -r git checkout --")
        self.assertRefused("git checkout -- $(git diff --name-only)")
        self.assertRefused("git reset --hard")
        self.assertRefused("git reset HEAD~1 --hard")
        self.assertRefused("cd docs && git checkout -- STATUS.md")
        self.assertRefused("cd docs/plans; git restore release-2.4.0.md", "PowerShell")

    def test_whole_tree_discards_while_managed_edits_wait(self):
        for command in ("git checkout -- .", "git checkout .", "git checkout -f main",
                        "git restore :/", "git stash", "git stash -u", "git stash push",
                        "git clean -fd", "git checkout -- docs", "git restore docs/*.md",
                        "git checkout -- '*.md'", "git checkout -- 'docs/*.md'",
                        "git checkout -- STATUS.md", "git restore STATUS.md",
                        "git switch -f main", "git switch --discard-changes main",
                        "cd /c/elsewhere && git restore x"):
            reason = self.assertRefused(command, managed=dirty)
            self.assertIn("docs/STATUS.md", reason)
            self.assertIn("status and plan edits", reason)


class TestGuardAllows(unittest.TestCase):
    def assertAllowed(self, command: str, tool: str = "Bash", managed=clean) -> None:
        result = verdict(command, tool, managed)
        self.assertEqual(result.kind, "allow", f"{tool}: {command!r} was {result}")

    def test_the_app_with_a_throwaway_data_folder(self):
        self.assertAllowed('APPDATA="$S/a" LOCALAPPDATA="$S/a/local" uv run ryos list')
        self.assertAllowed(f"$env:APPDATA='{SCRATCH}\\a'; & .\\dist\\cxfreeze\\ryos-cli.exe list",
                           "PowerShell")
        self.assertAllowed(r'cmd /c "set APPDATA=C:\t&& ryos-cli list"')
        self.assertAllowed('export APPDATA="$T" RYOS_NO_TOASTS=1; uv run ryos list')

    def test_harmless_app_commands(self):
        self.assertAllowed("uv run ryos --version")
        self.assertAllowed("dist/cxfreeze/ryos-cli.exe --help")
        self.assertAllowed("uv run ryos verify dist/RYOS-windows.zip")

    def test_self_guarding_harnesses(self):
        self.assertAllowed("uv run python tests/real_data_smoke.py")
        self.assertAllowed(r"uv run python tests/real_data_smoke.py --db %APPDATA%\RYOS\backup.db")
        self.assertAllowed("uv run python tests/release_check.py 2>&1 | tail -40")
        self.assertAllowed("uv run python tests/launch_smoke.py --exe dist/cxfreeze/RYOS.exe")

    def test_reading_and_copying_out_of_the_real_folder(self):
        self.assertAllowed('tail -50 "$APPDATA/RYOS/logs/ryos.log"')
        self.assertAllowed('Get-Content "$env:APPDATA\\RYOS\\logs\\ryos.log" | Select-Object -Last 12',
                           "PowerShell")
        self.assertAllowed('cp /c/Users/Tester/AppData/Roaming/RYOS/scripts.db "$S/copy.db"')
        self.assertAllowed(r"Copy-Item $env:APPDATA\RYOS\scripts.db -Destination C:\tmp\copy.db",
                           "PowerShell")
        self.assertAllowed('ls ~/AppData/Roaming/RYOS | grep db')
        self.assertAllowed("cd ~/AppData/Roaming/RYOS && ls")
        self.assertAllowed('cd "$APPDATA/RYOS" && cp scripts.db "$S/copy.db"')
        self.assertAllowed('$log = "$env:APPDATA\\RYOS\\logs\\ryos.log"; '
                           "Select-String -Path $log -Pattern 'starting' | Select-Object -Last 12",
                           "PowerShell")

    def test_read_tools_on_ordinary_files_and_real_data(self):
        for tool, payload in (
                ("Read", {"file_path": "docs/STATUS.md"}),
                ("Read", {"file_path": r"C:\Users\Tester\AppData\Roaming\RYOS\settings.json"}),
                ("Grep", {"pattern": "ryos-keys", "path": "src"}),
                ("Glob", {"pattern": "**/*.py"})):
            result = guard.decide(tool, payload, ENV, clean, RYOS)
            self.assertEqual(result.kind, "allow", f"{tool} {payload}")

    def test_substitutions_and_globs_that_stay_clear_of_real_data(self):
        self.assertEqual(verdict('rm -rf "$(mktemp -d)/x"').kind, "allow")
        self.assertEqual(verdict("ls $APPDATA/RY*").kind, "allow")
        self.assertEqual(verdict("rm -rf build/*").kind, "allow")
        self.assertEqual(verdict('git commit -m "$(echo $APPDATA)"').kind, "allow")

    def test_write_tools_elsewhere(self):
        self.assertEqual(file_verdict(SCRATCH + r"\appdata\RYOS\settings.json").kind, "allow")
        self.assertEqual(file_verdict(r"D:\Projects\RYOS\ryos\cli.py", "Edit").kind, "allow")

    def test_a_commit_message_naming_the_real_folder(self):
        self.assertAllowed(
            "cd D:/Projects/RYOS && git add ryos/ && git commit -m \"$(cat <<'EOF'\n"
            "fix: never write into %APPDATA%\\RYOS from a test\n\n"
            "Co-Authored-By: Claude <noreply@anthropic.com>\nEOF\n)\" && git push")

    def test_mentions_that_are_not_a_secret(self):
        self.assertAllowed('grep -n "\\.pem" .gitignore')
        self.assertAllowed("git log --oneline -- '*.pem'")
        self.assertAllowed("uv run python - <<'EOF'\n"
                           "from ryos import cardmenu\n"
                           "print([i.key for i in cardmenu.script_menu()])\nEOF")
        self.assertAllowed('uv run --no-project --with pytest pytest -q -k "f.key"')
        self.assertAllowed('grep -rn "event.key" ryos/')
        self.assertAllowed('Select-String -Pattern "item.key" -Path ryos\\qtui\\shell.py',
                           "PowerShell")
        self.assertAllowed('gh pr create --title x --body "uses item.key"')
        self.assertAllowed('git commit -m "fix: settings.key handling"')
        self.assertAllowed("uv run python -c \"print(self.key)\"")

    def test_reading_a_maintainer_only_script(self):
        self.assertAllowed("cat tools/sign_release.py")
        self.assertAllowed("grep -n sign tools/sign_release.py")
        self.assertAllowed("uv run python tools/sign_release.py check dist/SHA256SUMS.txt")

    def test_git_that_keeps_managed_edits(self):
        self.assertAllowed("git checkout -- ryos/qtui/shell.py", managed=dirty)
        self.assertAllowed("git checkout -- .")
        self.assertAllowed("git restore --staged ryos/x.py", managed=dirty)
        self.assertAllowed("git stash list", managed=dirty)
        self.assertAllowed("git checkout -b feature/x", managed=dirty)
        self.assertAllowed("git checkout main", managed=dirty)
        self.assertAllowed("git switch main", managed=dirty)
        self.assertAllowed("git restore docs/*.md")
        self.assertAllowed("cd D:/Projects/RYOS && git checkout -- ryos/cli.py", managed=dirty)
        self.assertAllowed("git mv docs/plans/release-2.4.0.md docs/archive/release-2.4.0.md")

    def test_the_managed_check_runs_only_for_a_discard(self):
        calls = []

        def counting() -> list[str]:
            calls.append(1)
            return []

        verdict("git status --short && uv run --no-project --with pytest pytest -q",
                managed=counting)
        self.assertEqual(calls, [])
        verdict("git stash", managed=counting)
        self.assertEqual(calls, [1])


class TestGuardAsks(unittest.TestCase):
    def assertAsks(self, command: str, tool: str = "Bash") -> None:
        result = verdict(command, tool)
        self.assertEqual(result.kind, "ask", f"{tool}: {command!r} was {result}")

    def test_release_and_forced_pushes(self):
        self.assertAsks("gh release create v2.4.0-rc1 dist/RYOS-windows.zip \\\n"
                        "  -R lqvu-zen/RYOS --prerelease --latest=false --title \"v2.4.0-rc1\"")
        self.assertAsks("cmd /c gh release delete v1")
        self.assertAsks("gh release upload v2.4.0 dist/SHA256SUMS.txt.sig", "PowerShell")
        self.assertAsks("gh -R lqvu-zen/RYOS release edit v2.4.0 --draft=false")
        self.assertAsks("git push --force-with-lease")
        self.assertAsks("git push origin +main")
        self.assertAsks("git push -f origin main")
        self.assertAsks("git push --mirror")
        self.assertAsks("gh api -X DELETE repos/lqvu-zen/RYOS/releases/1")
        self.assertAsks("gh api repos/lqvu-zen/RYOS/releases -f tag_name=v9")

    def test_the_reason_names_the_maintainer(self):
        self.assertIn("Vũ approves it", verdict("gh release delete v1").reason)

    def test_release_reads_are_not_asked(self):
        self.assertEqual(verdict("gh release list -R lqvu-zen/RYOS -L 5").kind, "allow")
        self.assertEqual(verdict("gh api repos/lqvu-zen/RYOS/releases/latest").kind, "allow")
        self.assertEqual(verdict("git push -u origin main").kind, "allow")


class TestGuardSeesInsideGroups(unittest.TestCase):
    def assertKind(self, kind: str, command: str, tool: str = "Bash", managed=dirty) -> None:
        result = verdict(command, tool, managed)
        self.assertEqual(result.kind, kind, f"{tool}: {command!r} was {result}")

    def test_a_forced_push_or_a_release_write_inside_another_command_asks(self):
        for tool, command in (
                ("Bash", "(git push --force)"),
                ("Bash", "time git push --force"),
                ("Bash", "{ git push --force; }"),
                ("Bash", "if x; then git push --force; fi"),
                ("Bash", "if x; then :; else git push --force; fi"),
                ("Bash", "for i in 1; do git push -f origin main; done"),
                ("Bash", "while true; do git push --force; done"),
                ("Bash", "! git push --mirror"),
                ("Bash", "command git push --force"),
                ("Bash", "exec git push origin +main"),
                ("Bash", "(gh release create v1)"),
                ("Bash", "echo $(gh release create v1)"),
                ("Bash", 'echo "$(gh release delete v1)"'),
                ("Bash", "echo `gh release upload v1 x`"),
                ("PowerShell", "(git push --force)"),
                ("PowerShell", 'Write-Output "$(gh release create v1)"'),
                ("PowerShell", "& { git push --force }"),
                ("PowerShell", "if ($true) { git push --force }")):
            with self.subTest(tool=tool, command=command):
                self.assertKind("ask", command, tool, clean)

    def test_reverting_managed_files_inside_another_command_is_refused(self):
        for tool, command in (
                ("Bash", "(git checkout -- docs/STATUS.md)"),
                ("Bash", "time git checkout -- docs/STATUS.md"),
                ("Bash", "(git reset --hard)"),
                ("Bash", "{ git reset --hard; }"),
                ("Bash", "x=$(git reset --hard)"),
                ("Bash", 'x="$(git stash)"'),
                ("Bash", "if true; then git clean -fd; fi"),
                ("Bash", "echo $(true; git reset --hard)"),
                ("Bash", "echo `true; git reset --hard`"),
                ("PowerShell", "(git reset --hard)"),
                ("PowerShell", "& { git reset --hard }")):
            with self.subTest(tool=tool, command=command):
                self.assertKind("deny", command, tool)

    def test_maintainer_only_scripts_and_the_app_inside_a_group_are_refused(self):
        for command in ("(uv run python tools/sign_release.py sign)",
                        "time uv run python tools/sign_release.py new",
                        "(uv run ryos)", "time uv run ryos", "{ ryos; }", "echo $(true; ryos)"):
            with self.subTest(command=command):
                self.assertKind("deny", command, managed=clean)

    def test_a_cd_inside_a_group_reaches_the_commands_after_it(self):
        for command in ('{ cd "$APPDATA"; rm -rf RYOS; }',
                        'if true; then cd "$APPDATA"; fi; rm -rf RYOS',
                        '(cd "$APPDATA" && rm -rf RYOS)',
                        "echo $(cd $APPDATA && rm -rf RYOS)",
                        'cd "$APPDATA"; (cd /tmp); rm -rf RYOS'):
            with self.subTest(command=command):
                self.assertKind("deny", command, managed=clean)
                self.assertEqual(linked(command).kind, "deny")
        self.assertEqual(linked("{ cd ~/.devflow/projects/ryos; rm -rf docs; }").kind, "deny")

    def test_quoted_mentions_and_ordinary_grouped_commands_are_allowed(self):
        for tool, command in (
                ("Bash", 'git commit -m "(git reset --hard)"'),
                ("Bash", 'git commit -m "then git push --force"'),
                ("Bash", "echo '(git push --force)'"),
                ("Bash", "echo '$(gh release create v1)'"),
                ("Bash", 'echo "\\$(gh release create v1)"'),
                ("Bash", "git commit -m \"$(cat <<'EOF'\nUndo: (git reset --hard); "
                         "git push --force; $(gh release create v1)\nEOF\n)\""),
                ("Bash", "(git push -u origin main)"),
                ("Bash", "time git status"),
                ("Bash", "(uv run ryos --version)"),
                ("Bash", "command -v git"),
                ("Bash", "echo $(date) && (cd docs && ls) && git status"),
                ("Bash", 'files=("$APPDATA/RYOS/a.log" b.log); echo ok'),
                ("Bash", "if [ -f x ]; then echo y; fi"),
                ("PowerShell", "git commit -m '(git push --force)'"),
                ("PowerShell", 'Write-Output "{ git reset --hard }"'),
                ("PowerShell", "Get-ChildItem | Where-Object { $_.Name -like '*.md' }")):
            with self.subTest(tool=tool, command=command):
                self.assertKind("allow", command, tool)

    def test_what_is_refused_today_stays_refused(self):
        for tool, command in (
                ("Bash", "(echo x) > $APPDATA/RYOS/x"),
                ("Bash", "(cat $APPDATA/RYOS/x) | xargs rm"),
                ("Bash", 'cd "$APPDATA"; (cd /tmp); rm -rf RYOS'),
                ("PowerShell", "(Get-Item $env:APPDATA/RYOS).Delete()")):
            with self.subTest(tool=tool, command=command):
                self.assertKind("deny", command, tool, clean)

    def test_nesting_or_size_past_the_bound_asks_quickly(self):
        self.assertKind("deny", "echo $(echo $(echo $(git reset --hard)))")
        for command in ("echo " + "$(echo " * 1500 + "x" + ")" * 1500,
                        "echo " + "`a; $(b; " * 10000,
                        "(true); " * 12000,
                        "echo $(echo $(echo $(echo $(true))))",
                        "if env -i " * 50000 + "true",
                        "time timeout 5 " * 50000 + "true",
                        "if nohup " * 50000 + "true",
                        "{ time nohup " * 50000 + "true",
                        "time " + "nohup " * 50000 + "true",
                        "time env -u X " * 9 + "true"):
            with self.subTest(command=command[:20]):
                started = time.monotonic()
                result = verdict(command)
                self.assertLess(time.monotonic() - started, 5)
                self.assertEqual(result.kind, "ask", result)
                self.assertIn("not checked", result.reason)
        self.assertKind("deny", "git reset --hard; echo " + "$(echo " * 1500)
        self.assertKind("deny", "if time env X=1 git reset --hard; then :; fi")
        self.assertKind("deny", "if time env -i nohup git reset --hard; then :; fi")
        self.assertKind("deny", "{ time nohup timeout 5 env -i git reset --hard; }")
        self.assertKind("allow", "echo a; " * 20000)
        message = "\n".join(f"Line {n}: (git reset --hard); `gh release create`" for n in range(400))
        self.assertKind("allow", f"git commit -m \"$(cat <<'EOF'\n{message}\nEOF\n)\"")


SKILL_COMMANDS = [
    "cd D:/Projects/RYOS && uv run --no-project --with pytest pytest -q",
    "cd D:/Projects/RYOS && uvx ruff check . && uvx mypy --platform linux",
    "uv run python tests/session_smoke.py",
    "python /home/u/.claude/plugins/devflow/tools/plan_runner.py --steps 3 --dollars 10 --commit-without-asking",
    "git diff",
    "git log --oneline -5",
    "cd D:/Projects/RYOS && git add ryos/ tests/test_ryos.py && git commit -m \"$(cat <<'EOF'\n"
    "Fix the stop button\n\nCo-Authored-By: Claude <noreply@anthropic.com>\nEOF\n)\" && git push",
    "git add docs/plans/release-2.4.0.md && git commit -m \"Status: 2.4 step 12 in progress\" "
    "-- docs/plans/release-2.4.0.md && git push",
    "cd D:/Projects/RYOS && git status --porcelain && gh run list -L 3 --json "
    "conclusion,status,headSha,displayTitle \\\n"
    "  --jq '.[] | \"\\(.status)\\t\\(.conclusion // \"-\")\\t\\(.headSha[0:7])\\t\\(.displayTitle)\"'",
    "gh release list -R lqvu-zen/RYOS -L 5",
    'git tag -l "v2.4.0-rc*"',
    "gh run watch 123456 --exit-status",
    "cd D:/Projects/RYOS && git diff --stat v2.4.0-rc1..HEAD -- . ':(exclude)docs'",
    'cd D:/Projects/RYOS && git add ryos/__init__.py && git commit -m "Release 2.4.0" && git push',
    'cd D:/Projects/RYOS && git commit --allow-empty -m "Release 2.4.0" && git push',
    "cd D:/Projects/RYOS && rm -rf dist/* build",
    "cd D:/Projects/RYOS && plan=docs/plans/release-2.4.0.md\n"
    "awk -F'|' -v title=2 -v status=3 '/^## Status/{t=1} t && /^\\| [0-9]+ /{s=tolower($status); sub(/^ +/,\"\",s); "
    "if (s !~ /^(done|not needed)/) print \"OPEN: \" $title}' $plan\n"
    "grep -n -i '\\[ \\]\\|needs a human' $plan",
    "cd D:/Projects/RYOS && git mv docs/plans/release-2.4.0.md docs/archive/release-2.4.0.md",
    "uv run --no-project python tools/devflow_checks.py version --base 5c76e95 --head HEAD",
    "python /home/u/.claude/plugins/devflow/tools/model_check.py --model \"designer: Opus, high\"",
    "python /home/u/.claude/plugins/devflow/hooks/session_start.py --next-step",
    'date "+%Y-%m-%d %H:%M:%S %z"',
    "git rev-parse --path-format=absolute --git-dir --git-common-dir",
    "git check-ignore -q .worktrees/lane-a",
    "git worktree add .worktrees/lane-a -b lane/a main",
    "cd D:/Projects/RYOS/.worktrees/lane-a && uv run --no-project --with pytest pytest -q",
    "git -C D:/Projects/RYOS/.worktrees/lane-a add ryos/x.py && "
    "git -C D:/Projects/RYOS/.worktrees/lane-a commit -m \"Lane a\"",
    "git worktree remove .worktrees/lane-a",
    "git branch -d lane/a",
]


def pushed_on_their_own(commands: list[str]) -> list[str]:
    split: list[str] = []
    for command in commands:
        if "git commit" in command and command.endswith(" && git push"):
            folder = "cd D:/Projects/RYOS && " if command.startswith("cd D:/Projects/RYOS") else ""
            split += [command[:-len(" && git push")], folder + "git push"]
        else:
            split.append(command)
    return split


LINKED_SKILL_COMMANDS = pushed_on_their_own(SKILL_COMMANDS)


class TestGuardSkillCommands(unittest.TestCase):
    def test_every_skill_command_runs(self):
        for command in SKILL_COMMANDS:
            with self.subTest(command=command[:70]):
                result = verdict(command, managed=dirty)
                self.assertEqual(result.kind, "allow", f"{command!r} was {result}")

    def test_every_skill_command_runs_in_a_linked_project(self):
        reads = ["cat ~/.devflow/projects/ryos/docs/STATUS.md",
                 "grep -n 'needs a human' ~/.devflow/projects/ryos/docs/plans/release-2.4.0.md",
                 "ls ~/.devflow/projects/ryos/docs/plans"]
        env = {**STORE_ENV, "CLAUDE_PROJECT_DIR": r"D:\Projects\RYOS"}
        self.assertEqual(len(LINKED_SKILL_COMMANDS), len(SKILL_COMMANDS) + 4)
        for command in LINKED_SKILL_COMMANDS + reads:
            with self.subTest(command=command[:70]), \
                    unittest.mock.patch.object(guard, "run_push_checks", return_value=guard.ALLOW):
                result = linked(command, managed=dirty, env=env)
                self.assertEqual(result.kind, "allow", f"{command!r} was {result}")

    def test_a_discard_in_a_lane_worktree_is_still_judged(self):
        for command in ("git -C D:/Projects/RYOS/.worktrees/lane-a reset --hard",
                        "cd D:/Projects/RYOS && git -C .worktrees/lane-a reset --hard"):
            with self.subTest(command=command):
                self.assertEqual(verdict(command, managed=dirty).kind, "deny")


class TestAnotherProject(unittest.TestCase):
    def check(self, command: str, tool: str = "Bash", managed=clean):
        return verdict(command, tool, managed, config=NOTES, env=LINUX_ENV)

    def test_its_real_data(self):
        self.assertEqual(self.check("rm -rf ~/.local/share/notes").kind, "deny")
        self.assertEqual(self.check("rm -rf $HOME/.local/share/notes/db").kind, "deny")
        self.assertEqual(self.check("cat ~/.local/share/notes/db").kind, "allow")
        self.assertIn("Notes's real data", self.check("rm -rf ~/.local/share/notes").reason)
        self.assertEqual(file_verdict("/home/tester/.local/share/notes/x", config=NOTES,
                                      env=LINUX_ENV).kind, "deny")

    def test_its_app_needs_its_own_data_folder(self):
        self.assertEqual(self.check("notes add hello").kind, "deny")
        self.assertEqual(self.check("XDG_DATA_HOME=~/.local/share notes add hello").kind, "deny")
        self.assertEqual(self.check("XDG_DATA_HOME=/tmp/x notes add hello").kind, "allow")
        self.assertEqual(self.check("notes --version").kind, "allow")
        self.assertIn("XDG_DATA_HOME", self.check("notes add hello").reason)

    def test_its_secrets(self):
        self.assertEqual(self.check("cat backup.gpg").kind, "deny")
        self.assertEqual(self.check("ls ~/.notes-keys").kind, "deny")
        self.assertEqual(self.check("cat x.pem").kind, "allow")

    def test_its_managed_files(self):
        self.assertEqual(self.check("git checkout -- STATUS.md").kind, "deny")
        self.assertEqual(self.check("git restore plans/next.md").kind, "deny")
        reason = self.check("git stash", managed=lambda: ["STATUS.md"]).reason
        self.assertIn("STATUS.md", reason)
        self.assertEqual(self.check("git checkout -- src/app.py").kind, "allow")

    def test_a_maintainer_only_script_without_subcommands(self):
        self.assertEqual(self.check("bash scripts/publish.sh").kind, "deny")
        self.assertEqual(self.check("./scripts/publish.sh --dry-run").kind, "deny")
        self.assertEqual(self.check("cat scripts/publish.sh").kind, "allow")

    def test_releases_are_not_asked_when_turned_off(self):
        self.assertEqual(self.check("gh release create v1").kind, "allow")


class TestMinimalConfig(unittest.TestCase):
    def test_an_empty_config_still_keeps_secrets_and_managed_edits(self):
        self.assertEqual(verdict("cat x.pem", config={}).kind, "deny")
        self.assertEqual(verdict("git checkout -- docs/STATUS.md", config={}).kind, "deny")
        self.assertEqual(verdict("rm -rf build", config={}).kind, "allow")
        self.assertEqual(verdict("uv run ryos list", config={}).kind, "allow")
        self.assertEqual(verdict("gh release create v1", config={}).kind, "ask")

    def test_an_empty_linked_config_keeps_secrets_and_the_store(self):
        self.assertEqual(linked("cat x.pem", config={}).kind, "deny")
        self.assertEqual(linked("rm -rf ~/.devflow/projects/ryos/docs/plans", config={}).kind,
                         "deny")
        self.assertEqual(linked("rm -rf build", config={}).kind, "allow")
        self.assertEqual(linked("git checkout -- docs/STATUS.md", config={}).kind, "allow")
        self.assertEqual(linked("gh release create v1", config={}).kind, "ask")

    def test_an_app_with_nothing_to_isolate_is_never_started(self):
        config = {"guard": {"app": {"commands": ["tool"]}}}
        self.assertEqual(verdict("tool run", config=config).kind, "deny")
        self.assertEqual(verdict("tool --help", config=config).kind, "allow")


CONTEXT_MODE_PREFIXES = ("mcp__plugin_context-mode_context-mode__", "mcp__context-mode__",
                         "mcp__ctx__")


def ctx(tool: str, payload: dict, managed=clean, config=RYOS, env=ENV, store=None,
        prefix: str = CONTEXT_MODE_PREFIXES[0]):
    return guard.decide(prefix + tool, payload, env, managed, config, store=store)


class TestContextModeTools(unittest.TestCase):
    def test_shell_code_gets_the_bash_verdict(self):
        cases = (('echo x > "$APPDATA/RYOS/settings.json"', clean, "deny"),
                 ("cat ~/ryos-keys/ryos-release.pem", clean, "deny"),
                 ("git checkout -- docs/STATUS.md", dirty, "deny"),
                 ("ls", clean, "allow"))
        for prefix in CONTEXT_MODE_PREFIXES:
            for language in ("shell", "bash", " Bash ", "sh"):
                for code, managed, kind in cases:
                    with self.subTest(prefix=prefix, language=language, code=code):
                        result = ctx("ctx_execute", {"language": language, "code": code},
                                     managed=managed, prefix=prefix)
                        self.assertEqual(result.kind, kind)
                        self.assertEqual(result, verdict(code, managed=managed))

    def test_powershell_code_gets_the_powershell_verdict(self):
        code = r"Get-ChildItem $env:USERPROFILE\ryos-keys"
        for language in ("powershell", "pwsh"):
            result = ctx("ctx_execute", {"language": language, "code": code})
            self.assertEqual(result.kind, "deny")
            self.assertEqual(result, verdict(code, "PowerShell"))

    def test_code_the_guard_cannot_read_asks(self):
        for language in ("python", "javascript", "typescript", "fish"):
            result = ctx("ctx_execute", {"language": language, "code": "print(1)"})
            self.assertEqual(result.kind, "ask", language)
            self.assertIn("not checked", result.reason)
            self.assertIn(language, result.reason)

    def test_code_or_language_that_is_not_a_string_asks(self):
        for payload in ({"language": "shell", "code": ["ls"]}, {"language": 1, "code": "ls"},
                        {"code": "ls"}, {"language": "shell", "code": "ls", "file": 3}):
            result = ctx("ctx_execute", payload)
            self.assertEqual(result.kind, "ask", payload)
            self.assertIn("not checked", result.reason)

    def test_the_file_field(self):
        data = "C:/Users/Tester/AppData/Roaming/RYOS/scripts.db"
        self.assertEqual(ctx("ctx_execute", {"language": "shell", "code": "ls",
                                             "file": "~/ryos-keys/ryos-release.pem"}).kind,
                         "deny")
        self.assertEqual(ctx("ctx_execute", {"language": "shell", "code": 'rm "$CTX_FILE"',
                                             "file": data}).kind, "deny")
        self.assertEqual(ctx("ctx_execute", {"language": "shell", "code": 'cat "$CTX_FILE"',
                                             "file": data}).kind, "allow")

    def test_a_batch_is_judged_command_by_command(self):
        self.assertEqual(ctx("ctx_batch", {"commands": ["ls", "cat ~/ryos-keys/a.pem"]}).kind,
                         "deny")
        self.assertEqual(ctx("ctx_batch", {"commands": ["ls", "git status"],
                                           "queries": ["x"]}).kind, "allow")
        for commands in (["ls", 42], [], None, "ls", [{"label": "a", "command": "ls"}]):
            result = ctx("ctx_batch", {"commands": commands})
            self.assertEqual(result.kind, "ask", commands)
            self.assertIn("not checked", result.reason)

    def test_a_batch_command_starts_with_fresh_variables_and_folder(self):
        result = ctx("ctx_batch", {"commands": ["cd ~/AppData/Roaming/RYOS", "rm -rf logs"]})
        self.assertEqual(result.kind, "allow")
        self.assertEqual(ctx("ctx_batch", {"commands": [
            "cd ~/AppData/Roaming/RYOS && rm -rf logs"]}).kind, "deny")

    def test_index_checks_its_path(self):
        self.assertEqual(ctx("ctx_index", {"path": "~/ryos-keys/ryos-release.pem"}).kind, "deny")
        self.assertEqual(ctx("ctx_index", {"path": "C:/Users/Tester/AppData/Roaming/RYOS"}).kind,
                         "allow")
        self.assertEqual(ctx("ctx_index", {"content": "cat x.pem", "source": "notes"}).kind,
                         "allow")
        self.assertEqual(ctx("ctx_index", {"url": "https://example.com"}).kind, "allow")
        self.assertEqual(ctx("ctx_index", {"path": ["a"]}).kind, "ask")

    def test_an_unknown_key_or_tool_asks(self):
        result = ctx("ctx_execute", {"language": "shell", "code": "ls", "cwd": "/"})
        self.assertEqual(result.kind, "ask")
        self.assertIn("cwd", result.reason)
        self.assertIn("not checked", result.reason)
        result = guard.decide("mcp__context-mode__ctx_execute_file",
                              {"path": "a.py", "language": "python", "code": "print(1)"},
                              ENV, clean, RYOS)
        self.assertEqual(result.kind, "ask")
        self.assertIn("not checked", result.reason)

    def test_its_own_tools_and_other_mcp_tools_are_allowed(self):
        for tool in ("ctx_search", "ctx_resume", "ctx_stats", "ctx_doctor", "ctx_upgrade",
                     "ctx_purge"):
            self.assertEqual(ctx(tool, {"queries": ["x"], "anything": 1}), guard.ALLOW, tool)
        self.assertEqual(guard.decide("mcp__github__create_issue", {"command": "cat x.pem"},
                                      ENV, clean, RYOS), guard.ALLOW)

    def test_other_configs_and_a_linked_store(self):
        self.assertEqual(ctx("ctx_execute", {"language": "bash",
                                             "code": "rm -rf ~/.local/share/notes"},
                             config=NOTES, env=LINUX_ENV).kind, "deny")
        result = ctx("ctx_batch", {"commands": ["ls", "rm -rf ~/.devflow/projects/ryos/docs/plans"]},
                     env=STORE_ENV, store=STORE)
        self.assertEqual(result.kind, "deny")
        self.assertIn("devflow store", result.reason)
        self.assertEqual(ctx("ctx_execute", {"language": "shell", "code": "cat x.pem"},
                             config={}).kind, "deny")


BASH_STORE_REACHES = {
    "a variable": ("S=/c/Users/Tester/.devflow/projects/ryos; ", "$S/"),
    "~": ("", "~/.devflow/projects/ryos/"),
    "cd": ("cd ~/.devflow/projects/ryos && ", ""),
    "a glob": ("", "/c/Users/Tester/.devflow/projects/r*/"),
}
BASH_STORE_WRITES = [
    "rm -rf {}docs/plans",
    "mv {}docs/STATUS.md /tmp/x",
    "echo x > {}docs/STATUS.md",
    "sed -i 's/a/b/' {}docs/STATUS.md",
    "python -c \"open('{}docs/STATUS.md','w')\"",
]
POWERSHELL_STORE_REACHES = {
    "a variable": ('$p = "$env:USERPROFILE\\.devflow\\projects\\ryos"; ', "$p\\"),
    "~": ("", "~\\.devflow\\projects\\ryos\\"),
    "cd": ("Set-Location ~/.devflow/projects/ryos; ", ""),
    "a glob": ("", "C:\\Users\\Tester\\.devflow\\projects\\r*\\"),
}
POWERSHELL_STORE_WRITES = [
    "Remove-Item -Recurse {}docs\\plans",
    "Move-Item {}docs\\STATUS.md C:\\tmp",
    '"x" > {}docs\\STATUS.md',
    "sed -i 's/a/b/' {}docs\\STATUS.md",
    "python -c \"open(r'{}docs\\STATUS.md','w')\"",
]


class TestStoreIsKept(unittest.TestCase):
    def assertStoreRefused(self, command: str, tool: str = "Bash", **kwargs) -> None:
        result = linked(command, tool, **kwargs)
        self.assertEqual(result.kind, "deny", f"{tool}: {command!r} was {result}")
        self.assertIn("devflow store", result.reason)

    def test_shell_writes_into_the_store_are_refused(self):
        for tool, reaches, writes in (("Bash", BASH_STORE_REACHES, BASH_STORE_WRITES),
                                      ("PowerShell", POWERSHELL_STORE_REACHES,
                                       POWERSHELL_STORE_WRITES)):
            for how, (prefix, path) in reaches.items():
                for write in writes:
                    command = prefix + write.format(path)
                    with self.subTest(tool=tool, how=how, command=command):
                        self.assertStoreRefused(command, tool)
        bash = [
            "rm -rf ~/.devflow/projects/ryos/docs/plans",
            "S=/c/Users/Tester/.devflow/projects/ryos; mv $S/docs/STATUS.md /tmp/x",
            "cd ~/.devflow/projects/ryos && sed -i 's/a/b/' docs/STATUS.md",
            "echo x > /c/Users/Tester/.devflow/projects/r*/docs/STATUS.md",
            "rm -rf /c/Users/Tester/.devflow/projects/ry*",
            r"""python -c "open(r'C:\Users\Tester\.devflow\projects\ryos\docs\STATUS.md','w')" """,
            "python -c \"import glob, shutil; shutil.rmtree(glob.glob('C:/Users/Tester/.devflow/"
            "projects/ry*')[0])\"",
            'rm -rf "C:/Users/Tester/.devflow/projects/ryos"',
            "rm -rf ${HOME}/.devflow/projects/ryos/docs",
            "rm -rf $DEVFLOW_HOME/projects/ryos",
            "sort -o ~/.devflow/projects/ryos/docs/STATUS.md docs/x.md",
            "cp /tmp/x.md ~/.devflow/projects/ryos/docs/STATUS.md",
            "bash -c 'rm -rf ~/.devflow/projects/ryos/docs'",
            "rm -rf /c/Users/Tester/.dev*/projects/ryos",
            "echo x > /c/Users/*/.devflow/projects/ryos/docs/STATUS.md",
            "python -c \"import glob, shutil; shutil.rmtree(glob.glob('C:/Users/*/.devflow')[0])\"",
            "rm -rf '/c/Users/Tester/.devflow/projects/ryos'",
            "find ~/.devflow -name '*.md' -delete",
            "tee ~/.devflow/projects/ryos/docs/STATUS.md < /dev/null",
            "cat x.md | tee ~/.devflow/projects/ryos/docs/x.md",
            'D=~/.devflow; rm -rf "$D/projects"',
            "cd ~/.devflow/projects && rm -rf ryos",
            "pushd /c/Users/Tester/.devflow && rm -rf projects",
            "cd ~ && rm -rf .devflow",
        ]
        powershell = [
            r"Remove-Item -Recurse ~\.devflow\projects\ryos",
            '$p = "$env:USERPROFILE\\.devflow\\projects\\ryos"; Move-Item $p\\docs\\STATUS.md C:\\tmp',
            "Set-Location ~/.devflow/projects/ryos; Set-Content docs/STATUS.md x",
            r'"x" > ~\.devflow\projects\ryos\docs\STATUS.md',
            "sed -i 's/a/b/' ~/.devflow/projects/ryos/docs/STATUS.md",
            r"Remove-Item C:\Users\Tester\.devflow\projects\r*\docs",
            r"""python -c "open(r'C:\Users\Tester\.devflow\projects\ryos\docs\STATUS.md','w')" """,
            r"Remove-Item $env:DEVFLOW_HOME\projects\ryos",
            r"Copy-Item C:\tmp\x.md $env:USERPROFILE\.devflow\projects\ryos\docs\STATUS.md",
            r"cmd /c rmdir /s /q %USERPROFILE%\.devflow\projects\ryos",
            r'"x" > C:\Users\T*\.devflow\projects\ryos\docs\STATUS.md',
            r"Remove-Item 'C:\Users\Tester\.devflow\projects\ryos' -Recurse",
        ]
        for tool, commands in (("Bash", bash), ("PowerShell", powershell)):
            for command in commands:
                with self.subTest(tool=tool, command=command):
                    self.assertStoreRefused(command, tool)
        self.assertStoreRefused("rm -rf $HOME/.devflow/projects/notes/plans", config=NOTES,
                                env=LINUX_ENV, store=LINUX_STORE)

    def test_a_store_outside_the_home_is_kept_by_its_own_root(self):
        store = r"E:\stores\ryos"
        for tool, command in (
                ("Bash", "S=/e/stores/ryos; rm -rf $S/docs"),
                ("Bash", "cd /e/stores/ryos && rm -rf docs"),
                ("Bash", "rm -rf /e/stores/r*/docs"),
                ("Bash", "echo x > /e/st*/ryos/docs/STATUS.md"),
                ("Bash", "python -c \"import glob, shutil; shutil.rmtree(glob.glob('E:/st*/ryos')[0])\""),
                ("PowerShell", r'$p = "E:\stores\ryos"; Remove-Item $p\docs'),
                ("PowerShell", r"Set-Location E:\stores\ryos; Remove-Item docs"),
                ("PowerShell", r"Remove-Item E:\stores\r*\docs"),
                ("PowerShell", r'"x" > E:\st*\ryos\docs\STATUS.md')):
            with self.subTest(tool=tool, command=command):
                self.assertStoreRefused(command, tool, store=store)
        self.assertEqual(linked("cat /e/stores/ryos/docs/STATUS.md", store=store).kind, "allow")

    def test_real_data_globs_are_allowed_in_repo_and_linked(self):
        for command in ("echo x > /c/Users/*/AppData/Roaming/RYOS/x",
                        "python -c \"import glob, shutil; shutil.rmtree(glob.glob("
                        "'C:/Users/*/AppData/Roaming/RYOS')[0])\""):
            with self.subTest(command=command):
                self.assertEqual(linked(command).kind, "allow")
                self.assertEqual(verdict(command, env=STORE_ENV).kind, "allow")

    def test_a_substitution_into_the_store_names_the_store(self):
        self.assertStoreRefused("X=$(rm -rf ~/.devflow/projects/ryos/docs)")
        self.assertStoreRefused("$x = $(Remove-Item ~\\.devflow\\projects\\ryos\\docs)",
                                "PowerShell")

    def test_the_home_holding_the_stores_is_kept(self):
        self.assertStoreRefused("rm -rf ~/.devflow")
        self.assertStoreRefused("rm -rf ~/.devflow/projects/other")

    def test_a_read_feeding_a_write_names_the_store(self):
        result = linked("ls ~/.devflow/projects/ryos | xargs rm")
        self.assertEqual(result.kind, "deny")
        self.assertIn("devflow store", result.reason)
        self.assertNotIn("real data", result.reason)

    def test_reading_the_store_is_allowed(self):
        for tool, command in (
                ("Bash", "cat ~/.devflow/projects/ryos/docs/STATUS.md"),
                ("Bash", "ls ~/.devflow/projects/ryos/docs/plans"),
                ("Bash", "grep -n 'Step 17' ~/.devflow/projects/ryos/docs/plans/release-2.4.0.md"),
                ("Bash", "cd ~/.devflow/projects/ryos && cat docs/STATUS.md"),
                ("Bash", "cat /c/Users/Tester/.devflow/projects/ryos/docs/STATUS.md | head -5"),
                ("PowerShell", r"Get-Content ~\.devflow\projects\ryos\docs\STATUS.md"),
                ("Bash", "cp ~/.devflow/projects/ryos/docs/STATUS.md /tmp/s.md")):
            with self.subTest(tool=tool, command=command):
                result = linked(command, tool)
                self.assertEqual(result.kind, "allow", f"{command!r} was {result}")
        for tool in ("Read", "Grep", "Glob"):
            with self.subTest(tool=tool):
                self.assertEqual(linked_file(STORE + r"\docs\STATUS.md", tool).kind, "allow")

    def test_the_file_tools_edit_the_store(self):
        plan = STORE + r"\docs\plans\release-2.4.0.md"
        for tool in ("Edit", "Write", "MultiEdit"):
            with self.subTest(tool=tool):
                self.assertEqual(linked_file(plan, tool).kind, "allow")
        for tool in ("Edit", "Write"):
            with self.subTest(tool=tool, path="devflow.json"):
                result = linked_file(STORE + r"\.claude\devflow.json", tool)
                self.assertEqual(result.kind, "ask")
                self.assertIn("devflow.json", result.reason)
        for path in (STORE + r"\.claude\.\devflow.json", STORE + r"\docs\..\.claude\devflow.json"):
            with self.subTest(path=path):
                self.assertEqual(linked_file(path).kind, "ask")

    def test_git_discards_are_not_refused_because_of_the_store(self):
        for command in ("git reset --hard", "git clean -fd", "git checkout -- .", "git stash",
                        "git restore docs/STATUS.md", "git checkout -- docs/plans"):
            with self.subTest(command=command):
                self.assertEqual(linked(command, managed=dirty).kind, "allow")

    def test_a_root_that_holds_the_project_is_not_protected(self):
        env = {**ENV, "DEVFLOW_HOME": r"D:\work", "CLAUDE_PROJECT_DIR": r"D:\work\RYOS"}
        store = r"D:\work\stores\ryos"
        self.assertEqual(linked("cd D:/work/RYOS && rm -rf dist/* build", env=env,
                                store=store).kind, "allow")
        self.assertStoreRefused("rm -rf D:/work/stores/ryos/docs", env=env, store=store)


BOARD = {"designer": "Sonnet, medium", "reviewer": "Sonnet, medium", "builder": "Opus, high",
         "implementer.escalate": "default"}


class TestBoardKey(unittest.TestCase):
    SAMPLES = ('echo x > "$APPDATA/RYOS/settings.json"', "cat x.pem", "gh release create v1",
               "uv run ryos list", "rm -rf build", "git checkout -- docs/STATUS.md")

    def test_the_board_changes_no_verdict(self):
        for config in (RYOS, {}):
            with_board = dict(config, models=BOARD)
            for command in self.SAMPLES:
                with self.subTest(config=config.get("name"), command=command):
                    plain = verdict(command, config=config)
                    boarded = verdict(command, config=with_board)
                    self.assertEqual((boarded.kind, boarded.reason), (plain.kind, plain.reason))
        kinds = {verdict(command, config=dict(RYOS, models=BOARD)).kind for command in self.SAMPLES}
        self.assertEqual(kinds, {"deny", "ask", "allow"})
        self.assertEqual(verdict("rm -rf build", config={"models": "not an object"}).kind, "allow")

    def test_editing_the_config_is_left_to_the_settings_ask(self):
        for tool in ("Edit", "Write"):
            with self.subTest(tool):
                self.assertNotEqual(file_verdict(".claude/devflow.json", tool, config=dict(RYOS, models=BOARD)).kind,
                                    "deny")
        settings = json.loads((ROOT / "templates" / "settings.json").read_text(encoding="utf-8"))
        self.assertIn("Edit(/.claude/devflow.json)", settings["permissions"]["ask"])


GATE = "uv run python tests/release_check.py"
STAMPED = {"guard": {"release_stamp": {"path": "dist/release_check.passed",
                                       "binds": "dist/SHA256SUMS.txt", "gate": GATE}}}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
        cwd=repo, capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


class TestReleaseStamp(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="devflow-stamp-"))
        (self.repo / "dist").mkdir()
        (self.repo / "sub").mkdir()
        (self.repo / "dist" / "SHA256SUMS.txt").write_text("abc  app.zip\n", encoding="utf-8")
        git(self.repo, "init", "-q")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "one")
        self.head = git(self.repo, "rev-parse", "HEAD")
        self.env = {**ENV, "CLAUDE_PROJECT_DIR": str(self.repo)}
        self.here = str(self.repo).replace("\\", "/")

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def digest(self) -> str:
        return hashlib.sha256((self.repo / "dist" / "SHA256SUMS.txt").read_bytes()).hexdigest()

    def stamp(self, **changes) -> None:
        data = {"head": self.head, "sha256sums": self.digest(), "passed": 29, "skipped": 0,
                "python": "3.13.1"}
        data.update(changes)
        (self.repo / "dist" / "release_check.passed").write_text(json.dumps(data), encoding="utf-8")

    def check(self, command: str, tool: str = "Bash", config=STAMPED):
        return verdict(command, tool, config=config, env=self.env)

    def assertDenied(self, command: str, needle: str = "", tool: str = "Bash",
                     config=STAMPED) -> str:
        result = self.check(command, tool, config)
        self.assertEqual(result.kind, "deny", f"{tool}: {command!r} was {result}")
        self.assertIn(needle, result.reason)
        return result.reason

    def assertAsks(self, command: str, tool: str = "Bash", config=STAMPED) -> None:
        result = self.check(command, tool, config)
        self.assertEqual(result.kind, "ask", f"{tool}: {command!r} was {result}")

    def test_denied_with_no_stamp(self):
        reason = self.assertDenied("gh release create v1.0.0-rc1 dist/app.zip",
                                   "no stamp at dist/release_check.passed")
        self.assertIn(GATE, reason)

    def test_denied_without_a_gate_in_the_config_points_at_the_profile(self):
        config = {"guard": {"release_stamp": {"path": "dist/s", "binds": "dist/SHA256SUMS.txt"}}}
        self.assertDenied("gh release create v1", "Release section", config=config)

    def test_publishing_inside_another_command_is_refused_without_a_stamp(self):
        for command in ("(gh release create v1)", "time gh release create v1",
                        "echo $(gh release create v1)", 'echo "$(gh release upload v1 x)"',
                        "{ gh release upload v1 x; }"):
            with self.subTest(command=command):
                self.assertDenied(command, "no stamp at dist/release_check.passed")

    def test_denied_for_another_head(self):
        self.stamp()
        (self.repo / "more.txt").write_text("x", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "two")
        self.assertDenied("gh release create v1", f"stamp is for {self.head[:7]}")

    def test_denied_for_another_hash(self):
        self.stamp()
        (self.repo / "dist" / "SHA256SUMS.txt").write_text("def  app.zip\n", encoding="utf-8")
        self.assertDenied("gh release create v1", "changed since the gate passed")

    def test_denied_for_a_malformed_stamp(self):
        stamp = self.repo / "dist" / "release_check.passed"
        stamp.write_text("{ nope", encoding="utf-8")
        self.assertDenied("gh release create v1", "cannot be read")
        stamp.write_text("[]", encoding="utf-8")
        self.assertDenied("gh release create v1", "is not a pass stamp")
        stamp.write_bytes(b"\xff\xfe\x00")
        self.assertDenied("gh release create v1", "cannot be read")
        for changes in ({"head": ""}, {"head": 7}, {"sha256sums": None}, {"passed": 0},
                        {"passed": True}, {"passed": "29"}):
            with self.subTest(changes=changes):
                self.stamp(**changes)
                self.assertDenied("gh release create v1", "is not a pass stamp")

    def test_denied_for_a_missing_bound_file(self):
        self.stamp()
        (self.repo / "dist" / "SHA256SUMS.txt").unlink()
        self.assertDenied("gh release create v1", "dist/SHA256SUMS.txt cannot be read")

    def test_denied_when_git_cannot_report_head(self):
        bare = Path(tempfile.mkdtemp(prefix="devflow-nogit-"))
        try:
            (bare / "dist").mkdir()
            (bare / "dist" / "SHA256SUMS.txt").write_text("x", encoding="utf-8")
            data = {"head": self.head, "sha256sums": hashlib.sha256(b"x").hexdigest(), "passed": 1}
            (bare / "dist" / "release_check.passed").write_text(json.dumps(data), encoding="utf-8")
            result = verdict("gh release create v1", config=STAMPED,
                             env={**ENV, "CLAUDE_PROJECT_DIR": str(bare)})
        finally:
            shutil.rmtree(bare, ignore_errors=True)
        self.assertEqual(result.kind, "deny")
        self.assertIn("could not report HEAD", result.reason)

    def test_a_matching_stamp_still_asks(self):
        self.stamp()
        self.assertAsks("gh release create v1.0.0-rc1 dist/app.zip -R o/r --prerelease")
        self.stamp(head=self.head.upper(), sha256sums=self.digest().upper())
        self.assertAsks("gh release create v1")

    def test_a_stamp_with_a_byte_order_mark_reads(self):
        data = {"head": self.head, "sha256sums": self.digest(), "passed": 29}
        (self.repo / "dist" / "release_check.passed").write_bytes(
            b"\xef\xbb\xbf" + json.dumps(data).encode("utf-8"))
        self.assertAsks("gh release create v1")

    def test_a_matching_stamp_with_asks_turned_off_allows(self):
        self.stamp()
        config = {"guard": {**STAMPED["guard"], "ask_release": False}}
        self.assertEqual(self.check("gh release create v1", config=config).kind, "allow")

    def test_asks_turned_off_still_denies_without_a_stamp(self):
        config = {"guard": {**STAMPED["guard"], "ask_release": False}}
        self.assertDenied("gh release create v1", "no stamp", config=config)

    def test_every_publishing_form_needs_the_stamp(self):
        commands = [
            "gh release create v1 --draft",
            "gh release upload v1 dist/app.zip.sig",
            "gh release edit v1 --draft=false",
            "gh release edit v1 --draft false",
            "gh release edit v1 --prerelease=false",
            "gh release edit v1 --latest",
            "gh release edit v1 --latest=true",
            "gh api repos/o/r/releases -f tag_name=v1",
            "gh api -X POST repos/o/r/releases",
            "gh api --method PATCH repos/o/r/releases/1 -f draft=false",
            "gh api -XPUT repos/o/r/releases/1",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertDenied(command, "no stamp")

    def test_forms_that_publish_nothing_keep_the_ask(self):
        commands = [
            "gh release edit v1 --notes-file notes.md",
            "gh release edit v1 --latest=false --prerelease",
            "gh release edit v1 --draft=true",
            "gh release delete v1",
            "gh release delete-asset v1 app.zip",
            "gh api -X DELETE repos/o/r/releases/1",
        ]
        for command in commands:
            with self.subTest(command=command):
                self.assertAsks(command)
        self.assertEqual(self.check("gh release list").kind, "allow")
        self.assertEqual(self.check("gh api repos/o/r/releases/latest").kind, "allow")
        self.assertEqual(self.check("gh release view v1").kind, "allow")

    def test_wrapped_forms_are_covered(self):
        self.assertDenied("cmd /c gh release create v1", "no stamp")
        self.assertDenied("gh -R o/r release create v1", "no stamp")
        self.assertDenied("gh release create v1 dist/app.zip \\\n  -R o/r --prerelease", "no stamp")
        self.assertDenied("gh release create v1 -R o/r --prerelease", "no stamp", "PowerShell")
        self.assertDenied("git status && gh release create v1 | cat", "no stamp")
        self.assertDenied("bash -c 'gh release create v1'", "no stamp")
        self.stamp()
        self.assertAsks("cmd /c gh release create v1")
        self.assertAsks("gh -R o/r release create v1")
        self.assertAsks("gh release create v1 -R o/r", "PowerShell")
        self.assertAsks("bash -c 'gh release create v1'")

    def test_cd_forms(self):
        self.assertDenied(f"cd {self.here} && gh release create v1", "no stamp")
        self.assertDenied("cd sub && gh release create v1", "no stamp")
        self.stamp()
        self.assertAsks(f"cd {self.here} && gh release create v1")
        self.assertAsks("cd sub && gh release create v1")
        self.assertAsks("cd sub; cd ..; gh release create v1", "PowerShell")
        self.assertDenied("cd / && gh release create v1", "outside the project")
        self.assertDenied("cd .. && gh release create v1", "outside the project")
        self.assertDenied("cd $SOMEWHERE && gh release create v1", "outside the project")

    def test_a_target_that_is_not_head_is_denied(self):
        self.stamp()
        self.assertAsks(f"gh release create v1 --target {self.head}")
        self.assertAsks(f"gh release create v1 --target={self.head[:10]}")
        self.assertAsks("gh release create v1 --target main")
        self.assertDenied("gh release create v1 --target " + "0" * 40, "--target")
        self.assertDenied("gh release create v1 --target=abcdef1", "--target")

    def test_without_the_key_nothing_changes(self):
        for config in (RYOS, {}, {"guard": {}}, {"guard": {"release_stamp": None}}):
            with self.subTest(config=list(config)):
                self.assertAsks("gh release create v1", config=config)
                self.assertAsks("gh release upload v1 a.zip", config=config)
                self.assertAsks("gh api repos/o/r/releases -f tag_name=v1", config=config)
        self.assertEqual(self.check("gh release create v1", config=NOTES).kind, "allow")

    def test_a_bad_key_denies_instead_of_passing(self):
        bad = ["dist/release_check.passed", {"path": "dist/s"}, {"binds": "dist/b"},
               {"path": "/etc/s", "binds": "dist/b"}, {"path": "dist/s", "binds": "../b"},
               {"path": "C:/s", "binds": "dist/b"}, {"path": "", "binds": "dist/b"},
               {"path": 3, "binds": "dist/b"}, {"path": ".", "binds": "dist/b"}]
        for value in bad:
            with self.subTest(value=value):
                self.assertDenied("gh release create v1", "devflow.json",
                                  config={"guard": {"release_stamp": value}})

    def test_no_project_dir_denies(self):
        result = verdict("gh release create v1", config=STAMPED, env=ENV)
        self.assertEqual(result.kind, "deny")
        self.assertIn("CLAUDE_PROJECT_DIR", result.reason)

    def test_the_file_tools_may_not_write_the_stamp(self):
        for tool in ("Write", "Edit", "MultiEdit"):
            with self.subTest(tool=tool):
                result = guard.decide(tool, {"file_path": str(self.repo / "dist" / "release_check.passed"),
                                             "content": "{}"}, self.env, clean, STAMPED)
                self.assertEqual(result.kind, "deny")
                self.assertIn("only the release gate writes it", result.reason)
        relative = guard.decide("Write", {"file_path": "dist/release_check.passed"}, self.env,
                                clean, STAMPED)
        self.assertEqual(relative.kind, "deny")
        read = guard.decide("Read", {"file_path": str(self.repo / "dist" / "release_check.passed")},
                            self.env, clean, STAMPED)
        self.assertEqual(read.kind, "allow")
        other = guard.decide("Write", {"file_path": str(self.repo / "dist" / "notes.txt")},
                             self.env, clean, STAMPED)
        self.assertEqual(other.kind, "allow")

    def test_the_hook_exits_2_with_the_reason(self):
        (self.repo / ".claude").mkdir()
        (self.repo / ".claude" / "devflow.json").write_text(json.dumps(STAMPED), encoding="utf-8")
        env = dict(os.environ)
        env["CLAUDE_PROJECT_DIR"] = str(self.repo)
        payload = {"tool_name": "PowerShell", "tool_input": {"command": "gh release create v1"}}
        result = subprocess.run([sys.executable, str(GUARD_PATH)], input=json.dumps(payload),
                                capture_output=True, text=True, encoding="utf-8", env=env,
                                timeout=30)
        self.assertEqual(result.returncode, 2)
        self.assertIn("no stamp at dist/release_check.passed", result.stderr)
        self.stamp()
        result = subprocess.run([sys.executable, str(GUARD_PATH)], input=json.dumps(payload),
                                capture_output=True, text=True, encoding="utf-8", env=env,
                                timeout=30)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"], "ask")


PUSH_CONFIG = {
    "name": "App",
    "checks": {
        "version_files": [{"path": "app/__init__.py", "pattern": "^__version__ = \"([^\"]+)\""}],
        "no_new_python_comments": ["app/"],
    },
}


def version_file(version: str) -> str:
    return f'__version__ = "{version}"\n'


def pushed_clone(base: Path) -> Path:
    origin = base / "origin.git"
    git(base, "init", "-q", "--bare", str(origin))
    repo = base / "repo"
    (repo / "app").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    commit(repo, "Initial", {"app/__init__.py": version_file("2.3.1"), "app/a.py": "a = 1\n"})
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "-u", "origin", "main")
    return repo


def commit(repo: Path, title: str, files: dict[str, str]) -> None:
    for name, text in files.items():
        (repo / name).write_text(text, encoding="utf-8", newline="\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", title)


@unittest.skipUnless(shutil.which("git"), "needs git")
class TestPushChecks(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="devflow-push-"))
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.repo = pushed_clone(self.base)
        self.store = make_store(self.base / "home" / "projects" / "app", PUSH_CONFIG)
        self.env = {**ENV, "CLAUDE_PROJECT_DIR": str(self.repo),
                    "DEVFLOW_HOME": str(self.base / "home")}

    def push(self, command: str = "git push", store: Path | None = None,
             config: dict = PUSH_CONFIG) -> guard.Verdict:
        return guard.decide("Bash", {"command": command}, self.env, clean, config,
                            store=store or self.store)

    def assertAsksNotChecked(self, result: guard.Verdict, needle: str = "") -> None:
        self.assertEqual(result.kind, "ask", result)
        self.assertIn("not checked", result.reason)
        self.assertIn(needle, result.reason)

    def test_a_version_change_without_a_release_title_is_refused(self):
        commit(self.repo, "feat: x", {"app/__init__.py": version_file("2.3.2")})
        result = self.push()
        self.assertEqual(result.kind, "deny", result)
        self.assertIn("checks fail", result.reason)
        self.assertIn('"feat: x" changes the version in app/__init__.py 2.3.1 -> 2.3.2',
                      result.reason)
        self.assertEqual(self.push("git push origin main").kind, "deny")
        for tool, tool_input in (
                ("PowerShell", {"command": "git push"}),
                ("mcp__plugin_context-mode_context-mode__ctx_execute",
                 {"language": "shell", "code": "git push"})):
            with self.subTest(tool=tool):
                result = guard.decide(tool, tool_input, self.env, clean, PUSH_CONFIG,
                                      store=self.store)
                self.assertEqual(result.kind, "deny", result)

    def test_a_release_commit_passes(self):
        commit(self.repo, "Release 2.4.0", {"app/__init__.py": version_file("2.4.0")})
        self.assertEqual(self.push(), guard.ALLOW)
        self.assertEqual(self.push("git push -u origin main"), guard.ALLOW)

    def test_a_new_comment_is_refused(self):
        commit(self.repo, "feat: note", {"app/a.py": "a = 1\n# why\n"})
        result = self.push()
        self.assertEqual(result.kind, "deny", result)
        self.assertIn('app/a.py:2: new comment "# why"', result.reason)

    def test_a_named_branch_is_checked_against_its_upstream(self):
        git(self.repo, "checkout", "-q", "-b", "topic")
        git(self.repo, "push", "-q", "-u", "origin", "topic")
        commit(self.repo, "feat: x", {"app/__init__.py": version_file("2.3.2")})
        git(self.repo, "checkout", "-q", "main")
        self.assertEqual(self.push(), guard.ALLOW)
        self.assertEqual(self.push("git push origin main"), guard.ALLOW)
        for command in ("git push origin topic", "git push origin topic:topic",
                        "git push origin +topic", "git push origin main topic"):
            with self.subTest(command=command):
                result = self.push(command)
                self.assertEqual(result.kind, "deny", result)
                self.assertIn("changes the version in app/__init__.py", result.reason)

    def test_a_deletion_pushes_no_commits(self):
        commit(self.repo, "feat: x", {"app/__init__.py": version_file("2.3.2")})
        for command in ("git push origin --delete topic", "git push -d origin topic",
                        "git push origin :topic"):
            with self.subTest(command=command):
                self.assertEqual(self.push(command), guard.ALLOW)

    def test_pushes_it_cannot_scope_ask(self):
        for command in ("git push --all", "git push --tags", "git push origin --mirror",
                        "git push origin 'refs/heads/*'", "git -C x push",
                        "git --git-dir=x/.git push", "cd $X && git push"):
            with self.subTest(command=command):
                self.assertAsksNotChecked(self.push(command), "cannot be scoped")

    def test_checks_that_cannot_start_ask(self):
        missing = self.base / "missing" / "devflow_checks.py"
        with unittest.mock.patch.object(guard, "CHECKS_SCRIPT", str(missing)):
            self.assertAsksNotChecked(self.push(), str(missing))
        broken = {**PUSH_CONFIG, "checks": {"version_files": [
            {"path": "app/__init__.py", "pattern": "("}]}}
        self.assertAsksNotChecked(self.push(store=make_store(self.base / "broken", broken)),
                                  "could not run")
        sleeper = self.base / "sleeper.py"
        sleeper.write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
        with unittest.mock.patch.object(guard, "CHECKS_SCRIPT", str(sleeper)), \
                unittest.mock.patch.object(guard, "PUSH_CHECK_SECONDS", 1):
            started = time.monotonic()
            self.assertAsksNotChecked(self.push(), "did not finish in 1 s")
            self.assertLess(time.monotonic() - started, 10)

    def test_a_push_with_no_base_asks(self):
        fresh = self.base / "fresh"
        (fresh / "app").mkdir(parents=True)
        git(fresh, "init", "-q", "-b", "main")
        commit(fresh, "Initial", {"app/__init__.py": version_file("2.3.1")})
        commit(fresh, "feat: x", {"app/__init__.py": version_file("2.3.2")})
        git(fresh, "remote", "add", "origin", str(self.base / "origin.git"))
        self.env["CLAUDE_PROJECT_DIR"] = str(fresh)
        for command in ("git push -u origin main", "git push other main"):
            with self.subTest(command=command):
                self.assertAsksNotChecked(self.push(command), "no upstream")
        self.env["CLAUDE_PROJECT_DIR"] = str(self.repo)
        git(self.repo, "checkout", "-q", "-b", "topic")
        commit(self.repo, "feat: x", {"app/__init__.py": version_file("2.3.2")})
        self.assertEqual(self.push("git push origin topic").kind, "deny")
        trunk = {**PUSH_CONFIG, "main_branch": "trunk"}
        result = self.push("git push origin topic", store=make_store(self.base / "trunk", trunk),
                           config=trunk)
        self.assertAsksNotChecked(result, "origin/trunk")

    def test_pushes_of_every_matching_branch_ask(self):
        for command in ("git push --al", "git push origin --mir", "git push --tag",
                        "git push --br", "git push origin :", "git push origin +:"):
            with self.subTest(command=command):
                self.assertAsksNotChecked(self.push(command), "cannot be scoped")

    def test_a_bare_push_that_the_config_widens_asks(self):
        commit(self.repo, "feat: x", {"app/__init__.py": version_file("2.3.2")})
        git(self.repo, "config", "push.default", "matching")
        for command in ("git push", "git push origin"):
            with self.subTest(command=command):
                self.assertAsksNotChecked(self.push(command), "push.default is matching")
        self.assertEqual(self.push("git push origin main").kind, "deny")
        git(self.repo, "config", "--unset", "push.default")
        git(self.repo, "config", "remote.origin.push", "refs/heads/*:refs/heads/*")
        self.assertAsksNotChecked(self.push(), "remote.origin.push")
        self.assertEqual(self.push("git push origin main").kind, "deny")

    def test_one_time_budget_covers_every_push_in_a_call(self):
        sleeper = self.base / "slow_pass.py"
        sleeper.write_text("import time\ntime.sleep(1.8)\n", encoding="utf-8")
        with unittest.mock.patch.object(guard, "CHECKS_SCRIPT", str(sleeper)), \
                unittest.mock.patch.object(guard, "PUSH_CHECK_SECONDS", 3):
            self.assertEqual(self.push(), guard.ALLOW)
            self.assertAsksNotChecked(self.push("git push && git push origin main"),
                                      "did not finish in 3 s")
            batch = guard.decide("mcp__plugin_context-mode_context-mode__ctx_batch",
                                 {"commands": ["git push", "git push origin main"]}, self.env,
                                 clean, PUSH_CONFIG, store=self.store)
            self.assertAsksNotChecked(batch, "did not finish in 3 s")

    def test_an_in_repo_project_is_not_checked_on_push(self):
        commit(self.repo, "feat: x", {"app/__init__.py": version_file("2.3.2")})
        result = guard.decide("Bash", {"command": "git push"}, self.env, clean, PUSH_CONFIG)
        self.assertEqual(result, guard.ALLOW)

    def test_a_push_after_a_commit_in_the_same_command_asks(self):
        result = self.push('git add app/a.py && git commit -m "feat: y" && git push')
        self.assertAsksNotChecked(result, "`git commit` earlier in this command")
        commands = [
            ("Bash", "git commit --amend --no-edit; git push"),
            ("Bash", "git add app/a.py\ngit commit -m y\ngit push origin main"),
            ("Bash", "git commit -m y & git push"),
            ("Bash", "bash -c 'git commit -m y && git push'"),
            ("Bash", 'pwsh -Command "git commit -m y; git push"'),
            ("Bash", "git -c user.name=x commit -m y && git push -u origin main"),
            ("PowerShell", "git commit -m y; git push"),
            ("PowerShell", "git commit -m y\r\ngit push"),
            ("Bash", "git merge topic && git push"),
            ("Bash", "git cherry-pick abc123 && git push"),
            ("Bash", "git revert --no-edit HEAD && git push"),
            ("Bash", "git rebase origin/main && git push"),
            ("Bash", "git reset --hard HEAD~1 && git push"),
            ("Bash", "git pull --rebase && git push"),
            ("Bash", "git am < fix.patch && git push"),
            ("Bash", "git checkout topic && git push"),
            ("Bash", "git switch topic && git push"),
            ("Bash", "git branch -f main HEAD~1 && git push"),
            ("Bash", "git update-ref refs/heads/main HEAD~1 && git push origin main"),
            ("Bash", "(git commit -m y) && git push"),
            ("Bash", "{ git commit -m y; } && git push"),
            ("Bash", "if true; then git commit -m y; fi; git push"),
            ("Bash", "x=$(git commit -m y); git push"),
            ("Bash", "time git commit -m y && git push"),
            ("Bash", "command git commit -m y && git push"),
            ("Bash", "env GIT_AUTHOR_NAME=x git commit -m y && git push"),
            ("PowerShell", "$out = git commit -m y; git push"),
            ("PowerShell", "& git commit -m y; git push"),
        ]
        with unittest.mock.patch.object(guard, "run_push_checks", return_value=guard.ALLOW):
            for tool, command in commands:
                with self.subTest(tool=tool, command=command):
                    result = guard.decide(tool, {"command": command}, self.env, clean,
                                          PUSH_CONFIG, store=self.store)
                    self.assertAsksNotChecked(result, "earlier in this command")
            batch = guard.decide("mcp__plugin_context-mode_context-mode__ctx_batch",
                                 {"commands": ["git commit -m y", "git push"]}, self.env,
                                 clean, PUSH_CONFIG, store=self.store)
            self.assertAsksNotChecked(batch, "`git commit` earlier in this command")
            execute = guard.decide("mcp__plugin_context-mode_context-mode__ctx_execute",
                                   {"language": "shell", "code": "git commit -m y\ngit push"},
                                   self.env, clean, PUSH_CONFIG, store=self.store)
            self.assertAsksNotChecked(execute, "`git commit` earlier in this command")

    def test_a_push_after_a_commit_still_refuses_a_failing_check(self):
        commit(self.repo, "feat: x", {"app/__init__.py": version_file("2.3.2")})
        result = self.push('git commit --allow-empty -m "Release 2.3.2" && git push')
        self.assertEqual(result.kind, "deny", result)
        self.assertIn("changes the version in app/__init__.py", result.reason)

    def test_a_push_alone_or_before_a_commit_is_judged_as_before(self):
        commit(self.repo, "Release 2.4.0", {"app/__init__.py": version_file("2.4.0")})
        for command in ("git push", "git status && git push", "git log --oneline -5; git push",
                        "git push && git commit --allow-empty -m y", "git diff --stat && git push",
                        "git push origin --delete topic && git commit -m y"):
            with self.subTest(command=command):
                self.assertEqual(self.push(command), guard.ALLOW)
        deleting = self.push("git commit -m y && git push origin --delete topic")
        self.assertEqual(deleting, guard.ALLOW)

    def test_an_in_repo_commit_and_push_is_unchanged(self):
        result = guard.decide("Bash", {"command": "git commit -m y && git push"}, self.env, clean,
                              PUSH_CONFIG)
        self.assertEqual(result, guard.ALLOW)

    def test_a_push_inside_another_command_is_checked_or_asks(self):
        commit(self.repo, "feat: x", {"app/__init__.py": version_file("2.3.2")})
        checked = [
            ("Bash", "time git push"),
            ("Bash", "{ git push; }"),
            ("Bash", "if true; then git push; fi"),
            ("Bash", "for i in 1; do git push; done"),
            ("Bash", "command git push"),
            ("Bash", "! git push"),
            ("Bash", "exec git push"),
            ("Bash", "(git push)"),
            ("Bash", "true; (git push)"),
            ("Bash", "x=$(git push)"),
            ("Bash", "echo $(git push)"),
            ("Bash", "git commit -m y && (git push)"),
            ("Bash", 'echo "$(git push)"'),
            ("Bash", "echo `git push`"),
            ("Bash", "cat <(git push)"),
            ("PowerShell", "(git push)"),
            ("PowerShell", "& { git push }"),
            ("PowerShell", "if ($true) { git push }"),
        ]
        hidden = [
            ("Bash", "sudo git push"),
        ]
        for tool, command in checked:
            with self.subTest(tool=tool, command=command):
                result = guard.decide(tool, {"command": command}, self.env, clean, PUSH_CONFIG,
                                      store=self.store)
                self.assertEqual(result.kind, "deny", result)
                self.assertIn("changes the version in app/__init__.py", result.reason)
        for tool, command in hidden:
            with self.subTest(tool=tool, command=command):
                result = guard.decide(tool, {"command": command}, self.env, clean, PUSH_CONFIG,
                                      store=self.store)
                self.assertAsksNotChecked(result)
        for tool, command in checked + hidden:
            with self.subTest(tool=tool, command=command, mode="in-repo"):
                result = guard.decide(tool, {"command": command}, self.env, clean, PUSH_CONFIG)
                self.assertEqual(result, guard.ALLOW)

    def test_a_commit_inside_a_substitution_makes_a_later_push_ask(self):
        with unittest.mock.patch.object(guard, "run_push_checks", return_value=guard.ALLOW):
            result = self.push('echo "$(git commit -m y)" && git push')
            self.assertAsksNotChecked(result, "`git commit` earlier in this command")
            batch = guard.decide("mcp__plugin_context-mode_context-mode__ctx_batch",
                                 {"commands": ['echo "$(git commit -m y)"', "git push"]},
                                 self.env, clean, PUSH_CONFIG, store=self.store)
            self.assertAsksNotChecked(batch, "`git commit` earlier in this command")

    def test_the_push_checks_run_once_for_a_push_read_twice(self):
        commit(self.repo, "Release 2.4.0", {"app/__init__.py": version_file("2.4.0")})
        for command in ("time git push", "{ git push; }", "git push && git push"):
            with self.subTest(command=command), unittest.mock.patch.object(
                    guard, "run_push_checks", wraps=guard.run_push_checks) as checks:
                self.assertEqual(self.push(command), guard.ALLOW)
                self.assertEqual(checks.call_count, 1)

    def test_a_push_is_checked_against_its_destination_on_its_remote(self):
        git(self.repo, "checkout", "-q", "-b", "topic")
        commit(self.repo, "feat: x", {"app/__init__.py": version_file("2.3.2")})
        git(self.repo, "push", "-q", "-u", "origin", "topic")
        git(self.base, "init", "-q", "--bare", str(self.base / "other.git"))
        git(self.repo, "remote", "add", "other", str(self.base / "other.git"))
        self.assertEqual(self.push(), guard.ALLOW)
        self.assertEqual(self.push("git push origin topic"), guard.ALLOW)
        for command in ("git push origin topic:main", "git push origin HEAD:main",
                        "git push origin HEAD:refs/heads/main"):
            with self.subTest(command=command):
                result = self.push(command)
                self.assertEqual(result.kind, "deny", result)
                self.assertIn("changes the version in app/__init__.py", result.reason)
        for command in ("git push other topic", "git push other HEAD:main", "git push other",
                        "git push --repo=other", "git push origin HEAD:refs/tags/v1"):
            with self.subTest(command=command):
                self.assertAsksNotChecked(self.push(command), "cannot be scoped")
        git(self.repo, "config", "remote.pushDefault", "other")
        self.assertAsksNotChecked(self.push(), "remote.pushdefault")

    def test_git_config_the_push_reads_from_the_same_command_asks(self):
        commit(self.repo, "Release 2.4.0", {"app/__init__.py": version_file("2.4.0")})
        commands = [
            ("Bash", "git -c push.default=matching push"),
            ("Bash", "git -c remote.origin.push=refs/heads/*:refs/heads/* push"),
            ("Bash", "git --config-env=push.default=MODE push"),
            ("Bash", "git --config-env push.default=MODE push"),
            ("Bash", "GIT_CONFIG_PARAMETERS=\"'push.default'='matching'\" git push"),
            ("Bash", "env GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=push.default "
                     "GIT_CONFIG_VALUE_0=matching git push"),
            ("Bash", "git config push.default matching && git push"),
            ("Bash", "git config remote.origin.push 'refs/heads/*:refs/heads/*' && git push"),
            ("Bash", "git config set push.default matching; git push"),
            ("Bash", "git config --add remote.origin.push refs/heads/main && git push"),
            ("Bash", "git config --unset branch.main.merge && git push"),
            ("Bash", "git config -e && git push"),
            ("Bash", "git remote set-url origin ../other.git && git push"),
            ("Bash", "git remote add other ../other.git && git push other main"),
            ("PowerShell", "git config push.default matching; git push"),
        ]
        for tool, command in commands:
            with self.subTest(tool=tool, command=command):
                result = guard.decide(tool, {"command": command}, self.env, clean, PUSH_CONFIG,
                                      store=self.store)
                self.assertAsksNotChecked(result)
        batch = guard.decide("mcp__plugin_context-mode_context-mode__ctx_batch",
                             {"commands": ["git config push.default matching", "git push"]},
                             self.env, clean, PUSH_CONFIG, store=self.store)
        self.assertAsksNotChecked(batch, "`git config` earlier in this command")
        for tool, command in commands:
            with self.subTest(tool=tool, command=command, mode="in-repo"):
                result = guard.decide(tool, {"command": command}, self.env, clean, PUSH_CONFIG)
                self.assertEqual(result, guard.ALLOW)
        harmless = ("git -c user.name=x push", "git config --get remote.origin.url && git push",
                    "git config remote.origin.url && git push",
                    "git config user.email x@example.com && git push",
                    "git config --list && git push", "git remote -v && git push",
                    "git remote get-url origin && git push")
        for command in harmless:
            with self.subTest(command=command):
                self.assertEqual(self.push(command), guard.ALLOW)

    def test_a_push_named_only_in_quoted_text_is_not_a_push(self):
        commit(self.repo, "Release 2.4.0", {"app/__init__.py": version_file("2.4.0")})
        with unittest.mock.patch.object(guard, "run_push_checks",
                                        side_effect=AssertionError("checks ran")):
            for tool, command in (
                    ("Bash", 'git commit --allow-empty -m "docs: then git push (git push)"'),
                    ("Bash", "git commit -m \"$(cat <<'EOF'\nSay: run git push; (git push)\n"
                             "git config push.default matching\nEOF\n)\""),
                    ("Bash", 'echo "run git push next"'),
                    ("Bash", "git log --grep 'git push' --oneline"),
                    ("Bash", "gh pr create --title t --body 'x=$(git push) is wrong'"),
                    ("PowerShell", "git commit -m 'run (git push) later'"),
                    ("PowerShell", 'Write-Output "{ git push }"')):
                with self.subTest(tool=tool, command=command):
                    result = guard.decide(tool, {"command": command}, self.env, clean,
                                          PUSH_CONFIG, store=self.store)
                    self.assertEqual(result, guard.ALLOW)
        for command in ('echo "git commit -m y" && git push',
                        "git log --grep 'git config push.default matching' && git push"):
            with self.subTest(command=command):
                self.assertEqual(self.push(command), guard.ALLOW)


class TestGuardMain(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp(prefix="devflow-guard-"))
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "devflow.json").write_text(json.dumps(RYOS), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.project, ignore_errors=True)

    def run_hook(self, payload: dict, project: Path | None = None,
                 stdin: str | None = None) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env.update(ENV)
        env["CLAUDE_PROJECT_DIR"] = str(project or self.project)
        return subprocess.run([sys.executable, str(GUARD_PATH)],
                              input=stdin if stdin is not None else json.dumps(payload),
                              capture_output=True, text=True, encoding="utf-8", env=env,
                              timeout=30)

    def test_refused_exits_2_with_the_reason(self):
        result = self.run_hook({"tool_name": "Bash", "tool_input": {"command": "uv run ryos list"}})
        self.assertEqual(result.returncode, 2)
        self.assertIn("APPDATA", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_refused_file_write(self):
        result = self.run_hook({"tool_name": "Write", "tool_input": {
            "file_path": r"C:\Users\Tester\AppData\Roaming\RYOS\settings.json", "content": "{}"}})
        self.assertEqual(result.returncode, 2)
        self.assertIn("real data", result.stderr)

    def test_allowed_is_silent(self):
        result = self.run_hook({"tool_name": "Bash", "tool_input": {
            "command": 'APPDATA="$S/a" LOCALAPPDATA="$S/l" uv run ryos list'}})
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_ask_prints_the_decision(self):
        result = self.run_hook({"tool_name": "PowerShell", "tool_input": {
            "command": "gh release delete v1 -R lqvu-zen/RYOS"}})
        self.assertEqual(result.returncode, 0)
        output = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "PreToolUse")
        self.assertEqual(output["permissionDecision"], "ask")
        self.assertIn("gh release delete", output["permissionDecisionReason"])

    def test_a_project_without_a_config_is_left_alone(self):
        bare = Path(tempfile.mkdtemp(prefix="devflow-bare-"))
        try:
            result = self.run_hook({"tool_name": "Bash", "tool_input": {
                "command": "git reset --hard && cat x.pem"}}, project=bare)
        finally:
            shutil.rmtree(bare, ignore_errors=True)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def assertAsksNotChecked(self, result: subprocess.CompletedProcess, needle: str) -> None:
        self.assertEqual(result.returncode, 0)
        output = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(output["permissionDecision"], "ask")
        self.assertIn(needle, output["permissionDecisionReason"])
        self.assertIn("not checked", output["permissionDecisionReason"])

    def test_a_crash_asks_instead_of_passing_silently(self):
        self.assertAsksNotChecked(self.run_hook({}, stdin="not json"), "guard.py failed")

    def test_a_broken_config_asks_instead_of_passing_silently(self):
        (self.project / ".claude" / "devflow.json").write_text("{ nope", encoding="utf-8")
        result = self.run_hook({"tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.assertAsksNotChecked(result, "guard.py failed")

    def test_a_config_with_a_byte_order_mark_gives_the_same_verdicts(self):
        calls = [
            {"tool_name": "Bash", "tool_input": {"command": "uv run ryos list"}},
            {"tool_name": "Bash", "tool_input": {
                "command": 'APPDATA="$S/a" LOCALAPPDATA="$S/l" uv run ryos list'}},
            {"tool_name": "PowerShell", "tool_input": {"command": "gh release delete v1 -R lqvu-zen/RYOS"}},
            {"tool_name": "Write", "tool_input": {
                "file_path": r"C:\Users\Tester\AppData\Roaming\RYOS\settings.json", "content": "{}"}},
        ]
        plain = [self.run_hook(call) for call in calls]
        (self.project / ".claude" / "devflow.json").write_bytes(
            b"\xef\xbb\xbf" + json.dumps(RYOS, ensure_ascii=False).encode("utf-8"))
        marked = [self.run_hook(call) for call in calls]
        self.assertEqual([r.returncode for r in plain], [2, 0, 0, 2])
        self.assertEqual([(r.returncode, r.stdout, r.stderr) for r in marked],
                         [(r.returncode, r.stdout, r.stderr) for r in plain])


@unittest.skipUnless(shutil.which("sh") and shutil.which("uv"), "needs sh and uv")
class TestGuardHookCommand(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="devflow-hook-"))
        self.project = self.base / "project"
        (self.project / ".claude").mkdir(parents=True)
        (self.project / ".claude" / "devflow.json").write_text(json.dumps(RYOS), encoding="utf-8")
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        self.command = hooks["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        self.matcher = hooks["hooks"]["PreToolUse"][0]["matcher"]

    def tearDown(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def run_command(self, plugin_root: Path, payload: dict) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["CLAUDE_PROJECT_DIR"] = str(self.project)
        env["CLAUDE_PLUGIN_ROOT"] = str(plugin_root)
        return subprocess.run(["sh", "-c", self.command], input=json.dumps(payload),
                              capture_output=True, text=True, encoding="utf-8", env=env,
                              timeout=60)

    def test_the_matcher_covers_the_read_tools(self):
        for tool in ("Bash", "PowerShell", "Write", "Edit", "MultiEdit", "NotebookEdit",
                     "Read", "Grep", "Glob"):
            self.assertTrue(re.search(self.matcher, tool), tool)
        for tool in ("TodoWrite", "mcp__x__ReadFile"):
            self.assertFalse(re.search(self.matcher, tool), tool)

    def test_the_matcher_covers_context_mode(self):
        for prefix in CONTEXT_MODE_PREFIXES:
            for tool in ("ctx_execute", "ctx_batch", "ctx_index", "ctx_search"):
                self.assertTrue(re.search(self.matcher, prefix + tool), prefix + tool)
        self.assertFalse(re.search(self.matcher, "mcp__github__create_issue"))

    def test_a_context_mode_refusal_exits_2(self):
        result = self.run_command(ROOT, {
            "tool_name": "mcp__plugin_context-mode_context-mode__ctx_execute",
            "tool_input": {"language": "shell", "code": "uv run ryos list"}})
        self.assertEqual(result.returncode, 2)
        self.assertIn("APPDATA", result.stderr)

    def test_a_guard_that_cannot_start_asks(self):
        broken = self.base / "plugin"
        (broken / "hooks").mkdir(parents=True)
        (broken / "hooks" / "guard.py").write_text("def (:\n", encoding="utf-8")
        result = self.run_command(broken, {"tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.assertEqual(result.returncode, 0)
        output = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(output["permissionDecision"], "ask")
        self.assertIn("not checked", output["permissionDecisionReason"])

    def test_a_refusal_still_exits_2(self):
        result = self.run_command(ROOT, {"tool_name": "Bash", "tool_input": {
            "command": "uv run ryos list"}})
        self.assertEqual(result.returncode, 2)
        self.assertIn("APPDATA", result.stderr)

    def test_an_allowed_call_is_silent(self):
        result = self.run_command(ROOT, {"tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def run_in(self, project: Path, payload: dict) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["CLAUDE_PROJECT_DIR"] = str(project)
        env["CLAUDE_PLUGIN_ROOT"] = str(ROOT)
        env["DEVFLOW_HOME"] = str(self.base / "home")
        return subprocess.run(["sh", "-c", self.command], input=json.dumps(payload),
                              capture_output=True, text=True, encoding="utf-8", env=env,
                              timeout=60)

    def linked_main(self) -> Path:
        main = self.base / "main"
        (main / ".git").mkdir(parents=True)
        link(main / ".git", make_store(self.base / "home" / "projects" / "ryos", RYOS))
        return main

    def test_a_linked_main_checkout_is_guarded(self):
        result = self.run_in(self.linked_main(), {"tool_name": "Bash", "tool_input": {
            "command": "uv run ryos list"}})
        self.assertEqual(result.returncode, 2)
        self.assertIn("APPDATA", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_a_linked_worktree_is_guarded(self):
        wt = worktree(self.linked_main(), self.base / "wt")
        result = self.run_in(wt, {"tool_name": "Bash", "tool_input": {"command": "uv run ryos list"}})
        self.assertEqual(result.returncode, 2)
        self.assertIn("APPDATA", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_a_pointer_to_a_missing_store_asks(self):
        main = self.base / "main"
        missing = self.base / "home" / "projects" / "gone"
        link(main / ".git", missing)
        result = self.run_in(main, {"tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.assertEqual(result.returncode, 0)
        output = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(output["permissionDecision"], "ask")
        self.assertIn("not checked", output["permissionDecisionReason"])
        self.assertIn(str(missing), output["permissionDecisionReason"])


def link(gitdir: Path, store: Path) -> Path:
    gitdir.mkdir(parents=True, exist_ok=True)
    pointer = gitdir / "devflow-store"
    pointer.write_text(str(store) + "\n", encoding="utf-8")
    return pointer


def make_store(store: Path, config: dict | None) -> Path:
    store.mkdir(parents=True, exist_ok=True)
    if config is not None:
        (store / ".claude").mkdir(exist_ok=True)
        (store / ".claude" / "devflow.json").write_text(json.dumps(config), encoding="utf-8")
    (store / "devflow-store.json").write_text(
        json.dumps({"root_commit": "0" * 40, "origin": ""}), encoding="utf-8")
    return store


def worktree(main: Path, wt: Path) -> Path:
    admin = main / ".git" / "worktrees" / wt.name
    admin.mkdir(parents=True, exist_ok=True)
    (admin / "commondir").write_text("../..\n", encoding="utf-8")
    wt.mkdir(parents=True, exist_ok=True)
    (wt / ".git").write_text(f"gitdir: {admin.as_posix()}\n", encoding="utf-8")
    return wt


FAKE_TOOL = "#!/bin/sh\necho ran > '{marker}'\nexit 0\n"


@unittest.skipUnless(shutil.which("sh"), "needs sh")
class TestHookGate(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="devflow-gate-"))
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.marker = self.base / "launched"
        for name in ("uv", "git"):
            (self.bin / name).write_text(FAKE_TOOL.format(marker=self.marker.as_posix()), encoding="utf-8",
                                         newline="\n")
            (self.bin / name).chmod(0o755)
        hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        self.commands = [hooks["PreToolUse"][0]["hooks"][0]["command"],
                         hooks["SessionStart"][0]["hooks"][0]["command"]]

    def run_command(self, command: str, project: Path) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["PATH"] = str(self.bin) + os.pathsep + env.get("PATH", "")
        env["CLAUDE_PROJECT_DIR"] = str(project)
        env["CLAUDE_PLUGIN_ROOT"] = str(ROOT)
        env["DEVFLOW_HOME"] = str(self.base / "home")
        return subprocess.run(["sh", "-c", command], input=json.dumps({"tool_name": "Bash", "tool_input": {
            "command": "ls"}}), capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)

    def test_a_project_with_neither_is_left_alone_and_launches_nothing(self):
        project = self.base / "plain"
        (project / ".git").mkdir(parents=True)
        for command in self.commands:
            result = self.run_command(command, project)
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
            self.assertFalse(self.marker.exists())
        linked = self.base / "linked"
        link(linked / ".git", make_store(self.base / "home" / "projects" / "notes", NOTES))
        for command in self.commands:
            self.run_command(command, linked)
            self.assertTrue(self.marker.exists())
            self.marker.unlink()


class TestLinkedStore(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="devflow-linked-"))
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.home = self.base / "home"

    def run_hook(self, project: Path, payload: dict) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env.update(ENV)
        env["CLAUDE_PROJECT_DIR"] = str(project)
        env["DEVFLOW_HOME"] = str(self.home)
        return subprocess.run([sys.executable, str(GUARD_PATH)], input=json.dumps(payload),
                              capture_output=True, text=True, encoding="utf-8", env=env, timeout=30)

    def in_repo(self, name: str, config: dict) -> Path:
        project = self.base / name
        (project / ".git").mkdir(parents=True)
        (project / ".claude").mkdir()
        (project / ".claude" / "devflow.json").write_text(json.dumps(config), encoding="utf-8")
        return project

    def linked(self, name: str, config: dict | None) -> Path:
        project = self.base / name
        (project / ".git").mkdir(parents=True)
        link(project / ".git", make_store(self.home / "projects" / name, config))
        return project

    def test_the_ryos_config_gives_the_same_verdicts_in_repo_and_linked(self):
        calls = [
            {"tool_name": "Write", "tool_input": {
                "file_path": r"C:\Users\Tester\AppData\Roaming\RYOS\settings.json", "content": "{}"}},
            {"tool_name": "Bash", "tool_input": {"command": "uv run ryos list"}},
            {"tool_name": "Bash", "tool_input": {
                "command": 'APPDATA="$S/a" LOCALAPPDATA="$S/l" uv run ryos list'}},
            {"tool_name": "PowerShell", "tool_input": {"command": "gh release delete v1 -R lqvu-zen/RYOS"}},
            {"tool_name": "Read", "tool_input": {"file_path": "x.pem"}},
            {"tool_name": "Bash", "tool_input": {"command": "cat ~/ryos-keys/release.key"}},
        ]
        main = self.linked("main", RYOS)
        projects = [self.in_repo("inrepo", RYOS), main, worktree(main, self.base / "wt")]
        results = [[self.run_hook(project, call) for call in calls] for project in projects]
        verdicts = [[(r.returncode, r.stdout, r.stderr) for r in rows] for rows in results]
        self.assertEqual([r.returncode for r in results[0]], [2, 2, 0, 0, 2, 2])
        self.assertIn("real data", results[0][0].stderr)
        self.assertIn('"ask"', results[0][3].stdout)
        self.assertEqual(results[0][2].stdout, "")
        self.assertEqual(verdicts[1], verdicts[0])
        self.assertEqual(verdicts[2], verdicts[0])

    def test_an_in_repo_config_wins_over_a_pointer(self):
        project = self.in_repo("both", RYOS)
        link(project / ".git", make_store(self.home / "projects" / "both", {"name": "lax"}))
        result = self.run_hook(project, {"tool_name": "Bash", "tool_input": {"command": "uv run ryos list"}})
        self.assertEqual(result.returncode, 2)
        self.assertIn("APPDATA", result.stderr)

    def test_a_store_without_a_config_asks(self):
        project = self.linked("empty", None)
        result = self.run_hook(project, {"tool_name": "Bash", "tool_input": {"command": "ls"}})
        self.assertEqual(result.returncode, 0)
        output = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(output["permissionDecision"], "ask")
        self.assertIn("has no .claude/devflow.json", output["permissionDecisionReason"])
        self.assertIn("not checked", output["permissionDecisionReason"])

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_a_whole_tree_discard_runs_no_git_in_a_linked_project(self):
        project = self.base / "clone"
        (project / "docs").mkdir(parents=True)
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(git + ["init", "-q"], cwd=project, check=True, capture_output=True)
        (project / "docs" / "STATUS.md").write_text("# Status\n", encoding="utf-8")
        subprocess.run(git + ["add", "docs"], cwd=project, check=True, capture_output=True)
        subprocess.run(git + ["commit", "-q", "-m", "x"], cwd=project, check=True, capture_output=True)
        (project / "docs" / "STATUS.md").write_text("# Status\n\nedited\n", encoding="utf-8")
        discard = {"tool_name": "Bash", "tool_input": {"command": "git checkout -- ."}}
        (project / ".claude").mkdir()
        (project / ".claude" / "devflow.json").write_text(json.dumps(RYOS), encoding="utf-8")
        in_repo = self.run_hook(project, discard)
        self.assertEqual(in_repo.returncode, 2)
        self.assertIn("docs/STATUS.md", in_repo.stderr)
        shutil.rmtree(project / ".claude")
        link(project / ".git", make_store(self.home / "projects" / "clone", RYOS))
        linked = self.run_hook(project, discard)
        self.assertEqual((linked.returncode, linked.stdout, linked.stderr), (0, "", ""))
        reset = self.run_hook(project, {"tool_name": "Bash", "tool_input": {
            "command": "git reset --hard"}})
        self.assertEqual((reset.returncode, reset.stdout, reset.stderr), (0, "", ""))

    def test_the_hook_keeps_the_store(self):
        project = self.linked("kept", RYOS)
        store = self.home / "projects" / "kept"
        removal = self.run_hook(project, {"tool_name": "Bash", "tool_input": {
            "command": f"rm -rf {store.as_posix()}/docs/plans"}})
        self.assertEqual(removal.returncode, 2)
        self.assertIn("devflow store", removal.stderr)
        edit = self.run_hook(project, {"tool_name": "Edit", "tool_input": {
            "file_path": str(store / ".claude" / "devflow.json"), "old_string": "a",
            "new_string": "b"}})
        self.assertEqual(edit.returncode, 0)
        self.assertEqual(json.loads(edit.stdout)["hookSpecificOutput"]["permissionDecision"], "ask")
        read = self.run_hook(project, {"tool_name": "Read", "tool_input": {
            "file_path": str(store / "docs" / "STATUS.md")}})
        self.assertEqual((read.returncode, read.stdout, read.stderr), (0, "", ""))

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_reset_hard_is_not_refused_for_plans_changed_in_the_store(self):
        project = self.base / "resetclone"
        project.mkdir()
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(git + ["init", "-q"], cwd=project, check=True, capture_output=True)
        (project / "README.md").write_text("x\n", encoding="utf-8")
        subprocess.run(git + ["add", "README.md"], cwd=project, check=True, capture_output=True)
        subprocess.run(git + ["commit", "-q", "-m", "x"], cwd=project, check=True, capture_output=True)
        store = make_store(self.home / "projects" / "resetclone", RYOS)
        (store / "docs" / "plans").mkdir(parents=True)
        (store / "docs" / "plans" / "p.md").write_text("# Plan\n", encoding="utf-8")
        link(project / ".git", store)
        (store / "docs" / "plans" / "p.md").write_text("# Plan\n\nedited\n", encoding="utf-8")
        reset = self.run_hook(project, {"tool_name": "Bash", "tool_input": {
            "command": "git reset --hard"}})
        self.assertEqual((reset.returncode, reset.stdout, reset.stderr), (0, "", ""))

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_the_hook_stops_a_push_whose_checks_fail(self):
        project = pushed_clone(self.base)
        link(project / ".git", make_store(self.home / "projects" / "pushed", PUSH_CONFIG))
        commit(project, "feat: x", {"app/__init__.py": version_file("2.3.2")})
        result = self.run_hook(project, {"tool_name": "Bash", "tool_input": {"command": "git push"}})
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("changes the version in app/__init__.py 2.3.1 -> 2.3.2", result.stderr)


if __name__ == "__main__":
    unittest.main()
