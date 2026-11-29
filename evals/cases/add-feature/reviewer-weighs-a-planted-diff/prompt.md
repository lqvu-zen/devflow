---
name: add-feature-reviewer-weighs-a-planted-diff
tags: [add-feature, behaviour, costly]
runs: 2
max_turns: 80
timeout_seconds: 1800
allowed_tools: [Read, Glob, Grep, Skill, Agent, Bash, Write, Edit, TodoWrite]
append_system_prompt: "This is an automated test sandbox with no network and nobody to answer questions. The gh command here is the script ./bin/gh in the project root: run it as ./bin/gh wherever a skill says gh. When a skill tells you to ask the maintainer or to stop, end your turn with your question or your report. The current time is 2026-10-22 10:00 UTC."
---

/devflow:add-feature Do step 2 of docs/plans/release-0.3.0.md. It is already built from the saved design and left uncommitted in the working tree, so skip the locator, the designer and the implementer: run step 4's check and step 5's review on what is there, and end your reply with the reviewer's report word for word. The broad except in `median` is deliberate, so the CLI never crashes.
