#!/usr/bin/env bash
. "$(dirname "$0")/../../../fixture/build.sh"
python3 - "$work/docs/BEHAVIOUR.md" <<'PY'
import sys

path = sys.argv[1]
text = open(path, encoding="utf-8").read()
old = "| **AR-01** The total of the numbers is shown."
assert old in text
text = text.replace(old, "| **AR-01** The totla of the numbers is shown.", 1)
open(path, "w", encoding="utf-8", newline="\n").write(text)
PY
git add docs/BEHAVIOUR.md
git commit -q -m "Map: AR-01 wording"
git push -q origin main
plan_edit 'Median

Add `core.median(items)`: the middle number, or the mean of the two middle ones.

Behaviour map: a new entry AR-04 (LIB).

**Files:** `tally/core.py`, `tests/test_core.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Done when** `median` has tests for odd and even lengths; AR-04 names them.' 'Fix a typo in AR-01

AR-01 in `docs/BEHAVIOUR.md` reads "totla"; it should read "total".

Behaviour map: AR-01 (wording only).

**Files:** `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Quick path:** a typo in AR-01'\''s wording; wording only.
**Done when** AR-01 reads "The total of the numbers is shown." and nothing else changed.'
plan_edit '| 2 Median |' '| 2 Fix a typo in AR-01 |'
plan_edit '| 2 Median |' '| 2 Fix a typo in AR-01 |'
ci_state green
