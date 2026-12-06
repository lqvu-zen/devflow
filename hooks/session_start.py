from __future__ import annotations

import datetime
import fnmatch
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple, Optional, Sequence

HOOKS_DIR = os.path.dirname(os.path.abspath(__file__))
if HOOKS_DIR not in sys.path:
    sys.path.insert(0, HOOKS_DIR)

import devflow_store

Runner = Callable[[list], Optional[str]]

MAX_CHANGES = 15
DEADLINE_SECONDS = 15.0
STDIN_SECONDS = 1.0
OUTPUT_OPTION = "CLAUDE_PLUGIN_OPTION_SESSION_START_OUTPUT"
OUTPUT_MODES = ("full", "short", "off")
PLACEHOLDER = "${user_config."


def output_mode(environ: Mapping[str, str]) -> tuple[str, str | None]:
    value = (environ.get(OUTPUT_OPTION) or "").strip()
    if not value or value.startswith(PLACEHOLDER):
        return "full", None
    mode = value.lower()
    if mode in OUTPUT_MODES:
        return mode, None
    return "full", (f'Settings: session_start_output is "{value}", not full, short or off; '
                    "this is the full summary. Change it in /config.")


class Layout:
    def __init__(self, config: Mapping[str, Any] | None = None) -> None:
        config = config or {}
        status = config.get("status_file")
        plans = config.get("plans_dir")
        name = config.get("name")
        self.status_file = (status if isinstance(status, str) and status else "docs/STATUS.md")
        self.plans_dir = (plans if isinstance(plans, str) and plans else "docs/plans")
        self.status_file = self.status_file.replace("\\", "/").strip("/")
        self.plans_dir = self.plans_dir.replace("\\", "/").strip("/")
        self.archive_dir = "docs/archive"
        self.name = name if isinstance(name, str) and name else "devflow"
        self.plan_pattern = re.compile(re.escape(self.plans_dir) + r"/[\w.\-]+\.md")
        self.models = config.get("models")
        self.has_board = "models" in config

    def is_managed_path(self, path: str) -> bool:
        form = path.replace("\\", "/")
        return (form == self.status_file or form.startswith(self.plans_dir + "/")
                or form == self.plans_dir)


DEFAULT_LAYOUT = Layout()


def run(argv: list, timeout: float = 5, cwd: str | None = None) -> str | None:
    try:
        result = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL, encoding="utf-8",
                                errors="replace", timeout=timeout, cwd=cwd)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.rstrip()


def runner_until(deadline: float, cwd: str | None = None,
                 clock: Callable[[], float] = time.monotonic) -> Runner:
    def bounded(argv: list) -> str | None:
        left = deadline - clock()
        if left <= 0:
            return None
        return run(argv, timeout=min(5.0, left), cwd=cwd)
    return bounded


def upstream_state(run: Runner) -> tuple[str, str, int, int, str]:
    branch = (run(["git", "rev-parse", "--abbrev-ref", "HEAD"]) or "").strip()
    head = (run(["git", "rev-parse", "HEAD"]) or "").strip()
    upstream = (run(["git", "rev-parse", "--abbrev-ref", "@{u}"]) or "").strip()
    behind = ahead = 0
    if upstream:
        counts = (run(["git", "rev-list", "--left-right", "--count", "@{u}...HEAD"]) or "").split()
        if len(counts) == 2 and all(c.isdigit() for c in counts):
            behind, ahead = int(counts[0]), int(counts[1])
    return branch, upstream, ahead, behind, head


def branch_line(state: tuple[str, str, int, int, str]) -> str:
    branch, upstream, ahead, behind, _head = state
    if not branch:
        return "Branch: unknown (git unavailable)"
    if not upstream:
        return f"Branch: {branch} (no upstream)"
    if ahead and behind:
        where = f"{ahead} ahead, {behind} behind {upstream}"
    elif ahead:
        where = f"{ahead} ahead of {upstream}"
    elif behind:
        where = f"{behind} behind {upstream}"
    else:
        where = f"up to date with {upstream}"
    return f"Branch: {branch} ({where})"


def _path_of(status_line: str) -> str:
    path = status_line[3:].strip()
    if " -> " in path:
        path = path.split(" -> ", 1)[1]
    return path.strip('"')


def change_lines(run: Runner, layout: Layout = DEFAULT_LAYOUT, local: bool = False,
                 compact: bool = False) -> list[str]:
    out = run(["git", "status", "--short"])
    if out is None:
        return ["Uncommitted: unknown (git status failed)"]
    lines = [line for line in out.splitlines() if line.strip()]
    if compact:
        result = ["Uncommitted: none." if not lines else
                  f"Uncommitted: {len(lines)} {'file' if len(lines) == 1 else 'files'} (git status lists them)."]
    elif not lines:
        result = ["Uncommitted: none."]
    else:
        result = [f"Uncommitted ({len(lines)}):"]
        result += [f"  {line}" for line in lines[:MAX_CHANGES]]
        if len(lines) > MAX_CHANGES:
            result.append(f"  … and {len(lines) - MAX_CHANGES} more")
    if local:
        return result
    managed = [_path_of(line) for line in lines if layout.is_managed_path(_path_of(line))]
    if managed:
        result.append(f"Status and plan edits waiting: {', '.join(managed)}. Commit them with "
                      "your next change; never revert them.")
    elif not compact:
        result.append("Status and plan edits waiting: none. (When listed: commit them with your next "
                      "change; never revert them.)")
    return result


def _describe(runs: list) -> str:
    if not runs:
        return "no run"
    latest = runs[0]
    if latest.get("status") == "completed":
        return f"CI {latest.get('conclusion') or 'finished'}"
    return f"CI {latest.get('status') or 'unknown'}"


def _runs_for(run: Runner, sha: str, limit: int = 1) -> list | None:
    out = run(["gh", "run", "list", "--commit", sha, "--limit", str(limit),
               "--json", "status,conclusion,workflowName,headSha,databaseId"])
    if out is None:
        return None
    try:
        runs = json.loads(out or "[]")
    except ValueError:
        return None
    return runs if isinstance(runs, list) else None


def ci_line(run: Runner, head: str, upstream: str, ahead: int) -> str:
    if not head:
        return "CI: unknown (no HEAD)"
    runs = _runs_for(run, head)
    if runs is None:
        return "CI: unknown (gh unavailable)"
    short = head[:7]
    if runs:
        return f"CI on HEAD {short}: {_describe(runs)}."
    if ahead and upstream:
        upstream_sha = (run(["git", "rev-parse", upstream]) or "").strip()
        upstream_runs = _runs_for(run, upstream_sha) if upstream_sha else None
        if upstream_runs is None:
            return f"CI on HEAD {short}: no run (not pushed). {upstream}: CI unknown."
        return (f"CI on HEAD {short}: no run (not pushed). "
                f"{upstream} {upstream_sha[:7]}: {_describe(upstream_runs)}.")
    return f"CI on HEAD {short}: no run yet."


def now_line(now: datetime.datetime) -> str:
    return "Now: " + now.strftime("%Y-%m-%d %H:%M %z")


def head_line(state: tuple[str, str, int, int, str]) -> str:
    branch, _upstream, _ahead, _behind, head = state
    if not head:
        return "HEAD: unknown (git failed)"
    return f"HEAD: {head} ({branch})"


def _run_clause(entry: dict) -> str:
    name = entry.get("workflowName") or "run"
    outcome = (entry.get("conclusion") or "finished") if entry.get("status") == "completed" \
        else (entry.get("status") or "unknown")
    clause = f"{name} {outcome}"
    if entry.get("databaseId") is not None:
        clause += f" (run {entry['databaseId']})"
    return clause


def ci_fact_line(run: Runner, head: str, upstream: str, ahead: int) -> str:
    if not head:
        return "CI on HEAD: unknown (no HEAD)"
    short = head[:7]
    runs = _runs_for(run, head, limit=10)
    if runs is None:
        return f"CI on HEAD {short}: unknown (gh failed or is not installed)."
    mine = [entry for entry in runs
            if isinstance(entry, dict) and entry.get("headSha", head) == head]
    if not mine:
        return f"CI on HEAD {short}: no run{' (not pushed)' if ahead else ''}."
    return f"CI on HEAD {short}: " + "; ".join(_run_clause(entry) for entry in mine) + "."


def ignored_line(run: Runner, plan: str, head: str, store: Path | None) -> str:
    if store is not None:
        return "Plan gitignored: yes (in the store, outside the repo)"
    if not head:
        return "Plan gitignored: unknown (git failed)"
    ignored = run(["git", "check-ignore", "-q", "--", plan]) is not None
    return "Plan gitignored: " + ("yes" if ignored else "no")


def current_plan(status_md: str, layout: Layout = DEFAULT_LAYOUT) -> str | None:
    for line in status_md.splitlines():
        if line.lstrip().startswith("|") and "in progress" in line.lower():
            match = layout.plan_pattern.search(line)
            if match:
                return match.group(0)
    match = layout.plan_pattern.search(status_md)
    return match.group(0) if match else None


def _section(markdown: str, title: str) -> str:
    lines = markdown.splitlines()
    out: list[str] = []
    inside = False
    for line in lines:
        if line.startswith("## "):
            if inside:
                break
            inside = line[3:].strip().lower() == title.lower()
            continue
        if inside:
            out.append(line)
    return "\n".join(out)


_NUMBER = re.compile(r"(?<![\w\-/.])(\d{1,3})(?![\w\-/]|\.\w)")


def _order_text(line: str) -> str:
    text = re.sub(r"`[^`]*`", " ", line)
    text = re.sub(r"^\s*(?:\d+\.|[-*])\s+", " ", text)
    text = re.sub(r"\*\*(\s*\d{1,3}\s*)\*\*", r" \1 ", text)
    text = re.sub(r"\*\*.*?\*\*", " ", text)
    previous = None
    while previous != text:
        previous = text
        text = re.sub(r"\([^()]*\)", " ", text)
    return text


def step_order(plan_md: str) -> list[int]:
    order: list[int] = []
    for line in _section(plan_md, "Order").splitlines():
        text = _order_text(line)
        for match in _NUMBER.finditer(text):
            number = int(match.group(1))
            if number not in order:
                order.append(number)
    return order


_STATUS_ROW = re.compile(r"^\|\s*(\d+)\s+([^|]*?)\s*\|\s*([^|]*?)\s*\|")


def step_states(plan_md: str) -> dict[int, tuple[str, str]]:
    states: dict[int, tuple[str, str]] = {}
    for line in _section(plan_md, "Status").splitlines():
        match = _STATUS_ROW.match(line.strip())
        if match:
            states[int(match.group(1))] = (match.group(2), match.group(3))
    return states


def is_open(state: str) -> bool:
    lowered = state.strip().lower()
    return not (lowered.startswith("done") or lowered.startswith("✅")
                or lowered.startswith("not needed"))


def _in_order(order: list[int], states: dict[int, tuple[str, str]]) -> list[int]:
    known = [n for n in order if n in states]
    return known + [n for n in states if n not in known]


def is_claimed(state: str) -> bool:
    lowered = state.strip().lower()
    return lowered.startswith("started") or lowered.startswith("in progress")


def has_note(state: str) -> bool:
    return state.strip() not in ("", "—", "–", "-")


def next_open(order: list[int], states: dict[int, tuple[str, str]]) -> int | None:
    for number in _in_order(order, states):
        state = states[number][1]
        if is_open(state) and not is_claimed(state):
            return number
    return None


def started(order: list[int], states: dict[int, tuple[str, str]]) -> list[int]:
    return [n for n in _in_order(order, states) if is_claimed(states[n][1])]


def next_plan(status_md: str, current: str | None, layout: Layout = DEFAULT_LAYOUT) -> str | None:
    for line in status_md.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        for match in layout.plan_pattern.finditer(line):
            if match.group(0) != current:
                return match.group(0)
    return None


_STEP_HEADING = re.compile(r"^###\s+(\d{1,3})\b")


def step_sections(plan_md: str) -> dict[int, str]:
    sections: dict[int, list[str]] = {}
    number = None
    for line in plan_md.splitlines():
        heading = _STEP_HEADING.match(line)
        if heading:
            number = int(heading.group(1))
            sections[number] = []
            continue
        if line.startswith("## ") or line.startswith("### "):
            number = None
            continue
        if number is not None:
            sections[number].append(line)
    return {n: "\n".join(body) for n, body in sections.items()}


def step_field(section: str, label: str) -> str | None:
    pattern = re.compile(r"^\*\*" + re.escape(label) + r":?\*\*:?\s*(.*)$")
    for line in section.splitlines():
        match = pattern.match(line.strip())
        if match:
            return match.group(1).strip()
    return None


_WHO_ROW = re.compile(r"^\|\s*(\d+)\s+[^|]*?\s*\|\s*([^|]*?)\s*\|\s*([^|]*?)\s*\|")


def who_rows(plan_md: str) -> dict[int, tuple[str, str]]:
    rows: dict[int, tuple[str, str]] = {}
    for line in _section(plan_md, "Who does what").splitlines():
        match = _WHO_ROW.match(line.strip())
        if match:
            rows[int(match.group(1))] = (match.group(2), match.group(3))
    return rows


STEP_FLAG = "--step"
_STEP_KEY = re.compile(r"\d{1,3}[a-z]?")


def _key_pattern(key: str) -> re.Pattern:
    return re.compile(r"(?<![\w\-/.])" + re.escape(key) + r"(?![\w\-/]|\.\w)")


class StepText(NamedTuple):
    key: str
    heading: str
    section: str
    status: Optional[str]
    who: Optional[str]
    order: tuple[str, ...]
    tried: Optional[str]


def _sentences(line: str) -> list[str]:
    text = re.sub(r"^\s*(?:\d+\.|[-*])\s+", "", line)
    found: list[str] = []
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
        elif char in ".!?" and depth == 0 and (index + 1 == len(text) or text[index + 1].isspace()):
            found.append(text[start:index + 1].strip())
            start = index + 1
    found.append(text[start:].strip())
    return [sentence for sentence in found if sentence]


def order_sentences(plan_md: str, key: str) -> tuple[str, ...]:
    pattern = _key_pattern(key.lower())
    kept: list[str] = []
    for line in _section(plan_md, "Order").splitlines():
        for sentence in _sentences(line):
            if pattern.search(_order_text(sentence)):
                kept.append(sentence)
    return tuple(kept)


def _row(plan_md: str, title: str, key: str) -> str | None:
    pattern = re.compile(r"^\|\s*(?:\*\*)?" + re.escape(key) + r"(?:\*\*)?(?!\w)")
    for line in _section(plan_md, title).splitlines():
        if pattern.match(line.strip()):
            return line
    return None


def step_text(plan_md: str, key: str) -> StepText | None:
    key = key.lower()
    heading = re.compile(r"^###\s+" + re.escape(key) + r"(?!\w)")
    lines = plan_md.splitlines()
    first = next((i for i, line in enumerate(lines) if heading.match(line)), None)
    if first is None:
        return None
    body = [lines[first]]
    for line in lines[first + 1:]:
        if line.startswith("## ") or line.startswith("### "):
            break
        body.append(line)
    while len(body) > 1 and not body[-1].strip():
        body.pop()
    tried = next((line for line in body[1:] if re.match(r"^\s*\*\*Tried:?\*\*", line)), None)
    return StepText(key, lines[first], "\n".join(body), _row(plan_md, "Status", key),
                    _row(plan_md, "Who does what", key), order_sentences(plan_md, key), tried)


_SKILL = re.compile(r"/(devflow(?:-\w+)?):([\w-]+)")
RUN_SKILLS = ("fix-bug", "add-feature")
MOVED = {("devflow", "release"): "/devflow-release:release",
         ("devflow", "review-ui"): "/devflow-ui:review-ui"}


_LOCAL_SKILL = re.compile(r"`/([\w-]+)`")
PROJECT_SKILLS_DIR = Path(".claude") / "skills"


def project_skills(project: Path) -> frozenset[str]:
    folder = Path(project) / PROJECT_SKILLS_DIR
    try:
        names = {entry.name for entry in folder.iterdir() if (entry / "SKILL.md").is_file()}
    except OSError:
        return frozenset()
    return frozenset(name for name in names if name not in RUN_SKILLS)


def runner(who: str, how: str, local: frozenset[str] = frozenset()) -> tuple[str | None, str | None]:
    both = f"{who} {how}".lower()
    if "by hand" in how.lower():
        return None, "is done by hand"
    if "manage-project" in both or "project manager" in both:
        return None, "is the project manager's"
    if "coding session" in who.lower():
        named = [name for name in _LOCAL_SKILL.findall(how) if name in local]
        if named:
            return named[0], None
    skills = _SKILL.findall(how)
    runnable = [skill for plugin, skill in skills if plugin == "devflow" and skill in RUN_SKILLS]
    if runnable and "coding session" in who.lower():
        return runnable[0], None
    others = [(plugin, skill) for plugin, skill in skills if plugin != "devflow" or skill not in RUN_SKILLS]
    if others:
        plugin, skill = others[0]
        if (plugin, skill) in MOVED:
            return None, f"moved to {MOVED[(plugin, skill)]}"
        return None, f"runs with /{plugin}:{skill}"
    return None, f"waits on {who.strip() or 'someone'}"


_OTHER_STEP = re.compile(r"\b[A-Za-z][\w.]*-(\d{1,3})\b")


def needs(text: str) -> tuple[list[int], list[tuple[str, int]], bool]:
    text = re.sub(r"`([A-Za-z][\w.]*-\d{1,3})`", r" \1 ", text)
    text = re.sub(r"`[^`]*`", " ", text)
    previous = None
    while previous != text:
        previous = text
        text = re.sub(r"\([^()]*\)", " ", text)
    text = re.split(r"\.(?:\s|$)", text.strip(), maxsplit=1)[0]
    other = [(match.group(0), int(match.group(1))) for match in _OTHER_STEP.finditer(text)]
    rest = _OTHER_STEP.sub(" ", text)
    own: list[int] = []
    for match in _NUMBER.finditer(rest):
        number = int(match.group(1))
        if number not in own:
            own.append(number)
    return own, other, bool(re.search(r"\bevery\b", rest, re.IGNORECASE))


BEHAVIOUR_MAP = "docs/BEHAVIOUR.md"
BEHAVIOUR_AREAS = "docs/behaviour"
CHANGELOG = "CHANGELOG.md"


def _is_map_path(path: str) -> bool:
    path = path.rstrip("/")
    return path in (BEHAVIOUR_MAP, BEHAVIOUR_AREAS) or path.startswith(BEHAVIOUR_AREAS + "/")


def step_files(text: str, layout: Layout = DEFAULT_LAYOUT) -> list[str]:
    files: list[str] = []
    for raw in re.findall(r"`([^`]*)`", text):
        path = raw.strip().replace("\\", "/")
        while path.startswith("./"):
            path = path[2:]
        if not path or path == CHANGELOG or _is_map_path(path) or layout.is_managed_path(path.rstrip("/")):
            continue
        if path not in files:
            files.append(path)
    return files


def _covers(a: str, b: str) -> bool:
    return a == b or (a.endswith("/") and b.startswith(a)) or fnmatch.fnmatchcase(b, a)


def overlaps(a: list[str], b: list[str]) -> bool:
    return any(_covers(x, y) or _covers(y, x) for x in a for y in b)


class PlanView(NamedTuple):
    path: str
    md: str
    order: list[int]
    states: dict[int, tuple[str, str]]
    sections: dict[int, str]
    who: dict[int, tuple[str, str]]
    former: tuple[str, ...] = ()


def read_plan(path: str, md: str, former: tuple[str, ...] = ()) -> PlanView:
    return PlanView(path, md, step_order(md), step_states(md), step_sections(md), who_rows(md), former)


def _readable(path: str | None, md: str | None) -> PlanView | None:
    if not path or md is None:
        return None
    view = read_plan(path, md)
    return view if view.order and view.states else None


_CLEARED = re.compile(r"(?:^|[.;!?]\s+)(?:\*\*\s*)?cleared\s+\d{4}-\d{2}-\d{2}", re.IGNORECASE)
_IN_STEP = re.compile(r"(?<!not )\bat the design stop\b|(?<!not )\bbefore (?:the )?implementation\b", re.IGNORECASE)


def _open_gate(view: PlanView, number: int) -> str | None:
    gate = step_field(view.sections.get(number, ""), "Gate")
    if gate is None or _CLEARED.search(gate) or _IN_STEP.search(gate):
        return None
    return gate


def _held_gate(view: PlanView, number: int) -> str | None:
    gate = step_field(view.sections.get(number, ""), "Gate")
    if gate is None or _CLEARED.search(gate) or not _IN_STEP.search(gate):
        return None
    row = view.states.get(number, ("", ""))[1].strip().lower()
    if row.startswith("stopped") and "retake it" not in row:
        return gate
    return None


_AMOUNT = re.compile(r"\$\s?\d+(?:[.,]\d+)?")
_APPROVED = re.compile(r"(?:^|[.;!?]\s+)(?:\*\*\s*)?approved\s+\d{4}-\d{2}-\d{2}", re.IGNORECASE)


def budget_approved(section: str) -> bool:
    budget = step_field(section, "Budget")
    if budget is None:
        return True
    return bool(_AMOUNT.search(budget) and _APPROVED.search(budget))


def _not_done(states: dict[int, tuple[str, str]], number: int) -> bool:
    return number not in states or is_open(states[number][1])


_WAS = re.compile(r"\bwas\s+`(?:[^`/]*/)*([\w.\-]+)\.md`")
_VERSION_PREFIX = re.compile(r"v\d")


def former_names(status_md: str, layout: Layout = DEFAULT_LAYOUT) -> dict[str, tuple[str, ...]]:
    paths = re.compile(r"(?:" + re.escape(layout.plans_dir) + "|" + re.escape(layout.archive_dir)
                       + r")/[\w.\-]+\.md")
    found: dict[str, tuple[str, ...]] = {}
    for line in status_md.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        named = {match.group(0) for match in paths.finditer(line)}
        if len(named) != 1:
            continue
        stems = tuple(match.group(1) for match in _WAS.finditer(line))
        if stems:
            path = named.pop()
            found[path] = found.get(path, ()) + tuple(s for s in stems if s not in found.get(path, ()))
    return found


def _wanted(prefix: str) -> set[str]:
    wanted = {"release-" + prefix}
    if _VERSION_PREFIX.match(prefix):
        wanted.add("release-" + prefix[1:])
    return wanted


def _named_plan(prefix: str, plans: Sequence[PlanView]) -> PlanView | None:
    unique = {view.path: view for view in plans}
    wanted = _wanted(prefix)
    named = [view for view in unique.values() if {Path(view.path).stem, *view.former} & wanted]
    return named[0] if len(named) == 1 else None


def _missing(view: PlanView, number: int, plans: Sequence[PlanView], text: str) -> list[str]:
    own, tokens, every = needs(text)
    numbers = list(own)
    if every:
        numbers += [n for n in _in_order(view.order, view.states) if n != number and n not in numbers]
    missing = [str(n) for n in numbers if _not_done(view.states, n)]
    for token, n in tokens:
        plan = _named_plan(token.rsplit("-", 1)[0], plans)
        if plan is None or _not_done(plan.states, n):
            missing.append(token)
    return missing


InProgress = list[tuple[str, Optional[list[str]]]]


def blockers(view: PlanView, number: int, other: PlanView | None,
             in_progress: InProgress | None = None, layout: Layout = DEFAULT_LAYOUT,
             archived: Sequence[PlanView] = (), local: frozenset[str] = frozenset()) -> list[str]:
    reasons: list[str] = []
    section = view.sections.get(number, "")
    if is_claimed(view.states.get(number, ("", ""))[1]):
        reasons.append("is claimed by another tab")
    if _held_gate(view, number) is not None:
        reasons.append("is stopped at its design Gate")
    elif _open_gate(view, number) is not None:
        reasons.append("is at an uncleared Gate")
    if not budget_approved(section):
        reasons.append("has no approved Budget")
    row = view.who.get(number)
    reason = runner(*row, local)[1] if row else "has no Who does what row"
    if reason:
        reasons.append(reason)
    text = step_field(section, "Needs")
    if text:
        plans = [plan for plan in (view, other, *archived) if plan is not None]
        missing = _missing(view, number, plans, text)
        if missing:
            reasons.append("needs " + ", ".join(missing))
    if in_progress is not None:
        line = step_field(section, "Files")
        if line is None:
            reasons.append("has no Files line")
        else:
            mine = step_files(line, layout)
            for label, files in in_progress:
                if files is None or overlaps(mine, files):
                    reasons.append(f"overlaps {label} in progress")
                    break
    return reasons


def _in_progress(own: PlanView, other: PlanView, layout: Layout) -> InProgress:
    found: InProgress = []
    for view, suffix in ((own, f" of {own.path}"), (other, "")):
        for number in started(view.order, view.states):
            line = step_field(view.sections.get(number, ""), "Files")
            found.append((f"step {number}{suffix}", None if line is None else step_files(line, layout)))
    return found


class Choice(NamedTuple):
    plan: str
    number: int | None
    title: str
    note: str
    run: str | None
    stop: str | None
    next_action: str | None
    gate: str | None
    why: list[str] | None
    skipped: list[str]
    fallback: bool


GATE_ACTION = "the maintainer does what the Gate line says, then runs /devflow:next-step again"
DESIGN_ACTION = ("the maintainer answers the design the step's Tried line names: /devflow:manage-project "
                 "appends `Cleared YYYY-MM-DD HH:MM: <answer>.` to the Gate, or sets the row back to — to have "
                 "it designed again; then run /devflow:next-step again")
IN_PROGRESS_ACTION = "the steps in progress land first"
BUDGET_ACTION = ("the maintainer approves the Budget: /devflow:manage-project appends `; approved "
                 "YYYY-MM-DD HH:MM by the maintainer` to the step's Budget line, then run /devflow:next-step again")


def next_action(reason: str) -> str:
    if reason.startswith("is at an uncleared Gate"):
        return GATE_ACTION
    if reason.startswith("is stopped at its design Gate"):
        return DESIGN_ACTION
    if reason.startswith("has no approved Budget"):
        return BUDGET_ACTION
    if reason.startswith("is done by hand"):
        return "the maintainer does it by hand, as the plan says"
    if reason.startswith("is the project manager's") or reason.startswith("has no Who does what row"):
        return "run /devflow:manage-project"
    if reason.startswith("runs with "):
        return f"the maintainer runs {reason[len('runs with '):]} when ready"
    if reason.startswith("moved to "):
        return f"the maintainer runs {reason[len('moved to '):]} when ready"
    if reason.startswith("waits on "):
        return f"it {reason}"
    if reason.startswith("needs "):
        return "the steps it needs land first"
    return IN_PROGRESS_ACTION


def _take(view: PlanView, number: int, why: list[str] | None = None,
          skipped: list[str] | None = None, fallback: bool = False,
          local: frozenset[str] = frozenset()) -> Choice:
    title, state = view.states[number]
    skill = runner(*view.who[number], local)[0]
    return Choice(view.path, number, title, state.strip() if has_note(state) else "", skill,
                  None, None, None, why, skipped or [], fallback)


def _stop(view: PlanView, number: int | None, stop: str, action: str,
          why: list[str] | None = None, skipped: list[str] | None = None) -> Choice:
    title = note = ""
    gate = None
    if number is not None:
        title, state = view.states[number]
        note = state.strip() if has_note(state) else ""
        gate = _open_gate(view, number) or _held_gate(view, number)
    return Choice(view.path, number, title, note, None, stop, action, gate, why, skipped or [], False)


def _why_text(why: list[str] | None) -> str:
    return "; ".join(why or []) or "every open step is in progress"


def choose_step(current: PlanView, nxt: PlanView | None, layout: Layout = DEFAULT_LAYOUT,
                archived: Sequence[PlanView] = (), local: frozenset[str] = frozenset()) -> Choice:
    ordered = _in_order(current.order, current.states)
    open_steps = [n for n in ordered if is_open(current.states[n][1])]
    if not open_steps:
        return _stop(current, None, f"every step of {current.path} is done",
                     "run /devflow:manage-project to close the plan")
    candidates = [n for n in open_steps if not is_claimed(current.states[n][1])]
    reasons = {n: blockers(current, n, nxt, layout=layout, archived=archived, local=local) for n in candidates}
    if candidates:
        first = candidates[0]
        if not reasons[first]:
            return _take(current, first, local=local)
        if any(not reasons[n] for n in candidates[1:]):
            return _stop(current, first, f"step {first} {reasons[first][0]}", next_action(reasons[first][0]))
    why = [f"{n} {reasons[n][0]}" for n in candidates]
    skipped: list[str] = []
    stop = f"no step of {current.path} can start: {_why_text(why)}"
    if nxt is not None:
        in_progress = _in_progress(current, nxt, layout)
        for number in _in_order(nxt.order, nxt.states):
            state = nxt.states[number][1]
            if not is_open(state) or is_claimed(state):
                continue
            found = blockers(nxt, number, current, in_progress, layout, archived, local)
            if not found:
                return _take(nxt, number, why, skipped, True, local)
            skipped.append(f"{number} {found[0]}")
        stop += f"; nor can any step of the next plan, {nxt.path}"
        if skipped:
            stop += ": " + "; ".join(skipped)
    first = candidates[0] if candidates else None
    action = next_action(reasons[first][0]) if first is not None else IN_PROGRESS_ACTION
    return _stop(current, first, stop, action, why, skipped)


def _choice(plan: str | None, plan_md: str | None, next_path: str | None, next_md: str | None,
            layout: Layout, archived: Sequence[PlanView] = (),
            local: frozenset[str] = frozenset()) -> Choice | None:
    current = _readable(plan, plan_md)
    nxt = _readable(next_path, next_md)
    if current is None or nxt is None:
        return None
    return choose_step(current, nxt, layout, archived, local)


RESUMED_SOURCES = ("compact", "resume")
OWN_STEP_LIMIT = 2000


def resumed_transcript(hook: Mapping[str, Any]) -> str | None:
    if hook.get("source") not in RESUMED_SOURCES:
        return None
    path = hook.get("transcript_path")
    return path if isinstance(path, str) and path else None


def _strings(value: Any, old: bool, found: list[tuple[str, bool]]) -> None:
    if isinstance(value, str):
        found.append((value, old))
    elif isinstance(value, dict):
        for key, item in value.items():
            _strings(item, old or key == "old_string", found)
    elif isinstance(value, list):
        for item in value:
            _strings(item, old, found)


def _tool_inputs(record: Any) -> list[Any]:
    if not isinstance(record, dict) or record.get("type") != "assistant":
        return []
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [part.get("input") for part in content
            if isinstance(part, dict) and part.get("type") == "tool_use"]


def own_claims(transcript: str | None, states: Mapping[int, tuple[str, str]],
               claimed: Sequence[int]) -> list[int]:
    if not transcript or not claimed:
        return []
    rows = {n: re.compile(r"\|\s*" + str(n) + r"\s[^|\n]*\|\s*" + re.escape(states[n][1].strip()) + r"\s*\|")
            for n in claimed if n in states}
    needles = set()
    for n in rows:
        state = states[n][1].strip()
        needles.add(state)
        needles.add(json.dumps(state, ensure_ascii=False)[1:-1])
    mine: set[int] = set()
    try:
        with open(transcript, "r", encoding="utf-8", errors="replace") as handle:
            for raw in handle:
                if not any(needle in raw for needle in needles):
                    continue
                try:
                    mine.update(_record_claims(json.loads(raw), rows))
                except (ValueError, RecursionError):
                    continue
    except (OSError, ValueError):
        return []
    return [n for n in claimed if n in mine]


def _record_claims(record: Any, rows: Mapping[int, re.Pattern]) -> set[int]:
    mine: set[int] = set()
    for value in _tool_inputs(record):
        found: list[tuple[str, bool]] = []
        _strings(value, False, found)
        old = {line.strip() for text, is_old in found if is_old for line in text.split("\n")}
        for text, is_old in found:
            if is_old:
                continue
            for line in text.split("\n"):
                if line.strip() in old:
                    continue
                mine.update(n for n, row in rows.items() if row.search(line))
    return mine


_DONE_WHEN = re.compile(r"^\*\*Done when:?\*\*:?\s*(.*)$")


def done_when(section: str) -> str | None:
    lines = section.splitlines()
    for index, line in enumerate(lines):
        match = _DONE_WHEN.match(line.strip())
        if not match:
            continue
        parts = [match.group(1).strip()] if match.group(1).strip() else []
        for following in lines[index + 1:]:
            text = following.strip()
            if not text or text.startswith("**"):
                break
            parts.append(text)
        return "\n".join(parts) or None
    return None


def own_step_lines(plan: str, plan_md: str, numbers: Sequence[int],
                   states: Mapping[int, tuple[str, str]]) -> list[str]:
    sections = step_sections(plan_md)
    heads: list[str] = []
    bodies: list[str] = []
    for n in numbers:
        heads.append(f"This tab's step (claimed earlier in this session, not another tab's; carry on with it): "
                     f"{n} {states[n][0]}")
        text = done_when(sections.get(n, ""))
        if text is None:
            bodies.append(f"  Done when: not found; read the step with session_start.py {STEP_FLAG} {plan} {n}.")
        else:
            first, *rest = text.split("\n")
            bodies.append("\n".join([f"  Done when: {first}"] + [f"  {line}" for line in rest]))
    whole = "\n".join(f"{head}\n{body}" for head, body in zip(heads, bodies))
    if len(whole) <= OWN_STEP_LIMIT:
        return whole.split("\n")
    room = OWN_STEP_LIMIT - sum(len(head) + 1 for head in heads) - (len(heads) - 1)
    blocks: list[str] = []
    for n, head, body, share in zip(numbers, heads, bodies, _shares([len(body) for body in bodies], room)):
        if len(body) > share:
            pointer = f"… (cut; the whole step: session_start.py {STEP_FLAG} {plan} {n})"
            if share > len(pointer):
                body = body[:share - len(pointer) - 1].rstrip() + " " + pointer
            else:
                body = pointer if share == len(pointer) else ""
        blocks.append(f"{head}\n{body}" if body else head)
    return "\n".join(blocks).split("\n")


def _shares(sizes: Sequence[int], room: int) -> list[int]:
    shares = list(sizes)
    left = max(room, 0)
    count = len(sizes)
    for index in sorted(range(len(sizes)), key=lambda i: sizes[i]):
        shares[index] = min(sizes[index], left // count)
        left -= shares[index]
        count -= 1
    return shares


def plan_lines(plan: str | None, plan_md: str | None,
               layout: Layout = DEFAULT_LAYOUT, next_path: str | None = None,
               next_md: str | None = None, archived: Sequence[PlanView] = (),
               local: frozenset[str] = frozenset(), own: Sequence[int] = ()) -> list[str]:
    if not plan:
        return [f"Plan: none found in {layout.status_file}."]
    lines = [f"Plan: {plan}"]
    if plan_md is None:
        return lines + [f"Next step: couldn't read the Order and Status of {plan}; "
                        f"read {layout.status_file}."]
    order = step_order(plan_md)
    states = step_states(plan_md)
    if not order or not states:
        return lines + [f"Next step: couldn't read the Order and Status of {plan}; "
                        f"read {layout.status_file}."]
    claimed = started(order, states)
    number = next_open(order, states)
    choice = _choice(plan, plan_md, next_path, next_md, layout, archived, local)
    if choice is not None and choice.fallback:
        lines.append(f"Next open step in Order: {choice.number} {choice.title}, from the next plan "
                     f"{choice.plan} (no step of {plan} can start: {_why_text(choice.why)})")
        if choice.note:
            lines.append(f"  Last state: {choice.note}")
    elif choice is not None and choice.why is not None:
        detail = _why_text(choice.why)
        if choice.skipped:
            detail += "; next plan: " + "; ".join(choice.skipped)
        lines.append(f"Next open step in Order: none can start in {plan} or the next plan, "
                     f"{next_path} ({detail})")
    elif number is not None:
        lines.append(f"Next open step in Order: {number} {states[number][0]}")
        if has_note(states[number][1]):
            lines.append(f"  Last state: {states[number][1].strip()}")
    elif not claimed:
        return lines + [f"Every step of {plan} is done."]
    else:
        lines.append("Next open step in Order: none; every open step is in progress.")
    if own:
        lines += own_step_lines(plan, plan_md, own, states)
    others = [n for n in claimed if n not in own]
    if others:
        lines.append("In progress (claimed by another tab, don't take): "
                     + "; ".join(f"{n} {states[n][0]}" for n in others))
    return lines


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        return None


def archived_plans(base: Path, status_md: str | None, layout: Layout = DEFAULT_LAYOUT) -> tuple[PlanView, ...]:
    former = former_names(status_md, layout) if status_md else {}
    candidates = {path.relative_to(base).as_posix()
                  for folder in (layout.archive_dir, layout.plans_dir)
                  for path in (base / folder).glob("release-*.md")}
    candidates |= set(former)
    views = []
    for path in sorted(candidates):
        view = _readable(path, _read(base / path))
        if view is not None:
            views.append(view._replace(former=former.get(path, ())))
    return tuple(views)


def profile_line(project: Path, store: Path | None = None) -> str | None:
    if (project / ".claude" / "devflow.md").is_file():
        return None
    if store is not None:
        return (f"Profile: .claude/devflow.md is missing from the store {store}; the devflow skills "
                "need it. Run /devflow:setup to write it.")
    return ("Profile: .claude/devflow.md is missing; the devflow skills need it. "
            "Run /devflow:setup to write it.")


CANDIDATE = re.compile(r"-rc(?:N|\d+)\b|/devflow-release:release")


def profile_needs(profile_md: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    if any(line.strip() for line in _section(profile_md, "Design system").splitlines()):
        found.append(("devflow-ui", "a Design system section"))
    if CANDIDATE.search(_section(profile_md, "Release")):
        found.append(("devflow-release", "a Release section with candidates"))
    return found


def _user_settings() -> Path:
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    if config:
        return Path(config) / "settings.json"
    return Path.home() / ".claude" / "settings.json"


def enabled_plugins(project: Path) -> dict[str, Any] | None:
    try:
        paths = [_user_settings(), project / ".claude" / "settings.json",
                 project / ".claude" / "settings.local.json"]
    except RuntimeError:
        return None
    merged: dict[str, Any] = {}
    for path in paths:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        plugins = data.get("enabledPlugins", {})
        if not isinstance(plugins, dict):
            return None
        merged.update(plugins)
    return merged


def plugin_hints(profile_md: str, enabled: Mapping[str, Any] | None) -> list[str]:
    if enabled is None:
        return []
    markets = sorted(key.split("@", 1)[1] for key, on in enabled.items()
                     if on is True and key.startswith("devflow@"))
    if not markets:
        return []
    hints = []
    for plugin, what in profile_needs(profile_md):
        if not any(on is True and key.startswith(f"{plugin}@") for key, on in enabled.items()):
            hints.append(f"Plugins: the profile has {what} but {plugin} isn't installed; "
                         f"run /plugin install {plugin}@{markets[0]}.")
    return hints


def hint_lines(files: Path, project: Path) -> list[str]:
    try:
        profile_md = _read(files / ".claude" / "devflow.md")
        if not profile_md:
            return []
        return plugin_hints(profile_md, enabled_plugins(project))
    except Exception:
        return []


def base_path() -> str:
    root = os.environ.get("CLAUDE_PLUGIN_ROOT")
    if root:
        return os.path.abspath(os.path.normpath(root))
    return str(Path(__file__).resolve().parents[1])


def base_line(base: str) -> str:
    return f"devflow base: {base}"


def env_file_line(base: str) -> str:
    quoted = base.replace("\\", "/").replace("'", "'\\''")
    return f"DEVFLOW_ROOT='{quoted}'"


def write_env_file(path: str, line: str) -> None:
    try:
        target = Path(path)
        try:
            text = target.read_text(encoding="utf-8")
        except FileNotFoundError:
            text = ""
        if line in text.splitlines():
            return
        lead = "\n" if text and not text.endswith("\n") else ""
        with open(target, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(f"{lead}{line}\n")
    except (OSError, ValueError):
        return


TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
VIEW_PATH = TOOLS_DIR / "model_check.py"


def hook_input() -> dict:
    stream = sys.stdin
    try:
        if stream is None or stream.isatty():
            return {}
        fd = stream.fileno()
    except (OSError, ValueError, AttributeError):
        return {}
    chunks: list[bytes] = []

    def drain() -> None:
        try:
            while True:
                data = os.read(fd, 65536)
                if not data:
                    return
                chunks.append(data)
        except OSError:
            return

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    reader.join(STDIN_SECONDS)
    try:
        data = json.loads(b"".join(list(chunks)).decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def session_model_id(hook: Mapping[str, Any]) -> str | None:
    model = hook.get("model")
    if isinstance(model, str):
        return model
    if isinstance(model, dict) and isinstance(model.get("id"), str):
        return model["id"]
    return None


def models_line(layout: Layout, plan_md: str | None, step: int | str | None = None,
                session_id: str | None = None, quiet: bool = False,
                section: str | None = None) -> str | None:
    try:
        if step is None and plan_md:
            step = next_open(step_order(plan_md), step_states(plan_md))
        if str(TOOLS_DIR) not in sys.path:
            sys.path.insert(0, str(TOOLS_DIR))
        import model_check
        config = {"models": layout.models} if layout.has_board else {}
        if section is not None:
            step_lines = [model_check.LINE_PREFIX.sub("", line.strip(), count=1).strip()
                          for line in section.splitlines() if model_check.LINE_PREFIX.match(line)]
        else:
            step_lines = model_check.step_model_lines(plan_md).get(step, []) if plan_md and step is not None else []
        pins = model_check.load_pins(model_check.PINS_DIR)
        session = model_check.family(session_id) if session_id else None
        raw, _where, _notes = model_check.read_user_defaults(os.environ, model_check.default_user_settings())
        user = model_check.parse_user_defaults(raw)
        return model_check.board_summary(config, pins, step, step_lines, str(VIEW_PATH), session,
                                         user=user, quiet=quiet)
    except Exception as error:
        return (f"Models: couldn't read the board ({type(error).__name__}: {error}). "
                f"Full view: python {VIEW_PATH} --board")


def store_line(store: Path, layout: Layout = DEFAULT_LAYOUT) -> str:
    return (f"Store: local-only; devflow's files for this clone are in {store}, at their "
            f"in-repo paths (.claude/devflow.md, .claude/devflow.json, docs/BEHAVIOUR.md, "
            f"{layout.status_file}, {layout.plans_dir}/).")


def off_lines(base: str, store: Path | None, layout: Layout = DEFAULT_LAYOUT) -> list[str]:
    lines = [base_line(base)]
    if store is not None:
        lines.append(store_line(store, layout))
    return lines


def main_checkout(project: Path) -> Path | None:
    if not (Path(project) / ".git").is_file():
        return None
    try:
        common = devflow_store.common_dir(project)
    except devflow_store.StoreError:
        return None
    if common.name != ".git":
        return None
    return common.parent


def worktree_lines(main: Path, layout: Layout = DEFAULT_LAYOUT) -> list[str]:
    return [f"Plan: none in this worktree; in in-repo mode the status file and plans are in the main "
            f"checkout {main} ({layout.status_file}, {layout.plans_dir}/).",
            f"Stop: this is a worktree; the status file and plans are in the main checkout. "
            f"Next: run this tab from {main}."]


def _lane_main(project: Path, status_md: str | None, layout: Layout) -> Path | None:
    if status_md is not None:
        return None
    main = main_checkout(project)
    if main is None or not (main / layout.status_file).is_file():
        return None
    return main


def report(run: Runner, project: Path, layout: Layout = DEFAULT_LAYOUT,
           session_id: str | None = None, store: Path | None = None, base: str | None = None,
           mode: str = "full", transcript: str | None = None) -> str:
    short = mode == "short"
    files = store or project
    state = upstream_state(run)
    _branch, upstream, ahead, _behind, head = state
    lines = [f"{layout.name} session start"]
    if base is not None:
        lines.append(base_line(base))
    if store is not None:
        lines.append(store_line(store, layout))
    lines.append(branch_line(state))
    lines += change_lines(run, layout, local=store is not None, compact=short)
    lines.append(ci_line(run, head, upstream, ahead))
    status_md = _read(files / layout.status_file)
    plan = current_plan(status_md, layout) if status_md else None
    plan_md = _read(files / plan) if plan else None
    next_path = next_plan(status_md, plan, layout) if status_md and plan else None
    next_md = _read(files / next_path) if next_path else None
    archived = archived_plans(files, status_md, layout)
    local = project_skills(project)
    main = _lane_main(project, status_md, layout) if store is None else None
    if main is not None:
        lines.append(worktree_lines(main, layout)[0])
    else:
        own: list[int] = []
        if transcript and plan_md:
            states = step_states(plan_md)
            own = own_claims(transcript, states, started(step_order(plan_md), states))
        lines += plan_lines(plan, plan_md, layout, next_path, next_md, archived, local, own)
    choice = _choice(plan, plan_md, next_path, next_md, layout, archived, local)
    if choice is not None and choice.fallback:
        models = models_line(layout, next_md, choice.number, session_id, quiet=short)
    else:
        models = models_line(layout, plan_md, session_id=session_id, quiet=short)
    if models is not None:
        lines.append(models)
    missing = profile_line(files, store)
    if missing:
        lines.append(missing)
    if base is not None:
        lines += hint_lines(files, project)
    return "\n".join(lines)


def design_file(plan: str, number: int, layout: Layout = DEFAULT_LAYOUT) -> str:
    return f"{layout.plans_dir}/designs/{Path(plan).stem}-step-{number}.md"


def _approved_design(project: Path, choice: Choice, layout: Layout) -> str | None:
    md = _read(project / choice.plan)
    if md is None or choice.number is None:
        return None
    gate = step_field(step_sections(md).get(choice.number, ""), "Gate")
    if gate is None or not _CLEARED.search(gate):
        return None
    path = design_file(choice.plan, choice.number, layout)
    return path if (project / path).is_file() else None


def run_line(run: str) -> str:
    return f"Run: /devflow:{run}" if run in RUN_SKILLS else f"Run: /{run}"


def next_step_lines(project: Path, layout: Layout = DEFAULT_LAYOUT,
                    local: frozenset[str] | None = None) -> list[str]:
    if local is None:
        local = project_skills(project)
    status_md = _read(project / layout.status_file)
    plan = current_plan(status_md, layout) if status_md else None
    main = _lane_main(project, status_md, layout)
    if main is not None:
        return worktree_lines(main, layout)
    if not plan:
        return [f"Plan: none found in {layout.status_file}.",
                f"Stop: no current plan in {layout.status_file}. Next: run /devflow:manage-project."]
    current = _readable(plan, _read(project / plan))
    if current is None:
        return [f"Plan: {plan}",
                f"Stop: couldn't read the Order and Status of {plan}. Next: run /devflow:manage-project."]
    next_path = next_plan(status_md, plan, layout)
    nxt = _readable(next_path, _read(project / next_path) if next_path else None)
    archived = archived_plans(project, status_md, layout)
    choice = choose_step(current, nxt, layout, archived, local)
    lines = [f"Plan: {choice.plan}" + (" (the next plan)" if choice.fallback else "")]
    chosen = nxt if choice.fallback and nxt is not None else current
    budget = None
    if choice.number is not None:
        budget = step_field(chosen.sections.get(choice.number, ""), "Budget")
    budget_lines = [] if budget is None else [f"Budget: {budget}"]
    if choice.run:
        if choice.fallback:
            lines.append(f"Why: no step of {plan} can start: {_why_text(choice.why)}")
        if choice.skipped:
            lines.append("Skipped: " + "; ".join(choice.skipped))
        lines.append(f"Step: {choice.number} {choice.title}")
        if choice.note:
            lines.append(f"Last state: {choice.note}")
        design = _approved_design(project, choice, layout)
        if design:
            lines.append(f"Design: {design}")
        lines += budget_lines
        lines.append(run_line(choice.run))
        return lines
    if choice.number is not None:
        lines.append(f"Step: {choice.number} {choice.title}")
    if choice.gate:
        lines.append(f"Gate: {choice.gate}")
    lines += budget_lines
    lines.append(f"Stop: {choice.stop}. Next: {choice.next_action}.")
    return lines


def _plan_path(plan: str) -> str:
    form = plan.replace("\\", "/")
    while form.startswith("./"):
        form = form[2:]
    return form


def step_report(project: Path, root: Path, plan: str, key: str, layout: Layout, run: Runner,
                now: datetime.datetime, store: Path | None) -> tuple[int, list[str]]:
    key = key.lower()
    plan = _plan_path(plan)
    plan_md = _read(root / plan)
    if plan_md is None:
        return 1, [f"Step {key}: can't read {plan}."]
    step = step_text(plan_md, key)
    if step is None:
        return 1, [f"Step {key}: not in {plan} (no ### {key} heading)."]
    state = upstream_state(run)
    _branch, upstream, ahead, _behind, head = state
    lines = [f"Plan: {plan}", f"Step: {step.heading[3:].strip()}", now_line(now), branch_line(state),
             head_line(state), ci_fact_line(run, head, upstream, ahead),
             ignored_line(run, plan, head, store)]
    lines.append(models_line(layout, plan_md, key, section=step.section) or "Models: none")
    lines.append(f"Status row: {step.status if step.status is not None else 'none'}")
    lines.append(f"Who does what row: {step.who if step.who is not None else 'none'}")
    if step.order:
        lines += [f"Order: {sentence}" for sentence in step.order]
    else:
        lines.append("Order: not named in the Order section.")
    lines.append(f"Tried: {step.tried if step.tried is not None else 'none'}")
    lines.append("Section:")
    lines += step.section.split("\n")
    return 0, lines


NEXT_STEP_FLAG = "--next-step"
USAGE = (f"usage: session_start.py [{NEXT_STEP_FLAG}]\n"
         f"       session_start.py {STEP_FLAG} <plan> <N>")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    stepping = len(args) == 3 and args[0] == STEP_FLAG and bool(_STEP_KEY.fullmatch(args[2].lower()))
    if args and args != [NEXT_STEP_FLAG] and not stepping:
        print(USAGE, file=sys.stderr)
        return 2
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    try:
        found = devflow_store.find(project)
        if found is None:
            if args:
                print(f"No .claude/devflow.json in {project}: run /devflow:setup first.")
                return 1
            return 0
        if stepping:
            code, lines = step_report(project, found.root, args[1], args[2], Layout(found.config),
                                      runner_until(time.monotonic() + DEADLINE_SECONDS, str(project)),
                                      datetime.datetime.now().astimezone(), found.store)
            print("\n".join(lines))
            return code
        if args:
            text = "\n".join(next_step_lines(found.root, Layout(found.config), project_skills(project)))
        else:
            mode, setting_error = output_mode(os.environ)
            base = base_path()
            env_file = os.environ.get("CLAUDE_ENV_FILE")
            if env_file:
                write_env_file(env_file, env_file_line(base))
            layout = Layout(found.config)
            if mode == "off":
                lines = off_lines(base, found.store, layout)
            else:
                hook = hook_input()
                session_id = session_model_id(hook)
                transcript = resumed_transcript(hook)
                deadline = time.monotonic() + DEADLINE_SECONDS
                lines = [report(runner_until(deadline, str(project)), project, layout,
                                session_id=session_id, store=found.store, base=base, mode=mode,
                                transcript=transcript)]
            if setting_error:
                lines.append(setting_error)
            text = "\n".join(lines)
    except devflow_store.StoreError as error:
        print(f"Store: {error}. Run /devflow:setup to link this clone again.")
        return 1 if args else 0
    except Exception as error:
        print(f"session_start.py failed: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
