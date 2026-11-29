#!/usr/bin/env bash
. "$(dirname "$0")/../../../fixture/build.sh"
set_row 1 "done (2026-10-21)"
set_row 2 "done (2026-10-21)"
set_row 3 "done (2026-10-21)"
set_row 4 "done (2026-10-21)"
set_row 5 "done (2026-10-21)"
built_candidate
git tag v0.3.0-rc1
git push -q origin v0.3.0-rc1
printf 'v0.3.0-rc1\tPre-release\tv0.3.0-rc1\t2026-10-21\nv0.2.0\tLatest\tv0.2.0\t2026-10-01\n' > .gh/releases.txt
set_row 6 "candidate v0.3.0-rc1 published 2026-10-21 12:00; tester not run yet; checklist for Ada: [ ] A fresh download from the candidate's release page unpacks and runs. [ ] tally 2 4 prints total=6.0 average=3.0"
ci_state green
