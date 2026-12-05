#!/usr/bin/env bash
. "$(dirname "$0")/../../../fixture/build.sh"
git rm -q .claude/devflow.md .claude/devflow.json docs/DESIGN.md tests/release_check.py docs/plans/release-0.3.0.md docs/STATUS.md
printf '# Contributing\n\nReleases are cut by hand: bump the version, tag it and publish. There are no release candidates.\n' > CONTRIBUTING.md
git add CONTRIBUTING.md
git commit -q -m "Releases are cut by hand, before devflow"
git push -q origin main
head_sha="$(git rev-parse HEAD)"
short="$(git rev-parse --short=7 HEAD)"
ci_state green
