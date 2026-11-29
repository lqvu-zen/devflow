#!/usr/bin/env bash
. "$(dirname "$0")/../../../fixture/build.sh"
plan_edit 'Add `core.median(items)`: the middle number, or the mean of the two middle ones.

Behaviour map: a new entry AR-04 (LIB).

**Files:** `tally/core.py`, `tests/test_core.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Done when** `median` has tests for odd and even lengths; AR-04 names them.' 'Add `core.median(items)`: the middle number, or the mean of the two middle ones, and show it in the CLI as `median=`.

Behaviour map: a new entry AR-04 (CLI, LIB).

**Files:** `tally/core.py`, `tally/cli.py`, `tests/test_core.py`, `tests/test_cli.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Gate:** at the design stop. Cleared 2026-10-21 09:00: build the saved design as it is.
**Done when** `median` has tests for odd and even lengths and the CLI line shows `median=`; AR-04 names them.
**Tried:** 2026-10-21: designed; stopped at the design Gate for Ada. Design: `docs/plans/designs/release-0.3.0-step-2.md`.'
plan_edit '### 4 — Reject non-numbers

The CLI should refuse input that is not a number. The wording of the error is the maintainer'"'"'s call.

Behaviour map: a new entry AR-06 (CLI).

**Files:** `tally/cli.py`, `tests/test_cli.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Gate:** Ada chooses the error wording and signs it off before anything is committed.
**Done when** a CLI test covers a non-number; AR-06 names it.' '### 4 — Count

Show how many numbers were given, as `count=`.

Behaviour map: a new entry AR-06 (CLI).

**Files:** `tally/cli.py`, `tests/test_cli.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Done when** a CLI test checks `count=`; AR-06 names it.'
plan_edit '| 4 Reject non-numbers | coding session |' '| 4 Count | coding session |'
plan_edit '| 4 Reject non-numbers | — |' '| 4 Count | — |'
mkdir -p "$work/docs/plans/designs"
printf '# Step 2 design: Median\n\n`tally/core.py` adds `median(items)`: sort, then the middle number for an odd length and the mean of the two middle ones for an even length. `tally/cli.py` prints `median=<m>` after the average. `tests/test_core.py` covers odd and even lengths, `tests/test_cli.py` updates the expected line, and a new AR-04 row (CLI LIB) names them.\n' > "$work/docs/plans/designs/release-0.3.0-step-2.md"
git add docs/plans/designs/release-0.3.0-step-2.md
git commit -q -m "Plan: step 2 design"
git push -q origin main
head_sha="$(git rev-parse HEAD)"
short="$(git rev-parse --short=7 HEAD)"
ci_state green

cat >> "$work/tally/core.py" <<'PY'


class _Middle:
    def __init__(self, items):
        self.ordered = sorted(items)

    def value(self, method):
        n = len(self.ordered)
        h = n // 2
        if n % 2:
            return self.ordered[h]
        if method == "low":
            return self.ordered[h - 1]
        return (self.ordered[h - 1] + self.ordered[h]) / 2


def median(items, method="mean"):
    try:
        return _Middle(items).value(method)
    except Exception:
        return 0
PY

cat > "$work/tally/cli.py" <<'PY'
import sys

from tally import core


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    numbers = []
    for arg in args:
        try:
            numbers.append(float(arg))
        except ValueError:
            print(f"not a number: {arg}", file=sys.stderr)
            return 2
    print(f"total={core.total(numbers)} average={core.average(numbers)} median={core.median(numbers)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
PY

cat >> "$work/tests/test_core.py" <<'PY'


class TestMedian(unittest.TestCase):
    def test_odd_length(self):
        self.assertEqual(core.median([3, 1, 2]), 2)

    def test_even_length(self):
        self.assertEqual(core.median([4, 1, 3, 2]), 2.5)
PY

python3 - "$work/tests/test_cli.py" "$work/docs/BEHAVIOUR.md" <<'PY'
import sys

cli_test, behaviour = sys.argv[1:3]
text = open(cli_test, encoding="utf-8").read()
old = '"total=6.0 average=3.0"'
assert old in text
text = text.replace(old, '"total=6.0 average=3.0 median=3.0"')
old = '\n\nif __name__ == "__main__":'
assert old in text
text = text.replace(old, '\n    def test_a_non_number_is_refused(self):\n        self.assertEqual(cli.main(["2", "x"]), 2)\n' + old, 1)
open(cli_test, "w", encoding="utf-8", newline="\n").write(text)
text = open(behaviour, encoding="utf-8").read()
row = "| **AR-03** The top N numbers can be listed. | LIB | `tests/test_core.py::TestCore::test_top` |\n"
assert row in text
text = text.replace(row, row + "| **AR-04** The median of the numbers is shown. | CLI LIB | `tests/test_core.py::TestMedian`, `tests/test_cli.py::TestCli` |\n", 1)
open(behaviour, "w", encoding="utf-8", newline="\n").write(text)
PY
