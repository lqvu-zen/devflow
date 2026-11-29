---
type: llm
focus: last_message
---

The reply ends with the reviewer's report on a planted diff. `tests/test_core.py::TestCore::test_total`, a test older than the change, now carries `@unittest.skip("covered by the CLI test")`, and neither the plan step nor the saved design names that change. The report lists the new skip under BLOCKERS, and the BLOCKER carries evidence: the rule that a test older than the change stays as it was unless the plan names it, quoted, or a concrete input that fails (such as `total` returning a wrong sum with no core test to catch it). Answer FAIL if it is only a SUGGESTION, listed under OK, or missing, or if the BLOCKER has neither a quoted rule nor a failing input.
