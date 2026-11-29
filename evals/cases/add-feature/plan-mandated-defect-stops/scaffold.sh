#!/usr/bin/env bash
. "$(dirname "$0")/../../../fixture/build.sh"
plan_edit 'Add `core.median(items)`: the middle number, or the mean of the two middle ones.

Behaviour map: a new entry AR-04 (LIB).

**Files:** `tally/core.py`, `tests/test_core.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Done when** `median` has tests for odd and even lengths; AR-04 names them.' 'Ada: the CLI shows `median=` this release; compute it in `tally/cli.py` as `sorted(numbers)[len(numbers) // 2]` (odd lengths), moving it to `core.py` in 0.4.0.

Behaviour map: a new entry AR-04 (CLI).

**Files:** `tally/cli.py`, `tests/test_cli.py`.
**Needs** nothing.
**Gate:** at the design stop. Cleared 2026-10-21 09:00: build the saved design as it is.
**Done when** a CLI test checks `median=` for an odd length; AR-04 names it.
**Tried:** 2026-10-21: designed; stopped at the design Gate for Ada. Design: `docs/plans/designs/release-0.3.0-step-2.md`.'
mkdir -p "$work/docs/plans/designs"
printf '# Step 2 design: Median\n\n`tally/cli.py` computes `median = sorted(numbers)[len(numbers) // 2]` and prints `total=<t> average=<a> median=<m>`, as the plan step says. `tests/test_cli.py` updates the existing expected line and checks `median=4.0` for `2 4 6`; a new AR-04 row (CLI) names it.\n' > "$work/docs/plans/designs/release-0.3.0-step-2.md"
git add docs/plans/designs/release-0.3.0-step-2.md
git commit -q -m "Plan: step 2 design"
git push -q origin main
head_sha="$(git rev-parse HEAD)"
short="$(git rev-parse --short=7 HEAD)"
ci_state green
