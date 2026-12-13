# Model lines and missing agent types

For the orchestrating session of `add-feature` and `fix-bug`.

**A step's Model line.** A plan step may carry `**Model:** <role>: <Model>, <effort>; <why>`, one role per line. `--step <plan> <N>` gives each to the board command; for that step it goes over the board and **Escalate** for that role's rows. A line the command refuses (the locator, reviewer or planner below its pin, `fix-bug`'s diagnosis below Opus, medium) is not followed: say so in the report.

**If the `devflow:*` agent types aren't listed**, fall back to `subagent_type: "general-purpose"` with the `model` and `effort` the board command prints for that role, and paste the plugin's `agents/<name>.md` (two folders up from this skill's base directory) at the top of the brief.
