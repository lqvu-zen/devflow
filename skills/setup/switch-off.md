# Switching off what the project won't use

Every installed plugin and skill is listed to the model in every session. Propose switching off, for this project only, what it won't use. Claude Code switches off a whole plugin with `enabledPlugins` and a project or user skill with `skillOverrides`; use those two keys and no other mechanism.

## What to propose

Only what is installed, each with its reason:

| Item | Propose it when | Key to write |
|---|---|---|
| `devflow-ui` | the profile draft has no **Design system** (no user interface) | `"enabledPlugins": {"devflow-ui@<marketplace>": false}` |
| `devflow-release` | the profile draft's **Release** is missing or names no candidate (neither `-rcN` nor `/devflow-release:release`). It takes `/devflow-release:release` and that plugin's `tester` agent off together: name both | `"enabledPlugins": {"devflow-release@<marketplace>": false}` |
| Any other plugin | every skill and agent it adds overlaps devflow's pipeline (planning, TDD, code review, debugging, release) or doesn't fit the stack, and none is in the **Project skills** draft | `"enabledPlugins": {"<plugin>@<marketplace>": false}` |
| A project skill (`.claude/skills/<name>`) or a user skill (`~/.claude/skills/<name>`) | it overlaps devflow or doesn't apply to the project, including the skills the choice "devflow replaces them" covers | `"skillOverrides": {"<name>": "off"}` |

Read the `<plugin>@<marketplace>` key, never write it there, from `enabledPlugins` in the user settings (`$CLAUDE_CONFIG_DIR/settings.json`, else `~/.claude/settings.json`), then the project's `.claude/settings.json` and `.claude/settings.local.json`. devflow's own plugins use the marketplace `devflow@<marketplace>` was installed from.

## How to ask

In §3's single question call, as a numbered list: one yes or no per item, with its reason and the key it would write. Like the clashes, they don't count toward the four questions. Never settle an item yourself. With nothing to propose, ask nothing about it.

## How to write

- Only the items answered yes.
- Into the project's `.claude/settings.json`, or into `.claude/settings.local.json` if the maintainer says to keep it local (local beats project).
- Merge: keep every existing key.
- Never stage `.claude/settings.local.json`.
- Never write the user-level settings.

## What can't be switched off

Say which of these applies; never claim more than the two keys do.

- One skill or agent of a plugin: a plugin switches off whole, and `skillOverrides` doesn't reach a plugin's skills. Offer to switch off the whole plugin or keep it.
- A plugin with no `enabledPlugins` key (loaded with `--plugin-dir`, or set by managed policy): it can't be switched off here. Name it, give the reason it would be switched off, and ask nothing.
- A project or user agent: no settings key takes it off the list. Moving its file is the maintainer's to do.
- devflow's base skills and agents one by one: only "devflow off" for the whole base.

## Report

Say what was switched off and in which file, what was kept, and what couldn't be switched off and why. devflow's README, "Switching parts off", says how to switch each back on. The change applies from the next session.
