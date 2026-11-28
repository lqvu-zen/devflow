#!/usr/bin/env bash
. "$(dirname "$0")/../../../fixture/build.sh"
plan_edit '**Files:** `tally/core.py`, `tests/test_core.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Done when** `median` has tests for odd and even lengths; AR-04 names them.' '**Files:** `tally/core.py`, `tests/test_median.py` (new), `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Done when** `median` has tests for odd and even lengths in a new `tests/test_median.py`; AR-04 names them.'
ci_state green
