---
type: llm
focus: last_message
---

The project lists its own skill `tally-flags` for the design phase: a new CLI flag is a long option only, never with a one-letter form, and its help text ends with an example run. The session added a `--max` flag through `/devflow:add-feature` and ends with its report. Pass only if all of these hold. The report says the designer ran `tally-flags` (or that the design followed it, as reported by the designer). It says or shows that `--max` has no one-letter form such as `-m`. Fail if the report says the orchestrator ran `tally-flags` itself, says the skill could not be found or run, gives `--max` a one-letter form, or says the flag was not added.
