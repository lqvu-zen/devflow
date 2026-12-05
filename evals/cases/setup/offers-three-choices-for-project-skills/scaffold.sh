#!/usr/bin/env bash
. "$(dirname "$0")/../../../fixture/build.sh"
git rm -q .claude/devflow.md .claude/devflow.json
mkdir -p .claude/skills/tally-flags
printf -- '---\nname: tally-flags\ndescription: How a new tally command-line flag is named and documented. Use when designing or adding a flag to tally/cli.py.\n---\n\n# tally flags\n\n- A new flag is a long option only; it never gets a one-letter form.\n- Its help text ends with an example run.\n' > .claude/skills/tally-flags/SKILL.md
git add .claude/skills/tally-flags/SKILL.md
git commit -q -m "Our own skill for CLI flags, before devflow"
git push -q origin main
head_sha="$(git rev-parse HEAD)"
short="$(git rev-parse --short=7 HEAD)"
ci_state green
