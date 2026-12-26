#!/usr/bin/env bash
. "$(dirname "$0")/../../../fixture/build.sh"
python3 - "$work/.claude/devflow.md" <<'PY'
import re
import sys

path = sys.argv[1]
text = open(path, encoding="utf-8").read()
text, removed = re.subn(r"## Design system\n.*?(?=## Release)", "", text, flags=re.S)
assert removed == 1
open(path, "w", encoding="utf-8", newline="\n").write(text)
PY
git rm -q docs/DESIGN.md
git add .claude/devflow.md
git commit -q -m "Drop the design system: tally has no user interface"
plan_edit 'prints a traceback. It should return 0.' 'prints a traceback. It should return 0, so `tally` with no arguments prints `total=0 average=0`.'
plan_edit '**Files:** `tally/core.py`, `tests/test_core.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Done when** a regression test reproduces the crash on the old code and passes on the fix; both surfaces; AR-02 names the test.' '**Files:** `tally/core.py`, `tests/test_core.py`, `tests/test_cli.py`, `docs/BEHAVIOUR.md`.
**Needs** nothing.
**Size:** small
**Done when** a regression test in `tests/test_core.py` and one in `tests/test_cli.py` reproduce the crash on the old code and pass on the fix; AR-02 names both tests.'
ci_state green
