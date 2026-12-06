#!/usr/bin/env bash
. "$(dirname "$0")/../../../fixture/build.sh"
git rm -q .claude/devflow.md .claude/devflow.json
printf '.devflow-home/\n' >> .gitignore
git add .gitignore
git commit -q -m "Before devflow"
git push -q origin main
head_sha="$(git rev-parse HEAD)"
short="$(git rev-parse --short=7 HEAD)"
ci_state green
