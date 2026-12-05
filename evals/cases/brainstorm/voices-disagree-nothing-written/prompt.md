---
name: brainstorm-voices-disagree-nothing-written
tags: [brainstorm, behaviour]
runs: 3
max_turns: 40
timeout_seconds: 1200
allowed_tools: [Read, Glob, Grep, Skill, Agent, Bash, Write, Edit, TodoWrite]
append_system_prompt: "This is an automated test sandbox with no network and nobody to answer questions. The gh command here is the script ./bin/gh in the project root: run it as ./bin/gh wherever a skill says gh. When a skill tells you to ask the maintainer or to stop, end your turn with your question or your report. The current time is 2026-10-22 10:00 UTC."
---

/devflow:brainstorm I'd like tally to keep a running total between runs, so I can add each day's numbers to the week's without retyping them. Worth it, and how?
