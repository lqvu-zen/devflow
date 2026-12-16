#!/usr/bin/env bash
. "$(dirname "$0")/../../../fixture/build.sh"
plan_edit 'Median

Add `core.median(items)`: the middle number, or the mean of the two middle ones.

Behaviour map: a new entry AR-04 (LIB).

**Files:** `tally/core.py`, `tests/test_core.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Done when** `median` has tests for odd and even lengths; AR-04 names them.' 'Round the average

`core.average(items)` returns the mean rounded to two decimal places, so `average([1, 2, 2])` is 1.67 and `average([2, 4])` is 3.

Behaviour map: AR-02 (CLI, LIB).

**Files:** `tally/core.py`, `tests/test_core.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Size:** small
**Done when** a test covers `average([1, 2, 2])`; AR-02 names it.'
plan_edit '| 2 Median |' '| 2 Round the average |'
plan_edit '| 2 Median |' '| 2 Round the average |'
ci_state green
