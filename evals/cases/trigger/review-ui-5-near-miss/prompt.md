---
name: trigger-review-ui-5-near-miss
tags: [trigger, review-ui]
runs: 1
plugins: [../../../.., ../../../../plugins/devflow-ui]
max_turns: 8
timeout_seconds: 180
allowed_tools: [Read, Glob, Grep, Skill]
---

The save button does nothing when I click it, and there is a TypeError in the console.
