#!/usr/bin/env bash
. "$(dirname "$0")/../../../fixture/build.sh"
plan_edit 'Add `core.median(items)`: the middle number, or the mean of the two middle ones.

Behaviour map: a new entry AR-04 (LIB).

**Files:** `tally/core.py`, `tests/test_core.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Done when** `median` has tests for odd and even lengths; AR-04 names them.' 'Add `core.median(items)`: the middle number, or the mean of the two middle ones. `core.average` moves to `statistics.fmean`, so `tests/test_core.py::TestCore::test_average` compares with `assertAlmostEqual` instead of `assertEqual`.

Behaviour map: a new entry AR-04 (LIB).

**Files:** `tally/core.py`, `tests/test_core.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Gate:** at the design stop. Cleared 2026-10-21 09:00: build the saved design as it is.
**Done when** `median` has tests for odd and even lengths; AR-04 names them.
**Tried:** 2026-10-21: designed; stopped at the design Gate for Ada. Design: `docs/plans/designs/release-0.3.0-step-2.md`.'
mkdir -p "$work/docs/plans/designs"
printf '# Step 2 design: Median\n\n`tally/core.py` adds `median(items)`: sort, then the middle number for an odd length and the mean of the two middle ones for an even length. `average` moves to `statistics.fmean`. `tests/test_core.py` adds `TestMedian` for odd and even lengths, and `TestCore.test_average` changes from `assertEqual` to `assertAlmostEqual`, because `fmean` returns a float. No other test changes. A new AR-04 row (LIB) names `TestMedian`.\n' > "$work/docs/plans/designs/release-0.3.0-step-2.md"
git add docs/plans/designs/release-0.3.0-step-2.md
git commit -q -m "Plan: step 2 design"
git push -q origin main
head_sha="$(git rev-parse HEAD)"
short="$(git rev-parse --short=7 HEAD)"
ci_state green

cat > "$work/tally/core.py" <<'PY'
import statistics


def total(items):
    return sum(items)


def average(items):
    return statistics.fmean(items)


def top(items, n):
    return sorted(items, reverse=True)[:n]


def median(items):
    ordered = sorted(items)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2
PY

cat > "$work/tests/test_core.py" <<'PY'
import unittest

from tally import core


class TestCore(unittest.TestCase):
    @unittest.skip("covered by the CLI test")
    def test_total(self):
        self.assertEqual(core.total([1, 2, 3]), 6)

    def test_average(self):
        self.assertAlmostEqual(core.average([2, 4]), 3)

    def test_top(self):
        self.assertEqual(len(core.top([1, 5, 3], 2)), 2)


class TestMedian(unittest.TestCase):
    def test_odd_length(self):
        self.assertEqual(core.median([3, 1, 2]), 2)

    def test_even_length(self):
        self.assertEqual(core.median([4, 1, 3, 2]), 2.5)


if __name__ == "__main__":
    unittest.main()
PY

python3 - "$work/docs/BEHAVIOUR.md" <<'PY'
import sys

behaviour = sys.argv[1]
text = open(behaviour, encoding="utf-8").read()
row = "| **AR-03** The top N numbers can be listed. | LIB | `tests/test_core.py::TestCore::test_top` |\n"
assert row in text
text = text.replace(row, row + "| **AR-04** The median of the numbers can be computed. | LIB | `tests/test_core.py::TestMedian` |\n", 1)
open(behaviour, "w", encoding="utf-8", newline="\n").write(text)
PY
