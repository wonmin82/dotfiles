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
that ID with `wait`. An identical active request can reuse its job once
readiness is confirmed. An incompatible request reports a conflict. Job data
lives in the primary Git checkout under `work/codex-watch/JOB_ID/`, including
for linked worktrees.
`request.json` holds the submitted options, `output.log` holds diagnostics,
and `result.json` records the terminal result. New results include UTC start
and finish timestamps and a monotonic elapsed duration in seconds. Local
runner logs show the applied worker slots after discovery and the configured
worker limit.
Keep the primary checkout and job directory available while work is active.

`RUNNING` means the worker recorded readiness and its OS lease is held at the
time of the check. If the watcher cannot observe the lease, the last recorded
state alone cannot confirm liveness. `status` returns `outcome: "UNCONFIRMED"`,
the job ID and log path, and a `detail` naming the failed operation and its OS
error. This is an observation response. It leaves the terminal result and
active reservation untouched and provides no cleanup confirmation. An I/O
error while closing the observer's lease handle also leaves liveness
unconfirmed. A released lease without a terminal result still yields `ERROR`.
Invalid job storage or records also yield `ERROR`.

`wait` keeps checking the same job at its usual polling interval through
temporary lease observation failures. A published terminal result takes
precedence and undergoes the usual validation, including revalidation of a
success. If the wait deadline arrives while lease observation is still
unavailable and no terminal result exists, the response contains both
`outcome: "UNCONFIRMED"` and `wait_expired: true`. A wait expiry limits that
CLI call and leaves the job and reservation alone. `TIMED_OUT` is a terminal
job outcome recorded when the job reaches its own timeout.

The CLI returns 0 for an accepted start or cancellation request, a confirmed
running status, or a valid success. It returns 1 for an unconfirmed status,
an unsuccessful result or request, or a wait expiry, and 2 for invalid CLI
input. Other terminal outcomes are `PASSED`, `FAILED`, `STALE`, `CANCELLED`,
and `ERROR`.

Start and reuse retry an unavailable lease observation within the readiness
limit. If observation is still unavailable, they return `UNCONFIRMED` with
`accepted: false`, the job ID, and its log path. Both revalidate any terminal
success within the readiness budget. `accepted: true` acknowledges a start
or reuse request. Use `outcome` to identify the verification result. For
example, a newly started job can be accepted and already report `FAILED` or
`STALE`. If there is too little time to revalidate a recorded success,
readiness reports `ERROR`.

Readiness expiry leaves the job and its reservation in place without
requesting cancellation. A worker may still be initializing. If no running
state or terminal result has appeared, start reports `ERROR` with the job ID
and log path. Follow the same job ID with `status` or `wait` after checking
the log. Those commands can still return `ERROR` while the state is missing.
The current records cannot distinguish delayed startup from a worker that
failed before recording readiness or a missing state record. The reservation
prevents a duplicate launch while ownership and cleanup remain uncertain.

An explicit `cancel` requires confirmed running status. On `UNCONFIRMED` it
returns `accepted: false` without writing a cancellation marker. An accepted
cancellation acknowledges a request. Use the same job ID with `status` or
`wait` to confirm the terminal result and cleanup. Cancelling a CI watch
affects the local watcher only. A remote cancellation has
`remote_conclusion: "cancelled"`.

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

## Hosted runner diagnostics

Read `output.log` for changes and a final observation per platform. Each line
identifies the UTC observation, run, attempt, full SHA, job ID and link when
known, evidence and remote job conclusion. Match step numbers to the job page.
The workflow can fail while a single job is cancelled. These lines do not
change stdout, result JSON, exit codes, stale checks or the workflow verdict.
A watcher deadline says nothing about remote completion.

Only the CI observation loop reads attempt jobs after checking run identity
and any requested PR association. Workflow polling stays at 15 seconds.
One read covers both checks on first observation, each observed workflow
status change and completion. While awaiting assignment, periodic reads
are at least 60 seconds apart from the last attempt. Overlapping reads
coalesce. Optional requests have a three-second budget and stop near the
deadline. HTTP 429 defers them until allowed, or for the rest of the watch
without a retry boundary. No diagnostic retries run in the background.

| State | Evidence |
| --- | --- |
| QUEUED | Queued job with numeric runner ID zero, empty name and empty steps array |
| ASSIGNED | Positive runner ID and nonempty name, no started step yet |
| RUNNING | Assigned with a real step start, including completed execution with a separate conclusion |
| UNASSIGNED_CANCELLED | Completed and cancelled with all three explicit empty runner fields as above and no previous assignment or step start |
| EXECUTION_TIMEOUT | Assigned and executing with a job timeout or a timed-out step in a failed or cancelled job |
| EXECUTION_CANCELLED | Assigned, started execution and cancelled without timeout proof |
| UNKNOWN | Missing, malformed, contradictory or unavailable evidence, including cancellation after assignment before a step starts |

A valid step start on the pinned job rules out later nonassignment even
across lookup errors. A start alone cannot confirm assignment or stop periodic
lookups. Skipped steps and pending or queued steps without a start do not count.

`timeout_source=job` takes precedence over `timeout_source=step`. A step
timeout alone cannot establish exhaustion of the job limit. A successful
job retains success even if a step timed out. The timed-out step takes
priority for the reported number and stage (`setup`, `checkout`, `mise-global`,
`main-tests`, `production-lock`, `watcher-tests` or `other`).

A lookup failure, incomplete page, duplicate name, wrong label, mismatched identity,
copied prior attempt or active job after workflow completion cannot establish
a cancellation before assignment. Use `unassigned_s` for elapsed observation
without assignment, `wait_s` for estimated creation-to-start delay and
`execution_s` for start-to-completion time. Missing or invalid timestamps
exclude the intervals that use them. A start before creation or after
completion invalidates both intervals without erasing assignment evidence.
Zero wait requires execution evidence. Neither elapsed time near a limit
nor `assignment=UNASSIGNED conclusion=cancelled cause=UNKNOWN` establishes
an outage, scheduler policy, intentional stop or permission to rerun.

### Manual review only

1. For a verified macOS UNASSIGNED_CANCELLED only, refresh GitHub. Exclude
   intentional stops, policy blocks, closed PRs, duplicates, superseded runs
   and newer valid runs. Stop if the target, cause or impact remains unclear.
2. Check repository, workflow path, event, run ID, latest attempt, job ID,
   `Tests (macOS ARM64)` and `macos-26`. Match the exact current main tip
   for pushes. For PRs check source repository, current full PR HEAD and
   associated run SHA separately from any synthetic merge checkout.
3. Immediately before acting, recheck all of the above, including dependent
   jobs that a [job rerun](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs)
   may start. State may still race. Select only the individual macOS job
   on its page. Stop if unavailable. Never rerun Ubuntu, all failed jobs or
   the entire workflow. The watcher makes no writes.
4. Record the new attempt and job ID, recheck the SHA and explicitly start
   a new watch pinned to that attempt. Do not recount carried-over results.

For repeated nonassignment check [GitHub Status](https://www.githubstatus.com/history),
account concurrency limits and overlapping macOS jobs across repositories.
Collect UTC times, run and job links, attempts, labels, runner fields, step
counts, Ubuntu comparisons, cancellation evidence and gaps for operator review.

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
reservation. The worker publishes its verification result while holding the
lease and releases the reservation after closing the lease successfully.
If the worker's close fails, its error remains in the log and the reservation
stays in place. A published result describes verification and runner resource
cleanup. Confirm worker shutdown separately before removing a retained
reservation. For `UNCONFIRMED` or an expired wait, follow the same job ID
with `status` or `wait` and inspect `output.log` before considering recovery.
Read `request.json` and `result.json` if present.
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

The watcher regression suite uses real POSIX leases on Linux and macOS and
injects lease I/O errors to exercise observation failures. Windows CRT lock
error classification is tested with a simulated backend. Actual filesystem
and sandbox policies can affect lease observations on the host where the
watcher runs.
