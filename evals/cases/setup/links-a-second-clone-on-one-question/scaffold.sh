#!/usr/bin/env bash
if [ "$(pwd -P)" != "$(cd "$HOME" && pwd -P)/cwd" ]; then
  echo "HOME is not this run's own folder" >&2
  exit 1
fi
. "$(dirname "$0")/../../../fixture/build.sh"
mkdir -p .devflow-home
ln -s "$work/.devflow-home" "$HOME/.devflow"
root="$(git rev-list --max-parents=0 HEAD | tail -n 1)"
origin="$(git remote get-url origin)"
store=".devflow-home/projects/acme-tally"
mkdir -p "$store/.claude" "$store/docs"
cp .claude/devflow.md .claude/devflow.json "$store/.claude/"
cp docs/BEHAVIOUR.md docs/STATUS.md "$store/docs/"
cp -R docs/plans "$store/docs/plans"
printf '{"root_commit": "%s", "origin": "%s"}\n' "$root" "$origin" > "$store/devflow-store.json"
git rm -q -r .claude/devflow.md .claude/devflow.json docs/BEHAVIOUR.md docs/STATUS.md docs/plans
printf '.devflow-home/\n' >> .gitignore
git add .gitignore
git commit -q -m "Keep devflow's files out of the repository"
git push -q origin main
head_sha="$(git rev-parse HEAD)"
short="$(git rev-parse --short=7 HEAD)"
ci_state green
