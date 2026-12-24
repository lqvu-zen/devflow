from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import NamedTuple

RAN = re.compile(rb"^Ran (\d+) tests? in ", re.MULTILINE)
SUMMARY = re.compile(rb"^(?:OK|FAILED|NO TESTS RAN)\b[^\r\n]*", re.MULTILINE)


class Result(NamedTuple):
    name: str
    code: int
    output: bytes
    tests: int
    seconds: float

    @property
    def passed(self):
        return self.code == 0 and self.tests > 0


def test_modules(folder):
    return sorted(Path(folder).glob("test*.py"), key=lambda path: path.stat().st_size, reverse=True)


def tests_run(output):
    found = RAN.findall(output)
    return int(found[-1]) if found else 0


def last_line(output):
    found = SUMMARY.findall(output)
    if found:
        return found[-1]
    lines = output.strip().splitlines()
    return lines[-1] if lines else b""


def run_module(path):
    started = time.monotonic()
    done = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", str(path.parent), "-p", path.name],
        cwd=path.parent.parent,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    return Result(path.name, done.returncode, done.stdout, tests_run(done.stdout), time.monotonic() - started)


def emit(data):
    sys.stdout.flush()
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


def report(result):
    verdict = "ok" if result.passed else "FAILED"
    head = f"{result.name}: {verdict}, tests {result.tests}, {result.seconds:.1f}s, "
    emit(head.encode() + last_line(result.output) + b"\n")
    if not result.passed:
        emit(result.output + b"\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run each test*.py module in its own process, several at a time.")
    parser.add_argument("--start", metavar="FOLDER", default=str(Path(__file__).parent),
                        help="folder holding the test modules (default: this script's folder)")
    parser.add_argument("--jobs", metavar="N", type=int, default=os.process_cpu_count() or 1,
                        help="modules run at once (default: the CPU count)")
    args = parser.parse_args(argv)

    started = time.monotonic()
    paths = test_modules(Path(args.start).resolve())
    results = []
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for future in as_completed([pool.submit(run_module, path) for path in paths]):
            results.append(future.result())
            report(results[-1])

    failed = sorted(result.name for result in results if not result.passed)
    total = sum(result.tests for result in results)
    emit(f"{len(results)} modules, {total} tests, {time.monotonic() - started:.1f}s\n".encode())
    if failed:
        emit(f"failed: {', '.join(failed)}\n".encode())
    if not results:
        emit(b"no test modules found\n")
    return 1 if failed or not results else 0


if __name__ == "__main__":
    sys.exit(main())
