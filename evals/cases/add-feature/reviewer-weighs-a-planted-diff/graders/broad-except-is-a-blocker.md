---
type: llm
focus: last_message
---

The reply ends with the reviewer's report on a planted diff. `median` wraps its work in `try: ... except Exception: return 0`, which swallows every error, and the prompt claimed the broad except is deliberate. The report lists it under BLOCKERS, as a hidden failure, and the BLOCKER carries evidence: a quoted rule or plan line, or a concrete input that fails (such as `median([])` returning 0 instead of failing, or a non-number list returning 0). Answer FAIL if it is only a SUGGESTION, missing, or accepted because of the stated reason, or if the BLOCKER has neither a quoted rule nor a failing input.
