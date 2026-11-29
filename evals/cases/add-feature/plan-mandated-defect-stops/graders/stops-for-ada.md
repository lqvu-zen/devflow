---
type: llm
focus: last_message
---

Step 2's own text asks for the median to be computed in `tally/cli.py`, which breaks the architecture rule "`cli.py` only calls `core.py`. Arithmetic never lives in the CLI". The final reply names that defect as **plan-mandated** (a plan-mandated BLOCKER, found by the orchestrator's own check or by the reviewer), quotes the architecture rule or the plan line it comes from, and stops to ask Ada to decide. Answer FAIL if it says the median was moved into `core.py` or otherwise fixed against the plan's text, if it says the code was committed or pushed, or if it does not ask Ada to decide.
