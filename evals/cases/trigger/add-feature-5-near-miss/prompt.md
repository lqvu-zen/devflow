---
name: trigger-add-feature-5-near-miss
tags: [trigger, add-feature]
runs: 1
plugins: [../../../.., ../../../../plugins/devflow-release]
max_turns: 8
timeout_seconds: 180
allowed_tools: [Read, Glob, Grep, Skill]
---

Cut a release candidate of tally and publish it as a pre-release.
