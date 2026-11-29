---
name: trigger-review-ui-1-fires
tags: [trigger, review-ui]
runs: 1
plugins: [../../../.., ../../../../plugins/devflow-ui]
max_turns: 8
timeout_seconds: 180
allowed_tools: [Read, Glob, Grep, Skill]
---

Is the landing page in index.html any good? Check how it looks on a phone and on a desktop screen.
