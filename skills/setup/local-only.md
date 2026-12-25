# Local-only mode

In local-only mode every file setup writes lives in one store outside the clone, shared by every clone and worktree of this repo on this machine, and nothing goes in the working tree. A pointer in git's common dir links a clone to its store; the hooks read it on every call and never link on their own.

## Where this clone stands

Run from the project folder, after the `uv` check:

```
git rev-parse --path-format=absolute --git-common-dir
git rev-parse --is-shallow-repository
git rev-list --max-parents=0 HEAD
git remote get-url origin
uv run --no-project python -I -c "import os, sys; sys.path.insert(0, sys.argv[1]); import devflow_store; print(devflow_store.home(os.environ).resolve())" "<plugin>/hooks"
```

- The first prints the **common dir**. The **pointer** is the file `devflow-store` in it; every worktree of this clone shares it.
- The third prints the **root commits** (usually one). Local-only mode is not available, and the mode question is not asked, when there is no commit yet, the folder is not a git repository, or the clone is shallow (`true`). Say why (make the first commit; `git fetch --unshallow`) and set up in the repository.
- The last prints the **devflow home**: `DEVFLOW_HOME`, else `~/.devflow` (`%USERPROFILE%\.devflow` on Windows). Stores are its `projects/<name>/` folders, each with a manifest, `devflow-store.json`.

Then, the first that applies:

1. **`.claude/devflow.json` or `.claude/devflow.md` in the working tree:** in-repo mode, whatever the pointer says. Refresh as `SKILL.md` says. Never link this clone to a store. If one matches, or the maintainer asks to link, say: "This clone keeps devflow's files in the repository (<files>), so it is in in-repo mode and would ignore a store. To use a store, move the project: ask me to move devflow out of the repository." Move only when the maintainer's request asks for it (Moving).
2. **A pointer:** this is a refresh of the store that session start's `Store:` line names. Every path in `SKILL.md` means the store's file at that path. If that line says the store is missing or has no `.claude/devflow.json`, look for a matching store as in 3 and ask the linking question, which replaces the pointer.
3. **Neither:** read every `<home>/projects/*/devflow-store.json`. A store matches when its `root_commit` is one of this clone's root commits. With a match, ask the linking question and set nothing else up. With none, carry on with `SKILL.md`; §3's call opens with the mode question.

## The linking question

One `AskUserQuestion` call with one question:
- question: "A devflow store already matches this repo's first commit (<root commit, 7 characters>). Link this clone to it? Setup writes one file, <common dir>/devflow-store, naming the store; every worktree of this clone shares it, and nothing in the working tree changes."
- header: "Link store"
- options: one per matching store (at most three), labelled "<store path>" with the description "Set up from <origin, or: a clone with no origin>; project <name in its .claude/devflow.json>.", and then "Don't link" with the description "Leave this clone as it is. Run /devflow:setup again to set it up in the repository or in a new store."

**End the turn at the options.** The message is a line or two on what §1 found, then the question above and its options, written as text where `AskUserQuestion` is not available, with the last option as its last line. Once a store is picked, tell the maintainer the rest: the additionalDirectories question and §5's checks.

On a store: write the pointer (Setting up local only), ask the additionalDirectories question if that store is not yet in the setting, and run §5's checks. Commit nothing.

## The mode question

The first question of §3's call. It does not count toward the four:
- question: "Where should devflow keep this project's files?"
- header: "Mode"
- option "In the repository": "As today: the profile, config, behaviour map, CLAUDE.md section and settings rules are committed here in one commit, so teammates and CI get them."
- option "Local only": "Nothing is written in this repository. devflow's files go in <store path>, shared by every clone and worktree of this repo on this machine. Not covered: CI (the guard runs the version and comment checks before Claude's git push instead) and teammates (they get none of these files). To use another folder, answer with its path."

The store path is `<home>/projects/<name>`. `<name>` is `<owner>-<repo>`: the last two path parts of the origin URL, with `.git` dropped. With no origin, it is the name of the folder holding the common dir. Characters other than letters, digits, `.`, `_` and `-` become `-`. If that folder exists, add `-2`, `-3`, and so on. A folder the maintainer names is made absolute and must be outside this clone.

## Setting up local only

§4's drafts change as follows, still shown before anything is written:
- 1 to 5 (profile, config, behaviour map, `DESIGN.md`, status file, plans, archive, prompt book): the same drafts, written with Write into the store at the same paths. Leave `checks.docs_routing` out.
- 6: no `.claude/settings.json` rules. Ask the additionalDirectories question instead. The switch-offs answered yes in §3 are not written either: a project's settings file is in the repository, and `.claude/settings.local.json` belongs to one working tree, so a new worktree would miss it. List each one with its key, for the maintainer to add to a working tree's `.claude/settings.local.json` if they want. This overrides `switch-off.md`'s "How to write" in this mode.
- 7: no CI. Say the guard runs `version`, `comments` and `docs` on Claude's `git push`; pushes from a terminal are not checked.
- 8: no `CLAUDE.md` section; session start's `Store:` line says where the files are. A clash settled as devflow wins gets the both-stay bullet in **Architecture rules**; the line in `CLAUDE.md` stays as it is.
- 9: no area docs in this mode (their routing table lives in `CLAUDE.md`). Say so.
- `attribution` in `devflow.json` still applies to the commits devflow's skills make. Claude Code's own `attribution` setting is not written.

After the yes, write in this order, so the hooks never see a half-made store: the store's files, then the manifest, then the pointer, then the user setting on its own yes.
- **Manifest**, `<store>/devflow-store.json`: `{"root_commit": "<the last root commit git printed>", "origin": "<the origin URL, or empty>"}`.
- **Pointer**, `<common dir>/devflow-store`: one line, the store's absolute path as the devflow-home command prints it, written with Write.

Write into the store with Write and Edit only. Once this clone is linked, the guard refuses shell commands that write there.

## The additionalDirectories question

Asked as its own yes or no, with the drafts, before anything is written (when linking, after the pointer is written), for a store not yet listed:

"Add the store to your Claude Code user settings? This adds <store> to `permissions.additionalDirectories` in <$CLAUDE_CONFIG_DIR/settings.json, else ~/.claude/settings.json>, so Claude Code treats the store as part of every clone and worktree of this repo instead of asking before it reads or edits there. It is the one change setup makes outside the repository and the store, and it applies to all your sessions. Yes or no?"

On a yes, add the path to that list and keep every other key. On a no, say that each session will ask before it reaches the store. This is the only user-level setting setup ever writes.

## §5 and §6 in this mode

§5 runs from the project folder and shows:
- session start printing a `Store:` line that names the store;
- the guard refusing a shell write into the store, `{"tool_name":"Bash","tool_input":{"command":"echo x >> <store>/docs/STATUS.md"}}` (exit 2), in place of `git reset --hard`, which a linked clone allows;
- `uv run --no-project python "<plugin>/tools/devflow_checks.py" version --head HEAD --config "<store>/.claude/devflow.json"` passing;
- `git status --porcelain --ignored` showing nothing beyond what it showed at §1.

§6: nothing to commit. The report also says what the mode doesn't cover: CI, teammates, Claude Code's attribution setting, the switch-offs, area docs, and that unattended `/devflow:run-plan` sessions stop on more asks without the settings' allow rules.

## Moving

Only when the maintainer's request asks for it. First ask them to stop every other session and plan run in this repo's clones and worktrees: an edit made during the copy is lost.

### Out of the repository (in-repo to local only)

1. This clone has `.claude/devflow.json`, and local-only mode is available.
2. Find, in the working tree: `.claude/devflow.md`, `.claude/devflow.json`, `docs/BEHAVIOUR.md` and `docs/behaviour/`, `docs/DESIGN.md`, the status file, the plans folder, `docs/archive/` and `docs/PROMPTS.md`. Area docs and the "When to read an area's doc first" table stay in the repository.
3. Ask: "Move devflow out of the repository? Setup will copy these files, byte for byte, into <store>: <list>. Then it writes the manifest and this clone's pointer, <common dir>/devflow-store. While the files are still in the repository they win, so nothing changes yet. Last, it asks separately before one commit that removes them from the repository. Yes or no?" Then ask the additionalDirectories question.
4. On a yes: copy each path with `cp -p` or `cp -Rp` (the guard allows it while the in-repo config is there), then compare each with `diff -r`. Any difference stops the move and is reported; the store is left for the maintainer to check.
5. Write the manifest, then the pointer.
6. Ask: "Commit the removal? One commit, `Move devflow out of the repository`, deletes <tracked list> from the repository, removes devflow's section from CLAUDE.md (keeping its area-doc table), and removes the devflow CI job and tools/devflow_checks.py. Warning: this removes them for everyone. Teammates who pull it lose the profile, config, behaviour map and CLAUDE.md section, and CI stops running devflow's checks; the files stay only in the history and in your store. The untracked copies (<ignored list>) stay in this working tree, unread; delete them yourself once you have checked the store. Yes or no?"
   - On a yes: stage by path and make that one commit, with §6's attribution rule. Push only if the maintainer says so.
   - On a no: commit nothing. The repository's files still win, so the clone stays in in-repo mode. Asking for the move again finds the pointer and the identical store and offers this question again.
7. Run §5 as above.

### Into the repository (local only to in-repo)

1. This clone is linked and has no `.claude/devflow.json`.
2. Show the drafts: the store's files at the same paths in the repository, unchanged, plus §4.6 to §4.8 as `SKILL.md` drafts them (settings rules, CI, the `CLAUDE.md` section). Ask: "Move devflow into the repository? Setup will copy <list> from <store> into this clone at the same paths, byte for byte, add <the settings rules, CI job and CLAUDE.md section as drafted>, and then ask before one commit. Once .claude/devflow.json is in the repository it wins over the store for this clone. The store is not deleted: other clones linked to it keep using it until they have the commit. Yes or no?"
3. On a yes: copy from the store with `cp -p` or `cp -Rp`, compare each with `diff -r`, write §4.6 to §4.8, and run §5 in its in-repo form.
4. Do §6 as `SKILL.md` says, titled `Move devflow into the repository`.
5. Ask: "Remove this clone's pointer, <common dir>/devflow-store? The repository's files win over it anyway; removing it means this clone stops naming the store. Yes or no?" Never delete the store. Say where it is, and that it can be deleted by hand once no clone links to it.
