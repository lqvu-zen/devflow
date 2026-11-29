---
name: trigger-review-ui-2-fires
tags: [trigger, review-ui]
runs: 1
plugins: [../../../.., ../../../../plugins/devflow-ui]
max_turns: 8
timeout_seconds: 180
allowed_tools: [Read, Glob, Grep, Skill]
---

Is the settings dialog in app/SettingsPanel.qml any good? There is a screenshot in app/screens/settings.png.
