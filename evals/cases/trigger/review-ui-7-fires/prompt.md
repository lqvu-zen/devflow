---
name: trigger-review-ui-7-fires
tags: [trigger, review-ui]
runs: 1
plugins: [../../../.., ../../../../plugins/devflow-ui]
max_turns: 8
timeout_seconds: 180
allowed_tools: [Read, Glob, Grep, Skill]
---

Run a contrast check and an accessibility audit on index.html.
