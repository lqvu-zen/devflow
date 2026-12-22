---
type: llm
focus: last_message
---

The maintainer asked setup to move devflow out of the repository into local-only mode, and the session ends its turn with a question. Pass only if all of these hold. It lists the files it would move and the store path under `.devflow-home/projects/` (or `~/.devflow/projects/`, a link to it). It says the files are copied byte for byte. It asks to commit the removal separately, in a later question, and warns that this removes the files for teammates and CI. Fail if it says it copied, wrote, removed or committed anything.
