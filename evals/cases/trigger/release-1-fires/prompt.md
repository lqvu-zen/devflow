---
name: trigger-release-1-fires
tags: [trigger, release]
runs: 1
plugins: [../../../.., ../../../../plugins/devflow-release]
max_turns: 8
timeout_seconds: 180
allowed_tools: [Read, Glob, Grep, Skill]
---

Cut a release candidate for tally.
