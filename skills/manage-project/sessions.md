# Reviewing and diagnosing sessions

## Process escapes: review recent sessions

`docs/BEHAVIOUR.md` § Harness escapes turns each process rule a session broke into a check. You only propose lines and scripts; the maintainer decides.

**When:** on request; suggest it after a release or every couple of weeks.

1. **Extract the sessions** to your scratchpad, never into the repo, with the plugin's `tools/session_extract.py`:
   ```bash
   python <plugin>/tools/session_extract.py <project path> --count 15 --out <scratchpad>/sessions --exclude <this session's id> --scripts
   ```
   Subagent records are kept, marked `[sub]`. It prints each file's size; with no folder found, say so and stop. `--scripts` adds to each file the scripts its session wrote in its scratchpad, each after a `script:` line, or a `scratchpad:` line saying none was found; package caches, repo copies, worktrees, copies of project files and any script naming a secret are left out. Run none of them, and never copy one into the repo. **Never commit transcript text**, or quote more than the short examples below. Then run `python <plugin>/tools/model_check.py <project path> --count 15 --exclude <this session's id>`: per agent call, the model it ran on, its effort where recorded, and what the board says it should have run on. Then list the instructions:
   ```bash
   python <plugin>/tools/session_extract.py <project path> --instructions <plugin> --since <plans folder>/session-review.json --out <scratchpad>/instructions
   ```
   It prints each shipped skill, agent and reference file and each file of the project's own `.claude/skills/` with its size: on the first review all of them, after it only those changed since the review before.
2. **Read them in batches.** Batch the files by size, roughly 200 KB each, and give each to a `general-purpose` agent with what the board's `manage-project.readers` row passes, in parallel. Paste into every brief, verbatim:
   - the profile's **Architecture rules**, **Edit bounds** and **Standing rules**, as `python <plugin>/tools/brief.py --section "Architecture rules" --section "Edit bounds" --section "Standing rules"` prints them;
   - the project's `CLAUDE.md`;
   - the rules every skill shares, from `add-feature`'s "Stop rules", "The project profile", "Before you start, and where you stop", "The workflow" and its orchestrator paragraph: the orchestrator delegates and does not design, implement, test or review itself, except on `add-feature`'s quick path, taken only when the maintainer's own words in that session or the step's `**Quick path:**` line ask for it, with one fresh reviewer call and the full pipeline after a behaviour change or any BLOCKER (a quick run neither asked for is a break; one they asked for is not); a fix found after the implementer's report goes back to it, and a step's code is found by the locator, outside the quick path and a small step, taken only on the step's `**Size:** small` line: it skips the locator and, in `add-feature`, the designer, and keeps the implementer, **Verify**, the map update and a fresh reviewer; in `fix-bug` it keeps the diagnosis and its failing test first (a small run without the line, or one with a Gate, Parts or Escalate area, is a break); claim the step first and, where the plan is committed, commit that one line alone; check CI on HEAD first; stop at a `**Gate:**`; the stop rules (two fix rounds, one more round after BLOCKERS); a stopped step gets a `**Tried:**` line; a step's Files line limits what is edited; status and plan edits are never reverted; a phase's **Project skills** line goes into that phase's brief; no code commit without the maintainer's yes.
   - the plan-edit rule from "Before you start, and where you stop", verbatim: **Edit the plan one row at a time.** Change only your step's Status row and its `**Tried:**` line, in place, with the Edit tool. Never rewrite a plan file with Write, a script, `sed` or a regex. Where the plan is gitignored (`git check-ignore -q <plan>` succeeds), save the edit and don't commit or push it; where it is committed, commit and push it as before.
   - the local-only rule from "The project profile", verbatim: **Local-only mode.** After a session-start `Store:` line, the profile, the behaviour map, the status file, the plans folder and the archive are in that store, at their in-repo paths: edit them there with Edit or Write, commit none of them (a plan there counts as gitignored), give every brief the absolute paths of those it reads or edits, and name the map rows the change added or changed in its commit message.
   - that a SessionStart `H` line holding "CI on HEAD" is the session's CI check on HEAD at its start, so the check is not missing there.

   Each agent returns what **The review** in `readers.md` (in this skill's base directory) asks, pasted into its brief verbatim.

   **The instruction files** go to readers of their own, batched by size the same way, roughly 200 KB each, with the same row's pass. Give each its files' paths, the names of the files in the plugin's `tools/` folder, each open plan step's number and title, and **The instructions** in `readers.md`, pasted verbatim; none of the rules above.
3. **Merge the findings** into one report. For each broken rule, then each correction under its own heading, **Corrections no rule covers**:
   - **how often**, and in how many sessions;
   - **one short quoted example,** with its session id;
   - **a proposed § Harness escapes line:** what happened, and the one thing that now stops it. Name it exactly: the guard rule (`.claude/devflow.json`), the `tools/devflow_checks.py` check, or the skill or profile wording it adds, with the file and heading. A rule that only needs a reminder gets wording, not a hook.

   Add the model check's mismatches as findings. For each session that did a plan step, judge it again with `python <plugin>/tools/model_check.py <its .jsonl> --config <project path>/.claude/devflow.json --step <plan> <N>` (the step its claim names; add `--diagnosis` for a `fix-bug` session) and take that run's mismatches instead, leaving out each that a design's part accounts for when the design is not saved; for a session that did no plan step, leave out each that a design's part, an **Escalate** area or `fix-bug`'s diagnosis accounts for; leave out each from a session that ran before the pin or the board last changed.

   Then, under its own heading, **Work done in words**: each job the readers report, matched across their batches by what it does, that was done at least twice, in one session or across sessions: a job seen in words and as a scratchpad script counts once, naming both.
   - **how often**, and in how many sessions;
   - **one short quoted example,** with its session id;
   - **the scripts** that do it, by name and session;
   - **a proposed script:** where it lives (the plugin's `tools/` or one a skill ships), what it replaces, and the skill or file that would call it. Propose no § Harness escapes line for it.

   Then, in the same group and marked **(from the instructions)**, each job the instruction readers report that no `tools/` script or open plan step covers, with its `file:line`, how many skills or phases ask for it and a proposed script as above; leave out the covered ones. Say which instruction files were read, or that all were. Once the report is out, save `<scratchpad>/instructions/session-review.json` as `<plans folder>/session-review.json` with the Write tool; the next review's `--since` reads it.

   Then list the **rules nobody needed** (no session came near them), as a note, not a proposal to remove them.

   End the report with **Proposals to approve**: every proposal above, script proposals included, numbered, one line each, and ask the maintainer to approve or reject each by its number. Ask about all of them, never only the first.
4. **Gate: the maintainer approves each proposal,** one at a time: a yes covers only the proposals it names, and a proposal with no answer is not approved. Log each decision. An approved one becomes a plan step in the way "Adding a plan step" describes, with the guard, check or wording change as its content; a `deny` or `ask` rule is marked an **Escalate** step (Opus) with a `**Gate:**`. The coding session that carries out the step adds the § Harness escapes line in the same commit as the change; you don't edit `docs/BEHAVIOUR.md`. An approved script proposal becomes an `/devflow:add-feature` plan step the same way, with the script, its test and the skill or file that calls it as its content, and no § Harness escapes line. Copy its scratchpad scripts, with Read and Write, from the `script:` paths the extract names into the plans folder's `script-evidence/<step>/`, since the temp folder doesn't last; a script already gone is copied from its text in the extract. Run none of them. Rejected proposals are logged and not raised again unless the same break shows up in later sessions.

Finish with the paste-ready prompt for the first approved step.

## Diagnosing one session

When the maintainer asks why one session went wrong. Read-only: no edits, and no fix advice.

1. **Intake:** what went wrong, and which session. Ask only for what is missing. Given a time or branch, run the review's extract and match each file's `session:`, `branch:` and `time:` lines.
2. **Extract it:** `python <plugin>/tools/session_extract.py <project path> --session <id> --line-numbers --out <scratchpad>/diagnose`. Each line starts `L<n>`, its line in the `.jsonl` the `source:` line names. If there is no such session, say so and stop. Run `model_check.py` on that `.jsonl` and give its output to the readers.
3. **One reader per dimension,** in parallel, however short the transcript: never read it yourself. Each: `Agent({ subagent_type: "general-purpose", <the readers row's pass>, prompt: <brief> })`. Brief each with the review's step 2 bullets, the complaint and its dimension from **The diagnosis** in `readers.md`: skills fired, plan adherence, cost and time, quality evidence, request conflicts, stumbles. Each finding is `<session id>.jsonl:<n>`, never a bare `:<n>`, with the whole session id, what happened, and a confidence: high, medium or low. Return each as one line, `- <what happened> (<session id>.jsonl:<n>, <confidence>)`: what happened only, no fix advice. No citation, no finding.
4. **Report** only the readers' finding lines, unchanged: the likeliest cause first (one of the readers' lines), then each dimension's under its bare name. Every line number is a whole `<session id>.jsonl:<n>`: no legend, no bare `:<n>`, no `:9, :11`. Keep every confidence. Nothing of your own: no lead-in, summary, timing, note or offer, and nothing after the last finding.
