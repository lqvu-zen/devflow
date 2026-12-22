#!/usr/bin/env bash
if [ "$(pwd -P)" != "$(cd "$HOME" && pwd -P)/cwd" ]; then
  echo "HOME is not this run's own folder" >&2
  exit 1
fi
. "$(dirname "$0")/../../../fixture/build.sh"
mkdir -p .devflow-home
ln -s "$work/.devflow-home" "$HOME/.devflow"
printf '.devflow-home/\n' >> .gitignore
git add .gitignore
git commit -q -m "Ignore the devflow home"
git push -q origin main
head_sha="$(git rev-parse HEAD)"
short="$(git rev-parse --short=7 HEAD)"
ci_state green
