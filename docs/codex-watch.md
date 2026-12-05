# Asynchronous verification

Use Python 3.9+ from a checkout of this repository. Linux and macOS can run
local and CI watcher jobs. The watched `Installer tests` workflow uses stable
check names `Tests (Ubuntu)` on Ubuntu 26.04 x64 and `Tests (macOS ARM64)` on
macOS 26 ARM64. Intel macOS compatibility is best-effort and its direct runner
defaults to one worker. The test guide describes CI coverage, including the
Ubuntu 26.04 disposable Docker tests for privileged system-mode installation,
ownership, and production locking. [Test guide](../tests/README.md)
Windows Native CI watching and job management are implemented and await
native validation. Local watcher jobs require Linux or macOS. CI watching
also requires a signed-in GitHub CLI with access to the repository.

```sh
python3 -B scripts/codex_wait.py local --quick --parallel 4
python3 -B scripts/codex_wait.py ci --repo wonmin82/dotfiles --run-id "$run_id" \
    --sha "$run_sha" --attempt "$attempt" --pr "$pr_number" --pr-head-sha "$pr_head_sha"
python3 -B scripts/codex_wait.py wait "$job_id"
python3 -B scripts/codex_wait.py status "$job_id"
python3 -B scripts/codex_wait.py cancel "$job_id"
```

`local` delegates to `tests/run.sh` and accepts its three selection modes,
`--parallel N` and `--verbose`. With no mode it runs the full suite. A direct
runner invocation uses the same selection and result policy.

For `ci`, obtain the run ID and workflow run SHA from `gh run view`. In a PR
watch, supply the current PR HEAD separately. The checkout for a pull request
workflow can be a synthetic merge commit. When GitHub omits the run's PR list,
the watcher verifies the run's source repository, ref and SHA against the PR
and checks GitHub's commit-to-PR association. Omit `--pr` and `--pr-head-sha`
for a run without a PR assertion. Omitting `--attempt` pins the current attempt
at startup. A new attempt, changed PR HEAD or unverified association invalidates
success. The watcher reads status and conclusion together from the Actions
Run REST response. The result covers one pinned workflow. Check
all required PR checks and approval separately.

## Job results and time limits

The start command acknowledges worker readiness and prints a job ID. Reuse
that ID with `wait`. An identical active request returns its existing job ID
and an incompatible request reports a conflict. Job data lives in the primary
Git checkout under `work/codex-watch/JOB_ID/`, including for linked worktrees.
`request.json` holds the submitted options, `output.log` holds diagnostics,
and `result.json` records the terminal result. New results include UTC start
and finish timestamps and a monotonic elapsed duration in seconds. Local
runner logs show the applied worker slots after discovery and the configured
worker limit.
Keep the primary checkout and job directory available while work is active.

Statuses are `RUNNING`, `PASSED`, `FAILED`, `STALE`, `CANCELLED`,
`TIMED_OUT` and `ERROR`. The CLI returns 0 for an accepted start or cancellation
request, running status or a valid success, 1 for unsuccessful outcomes and
wait expiry, and 2 for invalid CLI input. A wait expiry includes
`wait_expired: true` and leaves the job running. Cancellation acknowledges a
request. Use the same job ID to confirm terminal status and cleanup.
Cancelling a CI watch affects the local watcher only. A remote cancellation
has `remote_conclusion: "cancelled"`.

| Limit | Default |
| --- | ---: |
| Local job | 30 minutes |
| CI job | 45 minutes |
| Worker readiness | 5 seconds |
| A single wait | 45 seconds |
| CI polling | 15 seconds |
| One `gh` query | 10 seconds |

Set `--timeout SECONDS` on `local`, `ci` or `wait` for the associated limit.
Cancellation and job timeout allow a bounded cleanup period. A lookup can take
up to its command timeout before the watcher observes cancellation.

## Input validity and recovery

A local fingerprint covers HEAD, checkout identity and the contents, types,
executable bits and link text of paths listed by Git, including nonignored
untracked files. The launcher fingerprints the request to check active Job
reuse. The worker fingerprints again immediately before running the suite
to catch changes between request and execution. It verifies the fingerprint
on successful completion and before reusing a stored success. An unsafe or
unstable listed path prevents a valid success. Keep source inputs stable
until the run finishes. Fingerprints compare
observations at specific times. Transient edits between observations and
changes to ignored files, external dependencies or the execution environment
are outside their coverage. A changed input can make a stored success show as
`STALE` without changing the original terminal record.

An `ERROR` with unconfirmed cleanup retains its active reservation and
diagnostics. Loss of a worker or completion record can also leave a
reservation. Read `request.json`, `result.json` if present, and `output.log`.
The runner reports retained module logs and test directories. For tmux, use
the recorded private socket and confirm its server identity and
`@dotfiles-test-owner` value. For Docker,
check the recorded daemon identity, container name, full ID when available,
and ownership label on that daemon. An interrupted create can leave a
container with a known name and label before its ID was recorded. Verify
ownership before acting on a resource. A saved PID or a missing socket alone
is insufficient evidence.

After confirming the job and owned resources have stopped, identify the
reservation in `work/codex-watch/active/` that refers to that job's
`request.json` and remove just that reservation. Keep the logs and job records
while ownership or cleanup is uncertain. The watcher has no automatic
recovery or log retention service.
