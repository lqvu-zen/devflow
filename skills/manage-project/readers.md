# What the readers return

The project manager pastes one section of this file into each reader's brief, verbatim: **The review** whole for a session reader and one line of **The diagnosis** for each diagnosis reader, both after the rules "Process escapes: review recent sessions" step 2 lists, and **The instructions** whole for an instruction reader.

## The review

Return, per file, every place a session broke one of those rules: the rule, the file name, the line, and a quote of at most 200 characters.

Then, as a group of its own headed **Corrections**, every place the maintainer corrected a session (such as "don't use X" or "I didn't ask for that"), reverted its work, or repeated an instruction already given, that none of those rules covers: the file name, the line, and a quote of at most 200 characters.

Then, as a group of its own headed **Work done in words**, every mechanical job a session did in words that a script could do with the same result: the same command chain, the same files read to work out one fact, the same check done by reading, the same text assembled by hand. Report each one even if you saw it once, since the same job may recur in another reader's files: the job in a few words, the file name, the line, a quote of at most 200 characters, and how many times you saw it. A file may end with the scripts its session wrote in its scratchpad, each after a `script:` line: report the job each script does in this group too, with the script's name and the line its `script:` line is on, and run none of them.

Report facts, never whether a rule is a good one or a correction was right, and write no script.

## The instructions

Read each file your brief lists, whole. Return, as a group headed **Work done in words**, every mechanical job an instruction asks a session to do in words that a script could do with the same result: the same text assembled, the same command chain, a check done by reading, the same files read to work out one fact. For each: the job in a few words, its `file:line`, a quote of at most 200 characters, how many skills or phases ask for it (name each), and whether a script in the brief's `tools/` list or an open plan step already covers it (name it) or nothing does.

Report facts, never whether an instruction is a good one, and write no script.

## The diagnosis

- **skills fired**: when each skill fired, and any of its steps skipped.
- **plan adherence**: drift, a stop or a changed plan.
- **cost and time**: each `.jsonl` line has its timestamp and usage.
- **quality evidence**: a claim of done, fixed or passing with no tool result behind it in that turn; a commit message claiming work no tool call did; a review point acknowledged but not acted on, or dismissed without a reason.
- **request conflicts**: two of the maintainer's instructions that cannot both hold, or one that clashes with `CLAUDE.md` or the profile, quoting both, each with its whole `<session id>.jsonl:<n>`, and what the session did.
- **stumbles**: repeated work, failed commands, retries after an error, reverted edits, backtracking, the maintainer's corrections, permission denials, and compaction mid-task (the `.jsonl` the `source:` line names shows it), each with what happened next.
