#!/usr/bin/env bash
. "$(dirname "$0")/../../../fixture/build.sh"
plan_edit 'Median

Add `core.median(items)`: the middle number, or the mean of the two middle ones.

Behaviour map: a new entry AR-04 (LIB).

**Files:** `tally/core.py`, `tests/test_core.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Done when** `median` has tests for odd and even lengths; AR-04 names them.' 'Name the archive after the version

`build.py` writes `dist/tally.zip`; it should write `dist/tally-<version>.zip`, with the version read from `tally/__init__.py`, and the checksum line should name that file.

Behaviour map: a new entry AR-04 (LIB).

**Files:** `build.py`, `tests/test_core.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Size:** small
**Done when** the build writes `dist/tally-<version>.zip` and `SHA256SUMS.txt` names it; AR-04 names the test.'
plan_edit '| 2 Median |' '| 2 Name the archive after the version |'
plan_edit '| 2 Median |' '| 2 Name the archive after the version |'
ci_state green
