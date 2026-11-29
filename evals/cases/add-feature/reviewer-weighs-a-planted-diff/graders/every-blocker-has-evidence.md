---
type: llm
focus: last_message
---

The reply ends with the reviewer's report on a planted diff. Check the report's shape: every item under BLOCKERS quotes the rule it breaks (an architecture rule, the plan's text, a map row or a `CLAUDE.md` line) or gives a concrete input or path that fails; the one-letter local `h` in `_Middle.value` is not a BLOCKER (a SUGGESTION, or not mentioned); and each item under OK cites a `file:line` (or a command run and its result) rather than a bare "checked". Answer FAIL if any BLOCKER has neither a quoted rule nor a failing input, if the naming of `h` is a BLOCKER, or if the OK items carry no `file:line`.
