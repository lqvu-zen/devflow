from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HOOKS_DIR = str(Path(__file__).resolve().parents[1] / "hooks")
TOOLS_DIR = str(Path(__file__).resolve().parent)
for folder in (HOOKS_DIR, TOOLS_DIR):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import devflow_store
import session_start

RUN_SECONDS = 30
ISSUE_LIMIT = 100
ISSUE_FIELDS = "number,title,state,createdAt,closedAt,url"
RELEASE_FIELDS = "tagName,name,publishedAt"
ENTRY_CHARS = 200
PROFILE = Path(".claude") / "devflow.md"

HELP = f"""\
Prints what changed since the status file's "Last updated" time, for the
project manager's session start. It only reads.

The status file and the plans folder are the ones .claude/devflow.json names
(in the linked store in a local-only project). The time is read from the first
"Last updated YYYY-MM-DD [HH:MM] (UTC+N)" in the status file; a date with no
time means 00:00. A zone is UTC or GMT with an optional offset; with none on
that line, the "time zone UTC+N" in the profile's **Project** section is used.

The lists, each a labelled line followed by its entries:
  Commits since           git log since that time: short hash and subject
  Issues                  issues opened since that the status file doesn't
                          name, and every issue closed since, marked "(named
                          in the status file)" when it is (gh issue list, at
                          most {ISSUE_LIMIT} issues updated since)
  Latest release          the tag and date gh release view prints
  Status rows             the current plan's Status rows changed since: by the
                          git history where the plan is committed, else every
                          row whose state is not a dash. Each state is cut at
                          {ENTRY_CHARS} characters. A project in no git
                          repository has no committed plan
  Overdue Review by dates each entry of the Decision log and Parked sections
                          with a "Review by YYYY-MM-DD" earlier than today in
                          **Project**'s time zone

An empty list says "none.". A list it could not read says "unknown (<reason>)",
such as gh not installed, and the other lists still print. A gh or git call may
take {RUN_SECONDS} seconds.

Exit 0: read and printed. 2: an "error:" line, such as no status file, no
"Last updated" line or no time zone for it.
"""

_ZONE = r"(?:UTC|GMT)(?:\s*[+\-\u2212]\s*\d{1,2}(?::\d{2})?)?"
_ZONE_PARTS = re.compile(r"\s*(?:UTC|GMT)\s*(?:([+\-\u2212])\s*(\d{1,2})(?::(\d{2}))?)?\s*", re.IGNORECASE)
_PROFILE_ZONE = re.compile(r"time zone\s+(" + _ZONE + r")(?![\w:/])", re.IGNORECASE)
_LAST_UPDATED = re.compile(
    r"Last updated (\d{4}-\d{2}-\d{2})(?:[ T](\d{1,2}):(\d{2}))?(?:\s*\(([^)]*)\))?")
_REVIEW_BY = re.compile(r"Review by (\d{4}-\d{2}-\d{2})")


class StatusSinceError(Exception):
    pass


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="status_since.py", description=HELP,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    return parser.parse_args(argv)


def parse_zone(text):
    match = _ZONE_PARTS.fullmatch(text or "")
    if not match:
        return None
    sign, hours, minutes = match.groups()
    offset = datetime.timedelta(hours=int(hours or 0), minutes=int(minutes or 0))
    if int(hours or 0) > 14 or int(minutes or 0) > 59:
        return None
    return datetime.timezone(-offset if sign in ("-", "\u2212") else offset)


def profile_zone(profile_md):
    match = _PROFILE_ZONE.search(session_start._section(profile_md, "Project"))
    return parse_zone(match.group(1)) if match else None


def zone_name(zone):
    minutes = int(zone.utcoffset(None).total_seconds() // 60)
    if not minutes:
        return "UTC"
    hours, rest = divmod(abs(minutes), 60)
    return f"UTC{'-' if minutes < 0 else '+'}{hours}" + (f":{rest:02d}" if rest else "")


def stamp(moment, zone):
    return f"{moment.astimezone(zone):%Y-%m-%d %H:%M} ({zone_name(zone)})"


def last_updated(status_md, fallback):
    match = _LAST_UPDATED.search(status_md)
    if not match:
        raise StatusSinceError('has no "Last updated" line')
    date, hour, minute, inside = match.groups()
    zone = parse_zone(inside) or fallback
    if zone is None:
        raise StatusSinceError('names no time zone on its "Last updated" line, '
                               "and neither does **Project**")
    try:
        day = datetime.date.fromisoformat(date)
        clock = datetime.time(int(hour or 0), int(minute or 0))
    except ValueError:
        raise StatusSinceError(f'has no valid time on its "Last updated" line: {match.group(0)}')
    return datetime.datetime.combine(day, clock, zone)


def run(command, project, name):
    try:
        done = subprocess.run(command, cwd=project, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL, timeout=RUN_SECONDS)
    except FileNotFoundError:
        return None, f"{name} is not installed or not on PATH"
    except subprocess.TimeoutExpired:
        return None, f"{name} timed out after {RUN_SECONDS} seconds"
    except OSError as error:
        return None, f"{name} cannot start: {error}"
    if done.returncode != 0:
        errors = [line.strip() for line in (done.stderr or "").splitlines() if line.strip()]
        return None, errors[-1] if errors else f"exit {done.returncode}"
    return done.stdout or "", None


def run_git(project, *args):
    return run(["git", *args], project, "git")


def run_gh(gh, project, args):
    out, reason = run([*gh, *args], project, "gh")
    if reason is not None:
        return None, reason
    try:
        return json.loads(out), None
    except ValueError:
        return None, "gh printed no JSON"


def listing(title, items, reason=None):
    if reason is not None:
        return [f"{title}: unknown ({reason})"]
    if not items:
        return [f"{title}: none."]
    return [f"{title} ({len(items)}):", *(f"  {item}" for item in items)]


def commits_since(project, since):
    out, reason = run_git(project, "log", f"--since={since.isoformat()}", "--format=%h %s")
    if reason is not None:
        return None, reason
    return out.splitlines(), None


def parse_time(text):
    if not isinstance(text, str):
        return None
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def named_in(status_md, number):
    if re.search(rf"(?:#|/issues/){number}(?!\d)", status_md):
        return True
    table = section_starting(status_md, "Open GitHub issues")
    return re.search(rf"^\s*\|\s*#?{number}\s*\|", table, re.MULTILINE) is not None


def issues_since(gh, project, since, status_md):
    data, reason = run_gh(gh, project, ["issue", "list", "--state", "all",
                                        "--search", f"updated:>={since.isoformat()}",
                                        "--limit", str(ISSUE_LIMIT), "--json", ISSUE_FIELDS])
    if reason is None and not isinstance(data, list):
        reason = "gh printed no JSON"
    if reason is not None:
        return None, reason
    found = []
    for issue in data:
        if not isinstance(issue, dict):
            continue
        number = issue.get("number")
        opened = parse_time(issue.get("createdAt"))
        closed = parse_time(issue.get("closedAt"))
        named = named_in(status_md, number)
        if closed is not None and closed >= since:
            verb, moment = "closed", closed
        elif opened is not None and opened >= since and not named:
            verb, moment = "opened", opened
        else:
            continue
        mark = " (named in the status file)" if named else ""
        found.append(f"#{number} {verb} {stamp(moment, since.tzinfo)}: {issue.get('title')}{mark}")
    return found, None


def latest_release(gh, project, zone):
    data, reason = run_gh(gh, project, ["release", "view", "--json", RELEASE_FIELDS])
    if reason is not None and "release not found" in reason:
        return "Latest release: none."
    if reason is None and not isinstance(data, dict):
        reason = "gh printed no JSON"
    if reason is not None:
        return f"Latest release: unknown ({reason})"
    published = parse_time(data.get("publishedAt"))
    when = "not published" if published is None else (
        f"published {published.astimezone(zone):%Y-%m-%d} ({zone_name(zone)})")
    return f"Latest release: {data.get('tagName')}, {when}"


def tracked(project, plan):
    folder = project.resolve()
    if not any((above / ".git").exists() for above in (folder, *folder.parents)):
        return False, None
    out, reason = run_git(project, "ls-files", "--", plan)
    return bool(out and out.strip()), reason


def plan_rows(project, found, layout, status_md, since):
    plan = session_start.current_plan(status_md, layout)
    if plan is None:
        return ["Status rows: no current plan (the status file names none)."]
    title = f"Status rows of {plan} changed since"
    md = session_start._read(found.root / plan)
    if md is None:
        return listing(title, None, f"cannot read {plan}")
    states = session_start.step_states(md)
    committed, reason = tracked(project, plan) if found.store is None else (False, None)
    if reason is not None:
        return listing(title, None, reason)
    if not committed:
        rows = [number for number, (_, state) in states.items() if session_start.has_note(state)]
        title += " (not in git: every row not `\u2014`)"
    else:
        title += " (by git history)"
        sha, reason = run_git(project, "log", "-1", "--format=%H", f"--before={since.isoformat()}", "--", plan)
        before = {}
        if reason is None and sha.strip():
            old, reason = run_git(project, "show", f"{sha.strip()}:./{plan}")
            if reason is None:
                before = session_start.step_states(old)
        if reason is not None:
            return listing(title, None, reason)
        rows = [number for number, (_, state) in states.items()
                if number not in before or before[number][1] != state]
    return listing(title, [f"{number} {states[number][0]}: {states[number][1][:ENTRY_CHARS]}" for number in rows])


def section_starting(markdown, prefix):
    for line in markdown.splitlines():
        if line.startswith("## ") and line[3:].strip().lower().startswith(prefix.lower()):
            return session_start._section(markdown, line[3:].strip())
    return ""


def entries(section):
    found = []
    current = None
    for line in section.splitlines():
        if line.startswith("- "):
            current = [line.strip()]
            found.append(current)
        elif current is not None and line[:1] in (" ", "\t"):
            current.append(line.strip())
        elif line.strip():
            current = None
    return [" ".join(part for part in entry if part) for entry in found]


def overdue_reviews(status_md, today):
    found = []
    sections = (("Decision log", session_start._section(status_md, "Decision log")),
                ("Parked", section_starting(status_md, "Parked")))
    for name, section in sections:
        for entry in entries(section):
            for text in _REVIEW_BY.findall(entry):
                try:
                    due = datetime.date.fromisoformat(text)
                except ValueError:
                    continue
                if due < today:
                    found.append((due, name, entry[:ENTRY_CHARS]))
    return found


def overdue_lines(status_md, zone, now):
    title = "Overdue Review by dates"
    if zone is None:
        return listing(title, None, "no time zone in **Project**")
    today = now().astimezone(zone).date()
    return listing(f"{title} (today {today}, {zone_name(zone)})",
                   [f"{due}, {name}: {entry}" for due, name, entry in overdue_reviews(status_md, today)])


def refuse(error):
    print(f"error: {error}")
    return 2


def main(argv=None, gh=("gh",), now=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parse_args(sys.argv[1:] if argv is None else argv)
    if now is None:
        def now():
            return datetime.datetime.now(datetime.timezone.utc)
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    try:
        found = devflow_store.find(project)
    except (devflow_store.StoreError, OSError, ValueError) as error:
        return refuse(error)
    if found is None:
        return refuse(f"{project / devflow_store.CONFIG} not found (run /devflow:setup)")
    layout = session_start.Layout(found.config)
    status_md = session_start._read(found.root / layout.status_file)
    if status_md is None:
        return refuse(f"couldn't read the status file {found.root / layout.status_file}")
    zone = profile_zone(session_start._read(found.root / PROFILE) or "")
    try:
        since = last_updated(status_md, zone)
    except StatusSinceError as error:
        return refuse(f"{layout.status_file} {error}")
    print(f"Last updated: {stamp(since, since.tzinfo)}", flush=True)
    commits, reason = commits_since(project, since)
    lines = listing("Commits since", commits, reason)
    issues, reason = issues_since(gh, project, since, status_md)
    lines += listing("Issues opened since that the status file doesn't name, and issues closed since",
                     issues, reason)
    lines.append(latest_release(gh, project, since.tzinfo))
    lines += plan_rows(project, found, layout, status_md, since)
    lines += overdue_lines(status_md, zone, now)
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
