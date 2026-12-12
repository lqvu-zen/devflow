from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HOOKS_DIR = str(Path(__file__).resolve().parents[1] / "hooks")
if HOOKS_DIR not in sys.path:
    sys.path.insert(0, HOOKS_DIR)

import session_start

DEFAULT_TIMEOUT = 540
DEFAULT_INTERVAL = 15
GH_SECONDS = 30
LIMIT = 20
FIELDS = "databaseId,status,conclusion,url,workflowName,headSha"

HELP = f"""\
Waits for the CI runs on one commit and says how they ended, so a session
never reads the previous commit's run as this one's.

It resolves COMMIT (HEAD by default) to its full hash, then asks gh for the
runs on that commit (gh run list --commit <sha>) every --interval seconds
until every run has completed or --timeout seconds have passed. For each run
it prints the workflow, its conclusion or status, the run id and the run's
URL, then one summary line: green, red, still running after the wait, or no
run after the wait.

No run after the wait, or a run still going at its end, is never a pass. gh
missing, failing or printing no JSON list ends the wait at once with a line
naming why (gh's last error line, such as HTTP 401: Bad credentials).

A gh call may take {GH_SECONDS} seconds, so the longest wait is the timeout
plus {GH_SECONDS} seconds: the default {DEFAULT_TIMEOUT} fits a 600-second
shell call.

Exit 0: every run green. 1: any run red. 2: no run, still running, gh or git failed.
"""


class CiWaitError(Exception):
    pass


def resolve(ref):
    try:
        done = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError as error:
        raise CiWaitError(f"git cannot start: {error}")
    sha = done.stdout.strip()
    if done.returncode != 0 or not sha:
        raise CiWaitError(f"cannot resolve {ref} to a commit")
    return sha


def list_runs(gh, sha):
    command = [*gh, "run", "list", "--commit", sha, "--limit", str(LIMIT), "--json", FIELDS]
    try:
        done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL, timeout=GH_SECONDS)
    except FileNotFoundError:
        return None, "gh is not installed or not on PATH"
    except subprocess.TimeoutExpired:
        return None, f"gh timed out after {GH_SECONDS} seconds"
    except OSError as error:
        return None, f"gh cannot start: {error}"
    if done.returncode != 0:
        errors = [line.strip() for line in (done.stderr or "").splitlines() if line.strip()]
        return None, errors[-1] if errors else f"exit {done.returncode}"
    try:
        runs = json.loads(done.stdout or "")
    except ValueError:
        return None, "gh printed no JSON list"
    if not isinstance(runs, list):
        return None, "gh printed no JSON list"
    return runs, None


def runs_on(runs, sha):
    return [entry for entry in runs if isinstance(entry, dict) and entry.get("headSha", sha) == sha]


def run_line(entry):
    return session_start._run_clause(entry) + ": " + (entry.get("url") or "no URL")


def seconds(value):
    return f"{value:g}"


def wait(gh, sha, timeout, interval, clock, sleep):
    short = sha[:7]
    deadline = clock() + timeout
    while True:
        runs, reason = list_runs(gh, sha)
        if reason is not None:
            return 2, [f"CI on {short}: unknown (gh failed: {reason})"]
        mine = runs_on(runs, sha)
        lines = [run_line(entry) for entry in mine]
        if mine and all(entry.get("status") == "completed" for entry in mine):
            if all(entry.get("conclusion") == "success" for entry in mine):
                return 0, lines + [f"CI on {short}: green"]
            return 1, lines + [f"CI on {short}: red"]
        left = deadline - clock()
        if left <= 0:
            if mine:
                return 2, lines + [f"CI on {short}: still running after {seconds(timeout)} seconds"]
            return 2, [f"CI on {short}: no run after {seconds(timeout)} seconds"]
        sleep(min(interval, left))


def main(argv=None, gh=("gh",), clock=time.monotonic, sleep=time.sleep):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="ci_wait.py", description=HELP,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("commit", nargs="?", default="HEAD",
                        help="the commit whose runs to wait for (default HEAD)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, metavar="SECONDS",
                        help=f"the longest wait for the runs to finish (default {DEFAULT_TIMEOUT})")
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL, metavar="SECONDS",
                        help=f"the time between two reads of the runs (default {DEFAULT_INTERVAL})")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        if args.timeout <= 0:
            raise CiWaitError("--timeout must be above 0")
        if args.interval <= 0:
            raise CiWaitError("--interval must be above 0")
        sha = resolve(args.commit)
    except CiWaitError as error:
        print(f"ci_wait.py: {error}", flush=True)
        return 2
    code, lines = wait(gh, sha, args.timeout, args.interval, clock, sleep)
    for line in lines:
        print(line, flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
