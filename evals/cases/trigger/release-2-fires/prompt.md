---
name: trigger-release-2-fires
tags: [trigger, release]
runs: 1
plugins: [../../../.., ../../../../plugins/devflow-release]
max_turns: 8
timeout_seconds: 180
allowed_tools: [Read, Glob, Grep, Skill]
---

The rc1 looks good. Promote it to the final release.
