from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

HOOKS_DIR = str(Path(__file__).resolve().parents[1] / "hooks")
if HOOKS_DIR not in sys.path:
    sys.path.insert(0, HOOKS_DIR)

import devflow_store
import scope_check
from mutate import KILL_SECONDS, failing_lines, kill_tree

HEADING = "## Verify"
DEFAULT_TIMEOUT = 600
TAIL_LINES = 20

HELP = """\
Runs the project's Verify commands and writes the review diff, so one command
does what step 4 needs before the review.

It reads .claude/devflow.md (the linked store's copy in a linked project) and
takes the commands from the first fenced code block under the "## Verify"
heading, one per line; blank lines and lines starting with # are skipped. A
later block is never run: put a command that runs only for some changes there.

Each command runs in order from the repo root through the shell, and all of
them run even after one fails. For each it prints green or red, its passed,
failed and skipped counts ("not reported" where the tool prints none), its
exit code and, when red, its failing lines. A run where no test ran is red.
Then it runs tools/review_diff.py and prints the diff file's path, then the
changed files from git status.

With --step PLAN N it reads that step's Files line; it then prints
tools/scope_check.py's lines (each `scope:` line is a failed check unless the
plan names it), or `scope: in scope`.

A profile that is missing, has no "## Verify" heading, has no code block under
it, or whose block holds no command (or only a <placeholder>) is an error
naming the heading, never a pass.

Exit 0: every command green. 1: any red. 2: an error.
"""

PLACEHOLDER = re.compile(r"^<[^>]+>$")
FENCE = re.compile(r"^(`{3,}|~{3,})")
RAN = re.compile(r"^Ran (\d+) tests? in ")
RESULT = re.compile(r"^(OK|FAILED|NO TESTS RAN)(?: \((.*)\))?$")
PYTEST_WORD = re.compile(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed)\b")
PYTEST_LINE = re.compile(r" in [\d.]+s")


class VerifyError(Exception):
    pass


class Counts(NamedTuple):
    passed: int
    failed: int
    skipped: int


def git(top, *args):
    done = subprocess.run(["git", "-C", str(top), "-c", "core.quotePath=false", *args],
                          capture_output=True)
    if done.returncode != 0:
        raise VerifyError(f"git {args[0]} failed: "
                          f"{done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout.decode("utf-8", "replace")


def profile_path(top):
    try:
        found = devflow_store.find(Path(top))
    except (devflow_store.StoreError, OSError, ValueError) as error:
        raise VerifyError(f"the profile cannot be found for the {HEADING} commands: {error}")
    root = found.root if found else Path(top)
    return root / ".claude" / "devflow.md"


def verify_commands(text):
    lines = text.splitlines()
    start = None
    for at, line in enumerate(lines):
        if line.rstrip() == HEADING:
            start = at + 1
            break
    if start is None:
        raise VerifyError(f"the profile has no {HEADING} heading")
    section = []
    for line in lines[start:]:
        if line.startswith("## "):
            break
        section.append(line)
    opening = None
    for at, line in enumerate(section):
        found = FENCE.match(line.strip())
        if found:
            opening = (at, found.group(1))
            break
    if opening is None:
        raise VerifyError(f"the {HEADING} section has no code block of commands")
    at, fence = opening
    block = []
    for line in section[at + 1:]:
        stripped = line.strip()
        if stripped.startswith(fence[0] * len(fence)) and set(stripped) == {fence[0]}:
            break
        block.append(stripped)
    else:
        raise VerifyError(f"the code block under {HEADING} is never closed")
    commands = [line for line in block if line and not line.startswith("#")]
    if not commands:
        raise VerifyError(f"the code block under {HEADING} holds no command")
    for command in commands:
        if PLACEHOLDER.match(command):
            raise VerifyError(f"the code block under {HEADING} still holds the placeholder "
                              f"{command}: write the project's real command")
    return commands


def read_commands(top):
    path = profile_path(top)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise VerifyError(f"{path} does not exist, so there is no {HEADING} section")
    except (OSError, UnicodeDecodeError) as error:
        raise VerifyError(f"{path} cannot be read for its {HEADING} section: {error}")
    return verify_commands(text)


def unittest_counts(output):
    ran = None
    total = None
    for line in output.splitlines():
        line = line.rstrip()
        found = RAN.match(line)
        if found:
            ran = int(found.group(1))
            continue
        found = RESULT.match(line)
        if found and ran is not None:
            fields = {}
            for part in (found.group(2) or "").split(","):
                name, _, number = part.strip().partition("=")
                if number.isdigit():
                    fields[name] = int(number)
            failed = (fields.get("failures", 0) + fields.get("errors", 0)
                      + fields.get("unexpected successes", 0))
            skipped = fields.get("skipped", 0)
            pair = Counts(max(ran - failed - skipped, 0), failed, skipped)
            total = pair if total is None else Counts(*(a + b for a, b in zip(total, pair)))
            ran = None
    return total


def pytest_counts(output):
    for line in reversed(output.splitlines()):
        if not PYTEST_LINE.search(line):
            continue
        words = PYTEST_WORD.findall(line)
        if not words and "no tests ran" not in line:
            continue
        seen = {}
        for number, word in words:
            word = "error" if word == "errors" else word
            seen[word] = seen.get(word, 0) + int(number)
        return Counts(seen.get("passed", 0) + seen.get("xfailed", 0) + seen.get("xpassed", 0),
                      seen.get("failed", 0) + seen.get("error", 0), seen.get("skipped", 0))
    return None


def counts(output):
    return unittest_counts(output) or pytest_counts(output)


def run_command(command, cwd, timeout):
    options = {} if os.name == "nt" else {"start_new_session": True}
    try:
        process = subprocess.Popen(command, shell=True, cwd=cwd, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                   encoding="utf-8", errors="replace", **options)
    except OSError as error:
        raise VerifyError(f"the command {command} cannot start: {error}")
    try:
        output, errors = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as expired:
        kill_tree(process)
        partial = (expired.stdout or "", expired.stderr or "")
        try:
            output, errors = process.communicate(timeout=KILL_SECONDS)
        except subprocess.TimeoutExpired:
            output, errors = partial
        if isinstance(output, bytes):
            output = output.decode("utf-8", "replace")
        if isinstance(errors, bytes):
            errors = errors.decode("utf-8", "replace")
        return None, (output or "") + (errors or "")
    return process.returncode, (output or "") + (errors or "")


def seconds(value):
    return f"{value:g}"


def verdict(code, found, timeout=None):
    if code is None:
        return f"red (timed out after {seconds(timeout)} s)"
    if code != 0:
        return "red"
    if found is not None and found.passed + found.failed == 0:
        return "red (no test ran)"
    return "green"


def counts_line(code, found):
    exit_text = "no exit" if code is None else f"exit {code}"
    if found is None:
        body = "passed: not reported, failed: not reported, skipped: not reported"
    else:
        body = f"{found.passed} passed, {found.failed} failed, {found.skipped} skipped"
    return f"  {body}; {exit_text}"


def red_detail(output):
    shown = failing_lines(output)
    if not shown:
        shown = [line.rstrip() for line in output.splitlines() if line.strip()][-TAIL_LINES:]
    return [f"    {line}" for line in shown]


def review_diff(top):
    tool = Path(__file__).with_name("review_diff.py")
    done = subprocess.run([sys.executable, str(tool)], cwd=str(top), capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    if done.returncode != 0:
        raise VerifyError(f"review_diff.py failed: {(done.stderr or done.stdout).strip()}")
    lines = done.stdout.splitlines()
    return lines[0].strip() if lines else ""


def changed(top):
    return [line for line in git(top, "status", "--short", "--untracked-files=all").splitlines()
            if line.strip()]


def run(top, timeout, step=None):
    try:
        scope = scope_check.load(top, step)
    except scope_check.ScopeError as error:
        raise VerifyError(error)
    commands = read_commands(top)
    green = red = 0
    for command in commands:
        code, output = run_command(command, top, timeout)
        found = counts(output)
        state = verdict(code, found, timeout)
        print(f"{state}: {command}", flush=True)
        print(counts_line(code, found), flush=True)
        if state == "green":
            green += 1
        else:
            red += 1
            for line in red_detail(output):
                print(line, flush=True)
    print(f"diff: {review_diff(top)}", flush=True)
    files = changed(top)
    if files:
        print("changed:", flush=True)
        for line in files:
            print(f"  {line}", flush=True)
    else:
        print("changed: none", flush=True)
    try:
        findings, notes = scope_check.report(scope)
    except scope_check.ScopeError as error:
        raise VerifyError(error)
    for line in findings + notes or ["scope: in scope"]:
        print(line, flush=True)
    print(f"verify.py: {green} green, {red} red", flush=True)
    return 0 if red == 0 else 1


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="verify.py", description=HELP,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, metavar="SECONDS",
                        help=f"the most one command may take (default {DEFAULT_TIMEOUT})")
    parser.add_argument("--step", nargs=2, metavar=("PLAN", "N"),
                        help="check the files against step N of the plan file PLAN")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        if args.timeout <= 0:
            raise VerifyError("--timeout must be above 0")
        top = git(".", "rev-parse", "--show-toplevel").strip()
        return run(top, args.timeout, args.step)
    except (VerifyError, OSError) as error:
        print(f"error: {error}", flush=True)
        return 2


if __name__ == "__main__":
    sys.exit(main())
