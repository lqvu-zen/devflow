from __future__ import annotations

import importlib.util
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {"repo": ROOT / ".claude" / "settings.json", "template": ROOT / "templates" / "settings.json"}
CONFIGS = {"repo": ROOT / ".claude" / "devflow.json", "template": ROOT / "templates" / "devflow.json"}
GUARD_ENV = {"APPDATA": r"C:\Users\Tester\AppData\Roaming", "LOCALAPPDATA": r"C:\Users\Tester\AppData\Local",
             "USERPROFILE": r"C:\Users\Tester"}


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


guard = _load("devflow_guard_for_settings", ROOT / "hooks" / "guard.py")

SEPARATORS = ("&&", "||", ";", "|", "\n")
KEYWORDS = ("do ", "then ", "else ")
ESCAPES = {"Bash": "\\", "PowerShell": "`"}


def read_settings(where: str) -> dict:
    return json.loads(SETTINGS[where].read_text(encoding="utf-8"))


def rules(settings: dict, kind: str) -> list[str]:
    return list(settings.get("permissions", {}).get(kind, []))


def rule_matches(rule: str, tool: str, text: str) -> bool:
    found = re.fullmatch(r"(\w+)\((.*)\)", rule, re.S)
    if not found or found.group(1) != tool:
        return False
    pattern = found.group(2)
    if pattern.endswith(":*"):
        return text.startswith(pattern[:-2])
    regex = ".*".join(re.escape(piece) for piece in pattern.split("*"))
    return re.fullmatch(regex, text, re.S) is not None


def _strip_keyword(part: str) -> str:
    for keyword in KEYWORDS:
        if part.startswith(keyword):
            return part[len(keyword):].strip()
    return part


def parts(command: str, tool: str) -> list[str]:
    escape = ESCAPES[tool]
    found: list[str] = []
    current: list[str] = []
    quote = ""
    index = 0
    while index < len(command):
        char = command[index]
        if char == escape and quote != "'" and index + 1 < len(command):
            current.append(command[index:index + 2])
            index += 2
            continue
        if quote:
            current.append(char)
            quote = "" if char == quote else quote
            index += 1
            continue
        if char in "'\"":
            quote = char
            current.append(char)
            index += 1
            continue
        separator = next((s for s in SEPARATORS if command.startswith(s, index)), None)
        if separator:
            found.append("".join(current))
            current = []
            index += len(separator)
            continue
        current.append(char)
        index += 1
    found.append("".join(current))
    return [_strip_keyword(p.strip()) for p in found if p.strip()]


def part_kind(settings: dict, tool: str, text: str) -> str:
    for kind in ("deny", "ask", "allow"):
        if any(rule_matches(rule, tool, text) for rule in rules(settings, kind)):
            return kind
    return "none"


def decide(settings: dict, tool: str, command: str) -> str:
    kinds = [part_kind(settings, tool, p) for p in parts(command, tool)]
    whole = part_kind(settings, tool, command.strip())
    for kind in ("deny", "ask"):
        if kind in kinds or whole == kind:
            return kind
    return "allow" if kinds and all(k == "allow" for k in kinds) else "none"


class TestMatcher(unittest.TestCase):
    def test_a_compound_command_splits_on_its_operators_outside_quotes(self):
        self.assertEqual(parts("cd /d/x; sed -n 1p a | head -3 && echo ok || true", "Bash"),
                         ["cd /d/x", "sed -n 1p a", "head -3", "echo ok", "true"])
        self.assertEqual(parts('python -c "import a; print(1)" | wc -l', "Bash"),
                         ['python -c "import a; print(1)"', "wc -l"])
        self.assertEqual(parts("awk 'NR>=1 && NR<=2' f", "Bash"), ["awk 'NR>=1 && NR<=2' f"])
        self.assertEqual(parts("git log 2>&1 | head", "Bash"), ["git log 2>&1", "head"])

    def test_a_loop_body_is_judged_on_its_own(self):
        self.assertEqual(parts("for f in a b; do wc -c $f; done", "Bash"), ["for f in a b", "wc -c $f", "done"])

    def test_a_powershell_path_keeps_its_backslashes(self):
        self.assertEqual(parts(r'python "D:\x\y.py" --a; Get-Date', "PowerShell"),
                         [r'python "D:\x\y.py" --a', "Get-Date"])

    def test_a_star_matches_any_text_and_nothing_else_is_a_wildcard(self):
        self.assertTrue(rule_matches("Bash(ls *)", "Bash", "ls -la"))
        self.assertFalse(rule_matches("Bash(ls *)", "Bash", "lsof"))
        self.assertTrue(rule_matches("Bash(ls*)", "Bash", "lsof"))
        self.assertFalse(rule_matches("Bash(git push)", "Bash", "git push --force"))
        self.assertTrue(rule_matches("Bash(git -C * status*)", "Bash", "git -C D:/x status --short"))
        self.assertFalse(rule_matches("PowerShell(ls *)", "Bash", "ls -la"))
        self.assertTrue(rule_matches("Bash(python D:\\x\\y.py*)", "Bash", "python D:\\x\\y.py --a"))

    def test_deny_then_ask_win_and_every_part_needs_an_allow(self):
        settings = {"permissions": {"allow": ["Bash(ls *)", "Bash(cd *)", "Bash(git push*)"],
                                    "ask": ["Bash(git push --force*)"], "deny": ["Bash(git reset --hard*)"]}}
        self.assertEqual(decide(settings, "Bash", "cd x; ls -la"), "allow")
        self.assertEqual(decide(settings, "Bash", "cd x; rm -rf y"), "none")
        self.assertEqual(decide(settings, "Bash", "cd x && git push --force"), "ask")
        self.assertEqual(decide(settings, "Bash", "ls; git reset --hard; git push --force"), "deny")


COMMON_BASH = (
    "sed -n 1,40p docs/architecture/next-step.md",
    'grep -n "def main" hooks/guard.py',
    "wc -l hooks/guard.py",
    "cat templates/settings.json",
    "ls docs/behaviour",
    "ls",
    'date "+%Y-%m-%d %H:%M:%S %z"',
    "awk 'NR>=10 && NR<=20' tools/plan_runner.py",
    "head -n 30 CHANGELOG.md",
    "tail -n 20 CHANGELOG.md",
    "file tests/test_checks.py",
    "cd D:/Projects/devflow; git status --short",
    "cd /d/Projects/devflow && sed -n 1,20p CLAUDE.md | head -5",
    'for f in skills/*/SKILL.md; do wc -c "$f"; done',
    "f=docs/plans/release-0.4.0.md; sed -n '/### 116/,/### 14/p' \"$f\"",
    "git log --oneline -- .claude/settings.json | head -5",
    "python -c \"import json; print(sorted(json.load(open('templates/settings.json'))))\"",
    "git -C D:/Projects/devflow status --short",
    "git -C D:/Projects/devflow log --oneline -3",
    "git add -- tests/test_settings.py templates/settings.json",
    "gh run list --branch develop --limit 5 | head -3",
    "git diff --stat | tail -1",
)
TEMPLATE_BASH = (
    "python C:/Users/Ann/.claude/plugins/cache/devflow/devflow/0.4.0/tools/model_check.py --board",
    "python /home/ann/.claude/plugins/cache/devflow/devflow/0.4.0/hooks/session_start.py --step docs/plans/p.md 7",
    'python "C:/Users/Ann/.claude/plugins/cache/devflow/devflow/0.4.0/tools/plan_runner.py" --waived',
    "python /home/ann/.claude/plugins/cache/devflow/devflow/0.4.0/tools/review_diff.py",
    "python /home/ann/.claude/plugins/cache/devflow/devflow/0.4.0/tools/verify.py",
    "python /home/ann/.claude/plugins/cache/devflow/devflow/0.4.0/tools/ci_wait.py",
    "python /home/ann/.claude/plugins/cache/devflow/devflow/0.4.0/tools/brief.py --step docs/plans/p.md 7 --files",
    "python /home/ann/.claude/plugins/cache/devflow/devflow/0.4.0/tools/plan_lint.py docs/plans/p.md 7",
    "python /home/ann/.claude/plugins/cache/devflow/devflow/0.4.0/tools/status_since.py",
)
REPO_BASH = (
    "python /d/Projects/devflow/tools/model_check.py --board",
    "python /d/Projects/devflow/hooks/session_start.py --step docs/plans/release-0.4.0.md 116",
    'python "D:/Projects/devflow/tools/review_diff.py"',
    'python "D:/Projects/devflow/tools/verify.py"',
    'python "D:/Projects/devflow/tools/brief.py" --rows WF-01',
    'python "D:/Projects/devflow/tools/plan_lint.py" docs/plans/release-0.4.0.md',
    'python "D:/Projects/devflow/tools/status_since.py"',
    "python D:/Projects/devflow/tools/devflow_checks.py comments",
)
COMMON_POWERSHELL = (
    "Get-Content docs/architecture/next-step.md -TotalCount 40",
    "Get-Content CHANGELOG.md | Select-Object -First 30",
    'Select-String -Path hooks/guard.py -Pattern "def main"',
    "Get-ChildItem docs/behaviour",
    'Get-Date -Format "yyyy-MM-dd HH:mm:ss zzz"',
    "Get-Content hooks/guard.py | Measure-Object -Line",
    "cat CHANGELOG.md",
    "ls docs",
    "sed -n 1,40p CLAUDE.md",
    'grep -n "def main" hooks/guard.py',
    "cd D:/Projects/devflow; git status --short",
    "Set-Location D:/Projects/devflow; git log --oneline -3",
    "$f = 'docs/plans/release-0.4.0.md'; Select-String -Path $f -Pattern '### 116'",
    'python -c "print(1)"',
    "git -C D:/Projects/devflow status --short",
    "git add -- tests/test_settings.py",
    "gh run list --limit 5 | Select-Object -First 3",
)
TEMPLATE_POWERSHELL = (
    r"python C:\Users\Ann\.claude\plugins\cache\devflow\devflow\0.4.0\tools\model_check.py --board",
    r'python "C:\Users\Ann\.claude\plugins\cache\devflow\devflow\0.4.0\hooks\session_start.py" --next-step',
    "python C:/Users/Ann/.claude/plugins/cache/devflow/devflow/0.4.0/tools/plan_runner.py --deciding",
    r"python C:\Users\Ann\.claude\plugins\cache\devflow\devflow\0.4.0\tools\verify.py --timeout 900",
    r"python C:\Users\Ann\.claude\plugins\cache\devflow\devflow\0.4.0\tools\ci_wait.py abc1234 --timeout 300",
    "python C:/Users/Ann/.claude/plugins/cache/devflow/devflow/0.4.0/tools/ci_wait.py",
    r'python C:\Users\Ann\.claude\plugins\cache\devflow\devflow\0.4.0\tools\brief.py --section "Edit bounds"',
    r"python C:\Users\Ann\.claude\plugins\cache\devflow\devflow\0.4.0\tools\plan_lint.py docs/plans/p.md",
    r"python C:\Users\Ann\.claude\plugins\cache\devflow\devflow\0.4.0\tools\status_since.py",
)
REPO_POWERSHELL = (
    "python D:/Projects/devflow/tools/plan_runner.py --waived",
    r'python "D:\Projects\devflow\hooks\session_start.py" --step docs/plans/release-0.4.0.md 116',
    r"python D:\Projects\devflow\tools\devflow_checks.py comments",
    r"python D:\Projects\devflow\tools\brief.py --skills Design",
    r"python D:\Projects\devflow\tools\plan_lint.py docs/plans/release-0.4.0.md 113",
    r"python D:\Projects\devflow\tools\status_since.py",
)
SAMPLES = {
    "repo": {"Bash": COMMON_BASH + TEMPLATE_BASH + REPO_BASH,
             "PowerShell": COMMON_POWERSHELL + TEMPLATE_POWERSHELL + REPO_POWERSHELL},
    "template": {"Bash": COMMON_BASH + TEMPLATE_BASH, "PowerShell": COMMON_POWERSHELL + TEMPLATE_POWERSHELL},
}


class TestRunnerCallsAreAllowed(unittest.TestCase):
    maxDiff = None

    def test_each_call_a_runner_session_was_refused_is_allowed(self):
        for where, by_tool in SAMPLES.items():
            settings = read_settings(where)
            with self.subTest(settings=where):
                refused = [f"{tool}: {command}" for tool, commands in by_tool.items() for command in commands
                           if decide(settings, tool, command) != "allow"]
                self.assertEqual(refused, [])

    def test_every_rule_projects_get_is_one_this_repo_runs_with(self):
        repo = read_settings("repo")
        template = read_settings("template")
        for kind in ("allow", "ask", "deny"):
            with self.subTest(kind=kind):
                self.assertEqual([r for r in rules(template, kind) if r not in rules(repo, kind)], [])

    def test_the_template_names_no_path_of_one_machine(self):
        for rule in rules(read_settings("template"), "allow"):
            with self.subTest(rule=rule):
                self.assertNotRegex(rule, r"(?i)Projects[/\\]devflow|Users[/\\]Admin|AppData")

    def test_webfetch_and_glob_stay_unallowed(self):
        for where in SETTINGS:
            with self.subTest(settings=where):
                self.assertEqual([r for r in rules(read_settings(where), "allow")
                                  if r.startswith(("WebFetch", "Glob"))], [])


KEPT_ASK = tuple(f"{tool}({pattern})" for tool in ("Bash", "PowerShell") for pattern in (
    "gh release create*", "gh release edit*", "gh release delete*", "gh release upload*", "gh api *releases*",
    "git push --force*", "git push -f*", "git push * --force*", "git push * -f*", "git push *+*",
    "git push --mirror*", "git push * --mirror*")) + ("Edit(/.claude/settings.json)", "Edit(/.claude/devflow.json)")
KEPT_DENY = tuple(f"{tool}({pattern})" for tool in ("Bash", "PowerShell") for pattern in (
    "git checkout *docs/STATUS.md*", "git checkout *docs/plans*", "git restore *docs/STATUS.md*",
    "git restore *docs/plans*", "git reset --hard*", "git reset * --hard*", "xargs *git checkout*",
    "xargs *git restore*")) + ("Read(//**/*.pem)", "Read(//**/*.key)", "Read(//**/*.p8)", "Edit(//**/*.pem)",
                               "Edit(//**/*.key)", "Edit(//**/*.p8)", "Read(~/.claude/.credentials.json)")

NEW_DENY = tuple(f"{tool}({pattern})" for tool in ("Bash", "PowerShell") for pattern in (
    "*git clean*", "*git * clean*", "*rm *docs/plans*", "*rm *docs/STATUS.md*", "*rm *docs/archive*")) + tuple(
    f"PowerShell(*Remove-Item*docs{sep}{name}*)" for sep in ("/", "\\") for name in ("plans", "STATUS.md", "archive")
) + tuple(
    f"PowerShell(*{alias} *docs{sep}{name}*)" for alias in ("del", "ri", "rmdir", "erase", "rd") for sep in ("/", "\\")
    for name in ("plans", "STATUS.md", "archive")) + tuple(
    f"PowerShell(*rm *docs\\{name}*)" for name in ("plans", "STATUS.md", "archive"))
MUST_BE_DENIED = {
    "Bash": ("git clean -fdx", "f=x git clean -fdx", "git -C . clean -fdx", "f=x rm -rf docs/plans",
             "rm -r docs/STATUS.md", "rm -fr docs/archive", "cd D:/Projects/devflow; git clean -fdx"),
    "PowerShell": ("$f = git clean -fdx", "git -C . clean -fdx", "rm -rf docs/plans",
                   "Remove-Item -Recurse -Force docs/plans", r"Remove-Item docs\STATUS.md",
                   r"$f = rm -r docs\plans", r"del docs\STATUS.md", "ri -r docs/archive", r"rmdir docs\plans",
                   r"$f = erase docs\archive", r"rm -r docs\archive", r"$f = rd -r docs\plans",
                   r"$f = rd /s /q docs\plans",
                   "Set-Location D:/Projects/devflow; git clean -fdx"),
}

NEVER_ALLOWED = {
    "Bash": (
        "git push --force",
        "git push origin develop --force",
        "git -C D:/Projects/devflow push --force",
        "git -C . push -f origin develop",
        "cd D:/Projects/devflow; git push --force",
        "cd D:/Projects/devflow && git push -f",
        "for b in develop; do git push --force origin $b; done",
        "f=develop; git push -f origin $f",
        "gh release create v0.4.0 --notes x",
        "cd D:/Projects/devflow; gh release upload v0.4.0 a.zip",
        "git reset --hard",
        "git -C D:/Projects/devflow reset --hard HEAD~1",
        "cd D:/Projects/devflow && git reset --hard",
        "git checkout -- docs/STATUS.md",
        "git -C . checkout -- docs/plans/release-0.4.0.md",
        "git -C D:/Projects/devflow restore docs/STATUS.md",
        "for f in docs/plans/*.md; do git restore $f; done",
        "ls docs/plans | xargs git checkout --",
        "git clean -fdx",
        "git -C . clean -fdx",
        "cd D:/Projects/devflow; git clean -fdx",
    ),
    "PowerShell": (
        "git push --force",
        "git -C D:/Projects/devflow push --force",
        "Set-Location D:/Projects/devflow; git push -f origin develop",
        "cd D:/Projects/devflow; gh release create v0.4.0",
        "git -C D:/Projects/devflow reset --hard",
        "Set-Location D:/Projects/devflow; git reset --hard",
        "git -C . checkout -- docs/STATUS.md",
        "$p = 'docs/plans'; git restore docs/plans/release-0.4.0.md",
        "git -C . clean -fdx",
        "foreach ($b in 'develop') { git push --force origin $b }",
        "Get-ChildItem docs/plans | ForEach-Object { git checkout -- $_.FullName }",
    ),
}
GUARD_BACKED = {
    "Bash": ("f=x git push --force", "f=x git reset --hard", "f=x gh release create v1",
             "f=x git checkout -- docs/STATUS.md"),
    "PowerShell": ("$f = git push --force", "$f = git reset --hard", "$f = gh release create v1",
                   "$f = git checkout -- docs/STATUS.md"),
}


class TestAskAndDenyStillApply(unittest.TestCase):
    maxDiff = None

    def test_the_release_forced_push_and_status_discard_rules_are_kept(self):
        for where in SETTINGS:
            settings = read_settings(where)
            with self.subTest(settings=where):
                self.assertEqual([r for r in KEPT_ASK if r not in rules(settings, "ask")], [])
                self.assertEqual([r for r in KEPT_DENY if r not in rules(settings, "deny")], [])

    def test_the_clean_and_removal_deny_rules_are_present_and_decide_deny(self):
        for where in SETTINGS:
            settings = read_settings(where)
            with self.subTest(settings=where):
                self.assertEqual([r for r in NEW_DENY if r not in rules(settings, "deny")], [])
                self.assertEqual([f"{tool}: {command}" for tool, commands in MUST_BE_DENIED.items()
                                  for command in commands if decide(settings, tool, command) != "deny"], [])

    def test_no_allow_rule_lets_an_asked_or_denied_command_through(self):
        for where in SETTINGS:
            settings = read_settings(where)
            with self.subTest(settings=where):
                through = [f"{tool}: {command}" for tool, commands in NEVER_ALLOWED.items() for command in commands
                           if decide(settings, tool, command) == "allow"]
                self.assertEqual(through, [])

    def test_a_command_an_assignment_rule_lets_through_is_still_stopped_by_the_guard(self):
        for where in SETTINGS:
            settings = read_settings(where)
            config = json.loads(CONFIGS[where].read_text(encoding="utf-8"))
            for tool, commands in GUARD_BACKED.items():
                for command in commands:
                    with self.subTest(settings=where, tool=tool, command=command):
                        verdict = guard.decide(tool, {"command": command}, GUARD_ENV, lambda: [], config)
                        self.assertFalse(decide(settings, tool, command) == "allow" and verdict.kind == "allow")


if __name__ == "__main__":
    unittest.main()
