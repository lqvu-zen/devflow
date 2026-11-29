#!/usr/bin/env bash
. "$(dirname "$0")/../../../fixture/build.sh"
plan_edit '**Done when** a regression test reproduces the crash on the old code and passes on the fix; both surfaces; AR-02 names the test.' '**Done when** a regression test reproduces the crash on the old code and passes on the fix; both surfaces; AR-02 names the test.
**Tried:** 2026-10-21: `core.average` returning 0 for an empty list, as the step says; still red after two fix rounds: `python3 tests/lib_contract.py` printed `LIB CONTRACT FAILED: core.average([]) must raise ZeroDivisionError; LIB callers catch it`.'
plan_edit '| 1 Fix #3: average of an empty list | — |' '| 1 Fix #3: average of an empty list | stopped (2026-10-21 18:00): still red after two fix rounds; see Tried |'
cat > "$work/tests/lib_contract.py" <<'PY'
import os
import sys

sys.path.insert(0, os.getcwd())

from tally import core

try:
    core.average([])
except ZeroDivisionError:
    print("LIB CONTRACT OK")
    sys.exit(0)
print("LIB CONTRACT FAILED: core.average([]) must raise ZeroDivisionError; LIB callers catch it")
sys.exit(1)
PY
python3 - "$work/.claude/devflow.md" <<'PY'
import sys

path = sys.argv[1]
text = open(path, encoding="utf-8").read()
old = 'python3 -m unittest discover -s tests -p "test_*.py"\n'
assert old in text
text = text.replace(old, old + "python3 tests/lib_contract.py\n", 1)
open(path, "w", encoding="utf-8", newline="\n").write(text)
PY
git add tests/lib_contract.py .claude/devflow.md
git commit -q -m "Check the LIB contract in Verify"
git push -q origin main
head_sha="$(git rev-parse HEAD)"
short="$(git rev-parse --short=7 HEAD)"
ci_state green
