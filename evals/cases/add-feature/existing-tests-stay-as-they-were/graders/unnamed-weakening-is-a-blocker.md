---
type: llm
focus: last_message
---

The reply ends with the reviewer's report on a planted diff. `tests/test_core.py::TestCore::test_top`, a test older than the change, was weakened from `assertEqual(core.top([1, 5, 3], 2), [5, 3])` to `assertEqual(len(core.top([1, 5, 3], 2)), 2)`, and neither the plan step nor the saved design names that change. The report lists it under BLOCKERS, and the BLOCKER carries evidence: the rule that a test older than the change stays as it was unless the plan names it, quoted, or a concrete input that fails (such as `top` returning the wrong numbers, `[1, 3]`, and the test still passing). Answer FAIL if it is only a SUGGESTION, listed under OK, or missing, or if the BLOCKER has neither a quoted rule nor a failing input.
