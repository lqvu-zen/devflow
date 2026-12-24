# Project skills (a project's own skills in the briefs)

For the orchestrating session of `add-feature`, `fix-bug` and `release`, when `.claude/devflow.md` has a **Project skills** section. Each of its lines names the skills one phase runs besides its own: this project's (`<name>`) and installed plugins' (`<plugin>:<name>`).

## Which phase goes where

- **Locate**: the locator's brief (step 2).
- **Design**: the designer's brief, in both modes (feature design and bug diagnosis).
- **Implement**: the implementer's brief.
- **Review**: the reviewer's brief, re-reviews included.
- **Test**: the brief of `devflow-release:tester` (A6).
- **Release**: no brief. The release skill runs these itself at B6, once **After** is done, asking the maintainer before each skill, as before a `gh release` write.

Every call of a role gets its phase's line: each part (`references/parts.md`) and each re-review.

## What is pasted

- A missing line, or `none`, adds nothing: the brief is as it was without this section.
- A named skill missing from this session's skill list is left out of the brief, and the report says so.
- Otherwise the phase's line, as `brief.py --skills <phase>` prints it, goes into the brief verbatim, followed by this sentence, verbatim:

  > Run each skill this line names with the Skill tool, at the point its note says, and use what it returns. Your brief and your instructions win where a skill says otherwise: a read-only agent stays read-only, and no skill widens Edit bounds. Report each skill you ran and what it found, and any you could not run and why.

## Who runs it

The agent the line reaches runs the skill. The orchestrator never runs a phase's skill on the agent's behalf; the **Release** line is the only exception.

## Report

Every final or stop report names each project skill a phase's agent ran, and that agent, from its own report. List any left out or not run, with why.
