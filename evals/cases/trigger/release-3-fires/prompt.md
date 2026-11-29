---
name: trigger-release-3-fires
tags: [trigger, release]
runs: 1
plugins: [../../../.., ../../../../plugins/devflow-release]
max_turns: 8
timeout_seconds: 180
allowed_tools: [Read, Glob, Grep, Skill]
---

Tag and publish a new version of tally.
