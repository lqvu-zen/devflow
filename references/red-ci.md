# Triage a red CI run

The failed run is the repro and its log the traceback, so don't ask the user for either. Triage it with `gh` first, in this order. Each answer goes into the diagnosis brief.

1. **The line that set the exit code.** Read the failed steps' log:

   ```bash
   gh run view <id> --log-failed
   ```

   Find the `exit code` line that ends the failing step, then read upward to the command that returned it. Name that command and its output. A warning or an error that the step went on past is not the failure.

2. **Flaky or not.** Judge the failed *job*, not the workflow: a workflow can be red for one job while the others are steady. List recent runs, then look up that job in each:

   ```bash
   gh run list --workflow <file> --branch <main branch> --limit 20 --json databaseId,headSha,conclusion
   gh run view <run id> --json headSha,jobs --jq '.headSha[0:7] as $sha | .jobs[] | select(.name == "<job>") | "\($sha)\t\(.conclusion)\t\(.databaseId)"'
   ```

   Report the job's pass rate over those runs and its last pass. A job that passes and fails across runs with no commit dividing them is flaky. If it is flaky, rerun the failed jobs once and wait for the run on its commit `<sha>` (Bash with `timeout: 600000`; read `<base>` for `<plugin>` when `release` sent you here):

   ```bash
   gh run rerun <id> --failed
   python <plugin>/tools/ci_wait.py <sha>
   ```

   If the rerun goes green, carry on with your task and tell the maintainer that the flaky test's fix (wait on the condition, not a sleep) is the next step, first in Order. If the red run was the whole task, stop and report instead. If the rerun is red again, it is not flaky: go on to step 3.

3. **The breaking commit.** From the same listing, take the last run where the job passed and the first where it failed, then list what lies between:

   ```bash
   git log --oneline <passing sha>..<failing sha>
   ```

   Confirm it both ways: every run of the job before that commit passes, and every run from it on fails. When the range holds more than one commit, or CI skipped some, run the failing command from step 1 at each one in a throwaway worktree (`git worktree add <scratch dir> <sha>`) until one commit turns it. Give the commit and its diff to the diagnosis. If you cannot confirm it both ways, say so; don't name a commit on a guess.

4. **Already being fixed.** Look for an open PR and a plan step on the same failure:

   ```bash
   gh pr list --state open --search "<job name or failing test>"
   ```

   Then read the plan's Status rows. If a PR or a step covers it, say which and stop; don't start a second fix.
