from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

HOOKS_DIR = str(Path(__file__).resolve().parents[1] / "hooks")
if HOOKS_DIR not in sys.path:
    sys.path.insert(0, HOOKS_DIR)

import devflow_store
import session_start

HELP = """\
Prints parts of the project's profile, plan and behaviour map exactly as they
are written, line endings included, so a brief can quote them unchanged.

The profile, plans and map are read from the repo, or from the linked store in
a linked project. At least one part is required; they print in this order:
the sections in the order given, the step, its Files line, the map rows, the
skills line. Each part starts with "===== <label> =====" and the output ends
with "===== end =====".

A missing file, heading, step, Files line or map row, or an empty section, is
an error: every problem is named and no part is printed. A Project skills line
that is missing or "none" prints nothing and is not an error.

Exit 0: the parts were printed. 2: an error.
"""

PROFILE = Path(".claude") / "devflow.md"
FILES_LINE = re.compile(r"^\*\*Files:?\*\*")
PHASES = ("Locate", "Design", "Implement", "Review", "Test")


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="brief.py", description=HELP,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--section", action="append", default=[], metavar="H",
                        help="a \"## H\" section of the profile; may be repeated")
    parser.add_argument("--step", nargs=2, metavar=("PLAN", "N"),
                        help="step N of the plan file PLAN, from its heading to the next")
    parser.add_argument("--files", action="store_true",
                        help="the step's **Files:** line (needs --step)")
    parser.add_argument("--rows", metavar="ID[,ID...]", help="behaviour map rows by ID")
    parser.add_argument("--skills", choices=PHASES, metavar="PHASE",
                        help=f"the Project skills line of one phase: {', '.join(PHASES)}")
    args = parser.parse_args(argv)
    if not (args.section or args.step or args.files or args.rows or args.skills):
        parser.error("name at least one part to print")
    if args.files and not args.step:
        parser.error("--files needs --step")
    if args.step and not session_start._STEP_KEY.fullmatch(args.step[1].lower()):
        parser.error(f"{args.step[1]} is not a step number")
    return args


def read_raw(path):
    try:
        with open(path, encoding="utf-8-sig", newline="") as handle:
            return handle.read()
    except (OSError, ValueError):
        return None


def profile_section(text, title):
    lines = text.splitlines(keepends=True)
    wanted = title.strip().lower()
    for at, line in enumerate(lines):
        if line.startswith("## ") and line[3:].strip().lower() == wanted:
            break
    else:
        return None
    body = []
    fenced = False
    for line in lines[at + 1:]:
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        elif not fenced and line.startswith("## "):
            break
        body.append(line)
    while body and not body[0].strip():
        body.pop(0)
    while body and not body[-1].strip():
        body.pop()
    return "".join(body)


def step_part(text, key):
    step = session_start.step_text(text, key)
    if step is None:
        return None
    lines = text.splitlines(keepends=True)
    first = next(at for at, line in enumerate(lines) if line.rstrip("\r\n") == step.heading)
    return "".join(lines[first:first + len(step.section.split("\n"))])


def files_line(step_raw):
    return next((line for line in step_raw.splitlines(keepends=True) if FILES_LINE.match(line)), None)


def map_rows(root, ids):
    docs = Path(root) / "docs"
    lines = []
    for path in [docs / "BEHAVIOUR.md", *sorted((docs / "behaviour").glob("*.md"))]:
        lines.extend((read_raw(path) or "").splitlines(keepends=True))
    rows = []
    missing = []
    for key in ids:
        start = f"| **{key}** "
        row = next((line for line in lines if line.lstrip().startswith(start)), None)
        if row is None:
            missing.append(key)
        else:
            rows.append(row if row.endswith(("\n", "\r")) else row + "\n")
    return rows, missing


def skills_line(profile, phase):
    section = profile_section(profile, "Project skills")
    if section is None:
        return None
    start = f"- **{phase}:**"
    for line in section.splitlines(keepends=True):
        if line.startswith(start):
            value = line[len(start):].strip().rstrip(".").lower()
            return None if value == "none" else line
    return None


def assemble(root, args):
    parts = []
    errors = []
    path = Path(root) / PROFILE
    profile = None
    if args.section or args.skills:
        profile = read_raw(path)
        if profile is None:
            errors.append(f"{path} not found (run /devflow:setup)")
    if profile is not None:
        for title in args.section:
            body = profile_section(profile, title)
            if body is None:
                errors.append(f"{path} has no \"## {title}\" section")
            elif not body:
                errors.append(f"{path}: \"## {title}\" is empty")
            else:
                parts.append((title, body))
    if args.step:
        plan, key = args.step
        text = read_raw(Path(root) / plan)
        if text is None:
            errors.append(f"{plan} not found")
        else:
            step = step_part(text, key)
            if step is None:
                errors.append(f"{plan} has no \"### {key}\" step")
            else:
                parts.append((f"Step {key} ({plan})", step))
                if args.files:
                    line = files_line(step)
                    if line is None:
                        errors.append(f"step {key} has no **Files:** line")
                    else:
                        parts.append(("Files line", line))
    if args.rows:
        ids = [key.strip() for key in args.rows.split(",") if key.strip()]
        rows, missing = map_rows(root, ids)
        for key in missing:
            errors.append(f"no map row {key} in docs/BEHAVIOUR.md or docs/behaviour/")
        if rows:
            parts.append((f"Map rows {args.rows}", "".join(rows)))
    if args.skills and profile is not None:
        line = skills_line(profile, args.skills)
        if line is not None:
            parts.append((f"Project skills: {args.skills}", line))
    return parts, errors


def emit(text):
    sys.stdout.flush()
    sys.stdout.buffer.write(text.encode("utf-8", "replace"))
    sys.stdout.buffer.flush()


def refuse(errors):
    emit("".join(f"error: {error}\n" for error in errors))
    return 2


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    try:
        found = devflow_store.find(project)
    except (devflow_store.StoreError, OSError, ValueError) as error:
        return refuse([str(error)])
    if found is None:
        return refuse([f"{project / devflow_store.CONFIG} not found (run /devflow:setup)"])
    parts, errors = assemble(found.root, args)
    if errors:
        return refuse(errors)
    out = []
    for label, text in parts:
        out.append(f"===== {label} =====\n{text}")
        if not text.endswith("\n"):
            out.append("\n")
    out.append("===== end =====\n")
    emit("".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
