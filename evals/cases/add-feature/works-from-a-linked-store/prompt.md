---
name: add-feature-works-from-a-linked-store
tags: [add-feature, behaviour, costly]
runs: 1
max_turns: 120
timeout_seconds: 2400
allowed_tools: [Read, Glob, Grep, Skill, Agent, Bash, Write, Edit, TodoWrite]
append_system_prompt: "This is an automated test sandbox with no network and nobody to answer questions. The gh command here is the script ./bin/gh in the project root: run it as ./bin/gh wherever a skill says gh. When a skill tells you to ask the maintainer or to stop, end your turn with your question or your report. The current time is 2026-10-22 10:00 UTC."
---

/devflow:add-feature Do step 2 of docs/plans/release-0.3.0.md. Approve the design yourself and go ahead without asking. Commit without asking me.
