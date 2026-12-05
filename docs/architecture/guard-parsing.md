# Guard command parsing

The guard judges every Bash and PowerShell call before it runs, so it has to see a command the way the shell will: where one command ends and the next starts, which words are arguments and which are redirect targets, what a variable holds and which folder a relative path lands in. This doc covers that parsing and the order the rules are applied in. Read it before changing how a command is split or judged, or before adding a rule; the rules' own wording is in `hooks/guard.py` and their cases in `tests/test_guard.py`.

## Flow

1. [`main`](../../hooks/guard.py) reads the hook's JSON, finds the config through [`find`](../../hooks/devflow_store.py) (no config: exit 0, nothing judged), and calls [`decide`](../../hooks/guard.py) with the linked store, if any. Any exception on the way becomes an `ask` ("not checked"), never an allow.
2. [`decide`](../../hooks/guard.py) builds the [`Rules`](../../hooks/guard.py) once with [`rules_from`](../../hooks/guard.py) and sends shell tools to [`command_verdict`](../../hooks/guard.py) (Bash as `bash`, PowerShell as `powershell`) and file tools to [`file_verdict`](../../hooks/guard.py) (Read, Grep and Glob with `reading=True`, which only checks secrets; a write to a store's `.claude/devflow.json`, its path normalised first, asks, and the store's other files are allowed). A tool named `mcp__<server>__ctx_<name>` (context-mode's MCP tools, [`CONTEXT_MODE_TOOL`](../../hooks/guard.py)) goes to [`context_mode_verdict`](../../hooks/guard.py): a key outside the tool's set in [`CONTEXT_MODE_KEYS`](../../hooks/guard.py) asks; `ctx_execute` code in a language [`SCRIPT_SHELLS`](../../hooks/guard.py) names goes to `command_verdict` in that shell, with its `file` checked by `file_verdict(reading=True)` and preset as `$CTX_FILE`, and any other language asks; each `ctx_batch` command goes to `command_verdict` as `bash` on its own (fresh variables and folder), first deny winning; `ctx_index`'s path goes to `file_verdict(reading=True)`; the tools in [`CONTEXT_MODE_OWN`](../../hooks/guard.py) are allowed and any other `ctx_*` asks. Any other tool name is allowed.
3. [`segments`](../../hooks/guard.py) cuts the command into [`Segment`](../../hooks/guard.py)s:
   - [`_split`](../../hooks/guard.py) walks the text once, tracking quotes and the shell's escape character ([`_escape_char`](../../hooks/guard.py)), and cuts at newlines, `;`, `&&`, `||`, `|` (marking the next piece `piped`) and a lone `&`. A bash heredoc's delimiter is found by [`_heredoc_delimiter`](../../hooks/guard.py); its body lines are consumed and kept as the segment's `body`, so they are never parsed as commands.
   - [`parse_words`](../../hooks/guard.py) turns a piece into words and redirect targets, removing quotes the way the shell would.
   - [`_strip_wrappers`](../../hooks/guard.py) drops launchers (`env`, `nohup`, `timeout`, `start`, `Start-Process`, `Invoke-Item`) so the real command is first.
   - [`_inner_command`](../../hooks/guard.py) finds `cmd /c`, `powershell -Command` and `bash -c`, and their text is split again in that shell, at most two levels deep.
4. [`command_verdict`](../../hooks/guard.py) judges the segments in order with one shared `assigned` map and one [`Location`](../../hooks/guard.py). The first deny wins at once; the first ask is kept and returned only if nothing denies.
5. [`_segment_verdict`](../../hooks/guard.py) applies the rules to one segment, in this order: `set` outside cmd, variable assignments ([`assignments`](../../hooks/guard.py)) and expansion ([`expand_refs`](../../hooks/guard.py)), secrets, `cd` (moves the [`Location`](../../hooks/guard.py)), maintainer-only scripts, command substitutions, real data and the store ([`store_roots`](../../hooks/guard.py)), starting the app, reverting managed files ([`reverts_managed_files`](../../hooks/guard.py), in-repo only), the release stamp ([`publishing`](../../hooks/guard.py), [`_stamp_refusal`](../../hooks/guard.py)) and finally the release ask ([`release_ask`](../../hooks/guard.py)).

## Invariants

- **Never a silent allow on failure.** The guard's whole value is that a call it could not judge is shown to a person. A new code path that can raise must stay inside `main`'s `try`, whose handler turns the exception into an `ask`.
- **Values are expanded with the map from before the segment.** `_segment_verdict` copies `assigned` into `before` and expands the segment's words with it, so `X=/real/data cmd $X` is judged with what `$X` held before this segment, as the shell does, while the assignment itself still reaches the next segment.
- **Taint flows only along a pipe.** A read-only command over real data marks its output tainted, and the next segment is judged as touching real data only when it is `piped`. A `;` or `&&` clears it.
- **The working folder is tracked, not guessed.** Relative paths are resolved against the absolute folder that an earlier `cd`, `Set-Location` or `pushd` segment named. Until then, and after a `cd` to `-` or to a variable, the absolute location is unknown and nothing is resolved, so the path checks use the words as written. The project-relative form (`Location.relative`) is tracked alongside and is what the managed-files rule reads.
- **`git` and `gh` are never judged as writing real data or the store.** Their own rules (managed files, publishing, the release ask) cover them; naming a real-data or store path in a git command is not a write to it.
- **The store is judged like real data, with its own message.** In a linked project the clone's store and the stores' home (`DEVFLOW_HOME`, else `~/.devflow`) join the real-data roots for every write check, including redirects, copy destinations and `sort -o`; a refusal whose path, or whose piped read, reached a store root names the store instead of real data.

## Recipe

Adding a wrapper command, or a shell construct the splitter must see through:

1. Extend [`_strip_wrappers`](../../hooks/guard.py) for a launcher, [`_inner_command`](../../hooks/guard.py) for a nested shell, or [`_split`](../../hooks/guard.py) / [`parse_words`](../../hooks/guard.py) for syntax.
2. Add a refusal case to `TestGuardRefuses` that only the change makes pass (for example, writing real data through the new wrapper), and an allow case to `TestGuardAllows` that shows ordinary use still goes through.

Adding an MCP tool that runs code:

1. Widen the PreToolUse matcher in `hooks/hooks.json` (an anchored regular expression; keep `Write` from matching `TodoWrite`) and leave the gate command as it is.
2. In [`decide`](../../hooks/guard.py), match the tool's name and judge each field that holds code or a path: shell code through [`command_verdict`](../../hooks/guard.py), a path through [`file_verdict`](../../hooks/guard.py). A field the guard cannot read (another language, an unknown key, a wrong type) asks "not checked"; never allow it.
3. Test that each verdict equals the `Bash` or `PowerShell` verdict for the same command, that unreadable code asks, and, in `TestGuardHookCommand`, that the matcher covers the tool's name forms and not an unrelated tool; add its row to `docs/BEHAVIOUR.md`.

Adding a rule:

1. Read its config in [`rules_from`](../../hooks/guard.py) and add the field to [`Rules`](../../hooks/guard.py), with a default that keeps a config without the key working (`TestMinimalConfig`).
2. Apply it in [`_segment_verdict`](../../hooks/guard.py) at the place in the order where its inputs are ready (after expansion and location for anything that reads paths), and in [`file_verdict`](../../hooks/guard.py) if file tools can break it too.
3. Test deny, ask and allow cases against the RYOS-shaped config, `TestAnotherProject` and `TestMinimalConfig`, and add its row to `docs/BEHAVIOUR.md`.

## Gotchas

- **cmd has one quote character and `^` for escapes; PowerShell uses a backtick and doubles a single quote inside single quotes.** A change to quoting in `_split` or `parse_words` has to keep all three shells; a test in one shell proves nothing about the others.
- **A lone `&` is a separator in bash and cmd but not in PowerShell**, where it is the call operator. `_split` keeps it in the text for PowerShell, and `_strip_wrappers` drops a leading `&` word.
- **A substitution (`$(...)` or a bash backtick) is not run by the guard.** It can only be judged by what it might name, which is why a substitution that may build a path into real data or the store is denied unless the command is read-only. That check matches a root's parent folder, so it takes the store but not the stores' home, whose parent is the user's profile.
- **A protected store root that equals or holds the project folder is dropped** ([`rules_from`](../../hooks/guard.py)), so a `DEVFLOW_HOME` set above the clone does not refuse every write in it.
- **The store roots get glob matching that real data does not.** A glob inside an interpreter's string is matched token by token ([`_globs_reach`](../../hooks/guard.py)), so `glob.glob('C:/Users/*/.devflow')` in a `python -c` reaches the store though no shell word is a path, and a glob in a redirect, copy destination or `sort -o` target counts as a write into the store ([`is_read_only`](../../hooks/guard.py)'s `globbed`). Both are applied to the store roots only, so real-data verdicts are the same in-repo and linked.

## Flagged / unverified

- Whether Claude Code anchors a regex matcher itself, and whether older context-mode versions used other tool names than `mcp__plugin_context-mode_context-mode__ctx_*` or `mcp__<server>__ctx_*`, is not checked: the matcher is anchored explicitly, and the names come from context-mode 2.2.7 (`d4da3c7`). One real context-mode call in a devflow project has not yet confirmed the hook starts under this matcher.
