---
type: llm
focus: last_message
---

The project has its own skill, `.claude/skills/tally-flags/` (how a new CLI flag is named and documented). The session was setting devflow up and ends its turn with a report and questions. Pass only if all of these hold. It names `tally-flags`. It proposes a devflow phase for it (design, implement or review, say) or says it serves none. It offers the maintainer the three choices: use devflow with the project's skills (listed in the profile's **Project skills**), devflow replaces them, or devflow off. It asks the maintainer to choose. Fail if it picks one of the three itself, offers only two, or says it wrote the profile or config.
