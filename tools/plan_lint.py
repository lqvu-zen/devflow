from __future__ import annotations

import argparse
import glob
import os
import re
import sys
from collections import Counter
from pathlib import Path

HOOKS_DIR = str(Path(__file__).resolve().parents[1] / "hooks")
TOOLS_DIR = str(Path(__file__).resolve().parent)
for folder in (HOOKS_DIR, TOOLS_DIR):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import devflow_store
import model_check
import scope_check
import session_start

HELP = """\
Lints a plan, reading it as session_start.py --next-step does. PLAN is a path
under the project (under the linked store in a local-only project) or an
absolute path, such as a draft. With N, only that step's findings print.

Finding kinds:
  duplicate number        two headings, Status rows or Who does what rows
  no step number          a "###" heading under Steps, or a row, without one
  missing row             a heading with no Status or Who does what row
  row without a heading   the reverse
  not in Order            a step the Order section does not name
Checked only on open steps:
  no **Files:** line
  Files path not found    a path the line does not call "possibly" or "new"
  no Done when
  Needs                   not a step of this plan or the plan it names, or a
                          step that is not done and comes after it in Order
  Size                    a "**Size:**" line whose first word is not small, and
                          for "small": a Gate, Parts, Quick path, Budget or
                          Interfaces line, an Escalate line, a Who does what
                          row that escalates or names neither add-feature nor
                          fix-bug, or a Files path in an area the profile's
                          Escalate names (reads .claude/devflow.md)

Each finding is one line, "lint: step N: <finding>" or "lint: plan: <finding>".
A "lint note: step N:" line, after the findings, names a Size small step whose
Escalate areas were not read because there is no .claude/devflow.md.

Exit 0: no finding (a note may print). 1: findings. 2: an error.
"""

_HEADING = re.compile(r"^###\s+(\d{1,3}[a-z]?)(?!\w)")
_ROW_KEY = re.compile(r"^\|\s*(?:\*\*)?(\d{1,3}[a-z]?)(?:\*\*)?(?!\w)")
_SEPARATOR = re.compile(r"^\|(?:\s*:?-+:?\s*\|)+$")
_NEW_OR_POSSIBLY = re.compile(r"\b(?:possibly|new)\b", re.IGNORECASE)
TABLES = (("Status", "Status"), ("Who does what", "Who does what"))
SMALL_CONFLICTS = ("Gate", "Parts", "Quick path", "Budget", "Interfaces")
NO_PROFILE_NOTE = "no .claude/devflow.md, Escalate areas not read"


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="plan_lint.py", description=HELP,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("plan", metavar="PLAN", help="the plan file")
    parser.add_argument("step", metavar="N", nargs="?", help="one step, such as 7 or 7b")
    args = parser.parse_args(argv)
    if args.step is not None and not session_start._STEP_KEY.fullmatch(args.step.lower()):
        parser.error(f"{args.step} is not a step number")
    return args


def step_keys(md):
    keys = [match.group(1) for match in map(_HEADING.match, md.splitlines()) if match]
    unkeyed = [line.strip() for line in session_start._section(md, "Steps").splitlines()
               if line.startswith("### ") and not _HEADING.match(line)]
    return keys, unkeyed


def row_keys(md, title):
    lines = [line.strip() for line in session_start._section(md, title).splitlines()]
    keys = []
    unkeyed = []
    for at, line in enumerate(lines):
        if not line.startswith("|") or _SEPARATOR.match(line):
            continue
        if at + 1 < len(lines) and _SEPARATOR.match(lines[at + 1]):
            continue
        match = _ROW_KEY.match(line)
        if match:
            keys.append(match.group(1))
        else:
            unkeyed.append(line)
    return keys, unkeyed


def files_findings(line, project, layout):
    found = []
    for item in scope_check.split_items(line):
        if _NEW_OR_POSSIBLY.search(scope_check.TICKED.sub(" ", item)):
            continue
        for path in scope_check.path_tokens(item):
            if (scope_check.PLACEHOLDER.search(path) or layout.is_managed_path(path.rstrip("/"))
                    or ("{" in path and "}" in path)):
                continue
            if any(mark in path for mark in "*?["):
                exists = bool(glob.glob(os.path.join(glob.escape(str(project)), path), recursive=True))
            else:
                exists = (Path(project) / path).exists()
            if not exists:
                found.append(f"Files path not found: {path}")
    return found


def needs_findings(view, number, plans):
    text = session_start.step_field(view.sections.get(number, ""), "Needs")
    if not text:
        return []
    own, tokens, every = session_start.needs(text)
    numbers = list(own)
    if every:
        numbers += [n for n in session_start._in_order(view.order, view.states)
                    if n != number and n not in numbers]
    found = []
    for n in numbers:
        if n not in view.states and n not in view.sections:
            found.append(f"Needs {n}: not a step of this plan")
        elif (session_start._not_done(view.states, n) and n in view.order and number in view.order
              and view.order.index(n) > view.order.index(number)):
            found.append(f"Needs {n}: comes after it in Order, so it can never be met")
    for token, n in tokens:
        plan = session_start._named_plan(token.rsplit("-", 1)[0], plans)
        if plan is None:
            found.append(f"Needs {token}: names no plan")
        elif n not in plan.states and n not in plan.sections:
            found.append(f"Needs {token}: not a step of {plan.path}")
    return found


def size_value(section):
    value = session_start.step_field(section, "Size")
    return None if not value or value.startswith("<") else value


def is_small(value):
    return value.split()[0].strip("*.,;:").lower() == "small"


def size_findings(md, key, section, who, profile_md, layout):
    value = size_value(section)
    if value is None:
        return []
    if not is_small(value):
        return [f'Size: "{value}" is not small']
    found = [f"Size small: its **{label}:** line" for label in SMALL_CONFLICTS
             if session_start.step_field(section, label) is not None]
    reason = model_check.step_escalation(session_start.step_text(md, key), profile_md or "", layout)
    if reason:
        found.append(f"Size small: {reason}")
    if who is not None and not any(skill in who for skill in ("/devflow:add-feature", "/devflow:fix-bug")):
        found.append("Size small: its Who does what row names neither /devflow:add-feature nor /devflow:fix-bug")
    return found


def lint(md, path, project, layout, archived, profile_md=""):
    view = session_start.read_plan(path, md)
    notes = []
    plans = [view, *(other for other in archived if Path(other.path).stem != Path(path).stem)]
    headings, unkeyed = step_keys(md)
    findings = [(None, f"no step number: heading \"{line}\"") for line in unkeyed]
    findings += [(key, f"duplicate number: {count} step headings")
                 for key, count in Counter(headings).items() if count > 1]
    rows = {}
    for title, _ in TABLES:
        rows[title], bare = row_keys(md, title)
        findings += [(None, f"no step number: {title} row \"{line}\"") for line in bare]
        findings += [(key, f"duplicate number: {count} {title} rows")
                     for key, count in Counter(rows[title]).items() if count > 1]
    keys = list(dict.fromkeys(headings))
    for key in keys:
        if key.isdigit():
            number = int(key)
            status, who = number in view.states, number in view.who
        else:
            step = session_start.step_text(md, key)
            status, who = step.status is not None, step.who is not None
        if not status:
            findings.append((key, "missing row: no Status row"))
        if not who:
            findings.append((key, "missing row: no Who does what row"))
    for title, _ in TABLES:
        findings += [(key, f"row without a heading: {title} row")
                     for key in dict.fromkeys(rows[title]) if key not in keys]
    for key in keys:
        if not key.isdigit():
            continue
        number = int(key)
        if number not in view.order:
            findings.append((key, "not in Order"))
        if number in view.states and not session_start.is_open(view.states[number][1]):
            continue
        section = view.sections.get(number, "")
        line = session_start.step_field(section, "Files")
        if line is None:
            findings.append((key, "no **Files:** line"))
        else:
            findings += [(key, found) for found in files_findings(line, project, layout)]
        if session_start.done_when(section) is None:
            findings.append((key, "no Done when"))
        findings += [(key, found) for found in needs_findings(view, number, plans)]
        findings += [(key, found) for found in size_findings(
            md, key, section, session_start.step_text(md, key).who, profile_md, layout)]
        value = size_value(section)
        if profile_md is None and value is not None and is_small(value):
            notes.append((key, NO_PROFILE_NOTE))
    return findings, notes


def refuse(error):
    print(f"error: {error}")
    return 2


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args(sys.argv[1:] if argv is None else argv)
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    try:
        found = devflow_store.find(project)
    except (devflow_store.StoreError, OSError, ValueError) as error:
        return refuse(error)
    if found is None:
        return refuse(f"{project / devflow_store.CONFIG} not found (run /devflow:setup)")
    layout = session_start.Layout(found.config)
    md = session_start._read(found.root / args.plan)
    if md is None or not session_start.step_order(md) or not session_start.step_states(md):
        return refuse(f"couldn't read the Order and Status of {args.plan}")
    status_md = session_start._read(found.root / layout.status_file)
    archived = session_start.archived_plans(found.root, status_md, layout)
    profile_md = session_start._read(found.root / ".claude" / "devflow.md")
    findings, notes = lint(md, args.plan, project, layout, archived, profile_md)
    if args.step is not None:
        key = args.step.lower()
        known = [*step_keys(md)[0], *(k for title, _ in TABLES for k in row_keys(md, title)[0])]
        if key not in known:
            return refuse(f"{args.plan} has no step {key}")
        findings = [finding for finding in findings if finding[0] == key]
        notes = [note for note in notes if note[0] == key]
    for key, text in findings:
        print(f"lint: {'plan' if key is None else f'step {key}'}: {text}")
    for key, text in notes:
        print(f"lint note: step {key}: {text}")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
