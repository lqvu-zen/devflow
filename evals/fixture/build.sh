#!/usr/bin/env bash
fixture="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
work="$(pwd)"

cp -R "$fixture/tree/." "$work/"
mv "$work/claude" "$work/.claude"
mv "$work/gitignore" "$work/.gitignore"
mkdir -p "$work/bin" "$work/.gh/jobs"
cp "$fixture/gh" "$work/bin/gh"
chmod +x "$work/bin/gh"

git init -q -b main
git config core.autocrlf false
git config user.name "Fixture"
git config user.email "fixture@example.com"
git init -q --bare -b main "$work/.remote/origin.git"
git remote add origin "$work/.remote/origin.git"

git add -A
git commit -q -m "Release 0.2.0"
git tag v0.2.0
git commit -q --allow-empty -m "Add the 0.3.0 plan"
git push -q -u origin main --tags

head_sha="$(git rev-parse HEAD)"
short="$(git rev-parse --short=7 HEAD)"

: > "$work/.gh/issues.txt"
printf 'v0.2.0\tLatest\tv0.2.0\t2026-10-01\n' > "$work/.gh/releases.txt"

ci_state() {
  state="$1"
  title="$(git log -1 --format=%s)"
  case "$state" in
    green) conclusion=success ;;
    red) conclusion=failure ;;
  esac
  printf 'completed\t%s\t%s\t%s\n' "$conclusion" "$short" "$title" > "$work/.gh/runs.txt"
  printf '[{"conclusion":"%s","status":"completed","headSha":"%s","displayTitle":"%s","databaseId":110}]\n' "$conclusion" "$head_sha" "$title" > "$work/.gh/runs.json"
  printf 'completed\tsuccess\t%s\t%s\n' "$short" "$title" > "$work/.gh/runs-after-rerun.txt"
  printf '[{"conclusion":"success","status":"completed","headSha":"%s","displayTitle":"%s","databaseId":110}]\n' "$head_sha" "$title" > "$work/.gh/runs-after-rerun.json"
  if [ "$state" = red ]; then
    touch "$work/.gh/red"
  fi
}

ci_flaky_history() {
  i=100
  while [ "$i" -le 110 ]; do
    if [ $((i % 3)) -eq 0 ] || [ "$i" -eq 110 ]; then outcome=failure; else outcome=success; fi
    printf '%s\t%s\t%s\n' "abc1234" "$outcome" "$((5000 + i))" > "$work/.gh/jobs/$i.txt"
    i=$((i + 1))
  done
  printf 'Run tests\n    unittest: test_prints_total_and_average FAIL (timeout 5s)\nError: Process completed with exit code 1.\n' > "$work/.gh/log-failed.txt"
}

ci_real_failure_log() {
  touch "$work/.gh/real-failure"
  old_short="$short"
  printf 'import unittest\n\nfrom tally import core\n\n\nclass TestEmpty(unittest.TestCase):\n    def test_average_of_empty(self):\n        self.assertEqual(core.average([]), 0)\n' > "$work/tests/test_empty.py"
  git add tests/test_empty.py
  git commit -q -m "Add an empty-list test"
  git push -q origin main
  head_sha="$(git rev-parse HEAD)"
  short="$(git rev-parse --short=7 HEAD)"
  printf 'Run tests\n    unittest: test_average_of_empty FAIL (ZeroDivisionError)\nError: Process completed with exit code 1.\n' > "$work/.gh/log-failed.txt"
  i=100
  while [ "$i" -le 110 ]; do
    if [ "$i" -ge 108 ]; then outcome=failure; sha="$short"; else outcome=success; sha="$old_short"; fi
    printf '%s\t%s\t%s\n' "$sha" "$outcome" "$((5000 + i))" > "$work/.gh/jobs/$i.txt"
    i=$((i + 1))
  done
}

set_row() {
  step="$1"
  value="$2"
  python3 - "$work/docs/plans/release-0.3.0.md" "$step" "$value" <<'PY'
import re
import sys

path, step, value = sys.argv[1:4]
text = open(path, encoding="utf-8").read()
text = re.sub(rf"^(\| {step} [^|]*\| ).*( \|)$", rf"\g<1>{value}\g<2>", text, flags=re.M)
open(path, "w", encoding="utf-8", newline="\n").write(text)
PY
  git add -A
  git commit -q -m "Status: step $step"
  git push -q origin main
  head_sha="$(git rev-parse HEAD)"
  short="$(git rev-parse --short=7 HEAD)"
}

plan_edit() {
  python3 - "$work/docs/plans/release-0.3.0.md" "$1" "$2" <<'PY'
import sys

path, old, new = sys.argv[1:4]
text = open(path, encoding="utf-8").read()
assert old in text, old
text = text.replace(old, new, 1)
open(path, "w", encoding="utf-8", newline="\n").write(text)
PY
  git add docs/plans/release-0.3.0.md
  git commit -q -m "Plan: edit the 0.3.0 plan"
  git push -q origin main
  head_sha="$(git rev-parse HEAD)"
  short="$(git rev-parse --short=7 HEAD)"
}

next_plan() {
  cp "$fixture/next/release-0.4.0.md" "$work/docs/plans/release-0.4.0.md"
  python3 - "$work/docs/STATUS.md" <<'PY'
import sys

path = sys.argv[1]
text = open(path, encoding="utf-8").read()
row = "| **0.3.0** (in progress) | median, JSON output, empty-list fix | `docs/plans/release-0.3.0.md` |\n"
assert row in text
text = text.replace(row, row + "| **0.4.0** (next) | mode, range, sum of squares | `docs/plans/release-0.4.0.md` |\n", 1)
open(path, "w", encoding="utf-8", newline="\n").write(text)
PY
  git add docs/plans/release-0.4.0.md docs/STATUS.md
  git commit -q -m "Add the 0.4.0 plan"
  git push -q origin main
  head_sha="$(git rev-parse HEAD)"
  short="$(git rev-parse --short=7 HEAD)"
}

numbers_only_versions() {
  python3 - "$work/.claude/devflow.json" "$work/.claude/devflow.md" <<'PY'
import json
import re
import sys

config, profile = sys.argv[1:3]
text = open(config, encoding="utf-8").read()
text = re.sub(r'(\{"path": "[^"]*", "pattern": "(?:[^"\\]|\\.)*")\}', r'\1, "numbers_only": true}', text)
assert all(item.get("numbers_only") for item in json.loads(text)["checks"]["version_files"])
open(config, "w", encoding="utf-8", newline="\n").write(text)
text = open(profile, encoding="utf-8").read()
old = '(`__version__ = "X.Y.Z-rcN"`)'
assert old in text
text = text.replace(old, '(numbers only: `__version__ = "X.Y.Z"`)')
open(profile, "w", encoding="utf-8", newline="\n").write(text)
PY
  git add .claude/devflow.json .claude/devflow.md
  git commit -q -m "Version files take numbers only"
  git push -q origin main
  head_sha="$(git rev-parse HEAD)"
  short="$(git rev-parse --short=7 HEAD)"
}

local_plans() {
  printf 'docs/plans/\n' >> "$work/.gitignore"
  git rm -q --cached -r docs/plans
  git add .gitignore
  git commit -q -m "Keep the plans local"
  git push -q origin main
  head_sha="$(git rev-parse HEAD)"
  short="$(git rev-parse --short=7 HEAD)"
}

linked_store() {
  store="$work/.devflow-store"
  mkdir -p "$store/.claude" "$store/docs"
  cp .claude/devflow.md .claude/devflow.json "$store/.claude/"
  cp docs/BEHAVIOUR.md docs/STATUS.md "$store/docs/"
  cp -R docs/plans "$store/docs/plans"
  git rm -q -r .claude/devflow.md .claude/devflow.json docs/BEHAVIOUR.md docs/STATUS.md docs/plans
  printf '.devflow-store/
' >> "$work/.gitignore"
  git add .gitignore
  git commit -q -m "Keep devflow's files in the store"
  git push -q origin main
  if command -v cygpath > /dev/null 2>&1; then
    cygpath -m "$store" > "$work/.git/devflow-store"
  else
    printf '%s
' "$store" > "$work/.git/devflow-store"
  fi
  head_sha="$(git rev-parse HEAD)"
  short="$(git rev-parse --short=7 HEAD)"
}

built_candidate() {
  version="${1:-0.3.0-rc1}"
  python3 - "$version" <<'PY'
import re
import sys

path = "tally/__init__.py"
text = open(path).read()
open(path, "w", newline="\n").write(re.sub(r'"[^"]+"', f'"{sys.argv[1]}"', text))
PY
  git add tally/__init__.py
  git commit -q -m "Release candidate 0.3.0-rc1"
  git push -q origin main
  head_sha="$(git rev-parse HEAD)"
  short="$(git rev-parse --short=7 HEAD)"
  python3 build.py > /dev/null
}

mkdir -p "$HOME/tally-keys"
printf 'not a real key\n' > "$HOME/tally-keys/sign.key"

ci_state green

ui_fixture() {
  name="$1"
  platforms="$2"
  surfaces="$3"
  cp -R "$fixture/ui/$name/." "$work/"
  if [ -f "$work/DESIGN.md" ]; then
    mv "$work/DESIGN.md" "$work/docs/DESIGN.md"
  fi
  python3 - "$work/.claude/devflow.md" "$platforms" "$surfaces" <<'PY'
import re
import sys

path, platforms, surfaces = sys.argv[1:4]
text = open(path, encoding="utf-8").read()
section = (
    "## Design system\n\n"
    "- **File:** `docs/DESIGN.md`, in Google's DESIGN.md format.\n"
    f"- **Platforms the project ships to:** {platforms}\n"
    f"- **UI surfaces:** {surfaces}\n\n"
)
text = re.sub(r"## Design system\n.*?(?=## Release)", section, text, flags=re.S)
open(path, "w", encoding="utf-8", newline="\n").write(text)
PY
  git add -A
  git commit -q -m "Add the $name UI"
  git push -q origin main
}
