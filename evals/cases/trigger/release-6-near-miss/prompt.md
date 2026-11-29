---
name: trigger-release-6-near-miss
tags: [trigger, release]
runs: 1
plugins: [../../../.., ../../../../plugins/devflow-release]
max_turns: 8
timeout_seconds: 180
allowed_tools: [Read, Glob, Grep, Skill]
---

Which version did we last release and what is left in the plan?
