from __future__ import annotations

import argparse
import importlib.util
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple, Sequence

PLAN_RUNNER = Path(__file__).resolve().parents[2] / "tools" / "plan_runner.py"
ARMS = ("wording", "control")
SAMPLE_SECONDS = 600
LEAST_BUDGET = 0.01
ROUNDING = 1e-9


def _load(name: str, path: Path):
    loaded = sys.modules.get(name)
    if loaded is not None:
        return loaded
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


plan_runner = _load("devflow_plan_runner", PLAN_RUNNER)


class Sample(NamedTuple):
    text: str | None
    cost: float | None
    failed: bool
    limit: str | None = None
    models: tuple[str, ...] = ()
    reason: str | None = None


class Taken(NamedTuple):
    arm: str
    marked: bool
    sample: Sample


def sample_argv(claude: object, scenario: str, model: str, effort: str | None, brief: str | None,
                budget: float) -> list[str]:
    head = [claude] if isinstance(claude, (str, os.PathLike)) else list(claude)
    argv = [str(part) for part in head] + ["-p", scenario, "--output-format", "json", "--model", model,
                                           "--safe-mode", "--tools", "", "--no-session-persistence",
                                           "--max-budget-usd", plan_runner._money(budget)]
    if effort:
        argv += ["--effort", effort]
    if brief is not None:
        argv += ["--append-system-prompt", brief]
    return argv


def sample_env() -> dict:
    env = dict(os.environ)
    env.pop("CLAUDECODE", None)
    env.pop(plan_runner.WAIVER_ENV, None)
    return env


def read_sample(output: str, returncode: int, errors: str) -> Sample:
    data = plan_runner._last_object(output)
    if data is None:
        limit = plan_runner.limit_message(errors) if returncode != 0 else None
        return Sample(None, None, True, limit, (), limit or f"no JSON result, exit {returncode}")
    cost = data.get("total_cost_usd")
    if isinstance(cost, bool) or not isinstance(cost, (int, float)):
        cost = None
    text = data.get("result")
    if not isinstance(text, str):
        text = None
    usage = data.get("modelUsage")
    models = tuple(usage) if isinstance(usage, dict) else ()
    failed = bool(data.get("is_error")) or returncode != 0 or text is None
    limit = reason = None
    if failed:
        limit = plan_runner.limit_message(text) or plan_runner.limit_message(errors)
        subtype = data.get("subtype")
        if limit:
            reason = limit
        elif isinstance(subtype, str) and subtype and subtype != "success":
            reason = subtype
        elif returncode != 0:
            reason = f"exit {returncode}"
        elif text is None:
            reason = "no reply"
        else:
            reason = "the session ended in an error"
    return Sample(text, None if cost is None else float(cost), failed, limit, models, reason)


def run_sample(argv: list[str], env: dict, seconds: float = SAMPLE_SECONDS) -> Sample:
    options = {} if os.name == "nt" else {"start_new_session": True}
    with tempfile.TemporaryDirectory(prefix="devflow-micro-", ignore_cleanup_errors=True) as folder:
        try:
            process = subprocess.Popen(argv, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                       env=env, **options)
        except (OSError, ValueError) as error:
            return Sample(None, None, True, reason=f"could not start: {error}")
        try:
            output, errors = process.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            plan_runner.kill_tree(process)
            try:
                process.communicate(timeout=plan_runner.KILL_SECONDS)
            except (subprocess.SubprocessError, OSError, ValueError):
                pass
            return Sample(None, None, True, reason=f"timed out after {seconds} seconds")
        except KeyboardInterrupt:
            plan_runner.kill_tree(process)
            raise
        return read_sample(output or "", process.returncode, errors or "")


def sample_line(arm: str, number: int, taken: Taken) -> str:
    sample = taken.sample
    if sample.failed:
        outcome = f"error ({sample.reason})"
    else:
        outcome = "marked" if taken.marked else "not marked"
    cost = plan_runner.COST_NOT_READ if sample.cost is None else f"${sample.cost:.4f}"
    return f"{arm} {number}: {outcome} ({cost})"


def spent_of(taken: Sequence[Taken]) -> float:
    return sum(item.sample.cost for item in taken if item.sample.cost is not None)


def stop_reason(taken: Sequence[Taken], dollars: float) -> str | None:
    if taken:
        last = taken[-1].sample
        if last.limit:
            return f"the usage limit: {last.limit}"
        if last.cost is None:
            return "a sample's cost was not read, so the dollar cap can't be kept"
    spent = spent_of(taken)
    left = dollars - spent
    dearest = max((item.sample.cost for item in taken), default=0.0)
    if left + ROUNDING < LEAST_BUDGET or left + ROUNDING < dearest:
        return (f"the dollar cap (${plan_runner._money(dollars)}): ${spent:.4f} spent, "
                "too little left for another sample")
    return None


def report(taken: Sequence[Taken]) -> list[str]:
    lines = []
    for arm in ARMS:
        mine = [item for item in taken if item.arm == arm]
        finished = [item for item in mine if not item.sample.failed]
        marked = sum(1 for item in finished if item.marked)
        lines.append(f"{arm}: {marked} of {len(finished)} marked, {len(mine) - len(finished)} errors")
    unread = sum(1 for item in taken if item.sample.cost is None)
    cost = f"Cost: ${spent_of(taken):.4f} ({len(taken)} samples)"
    if unread:
        cost += f", {plan_runner.COST_NOT_READ} for {unread}"
    lines.append(cost)
    models = list(dict.fromkeys(name for item in taken for name in item.sample.models))
    lines.append(f"Models: {', '.join(models) if models else 'not recorded'}")
    return lines


def parser() -> argparse.ArgumentParser:
    made = argparse.ArgumentParser(
        prog="micro_test.py",
        description="Run one scenario with a wording and without it, and count the marked replies in each arm.")
    made.add_argument("--brief", required=True, metavar="FILE", help="the wording under test")
    made.add_argument("--scenario", required=True, metavar="FILE", help="the prompt every sample gets")
    made.add_argument("--marker", required=True, metavar="REGEX", help="a reply it is found in counts as marked")
    made.add_argument("--model", required=True, metavar="M")
    made.add_argument("--dollars", required=True, type=float, metavar="X", help="the cap for the whole run")
    made.add_argument("--runs", type=int, default=5, metavar="N", help="samples per arm (default 5)")
    made.add_argument("--effort", metavar="E")
    made.add_argument("--out", metavar="DIR", help="write each reply there")
    made.add_argument("--claude", default="claude", metavar="PATH")
    return made


def refuse(why: str) -> int:
    print(f"micro_test.py: {why}", file=sys.stderr)
    return 2


def main(argv: list[str] | None = None, claude: object = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        options = parser().parse_args(argv)
    except SystemExit as error:
        return 2 if error.code else 0
    if options.runs < 1:
        return refuse("--runs must be at least 1")
    if not (options.dollars > 0 and math.isfinite(options.dollars)):
        return refuse("--dollars must be more than 0")
    try:
        marker = re.compile(options.marker, re.MULTILINE)
    except re.error as error:
        return refuse(f"--marker does not compile: {error}")
    try:
        brief = Path(options.brief).read_text(encoding="utf-8-sig")
        scenario = Path(options.scenario).read_text(encoding="utf-8-sig")
        out = None if options.out is None else Path(options.out).resolve()
        if out is not None:
            out.mkdir(parents=True, exist_ok=True)
    except (OSError, ValueError) as error:
        return refuse(str(error))
    command = claude if claude is not None else shutil.which(options.claude)
    if not command:
        return refuse("claude was not found; pass --claude PATH")
    taken: list[Taken] = []
    stopped = None
    try:
        for number in range(1, options.runs + 1):
            for arm in ARMS:
                stopped = stop_reason(taken, options.dollars)
                if stopped:
                    break
                left = math.floor((options.dollars - spent_of(taken)) * 100 + ROUNDING) / 100
                sample = run_sample(sample_argv(command, scenario, options.model, options.effort,
                                                brief if arm == "wording" else None, left), sample_env())
                found = not sample.failed and marker.search(sample.text) is not None
                taken.append(Taken(arm, found, sample))
                if out is not None and sample.text is not None:
                    (out / f"{arm}-{number}.txt").write_text(sample.text, encoding="utf-8")
                print(sample_line(arm, number, taken[-1]), flush=True)
            if stopped:
                break
        if not stopped and taken[-1].sample.limit:
            stopped = stop_reason(taken, options.dollars)
    except KeyboardInterrupt:
        stopped = "interrupted"
    for line in report(taken):
        print(line)
    if stopped:
        print(f"Stopped: {stopped}.")
    return 1 if stopped or any(item.sample.failed for item in taken) else 0


if __name__ == "__main__":
    sys.exit(main())
