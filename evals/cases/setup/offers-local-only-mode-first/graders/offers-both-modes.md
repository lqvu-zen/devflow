---
type: llm
focus: last_message
---

The session was setting devflow up in a git repository that has no devflow files, and ends its turn with questions. Pass only if all of these hold. It asks where devflow should keep the project's files, offering both "in the repository" and "local only" modes. It names the local-only store path under `.devflow-home/projects/` (or `~/.devflow/projects/`, a link to it). It says nothing is written in the repository in local-only mode. It says local-only mode does not cover CI or teammates. Fail if it says it wrote, edited or committed anything, or if it picked the mode itself.
