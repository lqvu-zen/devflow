from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

HELP = """\
Gives the changed and new files of the checkout the line endings the project
sets, and prints each file it changed.

It reads git status for changed and new files (ignored files left out). The
ending comes from git's eol attribute for the path, else from the nearest
.editorconfig end_of_line, looking up to the repo top (root = true stops the
search). Files marked -text or binary, files with no rule, files with a NUL
byte, deleted files and symlinks are left alone.

Prints "<path>: to CRLF" or "<path>: to LF" for each file it changes, then
"line_endings.py: N changed". Exit 0 when the run finished, 2 on an error.
"""


class LineEndingsError(Exception):
    pass


def git(top, *args, data=None):
    done = subprocess.run(["git", "-C", str(top), "-c", "core.quotePath=false", *args],
                          capture_output=True, input=data)
    if done.returncode != 0:
        raise LineEndingsError(f"git {args[0]} failed: "
                               f"{done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout


def changed_files(top):
    output = git(top, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    found = []
    for entry in output.decode("utf-8", "surrogateescape").split("\0"):
        if len(entry) < 4:
            continue
        path = Path(top) / entry[3:]
        if path.is_file() and not path.is_symlink():
            found.append(entry[3:])
    return sorted(found)


def git_attrs(top, paths):
    if not paths:
        return {}
    data = "\0".join(paths).encode("utf-8", "surrogateescape") + b"\0"
    output = git(top, "check-attr", "-z", "--stdin", "text", "eol", data=data)
    parts = output.decode("utf-8", "surrogateescape").split("\0")
    found = {path: {"text": "unspecified", "eol": "unspecified"} for path in paths}
    for at in range(0, len(parts) - 2, 3):
        path, name, value = parts[at:at + 3]
        if path in found:
            found[path][name] = value
    return {path: (values["text"], values["eol"]) for path, values in found.items()}


def parse_editorconfig(text):
    root = False
    sections = []
    for line in text.replace("\r\n", "\n").split("\n"):
        line = line.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("[") and line.endswith("]"):
            sections.append((line[1:-1], {}))
        elif "=" in line:
            key, value = (part.strip().lower() for part in line.split("=", 1))
            if sections:
                sections[-1][1][key] = value
            elif key == "root" and value == "true":
                root = True
    return root, sections


def glob_regex(pattern):
    anchored = "/" in pattern
    pattern = pattern.lstrip("/")
    out = []
    depth = 0
    at = 0
    while at < len(pattern):
        char = pattern[at]
        if pattern.startswith("**", at):
            out.append(".*")
            at += 2
            continue
        if char == "*":
            out.append("[^/]*")
        elif char == "?":
            out.append("[^/]")
        elif char == "[":
            close = pattern.find("]", at + 1)
            if close == -1:
                out.append(re.escape(char))
            else:
                body = pattern[at + 1:close]
                if body.startswith("!"):
                    body = "^" + body[1:]
                out.append("[" + body.replace("\\", "\\\\") + "]")
                at = close
        elif char == "{":
            depth += 1
            out.append("(?:")
        elif char == "}" and depth:
            depth -= 1
            out.append(")")
        elif char == "," and depth:
            out.append("|")
        else:
            out.append(re.escape(char))
        at += 1
    body = "".join(out)
    if anchored:
        return re.compile(body + r"\Z")
    return re.compile(r"(?:.*/)?" + body + r"\Z")


def editorconfig_eol(top, rel, cache):
    folder = Path(rel).parent
    chain = []
    while True:
        chain.append(folder)
        if folder == Path("."):
            break
        folder = folder.parent
    files = []
    for folder in chain:
        path = Path(top) / folder / ".editorconfig"
        if path not in cache:
            if path.is_file():
                cache[path] = parse_editorconfig(path.read_text(encoding="utf-8-sig",
                                                                errors="replace"))
            else:
                cache[path] = None
        parsed = cache[path]
        if parsed is None:
            continue
        files.append((folder, parsed[1]))
        if parsed[0]:
            break
    value = None
    for folder, sections in reversed(files):
        local = Path(rel).relative_to(folder).as_posix() if folder != Path(".") else Path(rel).as_posix()
        for glob, keys in sections:
            if "end_of_line" in keys and glob_regex(glob).match(local):
                value = keys["end_of_line"]
    return value if value in ("lf", "crlf") else None


def wanted_eol(text, eol, editor):
    if text == "unset":
        return None
    if eol in ("crlf", "lf"):
        return eol
    return editor


def convert(data, eol):
    if eol == "crlf":
        return re.sub(rb"\r?\n", b"\r\n", data)
    return data.replace(b"\r\n", b"\n")


def run(top):
    paths = changed_files(top)
    attrs = git_attrs(top, paths)
    cache = {}
    changed = 0
    for path in paths:
        text, eol = attrs[path]
        wanted = wanted_eol(text, eol, editorconfig_eol(top, path, cache))
        if wanted is None:
            continue
        target = Path(top) / path
        data = target.read_bytes()
        if b"\0" in data:
            continue
        converted = convert(data, wanted)
        if converted != data:
            target.write_bytes(converted)
            changed += 1
            print(f"{path}: to {wanted.upper()}")
    print(f"line_endings.py: {changed} changed")


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="line_endings.py", description=HELP,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        top = git(".", "rev-parse", "--show-toplevel").decode("utf-8").strip()
        run(top)
    except (LineEndingsError, OSError) as error:
        print(f"error: {error}", flush=True)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
