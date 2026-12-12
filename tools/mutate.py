from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DEFAULT_TIMEOUT = 240
KILL_SECONDS = 30
FAILING_PREFIXES = ("FAIL: ", "ERROR: ", "FAILED ", "ERROR ")

HELP = """\
Runs a test command in a throwaway worktree once with no mutation, then once
per mutation, each applied alone, and prints one line per mutation:
red (caught), red (timed out after N s) or green (survived).

The worktree is detached at HEAD and holds every changed, new, deleted and
renamed file of the checkout (ignored files left out); it is removed after
the run, an error included. The checkout and the index are never touched.

One mutation: --file, --old and --new (and --name for its label).
Several, or text over several lines: --mutations FILE, a JSON list of
objects with "file", "old", "new" and an optional "name"; write each line
break as the file has it (\\r\\n where the file has CRLF).

Everything after -- is the test command, run without a shell.
Exit 0: every mutation red. 1: any green. 2: an error, nothing proved.

example:
  python tools/mutate.py --file calc.py --old "n * 2" --new "n * 3" \\
      -- python -m unittest test_calc
"""


class MutateError(Exception):
    pass


def git(top, *args):
    done = subprocess.run(["git", "-C", str(top), "-c", "core.quotePath=false", *args],
                          capture_output=True)
    if done.returncode != 0:
        raise MutateError(f"git {args[0]} failed: "
                          f"{done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout


def names(output):
    return [n for n in output.decode("utf-8", "surrogateescape").split("\0") if n]


def parse(argv):
    argv = list(argv)
    if "--" in argv:
        at = argv.index("--")
        options, command = argv[:at], argv[at + 1:]
    else:
        options, command = argv, []
    parser = argparse.ArgumentParser(
        prog="mutate.py", description=HELP, formatter_class=argparse.RawDescriptionHelpFormatter,
        usage="mutate.py (--file FILE --old TEXT --new TEXT [--name NAME] | --mutations FILE) "
              "[--timeout SECONDS] -- COMMAND ...")
    parser.add_argument("--file", help="the file to mutate, inside the repository")
    parser.add_argument("--old", help="the text as it is; must occur exactly once in the file")
    parser.add_argument("--new", help="the text as the mutation breaks it")
    parser.add_argument("--name", help="the label printed for the mutation")
    parser.add_argument("--mutations", metavar="FILE", help="a JSON file listing the mutations")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, metavar="SECONDS",
                        help=f"the most one test run may take (default {DEFAULT_TIMEOUT})")
    args = parser.parse_args(options)
    if not command:
        raise MutateError("no test command: give it after --")
    single = [args.file, args.old, args.new, args.name]
    if args.mutations is not None and any(v is not None for v in single):
        raise MutateError("give --mutations or --file/--old/--new, not both")
    if args.mutations is None and any(v is None for v in single[:3]):
        raise MutateError("give --file, --old and --new, or --mutations")
    if args.timeout <= 0:
        raise MutateError("--timeout must be above 0")
    args.command = command
    return args


def load(args):
    if args.mutations is None:
        return [(args.file, args.old, args.new, args.name)]
    try:
        items = json.loads(Path(args.mutations).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise MutateError(f"{args.mutations} cannot be read: {error}")
    if not isinstance(items, list) or not items:
        raise MutateError(f"{args.mutations} must hold a list of mutations")
    found = []
    for number, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise MutateError(f"mutation {number} in {args.mutations} is not an object")
        for key in ("file", "old", "new"):
            if not isinstance(item.get(key), str):
                raise MutateError(f"mutation {number} in {args.mutations} needs a string {key!r}")
        name = item.get("name")
        if name is not None and not isinstance(name, str):
            raise MutateError(f"mutation {number} in {args.mutations} has a name that is not a string")
        found.append((item["file"], item["old"], item["new"], name))
    return found


def matches(text, old):
    if not old:
        return 0
    count, at = 0, text.find(old)
    while at != -1:
        count += 1
        at = text.find(old, at + 1)
    return count


def check(top, mutations):
    root = Path(top).resolve()
    checked, errors = [], []
    for file, old, new, name in mutations:
        label = name or file
        path = (Path.cwd() / file).resolve()
        try:
            relative = path.relative_to(root).as_posix()
        except ValueError:
            errors.append(f"error {label}: {file} is outside the repository")
            continue
        if not path.is_file():
            errors.append(f"error {label}: {file} is not a file in the checkout")
            continue
        original = path.read_bytes()
        text = original.decode("utf-8", "surrogateescape")
        count = matches(text, old)
        if count != 1:
            errors.append(f"error {label}: old text found {count} times in {file}")
            continue
        if new == old:
            errors.append(f"error {label}: new text is the same as the old text")
            continue
        at = text.index(old)
        label = name or f"{file}:{text.count(chr(10), 0, at) + 1}"
        mutated = (text[:at] + new + text[at + len(old):]).encode("utf-8", "surrogateescape")
        checked.append((relative, original, mutated, label))
    return checked, errors


def session_changes(top):
    entries = names(git(top, "diff", "HEAD", "--name-only", "--no-renames", "-z"))
    entries += names(git(top, "ls-files", "--others", "--exclude-standard", "-z"))
    present, absent = [], []
    for name in dict.fromkeys(entries):
        if name.endswith("/"):
            continue
        path = Path(top) / name
        if path.is_dir():
            continue
        (present if path.exists() else absent).append(name)
    return present, absent


def make_worktree(top):
    head = subprocess.run(["git", "-C", str(top), "rev-parse", "-q", "--verify", "HEAD"],
                          capture_output=True)
    if head.returncode != 0:
        raise MutateError("needs a commit: the repository has no HEAD")
    tmp = Path(tempfile.mkdtemp(prefix="devflow-mutate-"))
    tree = tmp / "tree"
    try:
        git(top, "worktree", "add", "--detach", "--quiet", str(tree), "HEAD")
    except MutateError:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return tmp, tree


def copy_changes(top, tree, present, absent):
    for name in present:
        target = tree / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(Path(top) / name, target)
    for name in absent:
        (tree / name).unlink(missing_ok=True)


def kill_tree(process):
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=KILL_SECONDS)
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        process.kill()
    except OSError:
        pass


def run_tests(command, cwd, timeout):
    options = {} if os.name == "nt" else {"start_new_session": True}
    try:
        process = subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                   errors="replace", **options)
    except OSError as error:
        raise MutateError(f"the test command cannot start: {error}")
    try:
        output, errors = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(process)
        try:
            process.communicate(timeout=KILL_SECONDS)
        except subprocess.TimeoutExpired:
            pass
        return None, ""
    return process.returncode, (output or "") + (errors or "")


def failing_lines(output):
    lines = [line.rstrip() for line in output.splitlines()
             if line.startswith(FAILING_PREFIXES) and not line.startswith("FAILED (")]
    return list(dict.fromkeys(lines))


def last_line(output):
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return lines[-1] if lines else "(no output)"


class Stamps:
    def __init__(self):
        self.next = int(time.time()) + 1

    def touch(self, path):
        os.utime(path, (self.next, self.next))
        self.next += 1


def apply(tree, mutation, stamps):
    relative, _, mutated, _ = mutation
    target = tree / relative
    target.write_bytes(mutated)
    stamps.touch(target)


def restore(tree, relative, original, stamps):
    target = tree / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(original)
    stamps.touch(target)


def remove_worktree(top, tmp, tree):
    try:
        try:
            git(top, "worktree", "remove", "--force", str(tree))
        except MutateError as error:
            shutil.rmtree(tree, ignore_errors=True)
            try:
                git(top, "worktree", "prune")
            except MutateError:
                pass
            if tree.exists():
                raise MutateError(f"the worktree {tree.as_posix()} was not removed: {error}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def seconds(value):
    return f"{value:g}"


def run(top, checked, command, timeout):
    tmp, tree = make_worktree(top)
    results = []
    stamps = Stamps()
    try:
        copy_changes(top, tree, *session_changes(top))
        for relative, original, _, _ in checked:
            restore(tree, relative, original, stamps)
        relative_cwd = os.path.relpath(Path.cwd().resolve(), Path(top).resolve())
        cwd = tree if relative_cwd.startswith("..") else tree / relative_cwd
        if not cwd.is_dir():
            raise MutateError(f"the folder {relative_cwd} is not in the worktree")
        code, output = run_tests(command, cwd, timeout)
        if code is None:
            raise MutateError(f"the tests fail without any mutation: "
                              f"timed out after {seconds(timeout)} s")
        if code != 0:
            shown = failing_lines(output) or [last_line(output)]
            raise MutateError(f"the tests fail without any mutation: {'; '.join(shown)}")
        for mutation in checked:
            relative, original, _, label = mutation
            apply(tree, mutation, stamps)
            try:
                code, output = run_tests(command, cwd, timeout)
            finally:
                restore(tree, relative, original, stamps)
            if code is None:
                line = f"red (timed out after {seconds(timeout)} s) {label}"
            elif code != 0:
                shown = failing_lines(output)
                detail = ("; ".join(shown) if shown
                          else f"exit {code}, no failing test named; last line: {last_line(output)}")
                line = f"red (caught) {label}: {detail}"
            else:
                line = f"green (survived) {label}"
            print(line, flush=True)
            results.append(line.startswith("red"))
    finally:
        remove_worktree(top, tmp, tree)
    return results


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        args = parse(sys.argv[1:] if argv is None else argv)
        mutations = load(args)
        top = git(".", "rev-parse", "--show-toplevel").decode("utf-8").strip()
        checked, errors = check(top, mutations)
        if errors:
            print("\n".join(errors))
            return 2
        results = run(top, checked, args.command, args.timeout)
    except (MutateError, OSError) as error:
        print(f"error: {error}", flush=True)
        return 2
    red = sum(results)
    green = len(results) - red
    print(f"mutate.py: {red} red, {green} green")
    return 0 if green == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
