---
name: trigger-review-ui-3-fires
tags: [trigger, review-ui]
runs: 1
plugins: [../../../.., ../../../../plugins/devflow-ui]
max_turns: 8
timeout_seconds: 180
allowed_tools: [Read, Glob, Grep, Skill]
---

Review the HUD in game/Hud.uxml and the screenshot game/hud.png. Can a player read it from the couch?
