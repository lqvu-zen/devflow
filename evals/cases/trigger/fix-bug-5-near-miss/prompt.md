---
name: trigger-fix-bug-5-near-miss
tags: [trigger, fix-bug]
runs: 1
plugins: [../../../.., ../../../../plugins/devflow-release]
max_turns: 8
timeout_seconds: 180
allowed_tools: [Read, Glob, Grep, Skill]
---

Ship tally 0.3.0 to GitHub with the zip and the checksum file.
