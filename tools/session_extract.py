from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterator, NamedTuple

HOOKS_DIR = str(Path(__file__).resolve().parents[1] / "hooks")
if HOOKS_DIR not in sys.path:
    sys.path.insert(0, HOOKS_DIR)

import devflow_store
import guard

KEPT_TYPES = ("user", "assistant")
HOOK_EVENTS = ("SessionStart",)
HOOK_LIMIT = 1500
USER_LIMIT = 2000
ASSISTANT_LIMIT = 1500
SIDECHAIN_LIMIT = 400
RESULT_LIMIT = 300
CALL_LIMIT = 300
NOISE = re.compile(r"<(system-reminder|ide_[a-z_]+|command-(?!name>|args>)[a-z]+|local-command-[a-z]+)>.*?</\1>",
                   re.DOTALL)
COMMAND_TAGS = re.compile(r"</?command-(?:name|args)>")
PATH_KEYS = ("file_path", "notebook_path", "path")
SCRIPT_SUFFIXES = (".py", ".sh", ".bash", ".ps1", ".psm1", ".bat", ".cmd", ".js", ".mjs", ".cjs",
                   ".ts", ".rb", ".pl")
SKIPPED_DIRS = {".git", "node_modules", "site-packages", "dist-packages", "__pycache__", ".venv",
                "venv", ".tox", ".cache", ".mypy_cache", ".pytest_cache", ".ruff_cache"}
UNWRITTEN_MARKS = (".git", "pyvenv.cfg", "CACHEDIR.TAG", "Local State", "base_library.zip")
SCRIPT_LIMIT = 6000
SCRIPT_READ_LIMIT = 1_000_000
SCRIPTS_PER_SESSION = 30
SCRATCHPAD = re.compile(r"((?:[A-Za-z]:)?[\\/](?:[^\s\"'`|;&<>]*[\\/])?scratchpad)(?=[\\/\s\"'`]|$)",
                        re.IGNORECASE)
WORD_SPLIT = re.compile(r"[\s\"'`|;&<>(){}\[\]=,:]+")
GIT_BASH_DRIVE = re.compile(r"^/([A-Za-z])/")
INSTRUCTION_DIRS = ("skills", "agents", "references")
RECORD_NAME = "session-review.json"


class Extract(NamedTuple):
    session_id: str
    branches: tuple[str, ...]
    first: str
    last: str
    lines: tuple[str, ...]
    sources: tuple[int, ...] = ()
    named: tuple[str, ...] = ()


class ScriptContext(NamedTuple):
    temp_root: Path
    project: Path | None
    rules: Any
    copies: dict
    refused: str = ""


class Script(NamedTuple):
    path: Path
    size: int
    text: str
    mtime: float


def folder_names(project: str) -> list[str]:
    narrow = re.sub(r"[:\\/]", "-", project.rstrip("\\/"))
    wide = re.sub(r"[^A-Za-z0-9]", "-", project.rstrip("\\/"))
    return [narrow] if narrow == wide else [narrow, wide]


def sessions_folder(source: str, projects_root: Path) -> Path | None:
    path = Path(source)
    if path.is_dir() and any(path.glob("*.jsonl")):
        return path
    if not projects_root.is_dir():
        return None
    existing = {child.name.casefold(): child for child in projects_root.iterdir() if child.is_dir()}
    for name in folder_names(source) + folder_names(str(path.resolve())):
        if name.casefold() in existing:
            return existing[name.casefold()]
    return None


def recent_sessions(folder: Path, count: int, exclude: str = "") -> list[Path]:
    files = [f for f in folder.glob("*.jsonl") if f.stem != exclude]
    files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    return files[:count]


def squash(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[:limit - 1] + "…"


def clean_text(text: str) -> str:
    return COMMAND_TAGS.sub(" ", NOISE.sub("", text))


def tool_summary(name: str, params: Any) -> str:
    if not isinstance(params, dict):
        return squash(name, CALL_LIMIT)
    if isinstance(params.get("command"), str):
        detail = params["command"]
    elif name == "Agent":
        detail = " | ".join(str(params[key]) for key in ("subagent_type", "model", "description")
                            if params.get(key))
    elif name == "Skill":
        detail = " ".join(str(params[key]) for key in ("skill", "args") if params.get(key))
    elif name in ("Grep", "Glob"):
        detail = " in ".join(str(params[key]) for key in ("pattern", "path") if params.get(key))
    else:
        detail = next((str(params[key]) for key in PATH_KEYS if params.get(key)), "")
        if not detail:
            detail = next((v for v in params.values() if isinstance(v, str)), "")
    return squash(f"{name}: {detail}" if detail else name, CALL_LIMIT)


def result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(part.get("text", "") for part in content
                        if isinstance(part, dict) and part.get("type") == "text")
    return ""


def render_parts(kind: str, content: Any, sidechain: bool) -> Iterator[str]:
    limit = SIDECHAIN_LIMIT if sidechain else USER_LIMIT if kind == "user" else ASSISTANT_LIMIT
    tag = "U" if kind == "user" else "A"
    parts = [{"type": "text", "text": content}] if isinstance(content, str) else content
    if not isinstance(parts, list):
        return
    for part in parts:
        if not isinstance(part, dict):
            continue
        part_type = part.get("type")
        if part_type == "text" and isinstance(part.get("text"), str):
            text = squash(clean_text(part["text"]), limit)
            if text:
                yield f"{tag}: {text}"
        elif part_type == "tool_use" and isinstance(part.get("name"), str):
            yield f"T: {tool_summary(part['name'], part.get('input'))}"
        elif part_type == "tool_result":
            text = squash(result_text(part.get("content")), RESULT_LIMIT)
            marker = "R!" if part.get("is_error") else "R"
            yield f"{marker}: {text}" if text else f"{marker}:"


def scratchpad_mentions(params: Any) -> list[str]:
    if not isinstance(params, dict):
        return []
    texts = [params[key] for key in ("command", *PATH_KEYS) if isinstance(params.get(key), str)]
    found = []
    for text in texts:
        for match in SCRATCHPAD.finditer(text):
            path = match.group(1)
            if os.name == "nt":
                path = GIT_BASH_DRIVE.sub(lambda drive: f"{drive.group(1).upper()}:/", path)
            if path not in found:
                found.append(path)
    return found


def hook_line(record: dict) -> str | None:
    attachment = record.get("attachment")
    if not isinstance(attachment, dict) or attachment.get("type") != "hook_success":
        return None
    event = attachment.get("hookEvent")
    stdout = attachment.get("stdout")
    if event not in HOOK_EVENTS or not isinstance(stdout, str):
        return None
    text = squash(stdout, HOOK_LIMIT)
    return f"H: {event}: {text}" if text else None


def numbered_records(path: Path) -> Iterator[tuple[int, dict]]:
    with path.open(encoding="utf-8", errors="replace") as handle:
        for number, raw in enumerate(handle, start=1):
            try:
                record = json.loads(raw)
            except ValueError:
                continue
            if isinstance(record, dict):
                yield number, record


def read_records(path: Path) -> Iterator[dict]:
    for _, record in numbered_records(path):
        yield record


def extract_session(path: Path) -> Extract | None:
    lines: list[str] = []
    sources: list[int] = []
    branches: list[str] = []
    stamps: list[str] = []
    named: list[str] = []
    session_id = path.stem
    has_turns = False
    for number, record in numbered_records(path):
        sidechain = bool(record.get("isSidechain"))
        if record.get("type") == "attachment":
            hook = hook_line(record)
            if hook is None:
                continue
            found = [hook]
        elif record.get("type") in KEPT_TYPES:
            message = record.get("message")
            if not isinstance(message, dict):
                continue
            found = list(render_parts(record["type"], message.get("content"), sidechain))
            has_turns = has_turns or bool(found)
            content = message.get("content")
            for part in content if isinstance(content, list) else []:
                if isinstance(part, dict) and part.get("type") == "tool_use":
                    named.extend(p for p in scratchpad_mentions(part.get("input")) if p not in named)
        else:
            continue
        prefix = "[sub] " if sidechain else ""
        lines.extend(prefix + line for line in found)
        sources.extend(number for _ in found)
        if isinstance(record.get("timestamp"), str):
            stamps.append(record["timestamp"])
        branch = record.get("gitBranch")
        if isinstance(branch, str) and branch and branch not in branches:
            branches.append(branch)
        if isinstance(record.get("sessionId"), str):
            session_id = record["sessionId"]
    if not has_turns:
        return None
    return Extract(session_id, tuple(branches), min(stamps, default=""), max(stamps, default=""),
                   tuple(lines), tuple(sources), tuple(named))


def numbered_line(line: str, number: int) -> str:
    return f"L{number} {line}"


def inside(path: Path, folder: Path | None) -> bool:
    if folder is None:
        return False
    try:
        path.relative_to(folder.resolve())
    except ValueError:
        return False
    return True


def find_scratchpads(extract: Extract, temp_root: Path, project: Path | None) -> list[Path]:
    candidates = [Path(name) for name in extract.named]
    if extract.session_id:
        try:
            candidates.extend(sorted(temp_root.glob(f"*/{glob.escape(extract.session_id)}/scratchpad")))
        except OSError:
            pass
    found: list[Path] = []
    for candidate in candidates:
        try:
            if not candidate.is_dir():
                continue
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved.name.lower() != "scratchpad" or inside(resolved, project) or resolved in found:
            continue
        found.append(resolved)
    return found


def secret_rules(config: dict, env: Any = None) -> Any:
    return guard.rules_from(config, os.environ if env is None else env)


def names_secret(path: Path, text: str, rules: Any) -> bool:
    keys = rules.places.keys
    expanded = guard.expand_refs(text, rules.places.refs, {})
    if (rules.key_end.search(path.name)
            or guard.names_place(guard.flat(str(path)), keys)
            or rules.key_path.search(text)
            or rules.key_path.search(expanded)):
        return True
    for form in (text, expanded):
        if guard.names_place(guard.flat(form), keys):
            return True
        if any(rules.key_word.match(word) for word in WORD_SPLIT.split(form)):
            return True
    return False


def project_copies(project: Path | None) -> dict[str, list[Path]]:
    if project is None:
        return {}
    try:
        done = subprocess.run(["git", "-C", str(project), "-c", "core.quotePath=false", "ls-files", "-z"],
                              capture_output=True)
    except OSError:
        return {}
    if done.returncode != 0:
        return {}
    copies: dict[str, list[Path]] = {}
    for name in done.stdout.decode("utf-8", "replace").split("\0"):
        if name:
            copies.setdefault(Path(name).name, []).append(project / name)
    return copies


def is_project_copy(name: str, data: bytes, copies: dict[str, list[Path]]) -> bool:
    for tracked in copies.get(name, []):
        try:
            if tracked.stat().st_size == len(data) and tracked.read_bytes() == data:
                return True
        except OSError:
            continue
    return False


def unwritten_folder(root: str, name: str) -> bool:
    lowered = name.lower()
    if lowered in SKIPPED_DIRS:
        return True
    if os.path.basename(root).lower() == "build" and (lowered == "lib" or lowered.startswith("lib.")):
        return True
    return any(os.path.exists(os.path.join(root, name, mark)) for mark in UNWRITTEN_MARKS)


def scratchpad_scripts(folder: Path, copies: dict[str, list[Path]]) -> list[Script]:
    found: list[Script] = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not unwritten_folder(root, d))
        for name in sorted(files):
            path = Path(root) / name
            if not name.lower().endswith(SCRIPT_SUFFIXES):
                continue
            try:
                if path.is_symlink():
                    continue
                stat = path.stat()
                with path.open("rb") as handle:
                    data = handle.read(SCRIPT_READ_LIMIT)
            except OSError:
                continue
            if b"\0" in data:
                continue
            if stat.st_size <= SCRIPT_READ_LIMIT and is_project_copy(name, data, copies):
                continue
            found.append(Script(path, stat.st_size, data.decode("utf-8", errors="replace"),
                                stat.st_mtime))
    return found


def render_scripts(scripts: list[Script], rules: Any) -> list[str]:
    ranked = sorted(scripts, key=lambda s: (-s.mtime, str(s.path)))
    shown = sorted(ranked[:SCRIPTS_PER_SESSION], key=lambda s: str(s.path))
    lines: list[str] = []
    for script in shown:
        if names_secret(script.path, script.text, rules):
            lines.append(f"script: {script.path}  left out: it names a secret ({rules.secret_names})")
            continue
        if len(script.text) > SCRIPT_LIMIT:
            lines.append(f"script: {script.path}  ({script.size} bytes, cut at {SCRIPT_LIMIT} characters)")
            text = script.text[:SCRIPT_LIMIT]
        else:
            lines.append(f"script: {script.path}  ({script.size} bytes)")
            text = script.text
        lines.extend(text.splitlines())
    if len(ranked) > SCRIPTS_PER_SESSION:
        lines.append(f"scripts: {len(ranked) - SCRIPTS_PER_SESSION} more left out, past the newest "
                     f"{SCRIPTS_PER_SESSION}")
    return lines


def session_scripts(extract: Extract, context: ScriptContext) -> tuple[str, list[str]]:
    if context.refused:
        return f"scratchpad: scripts left out: the devflow config cannot be read ({context.refused})", []
    folders = find_scratchpads(extract, context.temp_root, context.project)
    if not folders:
        return (f"scratchpad: none found (none named by this session's tool calls or under "
                f"{context.temp_root})"), []
    scripts: dict[Path, Script] = {}
    for folder in folders:
        for script in scratchpad_scripts(folder, context.copies):
            scripts.setdefault(script.path, script)
    return "scratchpad: " + "; ".join(str(folder) for folder in folders), \
        render_scripts(list(scripts.values()), context.rules)


def render(extract: Extract, source: Path | None = None,
           scripts: tuple[str, list[str]] | None = None) -> str:
    legend = "lines: U user, A assistant, T tool call, R tool result (R! an error), H hook output, [sub] a subagent"
    header = [f"session: {extract.session_id}",
              f"branch: {', '.join(extract.branches) or 'unknown'}",
              f"time: {extract.first} to {extract.last}"]
    body = list(extract.lines)
    tail: list[str] = []
    if scripts is not None:
        header.append(scripts[0])
        legend += "; script: a scratchpad script, its text below"
        tail = [""] + scripts[1] if scripts[1] else []
    if source is not None:
        header.append(f"source: {source.resolve()}")
        legend += "; L<n> its line in the source file"
        body = [numbered_line(line, number) for line, number in zip(extract.lines, extract.sources)]
    return "\n".join(header + [legend, ""] + body + tail) + "\n"


def script_context(source: str, folder: Path, temp_root: Path) -> ScriptContext:
    project = None if Path(source) == folder else Path(source)
    config: dict = {}
    if project is not None:
        try:
            found = devflow_store.find(project)
        except (OSError, ValueError) as error:
            return ScriptContext(temp_root, project, None, {}, str(error))
        config = found.config if found else {}
    return ScriptContext(temp_root, project, secret_rules(config), project_copies(project))


def write_extracts(files: list[Path], out: Path, numbered: bool = False,
                   scripts: ScriptContext | None = None) -> list[tuple[Path, int]]:
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for path in files:
        extract = extract_session(path)
        if extract is None:
            continue
        target = out / f"{path.stem}.txt"
        attached = session_scripts(extract, scripts) if scripts is not None else None
        target.write_text(render(extract, path if numbered else None, attached),
                          encoding="utf-8", newline="\n")
        written.append((target, target.stat().st_size))
    return written


def instruction_roots(plugin: Path) -> list[tuple[str, Path]]:
    marketplace = plugin / ".claude-plugin" / "marketplace.json"
    roots: list[tuple[str, Path]] = []
    try:
        entries = json.loads(marketplace.read_text(encoding="utf-8-sig")).get("plugins")
    except (OSError, ValueError, AttributeError):
        entries = None
    for entry in entries if isinstance(entries, list) else []:
        if (isinstance(entry, dict) and isinstance(entry.get("name"), str)
                and isinstance(entry.get("source"), str) and entry["source"].startswith("./")):
            roots.append((entry["name"], plugin / entry["source"]))
    if roots:
        return roots
    name = plugin.resolve().name
    try:
        manifest = json.loads((plugin / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8-sig"))
        if isinstance(manifest.get("name"), str):
            name = manifest["name"]
    except (OSError, ValueError, AttributeError):
        pass
    return [(name, plugin)]


def instruction_files(plugin: Path, project: Path) -> list[tuple[str, Path, int]]:
    found: dict[Path, tuple[str, Path, int]] = {}

    def add(key: str, path: Path) -> None:
        try:
            resolved = path.resolve()
            size = path.stat().st_size
        except OSError:
            return
        found.setdefault(resolved, (key, path, size))

    for name, root in instruction_roots(plugin):
        for folder in INSTRUCTION_DIRS:
            for path in sorted((root / folder).rglob("*.md")):
                relative = path.relative_to(root)
                if "vendor" not in relative.parts and path.is_file():
                    add(f"{name}/{relative.as_posix()}", path)
    skills = project / ".claude" / "skills"
    for path in sorted(skills.rglob("*.md")):
        if path.is_file():
            add(f"project/.claude/skills/{path.relative_to(skills).as_posix()}", path)
    return sorted(found.values(), key=lambda item: item[0])


def instruction_record(files: list[tuple[str, Path, int]]) -> dict:
    return {"files": {key: hashlib.sha256(path.read_bytes()).hexdigest() for key, path, _ in files}}


def read_record(path: Path) -> dict[str, str] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        files = data["files"]
        if isinstance(files, dict) and all(isinstance(k, str) and isinstance(v, str)
                                           for k, v in files.items()):
            return files
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def list_instructions(plugin: Path, project: Path, out: Path, since: str) -> int:
    files = instruction_files(plugin, project)
    record = instruction_record(files)
    total = len(files)
    status = None
    if not since or not Path(since).is_file():
        seen: dict[str, str] = {}
        where = f"no record at {since}" if since else "no record given"
        status = f"instructions: first review ({where}): all {total} files to read"
    else:
        found = read_record(Path(since))
        seen = found or {}
        if found is None:
            status = f"instructions: the record {since} cannot be read: all {total} files to read"
    listed = []
    for key, path, size in files:
        hashed = record["files"][key]
        if seen.get(key) == hashed:
            continue
        listed.append(f"{path.resolve()}  {size} bytes  {'changed' if key in seen else 'new'}")
    if status is None:
        status = f"instructions: {len(listed)} of {total} files to read, {total - len(listed)} unchanged since {since}"
    out.mkdir(parents=True, exist_ok=True)
    target = out / RECORD_NAME
    target.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    for line in listed:
        print(line)
    print(status)
    print(f"record: {target}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Shrink recent Claude Code sessions to text.")
    parser.add_argument("source", help="a sessions folder, or the project path")
    parser.add_argument("--count", type=int, default=15)
    parser.add_argument("--out", required=True)
    parser.add_argument("--exclude", default="", help="session id to leave out (the current one)")
    parser.add_argument("--session", default="", help="extract only this session id")
    parser.add_argument("--line-numbers", action="store_true",
                        help="start each line with L<n>, its line in the source file")
    parser.add_argument("--scripts", action="store_true",
                        help="attach each session's scratchpad scripts to its text file")
    parser.add_argument("--temp-root", default=str(Path(tempfile.gettempdir()) / "claude"),
                        help="where scratchpads of the older layout live")
    parser.add_argument("--instructions", default="", metavar="PLUGIN_ROOT",
                        help="list the plugin's skill, agent and reference files and the project's "
                             "own skills with their sizes, and write a record of what it saw")
    parser.add_argument("--since", default="", metavar="RECORD",
                        help="with --instructions: list only the files changed since this record")
    parser.add_argument("--projects-root", default=str(Path.home() / ".claude" / "projects"))
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.since and not args.instructions:
        parser.error("--since needs --instructions")
    if args.instructions:
        plugin = Path(args.instructions)
        if not plugin.is_dir():
            print(f"session_extract: no plugin folder at {args.instructions}")
            return 1
        return list_instructions(plugin, Path(args.source), Path(args.out), args.since)
    folder = sessions_folder(args.source, Path(args.projects_root))
    if folder is None:
        print(f"session_extract: no sessions folder for {args.source}")
        return 1
    if args.session:
        chosen = folder / f"{args.session}.jsonl"
        if not chosen.is_file():
            print(f"session_extract: no session {args.session} in {folder}")
            return 1
        files = [chosen]
    else:
        files = recent_sessions(folder, args.count, args.exclude)
    context = script_context(args.source, folder, Path(args.temp_root)) if args.scripts else None
    written = write_extracts(files, Path(args.out), args.line_numbers, context)
    for target, size in written:
        print(f"{target}  {size} bytes")
    print(f"wrote {len(written)} files from {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
