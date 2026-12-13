from __future__ import annotations

import argparse
import ast
import fnmatch
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import NamedTuple

HOOKS_DIR = str(Path(__file__).resolve().parents[1] / "hooks")
if HOOKS_DIR not in sys.path:
    sys.path.insert(0, HOOKS_DIR)

import devflow_checks
import devflow_store
import session_start

HELP = """\
Lists what a change did outside its scope, comparing the working tree with HEAD,
new untracked files included.

It reads, from the repo (the linked store's copies in a linked project):
  .claude/devflow.json     the version files (checks.version_files)
  .claude/devflow.md       the "## Edit bounds" bullets, "- **Label:** `path`, ...":
                           "The implementer may edit", "Only when the plan names
                           them", "Never edited ...", "Never staged"; paths in
                           "(except `path`)" are left out
  the plan (with --step)   the step's "**Files:**" line; its backticked paths are
                           the files allowed, those of an item saying "possibly"
                           allowed and named when touched
The status file and plans are never listed. The behaviour map and
docs/architecture/ are never outside the Files line.

Each "scope:" line is a finding: a file outside the Files line or Edit bounds, a
never-staged file, a version file, or a test older than the change that was
deleted, removed, renamed, skipped, lost an assertion or was edited. Only Python
tests are read; for another language the file list only is read. Each
"scope note:" line names something allowed or something not read: a statement
outside the test functions of an older Python test file (a constant, a helper,
setUp, a class decorator) changed or removed, or an Edit bounds path with a
<placeholder> in it, which is left out while the rest of its line is read. A
change in scope prints nothing.

Exit 0: no finding (notes may print). 1: a finding. 2: an error.
"""

SKIP_DECORATORS = {"skip", "skipIf", "skipUnless", "expectedFailure", "xfail", "skipif"}
SKIP_CALLS = {"skipTest", "skip"}
TEST_DIRS = {"test", "tests", "__tests__", "spec"}
TEST_NAMES = ("test_*", "*_test.*", "*.test.*", "*.spec.*")
KINDS = (("the implementer may edit", "may"), ("only when the plan names", "named"),
         ("never edited", "release"), ("never staged", "never"))
BULLET = re.compile(r"^[-*]\s+(?:\*\*(?P<label>[^*]+?):?\*\*:?)?\s*(?P<body>.*)$")
EXCEPT_GROUP = re.compile(r"\(\s*except\b[^()]*\)", re.IGNORECASE)
TICKED = re.compile(r"`([^`]*)`")
PLACEHOLDER = re.compile(r"<[^<>]*>")
POSSIBLY = re.compile(r"\bpossibly\b", re.IGNORECASE)
NOTE = "scope note: "


class ScopeError(Exception):
    pass


class Bounds(NamedTuple):
    may: list | None
    named: list | None
    release: list | None
    never: list | None


class Scope(NamedTuple):
    top: str
    layout: session_start.Layout
    files: tuple | None
    possibly: tuple
    step: str | None
    bounds: Bounds
    version_files: tuple
    notes: tuple


class TestInfo(NamedTuple):
    body: str
    skips: Counter
    skip_calls: int
    asserts: Counter


def git_bytes(top, *args):
    try:
        done = subprocess.run(["git", "-C", str(top), *args], capture_output=True)
    except OSError as error:
        raise ScopeError(f"git cannot run: {error}")
    if done.returncode != 0:
        raise ScopeError(f"git {args[0]} failed: "
                         f"{done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout


def in_head(top, path):
    done = subprocess.run(["git", "-C", str(top), "cat-file", "-e", f"HEAD:{path}"],
                          capture_output=True)
    return done.returncode == 0


def head_bytes(top, path):
    return git_bytes(top, "show", f"HEAD:{path}")


def normalise(raw):
    path = raw.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def split_items(text):
    items = []
    depth = 0
    ticks = False
    start = 0
    for index, char in enumerate(text):
        if char == "`":
            ticks = not ticks
        elif ticks:
            continue
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif char in ",;" and depth == 0:
            items.append(text[start:index])
            start = index + 1
    items.append(text[start:])
    return items


def files_scope(text):
    allowed = []
    possibly = []
    for item in split_items(text):
        target = possibly if POSSIBLY.search(TICKED.sub(" ", item)) else allowed
        for raw in TICKED.findall(item):
            path = normalise(raw)
            if path and path not in target:
                target.append(path)
    return tuple(allowed), tuple(possibly)


def path_tokens(text):
    found = []
    for raw in TICKED.findall(text):
        token = raw.strip()
        if (not token or any(char.isspace() for char in token)
                or not any(mark in token for mark in "/.*") or token.startswith(("~", "/"))):
            continue
        found.append(normalise(token))
    return found


def read_bullet(body):
    groups = EXCEPT_GROUP.findall(body)
    if any(PLACEHOLDER.search(token) for group in groups for token in TICKED.findall(group)):
        return None
    excludes = []
    for group in groups:
        excludes.extend(path_tokens(group))
    rest = EXCEPT_GROUP.sub(" ", body)
    found = re.search(r"\bexcept\b", TICKED.sub(lambda match: "`" + "_" * len(match.group(1)) + "`", rest),
                      re.IGNORECASE)
    tail = rest[found.end():] if found else ""
    if path_tokens(tail) or any(PLACEHOLDER.search(token) for token in TICKED.findall(tail)):
        return None
    skipped = [token for token in TICKED.findall(rest) if PLACEHOLDER.search(token)]
    includes = path_tokens(TICKED.sub(lambda match: " " if PLACEHOLDER.search(match.group(1))
                                      else match.group(0), rest))
    if skipped and not includes:
        return None
    return includes, excludes, skipped


def bullets_of(section):
    bullets = []
    open_bullet = False
    for line in section.splitlines():
        if line.startswith(("- ", "* ")):
            bullets.append(line)
            open_bullet = True
        elif open_bullet and line.startswith((" ", "\t")) and line.strip():
            bullets[-1] += " " + line.strip()
        else:
            open_bullet = False
    return bullets


def edit_bounds(profile_md):
    section = session_start._section(profile_md, "Edit bounds")
    found = {kind: [] for _, kind in KINDS}
    broken = set()
    notes = []
    for bullet in bullets_of(section):
        match = BULLET.match(bullet)
        label = (match.group("label") or "").strip().lower()
        kind = next((kind for prefix, kind in KINDS if label.startswith(prefix)), None)
        read = read_bullet(match.group("body")) if kind else None
        if read is None:
            notes.append(f"{NOTE}Edit bounds not read: {bullet[:80]}")
            if kind:
                broken.add(kind)
            continue
        includes, excludes, skipped = read
        for token in skipped:
            notes.append(f"{NOTE}Edit bounds not read: `{token}` in \"{match.group('label').strip()}\"")
        found[kind].append((includes, excludes))
    if not section.strip():
        notes.append(f"{NOTE}Edit bounds not read: the profile has no \"## Edit bounds\" section")
    elif not found["may"] and "may" not in broken:
        notes.append(f"{NOTE}Edit bounds not read: no \"The implementer may edit\" bullet")
    bounds = Bounds(*(None if kind in broken or not found[kind] else found[kind]
                      for kind in Bounds._fields))
    return bounds, notes


def covers(pattern, path):
    return (session_start._covers(pattern, path)
            or path.startswith(pattern.rstrip("/") + "/")
            or (pattern.endswith("/") and fnmatch.fnmatchcase(path, pattern + "*")))


def in_bullets(bullets, path):
    return any(any(covers(p, path) for p in includes) and not any(covers(p, path) for p in excludes)
               for includes, excludes in bullets or ())


def load(top, step=None):
    try:
        found = devflow_store.find(Path(top))
        config = found.config if found else {}
        root = found.root if found else Path(top)
        version_files = devflow_checks.checks_from(config).version_files
    except (devflow_store.StoreError, OSError, ValueError, re.error) as error:
        raise ScopeError(f"the devflow config cannot be read: {error}")
    notes = []
    try:
        profile = (root / ".claude" / "devflow.md").read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        profile = None
    except (OSError, UnicodeDecodeError) as error:
        raise ScopeError(f"the profile cannot be read: {error}")
    if profile is None:
        bounds = Bounds(None, None, None, None)
        notes.append(f"{NOTE}no .claude/devflow.md, Edit bounds not read")
    else:
        bounds, unread = edit_bounds(profile)
        notes.extend(unread)
    files, possibly, label = None, (), None
    if step is None:
        notes.append(f"{NOTE}no step given, the Files line was not checked")
    else:
        plan, key = step
        label = key.lower()
        if not session_start._STEP_KEY.fullmatch(label):
            raise ScopeError(f"{key} is not a step number")
        try:
            plan_md = (root / plan).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as error:
            raise ScopeError(f"the plan {plan} cannot be read: {error}")
        found_step = session_start.step_text(plan_md, label)
        if found_step is None:
            raise ScopeError(f"{plan} has no \"### {label}\" step")
        line = session_start.step_field(found_step.section, "Files")
        if line is None:
            notes.append(f"{NOTE}step {label} has no **Files:** line, it was not checked")
        else:
            files, possibly = files_scope(line)
    return Scope(str(top), session_start.Layout(config), files, possibly, label, bounds,
                 version_files, tuple(notes))


def changed_paths(top):
    output = git_bytes(top, "status", "--porcelain=v1", "-z", "--untracked-files=all",
                       "--no-renames")
    return sorted(entry[3:].decode("utf-8", "replace") for entry in output.split(b"\0") if entry)


def path_findings(scope, paths):
    findings = []
    notes = []
    bounds = scope.bounds
    for path in paths:
        if scope.layout.is_managed_path(path):
            continue
        listed = scope.files is not None and any(
            covers(p, path) for p in (*scope.files, *scope.possibly))
        if in_bullets(bounds.never, path):
            findings.append(f"scope: Edit bounds, never staged: {path}")
        elif in_bullets(bounds.release, path):
            findings.append(f"scope: Edit bounds, never edited outside a release commit: {path}")
        elif in_bullets(bounds.named, path):
            if not listed:
                findings.append(f"scope: Edit bounds, only when the plan names it: {path}")
        elif bounds.may is not None and not in_bullets(bounds.may, path):
            findings.append(f"scope: outside Edit bounds: {path}")
        if (scope.files is None or session_start._is_map_path(path)
                or path.startswith(devflow_checks.DOCS_DIR + "/")):
            continue
        if not listed:
            findings.append(f"scope: outside the Files line: {path}")
        elif not any(covers(p, path) for p in scope.files):
            notes.append(f"{NOTE}\"possibly\" file touched (allowed): {path}")
    return findings, notes


def version_findings(top, paths, files):
    findings = []
    for file in files:
        if file.path not in paths:
            continue
        old = new = None
        if in_head(top, file.path):
            old = devflow_checks.version_of(
                head_bytes(top, file.path).decode("utf-8-sig", "replace").replace("\r\n", "\n"), file)
        try:
            text = (Path(top) / file.path).read_text(encoding="utf-8-sig", errors="replace")
        except FileNotFoundError:
            text = None
        if text is not None:
            new = devflow_checks.version_of(text, file)
        change = "version unchanged" if old == new else f"version {old or 'none'} -> {new or 'none'}"
        findings.append(f"scope: version file touched: {file.path} ({change})")
    return findings


def is_test_path(path):
    parts = path.split("/")
    return (any(part in TEST_DIRS for part in parts[:-1])
            or any(fnmatch.fnmatchcase(parts[-1], pattern) for pattern in TEST_NAMES))


def last_name(node):
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def test_info(node, classes):
    inside = [child for statement in node.body for child in ast.walk(statement)]
    calls = [child for child in inside if isinstance(child, ast.Call)]
    decorators = [d for owner in (*classes, node) for d in owner.decorator_list]
    asserts = [child for child in inside if isinstance(child, ast.Assert)]
    asserts += [call for call in calls if last_name(call).startswith("assert")]
    return TestInfo(
        ast.dump(node.args) + "".join(ast.dump(statement) for statement in node.body),
        Counter(ast.dump(d) for d in decorators if last_name(d) in SKIP_DECORATORS),
        sum(last_name(call) in SKIP_CALLS for call in calls),
        Counter(ast.dump(found) for found in asserts))


def python_tests(source):
    tests = {}

    def visit(body, classes):
        for node in body:
            if isinstance(node, ast.ClassDef):
                visit(node.body, (*classes, node))
            elif (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                  and node.name.startswith("test")):
                name = ".".join([*(owner.name for owner in classes), node.name])
                tests[name] = test_info(node, classes)

    visit(ast.parse(source).body, ())
    return tests


def is_test_function(node):
    return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test")


def outside_tests(source):
    found = Counter()

    def visit(body, owner):
        for node in body:
            if isinstance(node, ast.ClassDef):
                header = [*node.bases, *node.keywords, *node.decorator_list]
                found[(owner, "class " + node.name + "".join(ast.dump(part) for part in header))] += 1
                visit(node.body, f"{owner}{node.name}.")
            elif not is_test_function(node):
                found[(owner, ast.dump(node))] += 1

    visit(ast.parse(source).body, "")
    return found


def compare_tests(path, old, new):
    findings = []
    added = [name for name in new if name not in old]
    for name, before in old.items():
        after = new.get(name)
        if after is None:
            twin = next((other for other in added if new[other].body == before.body), None)
            if twin is None:
                findings.append(f"scope: test removed: {path}::{name}")
            else:
                added.remove(twin)
                findings.append(f"scope: test renamed: {path}::{name} -> {twin}")
            continue
        found = []
        if after.skips - before.skips or after.skip_calls > before.skip_calls:
            found.append(f"scope: test skipped: {path}::{name}")
        lost = sum((before.asserts - after.asserts).values())
        if lost:
            found.append(f"scope: assertion removed or changed: {path}::{name} ({lost})")
        if not found and after.body != before.body:
            found.append(f"scope: test edited: {path}::{name}")
        findings.extend(found)
    return findings


def test_findings(top, paths):
    findings = []
    notes = []
    for path in paths:
        if not is_test_path(path) or not in_head(top, path):
            continue
        current = Path(top) / path
        if not current.is_file():
            findings.append(f"scope: test file deleted: {path}")
            continue
        if not path.endswith(".py"):
            notes.append(f"{NOTE}not Python, only the file list was read: {path}")
            continue
        try:
            before = head_bytes(top, path)
            after = current.read_bytes()
            old = python_tests(before)
            new = python_tests(after)
            outside_lost = outside_tests(before) - outside_tests(after)
        except (SyntaxError, ValueError) as error:
            notes.append(f"{NOTE}not parsed ({type(error).__name__}), tests not read: {path}")
            continue
        findings.extend(compare_tests(path, old, new))
        if outside_lost:
            notes.append(f"{NOTE}changed or removed outside test functions: {path}")
    return findings, notes


def report(scope):
    findings = []
    notes = list(scope.notes)
    for path in changed_paths(scope.top):
        if scope.layout.is_managed_path(path):
            continue
        outside, allowed = path_findings(scope, [path])
        tests, unread = test_findings(scope.top, [path])
        findings.extend(outside)
        findings.extend(version_findings(scope.top, [path], scope.version_files))
        findings.extend(tests)
        notes.extend(allowed + unread)
    return findings, notes


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="scope_check.py", description=HELP,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--step", nargs=2, metavar=("PLAN", "N"),
                        help="check the files against step N of the plan file PLAN")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        top = git_bytes(".", "rev-parse", "--show-toplevel").decode("utf-8", "replace").strip()
        findings, notes = report(load(top, args.step))
    except (ScopeError, OSError) as error:
        print(f"error: {error}", flush=True)
        return 2
    for line in findings + notes:
        print(line, flush=True)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
