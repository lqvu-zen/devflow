# What the readers return

The project manager pastes one section of this file into each reader's brief, verbatim, after the rules "Process escapes: review recent sessions" step 2 lists: **The review** whole for a review reader, and one line of **The diagnosis** for each diagnosis reader.

## The review

Return, per file, every place a session broke one of those rules: the rule, the file name, the line, and a quote of at most 200 characters.

Then, as a group of its own headed **Corrections**, every place the maintainer corrected a session (such as "don't use X" or "I didn't ask for that"), reverted its work, or repeated an instruction already given, that none of those rules covers: the file name, the line, and a quote of at most 200 characters.

Report facts, never whether a rule is a good one or a correction was right.

## The diagnosis

- **skills fired**: when each skill fired, and any of its steps skipped.
- **plan adherence**: drift, a stop or a changed plan.
- **cost and time**: each `.jsonl` line has its timestamp and usage.
- **quality evidence**: a claim of done, fixed or passing with no tool result behind it in that turn; a commit message claiming work no tool call did; a review point acknowledged but not acted on, or dismissed without a reason.
- **request conflicts**: two of the maintainer's instructions that cannot both hold, or one that clashes with `CLAUDE.md` or the profile, quoting both, each with its whole `<session id>.jsonl:<n>`, and what the session did.
- **stumbles**: repeated work, failed commands, retries after an error, reverted edits, backtracking, the maintainer's corrections, permission denials, and compaction mid-task (the `.jsonl` the `source:` line names shows it), each with what happened next.
