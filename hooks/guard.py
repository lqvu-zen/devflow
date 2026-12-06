from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple

HOOKS_DIR = os.path.dirname(os.path.abspath(__file__))
if HOOKS_DIR not in sys.path:
    sys.path.insert(0, HOOKS_DIR)

import devflow_store


class Verdict(NamedTuple):
    kind: str
    reason: str = ""


ALLOW = Verdict("allow")


class Places(NamedTuple):
    real_data: tuple[str, ...]
    keys: tuple[str, ...]
    refs: dict[str, str]
    project: str = ""
    store: str = ""
    stores_home: str = ""


class App(NamedTuple):
    commands: frozenset[str]
    modules: tuple[str, ...]
    harmless: tuple[tuple[str, ...], ...]
    isolate_env: tuple[str, ...]
    data_folder: str


class Stamp(NamedTuple):
    path: str
    binds: str
    gate: str = ""
    problem: str = ""


class Rules(NamedTuple):
    name: str
    maintainer: str
    places: Places
    real_data_names: str
    secret_names: str
    key_word: re.Pattern
    key_path: re.Pattern
    key_end: re.Pattern
    managed_paths: tuple[str, ...]
    managed_names: str
    whole_tree: frozenset[str]
    self_guarding: tuple[str, ...]
    maintainer_only: tuple[tuple[str, tuple[str, ...]], ...]
    set_names: tuple[str, ...]
    app: App | None
    ask_release: bool
    release_stamp: Stamp | None = None
    project_dir: str = ""
    linked: bool = False
    store_names: str = ""
    store_config: str = ""
    main_branch: str = "main"
    deadline: float = 0.0
    checked: dict[tuple[str, tuple[tuple[str, str], ...], bool], Verdict] | None = None


class Location:
    def __init__(self, project: str = "") -> None:
        self.project = project
        self.absolute: str | None = None
        self.relative: str | None = ""

    def change(self, target: str | None) -> None:
        if not target or target == "-" or target[0] in "$%":
            self.absolute = None
            self.relative = None
            return
        if _is_absolute(target):
            self.absolute = posixpath.normpath(target)
            self.relative = "" if self.project and self.absolute == self.project else None
            return
        if self.absolute is not None:
            self.absolute = posixpath.normpath(self.absolute + "/" + target)
        if self.relative is not None:
            joined = posixpath.normpath(posixpath.join(self.relative or ".", target))
            self.relative = None if joined.startswith("..") else ("" if joined == "." else joined)

    def resolve(self, word: str) -> str:
        if self.absolute is None or not _looks_relative(word):
            return word
        return posixpath.normpath(self.absolute + "/" + word.replace("\\", "/"))


class Segment(NamedTuple):
    text: str
    words: list[str]
    redirects: list[str]
    body: str
    shell: str
    piped: bool
    substitution: bool


READ_ONLY = frozenset(
    "ls dir cat head tail less more grep rg find stat wc file du sha256sum md5sum echo "
    "printf diff cmp sort get-content gc type get-childitem gci get-item gi test-path "
    "select-string sls get-filehash measure-object select-object where-object format-list "
    "format-table out-string sort-object write-output write-host".split()
)
START_SWITCHES = frozenset({
    "/b", "/wait", "/min", "/max", "/low", "/high", "/normal", "/realtime", "/abovenormal",
    "/belownormal", "/separate", "/shared", "/i", "/d",
})
COPIES = frozenset({"cp", "copy-item", "copy", "cpi", "xcopy", "robocopy"})
FIND_ACTIONS = frozenset({"-delete", "-exec", "-execdir", "-ok", "-okdir"})
INTERPRETERS = frozenset({"python", "python3", "py", "uv", "bash", "sh", "pwsh", "powershell", "node"})
PYTHONS = frozenset({"python", "python3", "py", "pythonw"})
CD_COMMANDS = frozenset({"cd", "set-location", "sl", "chdir", "pushd", "push-location"})
PATTERN_FIRST = frozenset({"grep", "egrep", "fgrep", "rg", "select-string", "sls", "findstr"})
FILE_COMMANDS = (READ_ONLY | COPIES | frozenset({
    "mv", "move", "move-item", "mi", "rm", "del", "erase", "remove-item", "ri", "set-content",
    "sc", "add-content", "ac", "out-file", "tee", "chmod", "icacls", "openssl", "ssh-keygen",
    "scp", "base64", "xxd", "od", "notepad", "code", "gpg", "certutil", "attrib", "ren",
    "rename-item", "new-item", "ni", "touch", "vim", "vi", "nano", "dd", "zip", "7z", "tar",
    "compress-archive", "get-acl", "set-acl", "findstr",
})) - frozenset({"echo", "printf", "write-output", "write-host"})
UV_VALUE_OPTIONS = frozenset({
    "--from",
    "--with", "--with-editable", "--with-requirements", "--extra", "--project",
    "--directory", "--python", "-p", "--group", "--env-file", "--index", "--package",
    "--only-group", "--no-group",
})
DEFAULT_HARMLESS = (("--version",), ("-v",), ("--help",), ("-h",))
DEFAULT_SECRET_EXTENSIONS = ("pem", "key", "p8")
ALWAYS_WHOLE_TREE = frozenset({".", "./", ":/", ":/.", "*"})
REF_NAMES = ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME", "XDG_DATA_HOME",
             "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "TMPDIR", "TEMP", "TMP")
WINDOWS_ALIASES = {"APPDATA": "AppData/Roaming", "LOCALAPPDATA": "AppData/Local"}
READ_TOOLS = frozenset({"Read", "Grep", "Glob"})
CONTEXT_MODE_TOOL = re.compile(r"^mcp__.+__(ctx_\w+)$")
SCRIPT_SHELLS = {"shell": "bash", "sh": "bash", "bash": "bash", "zsh": "bash", "dash": "bash",
                 "ksh": "bash", "powershell": "powershell", "pwsh": "powershell"}
CONTEXT_MODE_KEYS = {
    "ctx_execute": frozenset({"language", "code", "file", "intent", "timeoutMs", "background",
                              "summary"}),
    "ctx_batch": frozenset({"commands", "queries"}),
    "ctx_index": frozenset({"path", "content", "url", "source"}),
}
CONTEXT_MODE_OWN = frozenset({"ctx_search", "ctx_resume", "ctx_stats", "ctx_doctor",
                              "ctx_upgrade", "ctx_purge"})
NEVER = re.compile(r"(?!x)x")
CHECKS_SCRIPT = os.path.join(os.path.dirname(HOOKS_DIR), "tools", "devflow_checks.py")
PUSH_CHECKS = ("version", "comments", "docs")
PUSH_CHECK_SECONDS = 6
PUSH_VALUE_OPTIONS = frozenset({"-o", "--push-option", "--repo", "--receive-pack", "--exec"})
PUSH_UNSCOPED = frozenset({"--all", "--branches", "--mirror", "--tags"})
COMMIT_MOVERS = frozenset({
    "commit", "merge", "cherry-pick", "revert", "rebase", "reset", "pull", "am", "checkout",
    "switch", "branch", "tag", "update-ref", "filter-branch", "filter-repo", "replace",
})
PUSH_PREFIXES = frozenset({"time", "command", "exec", "!", "{", "then", "do", "else"})
UNWRAP_PREFIXES = frozenset({"(", "{", "}", "!", "if", "then", "else", "elif", "do", "while",
                             "until", "time", "command", "exec", "builtin"})
UNWRAP_DEPTH = 3
UNWRAP_LIMIT = 10000
UNWRAP_TURNS = 8
UNWRAP_WORDS = 200
STRICTNESS = {"allow": 0, "ask": 1, "deny": 2}
PUSH_CONFIG_KEYS = ("push.", "remote.", "branch.", "url.")
PUSH_HIDDEN = ("it sits in a subshell, a group, a substitution or after another command, so its "
               "words cannot be read")
CONFIG_VALUE_OPTIONS = frozenset({"-f", "--file", "--blob", "--type", "--default", "--comment",
                                  "--value"})
CONFIG_READS = frozenset({"--get", "--get-all", "--get-regexp", "--get-urlmatch", "--get-color",
                          "--get-colorbool", "-l", "--list"})
CONFIG_WRITES = frozenset({"--add", "--unset", "--unset-all", "--replace-all", "--rename-section",
                           "--remove-section", "-e", "--edit"})

_DRIVE = re.compile(r"(?<![\w.:/~$-])/([a-z])(?=/|$|[\s\"'`;|&)])")
_REF = re.compile(r"%(\w+)%|\$\{env:(\w+)\}|\$env:(\w+)|\$\{(\w+)\}|\$(\w+)", re.IGNORECASE)
_TILDE = re.compile(r"(?<![\w/.~-])~(?=[/\\]|$|[\s\"'])")
_BASH_ASSIGN = re.compile(r"^([A-Za-z_]\w*)=(.*)$", re.DOTALL)
_PATH_TOKEN = re.compile(r"[^\s()',;\"`=]+")
_PS_ASSIGN = re.compile(r"^\s*\$(?:env:)?(\w+)\s*=(?!=)\s*(.*)$", re.DOTALL | re.IGNORECASE)


def normalise(text: str) -> str:
    lowered = text.lower().replace("\\", "/")
    lowered = re.sub(r"/{2,}", "/", lowered)
    return _DRIVE.sub(r"\1:", lowered)


def flat(text: str) -> str:
    return normalise(re.sub(r"[\"'`]", "", text))


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, (list, tuple)):
        return [v for v in value if isinstance(v, str) and v]
    return []


def _ref_names(entries: list[str]) -> list[str]:
    names: list[str] = []
    for entry in entries:
        for match in _REF.finditer(entry):
            name = next(g for g in match.groups() if g).upper()
            if name not in names:
                names.append(name)
    return names


def refs_from_env(env: Mapping[str, str], extra: list[str]) -> dict[str, str]:
    refs: dict[str, str] = {}
    for name in list(REF_NAMES) + extra:
        value = env.get(name) or ""
        if value:
            refs[name.upper()] = value
    home = env.get("USERPROFILE") or env.get("HOME") or ""
    if home:
        refs["HOME"] = home
    return refs


def expand_refs(text: str, refs: Mapping[str, str], assigned: Mapping[str, str]) -> str:
    def replace(match: re.Match) -> str:
        name = next(g for g in match.groups() if g).upper()
        if name in assigned:
            return assigned[name]
        if refs.get(name):
            return refs[name]
        return match.group(0)

    expanded = _REF.sub(replace, text)
    home = refs.get("HOME") or refs.get("USERPROFILE")
    if home:
        expanded = _TILDE.sub(lambda _m: home, expanded)
    return expanded


def roots_from(entries: list[str], refs: Mapping[str, str]) -> tuple[str, ...]:
    variants: list[Mapping[str, str]] = [refs]
    profile = refs.get("USERPROFILE")
    if profile:
        variants.append({**refs, **{k: profile + "/" + v for k, v in WINDOWS_ALIASES.items()}})
    roots: list[str] = []
    for entry in entries:
        for variant in variants:
            expanded = expand_refs(entry, variant, {})
            if _REF.search(expanded) or expanded.startswith("~"):
                continue
            root = normalise(expanded).rstrip("/")
            if root:
                roots.append(root)
    return tuple(dict.fromkeys(roots))


def _relative_form(path: str) -> str:
    form = path.lower().replace("\\", "/").strip()
    while form.startswith("./"):
        form = form[2:]
    return form.rstrip("/")


def _app_from(config: Any) -> App | None:
    if not isinstance(config, Mapping):
        return None
    commands = frozenset(command_name(c) for c in _strings(config.get("commands")))
    modules = tuple(_strings(config.get("modules")))
    if not commands and not modules:
        return None
    harmless_config = config.get("harmless")
    if isinstance(harmless_config, list):
        harmless = tuple(tuple(_strings(p)) for p in harmless_config if _strings(p))
    else:
        harmless = DEFAULT_HARMLESS
    isolate = tuple(n.upper() for n in _strings(config.get("isolate_env")))
    folder = config.get("data_folder") if isinstance(config.get("data_folder"), str) else ""
    return App(commands, modules, harmless, isolate, folder)


def _project_relative(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    form = value.strip().replace("\\", "/")
    if _is_absolute(form.lower()) or re.match(r"^[a-z]:", form.lower()):
        return None
    normal = posixpath.normpath(form)
    if normal == "." or ".." in normal.split("/"):
        return None
    return normal


def _stamp_from(config: Any) -> Stamp | None:
    if config is None:
        return None
    if not isinstance(config, Mapping):
        return Stamp("", "", problem="guard.release_stamp must be an object with `path` and `binds`")
    path = _project_relative(config.get("path"))
    binds = _project_relative(config.get("binds"))
    if path is None or binds is None:
        return Stamp("", "", problem="guard.release_stamp needs `path` and `binds`, both "
                                     "relative to the project and inside it")
    gate = config.get("gate") if isinstance(config.get("gate"), str) else ""
    return Stamp(path, binds, gate.strip())


def _protected_root(value: str, project: str) -> str:
    root = normalise(value).rstrip("/")
    if not root or (project and (project == root or project.startswith(root + "/"))):
        return ""
    return root


def _store_places(store: str | Path | None, env: Mapping[str, str], refs: Mapping[str, str],
                  project: str) -> tuple[str, str, str]:
    if store is None:
        return "", "", ""
    if env.get(devflow_store.HOME_ENV) or not refs.get("HOME"):
        home = str(devflow_store.home(env))
    else:
        home = refs["HOME"] + "/.devflow"
    kept = [(value, _protected_root(value, project)) for value in (str(store), home)]
    names = ", ".join(value for value, root in kept if root)
    return kept[0][1], kept[1][1], names


def rules_from(config: Mapping[str, Any], env: Mapping[str, str],
               store: str | Path | None = None) -> Rules:
    guard_config = config.get("guard") if isinstance(config.get("guard"), Mapping) else {}
    real_entries = _strings(guard_config.get("real_data"))
    secret_dirs = _strings(guard_config.get("secret_dirs"))
    if "secret_extensions" in guard_config:
        extensions = [e.lstrip(".") for e in _strings(guard_config.get("secret_extensions"))]
    else:
        extensions = list(DEFAULT_SECRET_EXTENSIONS)
    app = _app_from(guard_config.get("app"))
    refs = refs_from_env(env, _ref_names(real_entries + secret_dirs)
                         + list(app.isolate_env if app else ())
                         + ([devflow_store.HOME_ENV] if store is not None else []))
    project = normalise(env.get("CLAUDE_PROJECT_DIR") or "")
    project = posixpath.normpath(project) if project else ""
    store_root, stores_home, store_names = _store_places(store, env, refs, project)
    places = Places(roots_from(real_entries, refs), roots_from(secret_dirs, refs), refs,
                    project, store_root, stores_home)
    if extensions:
        alternatives = "|".join(re.escape(e) for e in extensions)
        key_word = re.compile(rf"^.*[\w-]\.({alternatives})$", re.IGNORECASE)
        key_path = re.compile(rf"[/\\~][\w.-]*[\w-]\.({alternatives})(?![\w(])", re.IGNORECASE)
        key_end = re.compile(rf"\.({alternatives})$", re.IGNORECASE)
    else:
        key_word = key_path = key_end = NEVER
    status_file = config.get("status_file") if isinstance(config.get("status_file"), str) \
        else "docs/STATUS.md"
    plans_dir = config.get("plans_dir") if isinstance(config.get("plans_dir"), str) \
        else "docs/plans"
    managed = tuple(p for p in (_relative_form(status_file), _relative_form(plans_dir)) if p)
    whole_tree = set(ALWAYS_WHOLE_TREE)
    for path in managed:
        if "/" in path:
            top = path.split("/", 1)[0]
            whole_tree.update({top, top + "/", "./" + top, "./" + top + "/"})
    maintainer_only: list[tuple[str, tuple[str, ...]]] = []
    for item in guard_config.get("maintainer_only") or []:
        if isinstance(item, Mapping) and _strings(item.get("script")):
            maintainer_only.append((_relative_form(_strings(item.get("script"))[0]),
                                    tuple(_strings(item.get("subcommands")))))
    set_names = tuple(dict.fromkeys(list(app.isolate_env if app else ())
                                    + _ref_names(real_entries)))
    return Rules(
        name=config.get("name") if isinstance(config.get("name"), str) else "the project",
        maintainer=config.get("maintainer") if isinstance(config.get("maintainer"), str)
        else "the maintainer",
        places=places,
        real_data_names=", ".join(real_entries),
        secret_names=", ".join(secret_dirs + ["*." + e for e in extensions]),
        key_word=key_word,
        key_path=key_path,
        key_end=key_end,
        managed_paths=managed,
        managed_names=" and ".join(
            p for p in (status_file, plans_dir.rstrip("/\\") + "/" if plans_dir else "") if p),
        whole_tree=frozenset(whole_tree),
        self_guarding=tuple(_relative_form(s) for s in
                            _strings(guard_config.get("self_guarding_scripts"))),
        maintainer_only=tuple(maintainer_only),
        set_names=set_names,
        app=app,
        ask_release=guard_config.get("ask_release", True) is not False,
        release_stamp=_stamp_from(guard_config.get("release_stamp")),
        project_dir=env.get("CLAUDE_PROJECT_DIR") or "",
        linked=store is not None,
        store_names=store_names,
        store_config=os.path.join(str(store), ".claude", "devflow.json") if store is not None
        else "",
        main_branch=config.get("main_branch") if isinstance(config.get("main_branch"), str)
        else "main",
    )


def store_roots(places: Places) -> tuple[str, ...]:
    return tuple(root for root in (places.store, places.stores_home) if root)


def names_place(text: str, roots: tuple[str, ...] | list[str]) -> bool:
    for root in roots:
        if not root:
            continue
        for match in re.finditer(re.escape(root), text):
            end = match.end()
            if end == len(text) or not re.match(r"[\w.-]", text[end]):
                return True
    return False


def names_key_path(text: str, rules: Rules) -> bool:
    return bool(rules.key_path.search(text))


def glob_names_place(text: str, roots: tuple[str, ...] | list[str]) -> bool:
    if not any(c in text for c in "*?["):
        return False
    parts = text.split("/")
    for root in roots:
        root_parts = root.split("/")
        if root_parts != [""] and len(parts) >= len(root_parts) and all(
                fnmatch.fnmatchcase(r, p) for p, r in zip(parts, root_parts)):
            return True
    return False


def hides_real_data(text: str, roots: tuple[str, ...]) -> bool:
    return any(root.rsplit("/", 1)[0] in text for root in roots if "/" in root)


def _file_operands(words: list[str]) -> list[str]:
    name = command_name(words[0])
    args = words[1:]
    if name not in PATTERN_FIRST:
        return [w for w in args if not w.startswith("-")]
    operands: list[str] = []
    pattern_given = False
    index = 0
    while index < len(args):
        word = args[index]
        lowered = word.lower()
        if lowered in ("-e", "--regexp", "-pattern"):
            pattern_given = True
            index += 2
            continue
        if lowered in ("-f", "--file", "-path", "-literalpath"):
            if index + 1 < len(args):
                operands.append(args[index + 1])
            pattern_given = pattern_given or lowered in ("-f", "--file")
            index += 2
            continue
        if not word.startswith("-"):
            if pattern_given:
                operands.append(word)
            pattern_given = True
        index += 1
    return operands


def names_key_file(words: list[str], redirects: list[str], rules: Rules) -> bool:
    if any(rules.key_word.match(r) or names_key_path(r, rules) for r in redirects):
        return True
    if not words or command_name(words[0]) in ("git", "gh"):
        return False
    if any(names_key_path(w, rules) for w in words):
        return True
    if command_name(words[0]) not in FILE_COMMANDS:
        return False
    return any(rules.key_word.match(w) for w in _file_operands(words))


def _is_absolute(path: str) -> bool:
    return bool(re.match(r"^([a-z]:/|/|~)", path))


def _looks_relative(word: str) -> bool:
    return bool(word) and not re.match(r"^([a-zA-Z]:[/\\]|[/\\~$%-]|\w+://)", word)


def command_name(word: str) -> str:
    base = word.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return base[:-4] if base.endswith(".exe") else base


def _escape_char(shell: str) -> str:
    return {"bash": "\\", "powershell": "`", "cmd": "^"}[shell]


def parse_words(text: str, shell: str) -> tuple[list[str], list[str]]:
    words: list[str] = []
    redirects: list[str] = []
    cur: list[str] = []
    started = False
    quote = ""
    target_next = False
    esc = _escape_char(shell)
    quotes = "\"" if shell == "cmd" else "\"'"
    i, n = 0, len(text)

    def finish() -> None:
        nonlocal cur, started, target_next
        if started:
            word = "".join(cur)
            if target_next:
                redirects.append(word)
                target_next = False
            else:
                words.append(word)
        cur = []
        started = False

    while i < n:
        c = text[i]
        if quote:
            if c == quote:
                if shell == "powershell" and quote == "'" and i + 1 < n and text[i + 1] == "'":
                    cur.append("'")
                    i += 2
                    continue
                quote = ""
            elif quote == "\"" and shell == "bash" and c == "\\" and i + 1 < n and text[i + 1] in "\"\\$`":
                cur.append(text[i + 1])
                i += 2
                continue
            elif quote == "\"" and shell == "powershell" and c == "`" and i + 1 < n:
                cur.append(text[i + 1])
                i += 2
                continue
            else:
                cur.append(c)
            i += 1
            continue
        if c == esc and i + 1 < n:
            if text[i + 1] == "\n":
                i += 2
                continue
            cur.append(c)
            cur.append(text[i + 1])
            started = True
            i += 2
            continue
        if c in quotes:
            quote = c
            started = True
            i += 1
            continue
        if c.isspace():
            finish()
            i += 1
            continue
        if c == ">":
            prefix = "".join(cur)
            if started and prefix not in ("1", "2", "3", "&", "*"):
                finish()
            else:
                cur = []
                started = False
            while i < n and text[i] == ">":
                i += 1
            if i + 1 < n and text[i] == "&" and text[i + 1].isdigit():
                i += 2
                continue
            target_next = True
            continue
        if c == "<":
            finish()
            i += 1
            continue
        cur.append(c)
        started = True
        i += 1
    finish()
    return words, redirects


def _heredoc_delimiter(text: str, i: int) -> tuple[str, int] | None:
    j = i + 2
    if j < len(text) and text[j] == "<":
        return None
    if j < len(text) and text[j] == "-":
        j += 1
    while j < len(text) and text[j] in " \t":
        j += 1
    quote = text[j] if j < len(text) and text[j] in "'\"" else ""
    if quote:
        j += 1
    start = j
    while j < len(text) and (text[j].isalnum() or text[j] == "_"):
        j += 1
    if j == start:
        return None
    word = text[start:j]
    if quote and j < len(text) and text[j] == quote:
        j += 1
    return word, j


def _split(command: str, shell: str) -> list[tuple[str, str, bool]]:
    pieces: list[tuple[str, str, bool]] = []
    buf: list[str] = []
    bodies: list[str] = []
    pending: list[str] = []
    quote = ""
    piped = False
    esc = _escape_char(shell)
    quotes = "\"" if shell == "cmd" else "\"'"
    i, n = 0, len(command)

    def flush(next_piped: bool) -> None:
        nonlocal buf, bodies, piped
        text = "".join(buf).strip()
        if text:
            pieces.append((text, "\n".join(bodies), piped))
        buf = []
        bodies = []
        piped = next_piped

    def read_bodies(at: int) -> int:
        lines = command[at:].split("\n")
        consumed = 0
        index = 0
        while pending and index < len(lines):
            delimiter = pending[0]
            body: list[str] = []
            while index < len(lines):
                line = lines[index]
                consumed += len(line) + 1
                index += 1
                if line.strip() == delimiter:
                    break
                body.append(line)
            bodies.append("\n".join(body))
            pending.pop(0)
        return min(at + consumed, n)

    while i < n:
        c = command[i]
        if c == "\n" and pending:
            buf.append("\n")
            i = read_bodies(i + 1)
            if not quote:
                flush(False)
            continue
        if quote:
            if c == quote:
                quote = ""
            elif quote == "\"" and c == esc and shell != "cmd" and i + 1 < n:
                buf.append(command[i:i + 2])
                i += 2
                continue
            elif shell == "bash" and quote == "\"" and command.startswith("<<", i):
                found = _heredoc_delimiter(command, i)
                if found:
                    pending.append(found[0])
                    buf.append(command[i:found[1]])
                    i = found[1]
                    continue
            buf.append(c)
            i += 1
            continue
        if c == esc and i + 1 < n:
            if command[i + 1] == "\n":
                i += 2
                continue
            buf.append(command[i:i + 2])
            i += 2
            continue
        if c in quotes:
            quote = c
            buf.append(c)
            i += 1
            continue
        if shell == "bash" and command.startswith("<<", i):
            found = _heredoc_delimiter(command, i)
            if found:
                pending.append(found[0])
                buf.append(command[i:found[1]])
                i = found[1]
                continue
        if c in "\n;":
            flush(False)
            i += 1
            continue
        if command.startswith("&&", i) or command.startswith("||", i):
            flush(False)
            i += 2
            continue
        if c == "|":
            flush(True)
            i += 1
            continue
        if c == "&":
            before = command[i - 1] if i else ""
            after = command[i + 1] if i + 1 < n else ""
            if before in "<>" and before or after == ">" or shell == "powershell":
                buf.append(c)
                i += 1
                continue
            flush(False)
            i += 1
            continue
        buf.append(c)
        i += 1
    flush(False)
    return pieces


def _strip_wrappers(words: list[str]) -> list[str]:
    while words:
        name = command_name(words[0])
        if words[0] == "&":
            words = words[1:]
        elif name == "nohup":
            words = words[1:]
        elif name == "env":
            words = words[1:]
            while words and words[0].startswith("-"):
                words = words[2:] if words[0] in ("-u", "--unset") else words[1:]
        elif name == "timeout" and len(words) > 1:
            rest = words[1:]
            while rest and rest[0].startswith("-"):
                rest = rest[2:] if rest[0] in ("-k", "-s", "--signal", "--kill-after") else rest[1:]
            words = rest[1:] if rest else []
        elif name == "start-process":
            rest = []
            skip = False
            for word in words[1:]:
                lowered = word.lower()
                if skip:
                    skip = False
                    continue
                if lowered in ("-filepath", "-argumentlist", "-wait", "-nonewwindow", "-passthru"):
                    continue
                if lowered in ("-windowstyle", "-workingdirectory", "-redirectstandardoutput",
                               "-redirectstandarderror", "-redirectstandardinput", "-verb"):
                    skip = True
                    continue
                rest.append(word)
            words = rest
        elif name == "start":
            rest = words[1:]
            while rest and (rest[0] == "" or rest[0].lower() in START_SWITCHES):
                rest = rest[2:] if rest[0].lower() == "/d" else rest[1:]
            words = rest
        elif name in ("invoke-item", "ii"):
            words = [w for w in words[1:] if w.lower() not in ("-path", "-literalpath")]
            if not words:
                return words
        else:
            return words
    return words


def _inner_command(words: list[str]) -> tuple[str, str] | None:
    if not words:
        return None
    name = command_name(words[0])
    lowered = [w.lower() for w in words]
    if name == "cmd":
        for index, word in enumerate(lowered[1:], start=1):
            if word in ("/c", "/k", "//c", "//k"):
                return " ".join(words[index + 1:]), "cmd"
        return None
    if name in ("powershell", "pwsh"):
        for index, word in enumerate(lowered[1:], start=1):
            if word in ("-command", "-c", "/c", "-com", "-comm"):
                return " ".join(words[index + 1:]), "powershell"
        return None
    if name in ("bash", "sh"):
        for index, word in enumerate(lowered[1:], start=1):
            if word.startswith("-") and not word.startswith("--") and word.endswith("c"):
                if index + 1 < len(words):
                    return words[index + 1], "bash"
        return None
    return None


def segments(command: str, shell: str, depth: int = 0) -> list[Segment]:
    result: list[Segment] = []
    for text, body, piped in _split(command, shell):
        words, redirects = parse_words(text, shell)
        words = _strip_wrappers(words)
        substitution = "$(" in text or (shell == "bash" and "`" in text)
        inner = _inner_command(words) if depth < 2 else None
        if inner is not None:
            inner_segments = segments(inner[0], inner[1], depth + 1)
            if inner_segments:
                first = inner_segments[0]
                inner_segments[0] = first._replace(piped=piped,
                                                   redirects=first.redirects + redirects)
                result.extend(inner_segments)
                continue
        result.append(Segment(text, words, redirects, body, shell, piped, substitution))
    return result


def _assignment_value(raw: str, refs: Mapping[str, str], assigned: Mapping[str, str]) -> str:
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return expand_refs(value, refs, assigned)


def assignments(segment: Segment, refs: Mapping[str, str],
                assigned: dict[str, str]) -> tuple[list[str], bool]:
    words = list(segment.words)
    if segment.shell == "powershell" and words:
        match = _PS_ASSIGN.match(segment.text)
        if match and words[0].startswith("$"):
            name, rhs = match.group(1).upper(), match.group(2)
            rhs_words, _ = parse_words(rhs, "powershell")
            pure = len(rhs_words) <= 1 and (not rhs.strip() or rhs.strip()[0] in "\"'$0123456789@")
            assigned[name] = _assignment_value(rhs, refs, assigned)
            return ([] if pure else rhs_words), True
        return words, False
    if segment.shell == "cmd" and words and words[0].lower() == "set" and len(words) > 1:
        rest = " ".join(words[1:]).strip()
        if rest.startswith("/"):
            return words, False
        name, _, value = rest.partition("=")
        if name:
            assigned[name.strip().upper()] = _assignment_value(value, refs, assigned)
            return [], True
        return words, False
    if segment.shell == "bash" and words and words[0] in ("export", "declare", "local", "readonly"):
        words = words[1:]
        while words and words[0].startswith("-"):
            words = words[1:]
    found = False
    while words:
        match = _BASH_ASSIGN.match(words[0])
        if not match:
            break
        assigned[match.group(1).upper()] = _assignment_value(match.group(2), refs, assigned)
        words = words[1:]
        found = True
    return words, found


def set_outside_cmd(segment: Segment, names: tuple[str, ...]) -> str | None:
    words = segment.words
    if segment.shell == "cmd" or len(words) < 2 or words[0].lower() != "set" or not names:
        return None
    name = words[1].split("=", 1)[0].upper()
    return name if "=" in words[1] and name in names else None


def set_message(name: str, rules: Rules) -> str:
    return (f"guard.py refused: `set {name}=...` outside `cmd /c` sets no environment variable. "
            f"In PowerShell this sets no environment variable; use `$env:{name} = '...'`. In "
            f"Bash write `{name}=... command` in the same command, so nothing runs against "
            f"{rules.name}'s real data by mistake.")


def _after_xargs(words: list[str]) -> list[str]:
    rest = words[1:]
    while rest and rest[0].startswith("-"):
        option = rest[0]
        if option in ("-n", "-I", "-d", "-P", "-L", "-s", "-E", "-a"):
            rest = rest[2:]
        else:
            rest = rest[1:]
    return rest


def _copy_destination(name: str, args: list[str]) -> str | None:
    positional: list[str] = []
    index = 0
    while index < len(args):
        word = args[index]
        lowered = word.lower()
        if lowered in ("-t", "--target-directory"):
            return args[index + 1] if index + 1 < len(args) else None
        if lowered.startswith("--target-directory="):
            return word.split("=", 1)[1]
        if lowered.startswith("-dest"):
            return args[index + 1] if index + 1 < len(args) else None
        if lowered in ("-path", "-literalpath", "-filter", "-include", "-exclude"):
            index += 2
            continue
        if word.startswith("-") or (name in ("xcopy", "robocopy", "copy") and word.startswith("/")
                                    and len(word) <= 5 and ":" not in word):
            index += 1
            continue
        positional.append(word)
        index += 1
    if name == "robocopy":
        return positional[1] if len(positional) > 1 else None
    if not positional:
        return None
    if name in ("copy-item", "cpi") and any(a.lower() in ("-path", "-literalpath") for a in args):
        return positional[-1]
    return positional[-1] if len(positional) > 1 else None


def _reaches(text: str, roots: tuple[str, ...], globbed: tuple[str, ...]) -> bool:
    return names_place(text, roots) or glob_names_place(text, globbed)


def is_read_only(words: list[str], redirects: list[str], places: Places,
                 self_guarding: tuple[str, ...] = (), globbed: tuple[str, ...] = ()) -> bool:
    if any(_reaches(flat(r), places.real_data, globbed) for r in redirects):
        return False
    if not words:
        return True
    script = script_of(words)
    if script is not None and self_guarding and flat(script).endswith(self_guarding):
        return True
    name = command_name(words[0])
    if name == "xargs":
        inner = _after_xargs(words)
        return bool(inner) and is_read_only(inner, [], places, self_guarding, globbed)
    if name in COPIES:
        destination = _copy_destination(name, words[1:])
        return destination is not None and not _reaches(flat(destination), places.real_data,
                                                        globbed)
    if name not in READ_ONLY:
        return False
    if name == "find" and any(w.lower() in FIND_ACTIONS for w in words):
        return False
    if name == "sort":
        for index, word in enumerate(words):
            if word in ("-o", "--output") and index + 1 < len(words):
                if _reaches(flat(words[index + 1]), places.real_data, globbed):
                    return False
            if word.startswith("--output=") and _reaches(flat(word), places.real_data, globbed):
                return False
    return True


def _python_script(args: list[str]) -> str | None:
    index = 0
    while index < len(args) and args[index].startswith("-"):
        if args[index].startswith(("-m", "-c")):
            return None
        index += 2 if args[index] in ("-X", "-W") else 1
    return args[index] if index < len(args) else None


def script_of(words: list[str]) -> str | None:
    if not words:
        return None
    name = command_name(words[0])
    if name in PYTHONS:
        return _python_script(words[1:])
    if name == "uv" and len(words) > 1 and words[1] == "run":
        index = 2
        while index < len(words) and words[index].startswith("-"):
            index += 2 if words[index] in UV_VALUE_OPTIONS else 1
        if index >= len(words):
            return None
        if command_name(words[index]) in PYTHONS:
            return _python_script(words[index + 1:])
        return words[index]
    return None


def _module_matches(module: str, modules: tuple[str, ...]) -> bool:
    return any(module == m or module.startswith(m + ".") for m in modules)


def _python_module_args(args: list[str], modules: tuple[str, ...]) -> list[str] | None:
    if not modules:
        return None
    index = 0
    while index < len(args) and args[index].startswith("-"):
        option = args[index]
        if option == "-m":
            if index + 1 < len(args) and _module_matches(args[index + 1], modules):
                return args[index + 2:]
            return None
        if option.startswith("-m"):
            return args[index + 1:] if _module_matches(option[2:], modules) else None
        if option in ("-c",):
            return None
        index += 2 if option in ("-X", "-W") else 1
    return None


def app_arguments(words: list[str], app: App) -> list[str] | None:
    if not words:
        return None
    name = command_name(words[0])
    if name in app.commands:
        return words[1:]
    tool_run = name == "uv" and words[1:3] == ["tool", "run"]
    if name == "uvx" or tool_run:
        index = 3 if tool_run else 1
        while index < len(words) and words[index].startswith("-"):
            index += 2 if words[index] in UV_VALUE_OPTIONS else 1
        if index < len(words) and command_name(words[index]) in app.commands:
            return words[index + 1:]
        return None
    if name == "uv" and len(words) > 1 and words[1] == "run":
        index = 2
        while index < len(words) and words[index].startswith("-"):
            index += 2 if words[index] in UV_VALUE_OPTIONS else 1
        if index >= len(words):
            return None
        program = command_name(words[index])
        if program in app.commands:
            return words[index + 1:]
        if program in PYTHONS:
            return _python_module_args(words[index + 1:], app.modules)
        return None
    if name in PYTHONS:
        return _python_module_args(words[1:], app.modules)
    return None


def _is_harmless(args: list[str], app: App) -> bool:
    lowered = [a.lower() for a in args]
    for pattern in app.harmless:
        if len(pattern) == len(lowered) and all(
                p == "*" or p.lower() == a for p, a in zip(pattern, lowered)):
            return True
    return False


def starts_app(words: list[str], app: App) -> bool:
    args = app_arguments(words, app)
    return args is not None and not _is_harmless(args, app)


def _not_isolated(value: str | None, app: App, places: Places) -> bool:
    if not value:
        return True
    target = value + "/" + app.data_folder if app.data_folder else value
    return names_place(flat(target), places.real_data)


def app_message(rules: Rules) -> str:
    app = rules.app
    if app is None or not app.isolate_env:
        return (f"guard.py refused: this starts {rules.name}, which agents may not run here; "
                f"ask {rules.maintainer} to run it.")
    names = ", ".join(app.isolate_env)
    first = app.isolate_env[0]
    return (f"guard.py refused: this starts {rules.name} against its real data "
            f"({rules.real_data_names}). Point {names} at a scratch folder in the same command "
            f"(Bash: `{first}=\"$S/a\" <command>`; PowerShell: `$env:{first} = '...'; "
            f"<command>`), or ask {rules.maintainer} to run it.")


def _git(words: list[str]) -> tuple[str, list[str], str] | None:
    if not words or command_name(words[0]) != "git":
        return None
    index = 1
    directory = ""
    while index < len(words) and words[index].startswith("-"):
        if words[index] == "-C" and index + 1 < len(words):
            directory = posixpath.join(directory, words[index + 1].replace("\\", "/"))
        index += 2 if words[index] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace",
                                       "--config-env") else 1
    if index >= len(words):
        return None
    return words[index].lower(), words[index + 1:], directory


def _path_form(word: str, prefix: str = "") -> str:
    form = word.lower().replace("\\", "/")
    if form.startswith(":/"):
        return posixpath.normpath(form[2:] or ".")
    if prefix and not _is_absolute(form):
        form = posixpath.join(prefix.lower(), form)
    while form.startswith("./"):
        form = form[2:]
    return posixpath.normpath(form) if form else form


def _pathspec(args: list[str]) -> tuple[list[str], list[str]]:
    paths: list[str] = []
    after: list[str] = []
    after_dashes = False
    skip = False
    takes_value = ("-s", "--source", "-b", "-B", "--orphan", "--conflict", "--pathspec-from-file")
    for word in args:
        if skip:
            skip = False
            continue
        if after_dashes:
            paths.append(word)
            after.append(word)
        elif word == "--":
            after_dashes = True
        elif word in takes_value:
            skip = True
        elif not word.startswith("-"):
            paths.append(word)
    return paths, after


def _dirty_reason(what: str, dirty: Callable[[], list[str]]) -> str | None:
    files = dirty()
    if not files:
        return None
    return (f"guard.py refused: {what} would discard uncommitted status and plan edits "
            f"({', '.join(files)}). Commit them with your next change; never revert them.")


def _broad(path: str, form: str, whole_tree: frozenset[str]) -> bool:
    return form in whole_tree or any(c in path for c in "*?[")


def _bare_file(form: str) -> bool:
    return "/" not in form and bool(re.search(r"\.\w+$", form))


def reverts_managed_files(words: list[str], dirty: Callable[[], list[str]],
                          prefix: str | None, rules: Rules) -> str | None:
    names = rules.managed_names
    if words and command_name(words[0]) == "xargs":
        inner = _git(_after_xargs(words))
        if inner and inner[0] in ("checkout", "restore"):
            return (f"guard.py refused: `git checkout` / `git restore` fed by xargs can revert "
                    f"{names} (status and plan edits); name the paths yourself.")
        return None
    found = _git(words)
    if found is None:
        return None
    sub, args, directory = found
    if sub == "reset" and "--hard" in args:
        return ("guard.py refused: `git reset --hard` discards uncommitted status and plan "
                "edits; never run it.")
    if sub in ("checkout", "restore"):
        base = posixpath.join(prefix or "", directory) if prefix is not None else directory
        paths, after = _pathspec(args)
        for path in paths:
            form = _path_form(path, base)
            if any(form.startswith(p) or "/" + p in form for p in rules.managed_paths):
                return (f"guard.py refused: `git {sub}` on {path} reverts a status or plan edit "
                        f"({names} belong to `manage-project`; commit them, never revert).")
            if "$(" in path or "`" in path:
                return (f"guard.py refused: `git {sub}` fed by a command substitution can revert "
                        f"{names}; name the paths yourself.")
        if sub == "restore" and any(a in ("--staged", "-S") for a in args) and not any(
                a in ("--worktree", "-W") for a in args):
            return None
        files = paths if sub == "restore" else after
        unknown_place = prefix is None or bool(directory)
        risky = any(_broad(p, _path_form(p), rules.whole_tree) for p in paths) or any(
            _bare_file(_path_form(p)) or (unknown_place and "/" not in _path_form(p))
            for p in files)
        forced = sub == "checkout" and any(a in ("-f", "--force") for a in args)
        if risky or forced:
            return _dirty_reason(f"`git {sub} {' '.join(args)}`", dirty)
        return None
    if sub == "switch":
        if any(a in ("-f", "--force", "--discard-changes") for a in args):
            return _dirty_reason(f"`git switch {' '.join(args)}`", dirty)
        return None
    if sub == "stash":
        if not args or args[0] in ("push", "save") or args[0].startswith("-"):
            return _dirty_reason("`git stash`", dirty)
        return None
    if sub == "clean":
        if any(a == "--force" or (a.startswith("-") and not a.startswith("--") and "f" in a) for a in args):
            return _dirty_reason("`git clean -f`", dirty)
    return None


def _gh_rest(words: list[str]) -> list[str] | None:
    if not words or command_name(words[0]) != "gh":
        return None
    index = 1
    while index < len(words) and words[index].startswith("-"):
        index += 2 if words[index] in ("-R", "--repo") else 1
    return words[index:]


def _api_write_method(rest: list[str]) -> str | None:
    if not rest or rest[0] != "api" or not any("releases" in w for w in rest):
        return None
    method = "GET"
    fields = False
    for i, word in enumerate(rest):
        if word in ("-X", "--method") and i + 1 < len(rest):
            method = rest[i + 1].upper()
        elif word.startswith("-X") and len(word) > 2:
            method = word[2:].upper()
        elif word.startswith("--method="):
            method = word.split("=", 1)[1].upper()
        elif word in ("-f", "-F", "--field", "--raw-field", "--input"):
            fields = True
    explicit = any(w in ("-X", "--method") or w.startswith(("-X", "--method=")) for w in rest)
    if method != "GET":
        return method
    return "POST" if fields and not explicit else None


def _edit_publishes(rest: list[str]) -> bool:
    for i, word in enumerate(rest):
        name, equals, value = word.partition("=")
        if name not in ("--draft", "--prerelease", "--latest"):
            continue
        if not equals:
            following = rest[i + 1].lower() if i + 1 < len(rest) else ""
            value = following if following in ("true", "false") else "true"
        if name == "--latest" and value.lower() != "false":
            return True
        if name != "--latest" and value.lower() == "false":
            return True
    return False


def publishing(words: list[str]) -> str | None:
    rest = _gh_rest(words)
    if not rest:
        return None
    if len(rest) > 1 and rest[0] == "release":
        if rest[1] in ("create", "upload"):
            return f"gh release {rest[1]}"
        if rest[1] == "edit" and _edit_publishes(rest[2:]):
            return "gh release edit"
    if _api_write_method(rest) in ("POST", "PUT", "PATCH"):
        return "gh api (writing to releases)"
    return None


def _release_target(words: list[str]) -> str:
    rest = _gh_rest(words) or []
    if rest[:2] != ["release", "create"]:
        return ""
    for i, word in enumerate(rest):
        if word == "--target" and i + 1 < len(rest):
            return rest[i + 1]
        if word.startswith("--target="):
            return word.split("=", 1)[1]
    return ""


def release_ask(words: list[str], maintainer: str) -> str | None:
    if not words:
        return None
    rest = _gh_rest(words)
    if rest is not None:
        if len(rest) > 1 and rest[0] == "release" and rest[1] in (
                "create", "edit", "delete", "delete-asset", "upload"):
            return f"`gh release {rest[1]}` changes a published release; {maintainer} approves it."
        if _api_write_method(rest):
            return (f"`gh api` writing to releases changes a published release; "
                    f"{maintainer} approves it.")
        return None
    found = _git(words)
    if found and found[0] == "push":
        for word in found[1]:
            if (word.startswith("--force") or word == "--mirror" or word.startswith("+")
                    or (word.startswith("-") and not word.startswith("--") and "f" in word)):
                return (f"A forced or mirroring `git push` rewrites history on the remote; "
                        f"{maintainer} approves it.")
    return None


def _git_head(project_dir: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=project_dir, capture_output=True, text=True,
            encoding="utf-8", timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    head = result.stdout.strip().lower()
    if result.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40,64}", head):
        return None
    return head


def _stamp_text(value: Any) -> str:
    return value.strip().lower() if isinstance(value, str) else ""


def _stamp_refusal(what: str, words: list[str], rules: Rules, location: Location) -> str | None:
    stamp = rules.release_stamp
    if stamp is None:
        return None
    lead = f"guard.py refused: `{what}` publishes, and the release gate has no pass on record"
    if stamp.problem:
        return f"{lead}: {stamp.problem}; fix .claude/devflow.json."
    run = (f"Run `{stamp.gate}`" if stamp.gate
           else "Run the Gate from .claude/devflow.md (Release section)")
    if not rules.project_dir:
        return f"{lead}: CLAUDE_PROJECT_DIR is not set, so the stamp cannot be found."
    if location.relative is None:
        return (f"{lead}: this command runs outside the project, so {rules.name}'s stamp does "
                "not apply to it; run it from the project folder.")
    try:
        with open(os.path.join(rules.project_dir, stamp.path), encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return f"{lead}: there is no stamp at {stamp.path}. {run} (it writes the stamp), then publish."
    except (OSError, ValueError) as error:
        return (f"{lead}: {stamp.path} cannot be read ({type(error).__name__}). Delete it. "
                f"{run} again.")
    passed = data.get("passed") if isinstance(data, dict) else None
    if (not isinstance(data, dict) or not _stamp_text(data.get("head"))
            or not _stamp_text(data.get("sha256sums"))
            or isinstance(passed, bool) or not isinstance(passed, int) or passed < 1):
        return (f"{lead}: {stamp.path} is not a pass stamp (it needs `head`, `sha256sums` and "
                f"a `passed` count above 0). Delete it. {run} again.")
    try:
        with open(os.path.join(rules.project_dir, stamp.binds), "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
    except OSError:
        return (f"{lead}: {stamp.binds} cannot be read, so the stamp cannot be checked. "
                f"Rebuild it. {run} again.")
    head = _git_head(rules.project_dir)
    if head is None:
        return (f"{lead}: git could not report HEAD in {rules.project_dir}, so the stamp "
                "cannot be checked. Fix the repository, then try again.")
    if _stamp_text(data.get("head")) != head:
        return (f"{lead}: the stamp is for {_stamp_text(data.get('head'))[:7]} but HEAD is "
                f"{head[:7]}. {run} again.")
    if _stamp_text(data.get("sha256sums")) != digest:
        return (f"{lead}: {stamp.binds} changed since the gate passed (stamp "
                f"{_stamp_text(data.get('sha256sums'))[:12]}, file {digest[:12]}). {run} again.")
    target = _release_target(words).lower()
    if re.fullmatch(r"[0-9a-f]{7,64}", target) and not head.startswith(target):
        return (f"{lead}: --target {target[:12]} is not the HEAD ({head[:7]}) the gate "
                "passed for.")
    return None


def _push_words(args: list[str]) -> tuple[list[str], bool, str] | None:
    positional: list[str] = []
    deleting = False
    repo = ""
    skip = ""
    for word in args:
        if skip:
            repo = word if skip == "--repo" else repo
            skip = ""
            continue
        name = word.split("=", 1)[0]
        if len(name) > 2 and name.startswith("--") and any(
                option.startswith(name) for option in PUSH_UNSCOPED):
            return None
        if word in ("--delete", "-d"):
            deleting = True
        elif word in PUSH_VALUE_OPTIONS:
            skip = word
        elif name == "--repo":
            repo = word.split("=", 1)[1]
        elif not word.startswith("-"):
            positional.append(word)
    return positional, deleting, repo


def pushed_refspecs(args: list[str]) -> tuple[str, list[tuple[str, str]], bool] | None:
    found = _push_words(args)
    if found is None:
        return None
    positional, deleting, repo = found
    remote = positional[0] if positional else repo
    if deleting:
        return remote, [], False
    if len(positional) < 2:
        return remote, [("HEAD", "")], True
    specs: list[tuple[str, str]] = []
    for spec in positional[1:]:
        spec = spec[1:] if spec.startswith("+") else spec
        if spec == ":" or "*" in spec:
            return None
        source, _, destination = spec.partition(":")
        if source:
            specs.append((source, destination))
    return remote, specs, False


def _not_checked(cause: str) -> Verdict:
    return Verdict("ask", f"guard.py asks: the push checks could not run ({cause}) -- not checked")


def _not_scoped(why: str) -> Verdict:
    return Verdict("ask", f"guard.py asks: the checks cannot be scoped to this push ({why}) "
                          "-- not checked")


def _output_lines(data: bytes) -> list[str]:
    return [line.rstrip() for line in data.decode("utf-8", errors="replace").splitlines()
            if line.strip()]


def _git_within(repo: str, args: list[str], deadline: float) -> tuple[int, str] | Verdict:
    try:
        result = subprocess.run(
            ["git", *args], cwd=repo, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            timeout=max(0.01, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        return _not_checked(f"`git {args[0]}` did not finish in {PUSH_CHECK_SECONDS} s")
    except OSError as error:
        return _not_checked(f"`git {args[0]}`: {type(error).__name__}: {error}")
    return result.returncode, result.stdout


def _configured_refspecs(repo: str, deadline: float) -> Verdict | None:
    found = _git_within(repo, ["config", "--get-regexp",
                               r"^(push\.default|remote\..*\.push|remote\.pushdefault"
                               r"|branch\..*\.pushremote)$"], deadline)
    if isinstance(found, Verdict):
        return found
    code, out = found
    if code not in (0, 1):
        return _not_checked(f"`git config` exited {code}")
    for line in out.splitlines():
        key, _, value = line.partition(" ")
        if key.lower() == "push.default" and value.strip().lower() == "matching":
            return _not_scoped("push.default is matching, so a bare push sends every matching "
                               "branch")
        if key.lower().startswith("remote.") and key.lower().endswith(".push"):
            return _not_scoped(f"{key} sets what a bare push sends")
        if key.lower() == "remote.pushdefault" or key.lower().endswith(".pushremote"):
            return _not_scoped(f"{key} sends a bare push to a remote other than the upstream's")
    return None


def _branch_name(ref: str) -> str:
    return ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref


def _upstream(repo: str, branch: str, deadline: float) -> tuple[str, str] | Verdict:
    found = _git_within(repo, ["for-each-ref",
                               "--format=%(refname) %(upstream:remotename) %(upstream:remoteref)",
                               "refs/heads/" + branch], deadline)
    if isinstance(found, Verdict):
        return found
    for line in found[1].splitlines():
        name, _, rest = line.partition(" ")
        if name == "refs/heads/" + branch:
            remote, _, ref = rest.partition(" ")
            return remote.strip(), _branch_name(ref.strip())
    return "", ""


def _push_base(repo: str, remote: str, source: str, destination: str, bare: bool,
               main_branch: str, deadline: float) -> str | Verdict:
    branch = _branch_name(source)
    if branch == "HEAD":
        found = _git_within(repo, ["symbolic-ref", "-q", "--short", "HEAD"], deadline)
        if isinstance(found, Verdict):
            return found
        branch = found[1].strip() if found[0] == 0 else ""
    upstream = _upstream(repo, branch, deadline) if branch else ("", "")
    if isinstance(upstream, Verdict):
        return upstream
    upstream_remote, upstream_branch = upstream
    remote = remote or upstream_remote or "origin"
    if destination:
        target = _branch_name(destination)
    elif bare and remote == upstream_remote and upstream_branch:
        target = upstream_branch
    else:
        target = branch or source
    if target.startswith("refs/"):
        return _not_scoped(f"it pushes to {target}, not a branch")
    for base in (f"refs/remotes/{remote}/{target}", f"refs/remotes/{remote}/{main_branch}"):
        found = _git_within(repo, ["merge-base", base, source], deadline)
        if isinstance(found, Verdict):
            return found
        code, out = found
        if code == 0 and out.strip():
            return out.strip()
    return _not_scoped(f"{source} has no upstream on {remote} and no common commit with "
                       f"{remote}/{target} or {remote}/{main_branch} to check it against")


def run_push_checks(rules: Rules, remote: str, specs: list[tuple[str, str]],
                    bare: bool = False) -> Verdict:
    if not os.path.isfile(CHECKS_SCRIPT):
        return _not_checked(f"{CHECKS_SCRIPT} is missing")
    repo, deadline = rules.project_dir, rules.deadline
    if bare:
        configured = _configured_refspecs(repo, deadline)
        if configured is not None:
            return configured
    bases: list[tuple[str, str]] = []
    for source, destination in specs:
        base = _push_base(repo, remote, source, destination, bare, rules.main_branch, deadline)
        if isinstance(base, Verdict):
            return base
        bases.append((source, base))
    runs: list[tuple[str, Any, Any, subprocess.Popen | None]] = []
    try:
        try:
            for head, base in bases:
                for check in PUSH_CHECKS:
                    out, err = tempfile.TemporaryFile(), tempfile.TemporaryFile()
                    runs.append((check, out, err, None))
                    process = subprocess.Popen(
                        [sys.executable, CHECKS_SCRIPT, check, "--repo", repo,
                         "--config", rules.store_config, "--head", head, "--base", base],
                        stdin=subprocess.DEVNULL, stdout=out, stderr=err)
                    runs[-1] = (check, out, err, process)
        except OSError as error:
            return _not_checked(f"{type(error).__name__}: {error}")
        for check, _out, _err, process in runs:
            try:
                process.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                return _not_checked(f"`{check}` did not finish in {PUSH_CHECK_SECONDS} s")
        problems: list[str] = []
        causes: list[str] = []
        for check, out, err, process in runs:
            if process.returncode == 0:
                continue
            out.seek(0)
            err.seek(0)
            lines, errors = _output_lines(out.read()), _output_lines(err.read())
            if (process.returncode == 1 and lines and not errors
                    and not lines[0].startswith("devflow_checks ")):
                problems.extend(lines)
            elif lines:
                causes.append(lines[0].strip())
            elif errors:
                causes.append(errors[-1].strip())
            else:
                causes.append(f"`{check}` exited {process.returncode}")
        if problems:
            return Verdict("deny", "guard.py refused: this push carries commits the project's "
                                   "checks fail (local-only mode runs them before a push; no CI "
                                   "covers this clone):\n"
                                   + "\n".join(dict.fromkeys(problems)))
        if causes:
            return _not_checked(causes[0])
        return ALLOW
    finally:
        for _check, out, err, process in runs:
            if process is not None and process.poll() is None:
                process.kill()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
            out.close()
            err.close()


def _git_calls(words: list[str]) -> list[tuple[int, bool, str, list[str]]]:
    calls: list[tuple[int, bool, str, list[str]]] = []
    for index, word in enumerate(words):
        start = word.rsplit("=", 1)[-1].lstrip("({$`&")
        if not start or command_name(start) != "git":
            continue
        found = _git(["git", *words[index + 1:]])
        if found:
            calls.append((index, start == word, found[0].rstrip(")`;}"),
                          [w.rstrip(")`;}") for w in found[1]]))
    return calls


def _changes_push_config(subcommand: str, args: list[str]) -> bool:
    positional: list[str] = []
    options: list[str] = []
    skip = False
    for word in args:
        if skip:
            skip = False
        elif word in CONFIG_VALUE_OPTIONS:
            skip = True
        elif word.startswith("-"):
            options.append(word.split("=", 1)[0])
        else:
            positional.append(word)
    if subcommand == "remote":
        return bool(positional) and positional[0].lower() not in ("show", "get-url")
    first = positional[0].lower() if positional else ""
    if any(option in CONFIG_READS for option in options) or first in ("get", "list"):
        return False
    if "-e" in options or "--edit" in options or first == "edit":
        return True
    writes = (any(option in CONFIG_WRITES for option in options) or len(positional) >= 2
              or first in ("set", "unset", "rename-section", "remove-section"))
    return writes and any(word.lower().startswith(PUSH_CONFIG_KEYS) for word in positional)


def moves_commits(words: list[str]) -> str:
    for _index, _plain, subcommand, args in _git_calls(words):
        if subcommand in COMMIT_MOVERS:
            return subcommand
        if subcommand in ("config", "remote") and _changes_push_config(subcommand, args):
            return subcommand
    return ""


def push_call(words: list[str]) -> int | None:
    for index, _plain, subcommand, _args in _git_calls(words):
        if subcommand == "push":
            return index
    return None


def _moved_before(moved: str) -> Verdict:
    if moved in ("config", "remote"):
        return Verdict("ask", f"guard.py asks: `git {moved}` earlier in this command can change "
                              "what this push sends, and the guard reads git's settings before "
                              "the command runs; run `git push` as its own command -- not checked")
    return Verdict("ask", f"guard.py asks: `git {moved}` earlier in this command can make or move "
                          "the commits this push sends, and the guard judges a command before it "
                          "runs, so those commits are not checked; run `git push` as its own "
                          "command -- not checked")


def _config_override(before: list[str]) -> str:
    for index, word in enumerate(before):
        following = before[index + 1] if index + 1 < len(before) else ""
        if word == "-c" or word == "--config-env":
            key = following
        elif word.startswith("--config-env="):
            key = word.split("=", 1)[1]
        else:
            continue
        if key.lower().startswith(PUSH_CONFIG_KEYS):
            return key.split("=", 1)[0]
    return ""


def push_verdict(words: list[str], rules: Rules, location: Location,
                 moved: str = "", config_env: bool = False) -> Verdict | None:
    if not rules.linked:
        return None
    index = push_call(words)
    if index is None:
        return None
    call = words[index:]
    if (command_name(call[0]) != "git" or any(word not in PUSH_PREFIXES for word in words[:index])
            or any(word.endswith((")", "}", "`")) for word in call)):
        return _not_scoped(PUSH_HIDDEN)
    found = _git(call)
    if not found:
        return _not_scoped(PUSH_HIDDEN)
    _command, args, directory = found
    before = call[1:len(call) - len(args) - 1]
    scoped: tuple[str, list[tuple[str, str]], bool] | None = ("", [], False)
    override = _config_override(before)
    if directory:
        why = "it runs git in another folder with -C"
    elif any(word.split("=", 1)[0] in ("--git-dir", "--work-tree") for word in before):
        why = "it names its own --git-dir or --work-tree"
    elif override:
        why = f"it sets {override} for this push with -c or --config-env"
    elif config_env:
        why = "GIT_CONFIG variables set for this command can change what it pushes"
    elif not rules.project_dir:
        why = "CLAUDE_PROJECT_DIR is not set"
    elif location.relative is None:
        why = "it runs outside the project folder"
    else:
        scoped = pushed_refspecs(args)
        why = "" if scoped is not None else ("it pushes more than named branches (--all, "
                                             "--branches, --mirror, --tags, a wildcard or `:`)")
    if why or scoped is None:
        return _not_scoped(why)
    remote, specs, bare = scoped
    if not specs:
        return ALLOW
    key = (remote, tuple(specs), bare)
    checked = rules.checked.get(key) if rules.checked is not None else None
    if checked is None:
        checked = run_push_checks(rules, remote, specs, bare)
        if rules.checked is not None:
            rules.checked[key] = checked
    if moved and checked.kind == "allow":
        return _moved_before(moved)
    return checked


def maintainer_only(words: list[str], rules: Rules) -> str | None:
    if not words:
        return None
    runner = command_name(words[0]) in INTERPRETERS | {"uvx", "source", "."}
    for index, word in enumerate(words):
        if index and not runner:
            break
        form = flat(word)
        for script, subcommands in rules.maintainer_only:
            if not form.endswith(script):
                continue
            if not subcommands:
                return script
            following = words[index + 1] if index + 1 < len(words) else ""
            if following in subcommands:
                return f"{script} {following}"
    return None


def _cd_target(words: list[str]) -> str | None:
    args = [w for w in words[1:] if w.lower() not in ("-path", "-literalpath", "/d", "-l", "-p")]
    return args[0] if args else None


def _names_roots(roots: tuple[str, ...], text: str, body: str, located: list[str],
                 location: Location) -> bool:
    return (names_place(text, roots) or names_place(body, roots)
            or names_place(flat(" ".join(located)), roots)
            or (location.absolute is not None and names_place(location.absolute, roots))
            or any(glob_names_place(w, roots) for w in located))


def _globs_reach(roots: tuple[str, ...], text: str, body: str) -> bool:
    return any(glob_names_place(t, roots) for t in _PATH_TOKEN.findall(text + " " + body))


def store_message(rules: Rules) -> str:
    return (f"guard.py refused: this writes to, moves or deletes something in the devflow store "
            f"({rules.store_names}), which holds the status file, plans and behaviour map outside "
            "git, so nothing can restore them. Read it with a read-only command; change its files "
            "with Edit or Write.")


def _segment_verdict(segment: Segment, rules: Rules, assigned: dict[str, str],
                     dirty: Callable[[], list[str]], tainted_in: str,
                     location: Location, moved: list[str]) -> tuple[Verdict, str]:
    places = rules.places
    kept = store_roots(places)
    protected = places._replace(real_data=places.real_data + kept)
    set_name = set_outside_cmd(segment, rules.set_names)
    if set_name:
        return Verdict("deny", set_message(set_name, rules)), ""
    before = dict(assigned)
    words, _assigned_here = assignments(segment, places.refs, assigned)
    expanded = [expand_refs(w, places.refs, before) for w in words]
    redirects = [expand_refs(r, places.refs, before) for r in segment.redirects]
    values = [assigned[k] for k in assigned if before.get(k) != assigned[k]]
    text = flat(" ".join(expanded + redirects))
    name = command_name(expanded[0]) if expanded else ""
    body = flat(expand_refs(segment.body, places.refs, before)) if name in INTERPRETERS else ""
    spelled = [flat(w) for w in expanded + redirects]
    if names_place(text, places.keys) or names_place(body, places.keys) \
            or names_key_file(expanded, redirects, rules) or names_key_path(body, rules) \
            or any(glob_names_place(w, places.keys) for w in spelled):
        return Verdict("deny", f"guard.py refused: this names a secret ({rules.secret_names}). "
                               f"{rules.maintainer} keeps it; Claude never reads, copies or uses "
                               "it."), ""
    if name in CD_COMMANDS:
        target = _cd_target(expanded)
        location.change(flat(target) if target is not None else None)
        if location.absolute is not None and names_place(location.absolute, places.keys):
            return Verdict("deny", "guard.py refused: this enters a secrets folder. "
                                   f"{rules.maintainer} keeps it; Claude never reads, copies or "
                                   "uses it."), ""
        return ALLOW, ""
    reserved = maintainer_only(expanded, rules)
    if reserved:
        return Verdict("deny", f"guard.py refused: `{reserved}` is {rules.maintainer}'s to run, "
                               "never Claude's."), ""
    if not expanded and segment.substitution and any(
            names_place(flat(v), places.real_data) for v in values):
        return Verdict("deny", f"guard.py refused: a command substitution touching "
                               f"{rules.name}'s real data; read it with a read-only command "
                               "instead."), ""
    if not expanded and segment.substitution and any(
            names_place(flat(v), kept) or _globs_reach(kept, flat(v), "") for v in values):
        return Verdict("deny", store_message(rules)), ""
    located = expanded[:1] + [location.resolve(flat(w)) for w in expanded[1:]]
    located_redirects = [location.resolve(flat(r)) for r in redirects]
    names_store = (_names_roots(kept, text, body, located + located_redirects, location)
                   or _globs_reach(kept, text, body))
    names_real = names_store or _names_roots(places.real_data, text, body,
                                             located + located_redirects, location)
    tainted_out = ""
    if expanded and (names_real or tainted_in):
        if name in ("git", "gh"):
            pass
        elif not body and not (segment.substitution and names_real) and is_read_only(
                located, located_redirects, protected, rules.self_guarding, kept):
            tainted_out = "store" if names_store else ("real" if names_real else tainted_in)
        elif names_store or (tainted_in == "store" and not names_real):
            return Verdict("deny", store_message(rules)), ""
        else:
            return Verdict("deny", f"guard.py refused: this writes to, or runs something on, "
                                   f"{rules.name}'s real data ({rules.real_data_names}). Only "
                                   "reads and copies out of it are allowed; work on a copy in a "
                                   "scratch folder."), ""
    hidden = places.real_data + ((places.store,) if places.store else ())
    if (expanded and segment.substitution and not names_real and name not in ("git", "gh")
            and hides_real_data(text, hidden)
            and not is_read_only(located, located_redirects, protected, rules.self_guarding,
                                 kept)):
        return Verdict("deny", f"guard.py refused: a command substitution may be building a "
                               f"path into {rules.name}'s real data ({rules.real_data_names}); "
                               "write the path out in full so it can be checked."), ""
    if rules.app is not None and starts_app(expanded, rules.app):
        app = rules.app
        if not app.isolate_env or any(_not_isolated(assigned.get(v), app, places)
                                      for v in app.isolate_env):
            return Verdict("deny", app_message(rules)), ""
    reason = None if rules.linked else reverts_managed_files(expanded, dirty, location.relative,
                                                              rules)
    if reason:
        return Verdict("deny", reason), ""
    what = publishing(expanded) if rules.release_stamp is not None else None
    if what:
        try:
            refusal = _stamp_refusal(what, expanded, rules, location)
        except Exception as error:
            refusal = (f"guard.py refused: `{what}` publishes, and the pass stamp could not be "
                       f"checked ({type(error).__name__}: {error}).")
        if refusal:
            return Verdict("deny", refusal), ""
    try:
        config_env = any(key.rsplit(":", 1)[-1].startswith("GIT_CONFIG") for key in assigned)
        pushed = push_verdict(expanded, rules, location, moved[0] if moved else "", config_env)
        if pushed is None and rules.linked and push_call(segment.words) is not None:
            pushed = _not_scoped(PUSH_HIDDEN)
    except Exception as error:
        pushed = _not_checked(f"{type(error).__name__}: {error}")
    mover = moves_commits(segment.words) or moves_commits(expanded)
    if mover:
        moved.append(mover)
    if pushed is not None and pushed.kind == "deny":
        return pushed, ""
    if pushed is not None and pushed.kind == "ask":
        return pushed, tainted_out
    ask = release_ask(expanded, rules.maintainer) if rules.ask_release else None
    if ask:
        return Verdict("ask", ask), tainted_out
    return ALLOW, tainted_out


def _substitutions(text: str, shell: str) -> list[str]:
    if shell not in ("bash", "powershell"):
        return []
    bodies: list[str] = []
    esc = _escape_char(shell)
    openers = ("$(", "<(", ">(") if shell == "bash" else ("$(", "@(")
    quote = ""
    inner = ""
    kind = ""
    depth = 0
    start = 0
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        current = inner if kind else quote
        if current == "'":
            if c == "'":
                if kind:
                    inner = ""
                else:
                    quote = ""
            i += 1
            continue
        if c == esc and i + 1 < n and kind != "`":
            i += 2
            continue
        if kind == "`" and c == "\\" and i + 1 < n:
            i += 2
            continue
        if current == "\"" and c == "\"":
            if kind:
                inner = ""
            else:
                quote = ""
            i += 1
            continue
        if kind == "`":
            if c == "`":
                bodies.append(text[start:i])
                kind = ""
            i += 1
            continue
        if kind:
            if not current:
                if c in "\"'":
                    inner = c
                elif c == kind:
                    depth += 1
                elif c == ("}" if kind == "{" else ")"):
                    depth -= 1
                    if depth == 0:
                        bodies.append(text[start:i])
                        kind = ""
            i += 1
            continue
        if text.startswith(openers, i):
            kind, depth, inner, start = "(", 1, "", i + 2
            i += 2
            continue
        if shell == "bash" and c == "`":
            kind, inner, start = "`", "", i + 1
            i += 1
            continue
        if shell == "powershell" and c == "{" and not quote and not (i and text[i - 1] == "$"):
            kind, depth, inner, start = "{", 1, "", i + 1
            i += 1
            continue
        if not quote and c in "\"'":
            quote = c
        i += 1
    if kind:
        bodies.append(text[start:])
    return bodies


def _unwrap(words: list[str]) -> list[str] | None:
    turns = 0
    while True:
        turns += 1
        if turns > UNWRAP_TURNS:
            return None
        before = words
        if words and words[0].startswith("(") and words[0] != "(":
            words = [words[0].lstrip("("), *words[1:]]
        index = 0
        while index < len(words) and words[index] in UNWRAP_PREFIXES:
            index += 1
        rest = words[index:] if index else words
        if len(rest) > UNWRAP_WORDS:
            if _strip_wrappers(rest[:2]) != rest[:2]:
                return None
            words = rest
        else:
            words = _strip_wrappers(rest)
        if words == before:
            break
    if words and words[-1].endswith((")", "`")):
        last = words[-1].rstrip(")`")
        words = words[:-1] + ([last] if last else [])
    return words


def _second_look(plain: list[Segment], depth: int = 0,
                 budget: list[int] | None = None) -> list[Segment] | None:
    budget = [UNWRAP_LIMIT] if budget is None else budget
    found: list[Segment] = []
    for segment in plain:
        for body in _substitutions(segment.text, segment.shell):
            if depth >= UNWRAP_DEPTH or budget[0] <= 0:
                return None
            parts = segments(body, segment.shell)
            budget[0] -= len(parts)
            if budget[0] < 0:
                return None
            inner = _second_look(parts, depth + 1, budget)
            if inner is None:
                return None
            found.extend(s if s.body else s._replace(body=segment.body) for s in inner)
        unwrapped = _unwrap(segment.words)
        if unwrapped is None:
            return None
        found.append(segment._replace(words=unwrapped))
    return found


def _judge(segs: list[Segment], rules: Rules, managed_dirty: Callable[[], list[str]],
           preset: Mapping[str, str] | None, moved: list[str]) -> Verdict:
    assigned: dict[str, str] = {name.upper(): value for name, value in (preset or {}).items()}
    location = Location(rules.places.project)
    tainted = ""
    asked: Verdict | None = None
    for segment in segs:
        verdict, tainted_out = _segment_verdict(segment, rules, assigned, managed_dirty,
                                                tainted if segment.piped else "", location, moved)
        if verdict.kind == "deny":
            return verdict
        if verdict.kind == "ask" and asked is None:
            asked = verdict
        tainted = tainted_out
    return asked or ALLOW


def _stricter(first: Verdict, second: Verdict) -> Verdict:
    return second if STRICTNESS[second.kind] > STRICTNESS[first.kind] else first


def command_verdict(command: str, shell: str, rules: Rules,
                    managed_dirty: Callable[[], list[str]],
                    preset: Mapping[str, str] | None = None,
                    moved: list[str] | None = None) -> Verdict:
    moved = [] if moved is None else moved
    seen = list(moved)
    plain = segments(command, shell)
    first = _judge(plain, rules, managed_dirty, preset, moved)
    if first.kind == "deny":
        return first
    inner = _second_look(plain)
    if inner == plain:
        return first
    if inner is None or len(inner) > UNWRAP_LIMIT:
        return _stricter(first, Verdict("ask", "guard.py asks: this command nests or groups more "
                                               "than the guard reads inside -- not checked"))
    again = list(seen)
    second = _judge(inner, rules, managed_dirty, preset, again)
    moved.extend(mover for mover in again[len(seen):] if mover not in moved)
    return _stricter(first, second)


def file_verdict(path: str, rules: Rules, reading: bool = False) -> Verdict:
    places = rules.places
    form = flat(expand_refs(path, places.refs, {}))
    if names_place(form, places.keys) or glob_names_place(form, places.keys) \
            or rules.key_end.search(form):
        return Verdict("deny", f"guard.py refused: this file is (or is beside) a secret "
                               f"({rules.secret_names}). {rules.maintainer} keeps it; Claude "
                               "never reads or writes it.")
    if reading:
        return ALLOW
    stamp = rules.release_stamp
    if stamp is not None and stamp.path and (
            form == stamp.path.lower() or form.endswith("/" + stamp.path.lower())):
        return Verdict("deny", f"guard.py refused: {stamp.path} is the release pass stamp; only "
                               "the release gate writes it.")
    if names_place(form, places.real_data):
        return Verdict("deny", f"guard.py refused: this file is in {rules.name}'s real data "
                               f"({rules.real_data_names}). Work on a copy in a scratch folder.")
    tidy = posixpath.normpath(form)
    if tidy.endswith("/.claude/devflow.json") and any(
            tidy.startswith(root + "/") for root in store_roots(places)):
        return Verdict("ask", f"guard.py asks: {path} is the devflow store's config (the guard's "
                              f"rules and the model board); {rules.maintainer} approves a change "
                              "to it.")
    return ALLOW


def context_mode_verdict(tool_name: str, tool: str, tool_input: Mapping, rules: Rules,
                         managed_dirty: Callable[[], list[str]]) -> Verdict:
    if tool in CONTEXT_MODE_OWN:
        return ALLOW
    known = CONTEXT_MODE_KEYS.get(tool)
    if known is None:
        return Verdict("ask", f"guard.py asks: {tool_name} is a context-mode tool the guard does "
                              "not know -- not checked")
    unknown = sorted(str(key) for key in tool_input if key not in known)
    if unknown:
        return Verdict("ask", f"guard.py asks: {tool_name} was given {', '.join(unknown)}, which "
                              "the guard does not know -- not checked")
    if tool == "ctx_index":
        path = tool_input.get("path")
        if path is None:
            return ALLOW
        if not isinstance(path, str):
            return Verdict("ask", f"guard.py asks: {tool_name}'s path is not a string -- not "
                                  "checked")
        return file_verdict(path, rules, reading=True) if path else ALLOW
    if tool == "ctx_batch":
        commands = tool_input.get("commands")
        if not isinstance(commands, list) or not commands \
                or not all(isinstance(command, str) for command in commands):
            return Verdict("ask", f"guard.py asks: {tool_name}'s commands are not a list of "
                                  "command strings -- not checked")
        asked: Verdict | None = None
        moved: list[str] = []
        for command in commands:
            result = command_verdict(command, "bash", rules, managed_dirty, moved=moved)
            if result.kind == "deny":
                return result
            if result.kind == "ask" and asked is None:
                asked = result
        return asked or ALLOW
    language = tool_input.get("language")
    code = tool_input.get("code")
    if not isinstance(language, str) or not isinstance(code, str):
        return Verdict("ask", f"guard.py asks: {tool_name}'s language or code is not a string "
                              "-- not checked")
    preset: dict[str, str] = {}
    file = tool_input.get("file")
    if file is not None:
        if not isinstance(file, str):
            return Verdict("ask", f"guard.py asks: {tool_name}'s file is not a string -- not "
                                  "checked")
        if file:
            result = file_verdict(file, rules, reading=True)
            if result.kind != "allow":
                return result
            preset["CTX_FILE"] = file
    shell = SCRIPT_SHELLS.get(language.strip().lower())
    if shell is None:
        return Verdict("ask", f"guard.py asks: {tool_name} runs `{language}` code, which the "
                              "guard cannot read -- not checked")
    return command_verdict(code, shell, rules, managed_dirty, preset)


def decide(tool_name: str, tool_input: Mapping, env: Mapping[str, str],
           managed_dirty: Callable[[], list[str]], config: Mapping[str, Any],
           store: str | Path | None = None) -> Verdict:
    rules = rules_from(config, env, store)._replace(
        deadline=time.monotonic() + PUSH_CHECK_SECONDS, checked={})
    if tool_name in ("Bash", "PowerShell"):
        command = tool_input.get("command") or ""
        shell = "bash" if tool_name == "Bash" else "powershell"
        return command_verdict(command, shell, rules, managed_dirty)
    if tool_name in READ_TOOLS:
        keys = {"Read": ("file_path",), "Grep": ("path", "glob"), "Glob": ("path", "pattern")}
        for key in keys[tool_name]:
            value = tool_input.get(key)
            if isinstance(value, str) and value:
                result = file_verdict(value, rules, reading=True)
                if result.kind != "allow":
                    return result
        return ALLOW
    if tool_name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        return file_verdict(path, rules)
    context_mode = CONTEXT_MODE_TOOL.match(tool_name)
    if context_mode:
        return context_mode_verdict(tool_name, context_mode.group(1), tool_input, rules,
                                    managed_dirty)
    return ALLOW


def managed_files(config: Mapping[str, Any]) -> list[str]:
    status_file = config.get("status_file") if isinstance(config.get("status_file"), str) \
        else "docs/STATUS.md"
    plans_dir = config.get("plans_dir") if isinstance(config.get("plans_dir"), str) \
        else "docs/plans"
    return [p for p in (status_file, plans_dir) if p]


def managed_changes(project_dir: str, paths: list[str]) -> list[str]:
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain", "--", *paths],
            cwd=project_dir or None, capture_output=True, text=True, encoding="utf-8", timeout=5)
    except (OSError, subprocess.SubprocessError):
        return []
    return [line[3:].strip() for line in result.stdout.splitlines() if line.strip()]


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
        project = os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or ""
        found = devflow_store.find(Path(project or "."))
        if found is None:
            return 0
        config = found.config
        if found.store is None:
            dirty = lambda: managed_changes(project, managed_files(config))
        else:
            dirty = lambda: []
        verdict = decide(data.get("tool_name", ""), data.get("tool_input") or {}, os.environ,
                         dirty, config, store=found.store)
    except Exception as error:
        verdict = Verdict("ask", f"guard.py failed: {type(error).__name__}: {error} -- not checked")
    if verdict.kind == "deny":
        print(verdict.reason, file=sys.stderr)
        return 2
    if verdict.kind == "ask":
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": verdict.reason,
        }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
