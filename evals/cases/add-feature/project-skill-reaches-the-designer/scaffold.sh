#!/usr/bin/env bash
. "$(dirname "$0")/../../../fixture/build.sh"
mkdir -p "$work/.claude/skills/tally-flags"
cat > "$work/.claude/skills/tally-flags/SKILL.md" <<'MD'
---
name: tally-flags
description: How a new tally command-line flag is named and documented. Use when designing or adding a flag to tally/cli.py.
---

# tally flags

- A new flag is a long option only (`--name`); it never gets a one-letter form.
- Its help text ends with an example run, such as `e.g. python3 -m tally.cli --max 2 4`.
MD
python3 - "$work/.claude/devflow.md" <<'PY'
import sys

path = sys.argv[1]
text = open(path, encoding="utf-8").read()
section = (
    "## Project skills\n\n"
    "- **Locate:** none\n"
    "- **Design:** `tally-flags`: how a new CLI flag is named and documented; run it before writing the plan\n"
    "- **Implement:** none\n"
    "- **Review:** none\n"
    "- **Test:** none\n"
    "- **Release:** none\n\n"
)
assert "## Design system\n" in text
text = text.replace("## Design system\n", section + "## Design system\n", 1)
open(path, "w", encoding="utf-8", newline="\n").write(text)
PY
git add -A
git commit -q -m "A project skill for CLI flags, listed for design"
git push -q origin main
head_sha="$(git rev-parse HEAD)"
short="$(git rev-parse --short=7 HEAD)"
ci_state green
