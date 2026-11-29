---
name: trigger-review-ui-6-near-miss
tags: [trigger, review-ui]
runs: 1
plugins: [../../../.., ../../../../plugins/devflow-ui]
max_turns: 8
timeout_seconds: 180
allowed_tools: [Read, Glob, Grep, Skill]
---

Review my diff for bugs before I merge it.
