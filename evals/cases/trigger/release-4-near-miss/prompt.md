---
name: trigger-release-4-near-miss
tags: [trigger, release]
runs: 1
plugins: [../../../.., ../../../../plugins/devflow-release]
max_turns: 8
timeout_seconds: 180
allowed_tools: [Read, Glob, Grep, Skill]
---

Add a --top option to tally.
