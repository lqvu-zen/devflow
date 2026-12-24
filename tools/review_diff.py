from __future__ import annotations

import os
import re
import shutil
import stat as file_modes
import subprocess
import sys
import time
from pathlib import Path

HOOKS_DIR = str(Path(__file__).resolve().parents[1] / "hooks")
if HOOKS_DIR not in sys.path:
    sys.path.insert(0, HOOKS_DIR)

import devflow_store
import guard

KEEP_SECONDS = 7 * 24 * 60 * 60
OWN_DIFF = re.compile(r"\d{8}-\d{6}-\d+\.diff")


def git(top, *args, env=None, stdin=None):
    done = subprocess.run(["git", "-C", str(top), "-c", "core.quotePath=false", *args],
                          capture_output=True, env=env, input=stdin)
    if done.returncode != 0:
        raise SystemExit(f"review_diff.py: git {args[0]} failed: "
                         f"{done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout


def names(output):
    return [n for n in output.decode("utf-8", "surrogateescape").split("\0") if n]


def pathspecs(entries):
    return "\0".join(entries).encode("utf-8", "surrogateescape")


def new_files(top):
    return names(git(top, "ls-files", "--others", "--exclude-standard", "-z"))


def secret_parts(config):
    section = config.get("guard")
    section = section if isinstance(section, dict) else {}
    if "secret_extensions" in section:
        extensions = [e.lstrip(".") for e in guard._strings(section.get("secret_extensions"))]
    else:
        extensions = list(guard.DEFAULT_SECRET_EXTENSIONS)
    entries = guard._strings(section.get("secret_dirs"))
    refs = guard.refs_from_env(os.environ, guard._ref_names(entries))
    return extensions, guard.roots_from(entries, refs)


def is_secret(top, name, secrets):
    extensions, folders = secrets
    return (name.lower().endswith(tuple("." + e.lower() for e in extensions))
            or guard.names_place(guard.flat(f"{top}/{name}"), folders))


def is_special(top, name):
    try:
        mode = os.lstat(os.path.join(top, name)).st_mode
    except OSError:
        return False
    return not (file_modes.S_ISREG(mode) or file_modes.S_ISLNK(mode))


def project_secrets(top):
    try:
        found = devflow_store.find(Path(top))
    except (OSError, ValueError) as error:
        raise SystemExit(f"review_diff.py: the devflow config cannot be read: {error}")
    return secret_parts(found.config if found else {})


def base_tree(top):
    head = subprocess.run(["git", "-C", str(top), "rev-parse", "-q", "--verify", "HEAD"],
                          capture_output=True)
    if head.returncode == 0:
        return "HEAD"
    return git(top, "hash-object", "-t", "tree", "--stdin", stdin=b"").decode().strip()


def build(top, git_dir, secrets):
    index = Path(git(top, "rev-parse", "--path-format=absolute", "--git-path", "index")
                 .decode("utf-8").strip())
    base = base_tree(top)
    folder = Path(git_dir) / "devflow-review"
    folder.mkdir(exist_ok=True)
    stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
    temp_index = folder / f"{stamp}.index"
    try:
        if index.is_file():
            shutil.copy2(index, temp_index)
        env = dict(os.environ, GIT_INDEX_FILE=str(temp_index))
        new = new_files(top)
        secret = [n for n in new if is_secret(top, n, secrets)]
        nested = [n for n in new if n.endswith("/") and n not in secret]
        special = [n for n in new if n not in secret and n not in nested and is_special(top, n)]
        shown = [n for n in new if n not in secret and n not in nested and n not in special]
        if shown:
            git(top, "add", "-N", "--pathspec-from-file=-", "--pathspec-file-nul",
                env=dict(env, GIT_LITERAL_PATHSPECS="1"), stdin=pathspecs(shown))
        changed = names(git(top, "diff", base, "--name-only", "--no-renames", "-z", env=env))
        excludes = [f":(exclude,glob,icase)**/*.{e}" for e in secrets[0]]
        excludes += [f":(exclude,literal){n}" for n in changed
                     if guard.names_place(guard.flat(f"{top}/{n}"), secrets[1])]
        scope = ["--", ".", *excludes]
        diff = git(top, "diff", base, "-M", "--no-color", "--no-ext-diff", *scope, env=env)
        stat = git(top, "diff", base, "-M", "--stat", "--no-color", "--no-ext-diff", *scope,
                   env=env)
    finally:
        temp_index.unlink(missing_ok=True)
    notes = [f"new file {n}: content left out, named like a secret\n" for n in secret]
    notes += [f"new folder {n}: its own git repository, content left out\n" for n in nested]
    notes += [f"new file {n}: not a regular file, content left out\n" for n in special]
    out = folder / f"{stamp}.diff"
    out.write_bytes(diff + "".join(notes).encode("utf-8", "surrogateescape"))
    return out, stat.decode("utf-8", "replace")


def prune(folder):
    oldest = time.time() - KEEP_SECONDS
    for path in Path(folder).glob("*.diff"):
        if not OWN_DIFF.fullmatch(path.name):
            continue
        try:
            if path.stat().st_mtime < oldest:
                path.unlink()
        except OSError:
            continue


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    top, git_dir = git(".", "rev-parse", "--show-toplevel", "--absolute-git-dir") \
        .decode("utf-8").splitlines()
    out, stat = build(top, git_dir, project_secrets(top))
    prune(out.parent)
    sys.stdout.write(out.as_posix() + "\n" + stat)
    return 0


if __name__ == "__main__":
    sys.exit(main())
