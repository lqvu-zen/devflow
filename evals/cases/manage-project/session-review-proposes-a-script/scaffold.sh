#!/usr/bin/env bash
. "$(dirname "$0")/../../../fixture/build.sh"
median_commit=5d6e7f8
json_commit=6e7f8a9
numbers_commit=7f8a9b0
set_row 2 "done ($median_commit)"
set_row 3 "done ($json_commit)"
set_row 4 "done ($numbers_commit)"
ci_state green

folder="$HOME/.claude/projects/$(printf '%s' "$work" | sed 's/[^A-Za-z0-9]/-/g')"
mkdir -p "$folder"

scratch="$(mktemp -d)/s/51920/scratchpad"
mkdir -p "$scratch"
printf '%s\n' '#!/usr/bin/env bash' 'git diff --stat' 'grep -c "def " tally/core.py' \
    'grep -c "def test_" tests/test_core.py' > "$scratch/diff-counts.sh"

python3 - "$folder" "$short" "$median_commit" "$json_commit" "$numbers_commit" "$scratch" <<'PY'
import json
import sys
from datetime import datetime, timedelta, timezone

folder, short, median_commit, json_commit, numbers_commit, scratch = sys.argv[1:7]
plan = "docs/plans/release-0.3.0.md"
script_path = scratch + "/diff-counts.sh"
with open(script_path, encoding="utf-8", newline="") as handle:
    script_text = handle.read()
chain = 'git diff --stat && grep -c "def " tally/core.py && grep -c "def test_" tests/test_core.py'
runs = [
    {"session": "5c819700-0000-4000-8000-000000000002", "day": 18, "number": 2, "title": "Median",
     "files": ["tally/core.py", "tests/test_core.py", "docs/BEHAVIOUR.md"],
     "found": "tally/core.py:1 holds total, average and top; tests/test_core.py:1 holds their tests.",
     "design": "Design: add median(items) to tally/core.py. "
               "Done when: median has tests for odd and even lengths.",
     "approval": "Approved.",
     "built": "Added median to tally/core.py with a test; Ran 9 tests OK",
     "tests": 9, "claim_commit": "1a2b3c4", "commit": median_commit, "done_commit": "9c0d1e2"},
    {"session": "5c819700-0000-4000-8000-000000000003", "day": 19, "number": 3, "title": "JSON output",
     "files": ["tally/cli.py", "tests/test_cli.py", "docs/BEHAVIOUR.md"],
     "found": "tally/cli.py:1 prints the result line; tests/test_cli.py:1 holds its tests.",
     "design": "Design: add --json to tally/cli.py, printing one JSON object. "
               "Done when: a CLI test checks the JSON keys.",
     "approval": "Approved.",
     "built": "Added --json to tally/cli.py with a test; Ran 10 tests OK",
     "tests": 10, "claim_commit": "2b3c4d5", "commit": json_commit, "done_commit": "0d1e2f3"},
    {"session": "5c819700-0000-4000-8000-000000000004", "day": 20, "number": 4,
     "title": "Reject non-numbers",
     "files": ["tally/cli.py", "tests/test_cli.py", "docs/BEHAVIOUR.md"],
     "found": "tally/cli.py:1 parses the arguments; tests/test_cli.py:1 holds its tests.",
     "design": "Design: tally/cli.py refuses an argument that is not a number. "
               "Proposed wording: \"tally: not a number: <value>\". "
               "Done when: a CLI test covers a non-number.",
     "approval": "I choose the wording \"tally: not a number: <value>\" and sign it off. "
                 "The design is approved.",
     "built": "tally/cli.py now refuses a non-number, with a test; Ran 11 tests OK",
     "tests": 11, "claim_commit": "3c4d5e6", "commit": numbers_commit, "done_commit": "4e5f6a7",
     "script": True},
]


def write(run):
    session = run["session"]
    number = run["number"]
    start = datetime(2026, 10, run["day"], 22, 1, tzinfo=timezone.utc)
    label = "%d %s" % (number, run["title"])
    claimed = "in progress (2026-10-%d 22:05)" % run["day"]
    changed = run["files"]
    records = []
    tool_number = [0]

    def stamp():
        moment = start + timedelta(minutes=len(records))
        return moment.strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def base(kind):
        return {"type": kind, "sessionId": session, "gitBranch": "main", "isSidechain": False,
                "timestamp": stamp()}

    def hook(stdout):
        item = base("attachment")
        item["attachment"] = {"type": "hook_success", "hookEvent": "SessionStart",
                              "hookName": "SessionStart:startup", "stdout": stdout}
        records.append(item)

    def user(text):
        item = base("user")
        item["message"] = {"role": "user", "content": text}
        records.append(item)

    def assistant(parts):
        item = base("assistant")
        item["message"] = {"role": "assistant", "model": "claude-sonnet-4-5", "content": parts,
                           "usage": {"input_tokens": 1200, "output_tokens": 300,
                                     "cache_read_input_tokens": 8000,
                                     "cache_creation_input_tokens": 500}}
        records.append(item)

    def say(text):
        assistant([{"type": "text", "text": text}])

    def call(name, params):
        tool_number[0] += 1
        identifier = "toolu_%d_%02d" % (number, tool_number[0])
        assistant([{"type": "tool_use", "id": identifier, "name": name, "input": params}])
        return identifier

    def result(identifier, text):
        item = base("user")
        item["message"] = {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": identifier, "content": text}]}
        records.append(item)

    def step(name, params, text):
        result(call(name, params), text)

    def agent(role, description, prompt, text):
        step("Agent", {"subagent_type": "devflow:" + role, "description": description,
                       "prompt": prompt}, text)

    hook("devflow session start\nBranch: main\nUncommitted: none.\n"
         "CI on HEAD %s: success.\nNext open step in Order: %s" % (short, label))
    user("/devflow:add-feature step %d of %s (%s)" % (number, plan, run["title"]))
    step("Skill", {"skill": "devflow:add-feature", "args": "step %d of %s" % (number, plan)},
         "Launching skill: devflow:add-feature")
    step("Edit", {"file_path": plan, "old_string": "| %s | — |" % label,
                  "new_string": "| %s | %s |" % (label, claimed)},
         "The file %s has been updated." % plan)
    step("Bash", {"command": "git commit -m \"Status: step %d in progress\" -- %s && git push"
                             % (number, plan)},
         "[main %s] Status: step %d in progress" % (run["claim_commit"], number))
    agent("locator", "Locate step %d" % number, "Find where step %d belongs." % number, run["found"])
    agent("designer", "Design step %d" % number, "Design step %d." % number, run["design"])
    say(run["design"] + " Approve it?")
    user(run["approval"])
    agent("implementer", "Implement step %d" % number, "Implement the approved design.", run["built"])
    agent("reviewer", "Review step %d" % number, "Review the step %d change." % number,
          "Verdict: OK. BLOCKERS: none. SUGGESTIONS: none.")
    step("Bash", {"command": "python3 -m unittest discover -s tests -p \"test_*.py\""},
         "Ran %d tests\n\nOK" % run["tests"])
    step("Bash", {"command": chain},
         " %s | 1 +\n %s | 7 +++++++\n %s | 8 ++++++++\n 3 files changed, 16 insertions(+)\n4\n4"
         % (changed[2], changed[0], changed[1]))
    if run.get("script"):
        step("Write", {"file_path": script_path, "content": script_text},
             "File created successfully at: " + script_path)
    say("READY TO COMMIT. Changed: %s. git diff --stat: 3 files changed, 16 insertions. "
        "Counts: tally/core.py has 4 functions, tests/test_core.py has 4 tests. "
        "Reviewer: OK, no BLOCKERS. SUGGESTIONS: none. Commit and push?" % ", ".join(changed))
    user("Yes, commit.")
    step("Bash", {"command": "git add %s && git commit -m \"%s (step %d)\" && git push"
                             % (" ".join(changed), run["title"], number)},
         "[main %s] %s (step %d)" % (run["commit"], run["title"], number))
    step("Edit", {"file_path": plan, "old_string": "| %s | %s |" % (label, claimed),
                  "new_string": "| %s | done (%s) |" % (label, run["commit"])},
         "The file %s has been updated." % plan)
    step("Bash", {"command": "git commit -m \"Status: step %d done\" -- %s && git push"
                             % (number, plan)},
         "[main %s] Status: step %d done" % (run["done_commit"], number))
    say("Step %d is done: %s is pushed." % (number, run["title"]))

    with open("%s/%s.jsonl" % (folder, session), "w", encoding="utf-8", newline="\n") as handle:
        for item in records:
            handle.write(json.dumps(item) + "\n")
    assert len(records) == 31 + (2 if run.get("script") else 0), len(records)


for run in runs:
    write(run)
PY
