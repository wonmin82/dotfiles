# Installer tests

The suite uses Python 3.9+ and its standard `unittest` library. Bash and the
standard platform utilities are still required. Bash syntax checks and
ShellCheck run separately in CI.

| Command | Coverage |
| --- | --- |
| `./tests/run.sh --quick` | CLI, manifests and tree expansion, file policy, backups, application paths, concurrency, and failure contracts |
| `./tests/run.sh` | Quick suite, all five simulated entry points, and available native regressions |
| `./tests/run.sh --ci --verbose` | Require applicable test groups and fail unexpected skips |
| `./tests/run.sh --ci --parallel 4 --verbose` | Run the same CI selection with up to four module workers |
| `./tests/run.sh --parallel 1` | Run selected tests sequentially in the discovery process |
| `./tests/run.sh --native` | Native installer checks and available Vim, Zsh, and tmux runtime regressions |
| `./tests/run.sh --verbose` | Report individual tests and skip reasons |
| `python3 -B -m unittest discover -s tests -v` | Standard discovery for the complete suite |
| `python3 -B -m unittest discover -s scripts/tests -v` | Exercise the watcher using independent fixtures |

Apple Silicon macOS uses up to four module workers by default with native
Python. Other hosts default to one worker. Each CI job sets an explicit limit
of four workers. Ubuntu has a 20-minute job limit and macOS ARM64 has a
25-minute limit. Intel macOS can run the same direct tests with a sequential
default. Intel compatibility is best-effort.
Use the runner's `Worker slots` line to see the limit applied after discovery.

The CI check names stay the same across OS version upgrades on each platform.

| CI check | GitHub-hosted runner | Native validation |
| --- | --- | --- |
| `Tests (Ubuntu)` | `ubuntu-26.04` (x64) | Ubuntu user-mode installer, host-side tests, and the real mise acceptance test |
| `Tests (macOS ARM64)` | `macos-26` (ARM64) | Apple Silicon installer, system Bash 3.2, runtime, the real mise acceptance test, and production-lock checks |

The Ubuntu job installs `man-db` and GNU `info` with apt and the official
mise 2026.12.7 standalone binary, verified against its published SHA-256, in
a root-owned `/usr/local/mise/bin`. The runner image makes `/usr/local/bin`,
`/opt` and `/usr/share` writable by everyone, and Dotfiles does not run a mise
there. The macOS job uses a checksum-verified mise 2026.12.14 standalone release
in the runner's temporary directory and supplies `texinfo` with Homebrew. It
uses the checksum-verified standalone uv 0.14.0 release for the SDK fixture.
Because CI mode fails on
unexpected skips, a local `--ci` run needs mise, `man`, GNU `info` and tmux
too.

The macOS CI job requires an individual pass of
`test_zsh.ZshRegression.test_mise_native_clean_preview_preserves_due_removals`.
With mise 2026.12.14 or later the test uses a disposable copy of the native
binary, verifies its resolved paths, and seeds overdue user and writable
system removals. The cleanup preview preserves both installations and the
receipt. A separate native listing processes the overdue removals. A
skipped, missing or failing case cannot satisfy the macOS requirement. The
Ubuntu host's pinned mise predates the cleanup support boundary. The
macOS fixture also declines a real prune in a private terminal. It checks
the generated activation paths and moves a simulated Homebrew link while
the session is active.

Both host jobs require separate protected listing, completion generation,
startup and actual Tab tests. These seed overdue removals before activation
and compare each query with an independent unprotected control under the
same setup. Check files, receipts and discovery before the first prompt,
after it and after three ordinary prompts. Each bare control must also expose
an ignored tracked config in the debug log and run both uninstall hooks.
The guarded queries and startup must leave all three signals absent.
A generated completer can
run native commands which still process removals. See the version limits in
[the Zsh guide](../zsh/README.md).

The macOS job also runs `test_zsh.MiseGlobal.test_native_macos_upgrade`
serially with `--mise-global` in a fresh non-admin account on the disposable
hosted VM. Its read-only test snapshot uses the pinned binary. The sandbox
confines every mise and Zsh invocation, denies outbound network access
and limits writes to the account home and the null device. Verify the actual
UID, account directory, default paths and system locations before testing.
The harness observes both processes under that UID from outside the sandbox
with the system ps. After activation each command receives an expired
installation and a retained control. Only an actual install blocks on a
private FIFO. The controller checks the global child's file descriptor,
device and inode with lsof, tests shared and exclusive lock contention,
then verifies exclusive acquisition on the same file after exit.
This gate is separate from the host cleanup test.
Never provision this account or set `DOTFILES_MISE_MAC` on a personal Mac.

The Ubuntu job separately runs `./tests/run.sh --mise-global --parallel 1
--verbose` in a fresh, network-disabled container. Only the workflow
provisions this account. Do not set `DOTFILES_MISE_CONTAINER` on a host.
The required ID is `test_zsh.MiseGlobal.test_native_upgrade`. A skip in
the general suite is expected and cannot satisfy this separate gate.
The container uses a checksum-verified Linux x64 mise 2026.12.14, a
read-only root and checkout, no capabilities and empty tmpfs mounts for
the account home and temporary files. It checks the UID, mounts, paths,
executable and native defaults before seeding a due receipt. A PTY permits
a positive self-update control using the native due-check marker. The
test traces the initial and re-executed upgrade, checks the effective
environment, correlates the successful lock with its PID and open descriptor,
and verifies contention and release. Local backends exercise named selection,
a missing system dependency and shim creation. A global shell source tests
the effect of refusing unsafe environment settings across direct, preview
and aggregate calls. A local plugin models a proxy and CA requirement
without using a network. Compare native output and status with a direct
control. Compare named preview install rows with the full preview and
check exact argv on both global processes.
The system config supplies a distinct retention period. A second tool
starts uninstalled and requests an exact pin, a minor series, an LTS
alias and the latest release. The local skill must remain unchanged.
The normal Ubuntu 2026.12.7 integration check remains separate.

| Issue #59 requirements | Regression coverage |
| --- | --- |
| T01–T08, T15–T17, T22, T29, T31 | Platform, maintenance, `test_clean_mise_*`, `test_mise_global_*` and simulated Homebrew replacement |
| T09–T14, T18, T21, T25–T28, T30–T32, T34 | Isolated native upgrade and cleanup fixtures. Check release-specific scope and remaining platform gaps in the PR |
| T19, T20, T37–T40 | Dispatch snapshots, partial hooks, pending evidence and private tmux reactivation |
| T33, T43 | Interleaved benchmark and raw traces below |
| T35, T41, T42 | Theme Python candidate, interruption, cache and SDK fixtures |
| T36 | Required test IDs and negative runner cases in `test_run_suite.py` |


From the repository root, validate installer, manifest, and test shell scripts
with the same commands as CI.

```bash
for script in install-*-config.sh lib/*.sh manifests/*.sh tests/*.sh; do
    /bin/bash -n "$script" || exit 1
done
shellcheck -x install-*-config.sh manifests/*.sh tests/*.sh
for script in zsh/startup/*.zsh zsh/runtime/*/*.zsh; do
    zsh -dfn "$script" || exit 1
done
/bin/sh -n zsh/startup/profile.synology.sh
git diff --check
```

Each installer test uses a temporary home, a controlled command path and a
private lock. Deliberately competing installers share the lock within a test.
Installer race tests use command fixtures and FIFOs. The test harness blocks
real `chsh`, sudo, and network tools. Application integration tests use local,
deterministic fixtures. Vim tests run without retrieving plugins. Zsh uses
an offline Antidote fixture for explicit maintenance and controlled
Homebrew and CLI fixtures for startup. The Antidote fixture renders the
`conditional:`, `pre:` and `post:` annotations in the layout of Antidote 2.4,
and a fixture modeled on the Oh My Zsh `brew` plugin tries to run `brew`
itself and to change `PATH` and `fpath`. tmux uses an identified server
with a disposable socket. Run tmux tests where Unix-domain sockets are
available. The tests fail if they cannot create the socket.

Each shared-history test starts two interactive Zsh writers in the private
tmux server. Each pane waits to start Zsh until the harness records its
identity. Cleanup requests shell exit, shuts down the server, and separately
checks both writer PIDs before recursive removal. An unconfirmed exit leaves
the test directory for recovery. The late-writer tests hold a real Zsh on a
private FIFO across server exit and check both a final history write and a
bounded cleanup failure.

Vim regressions start the host's Vim against both the installed files and the
checkout. The platform tests redirect probes in the temporary installed copy
and check Linux 64-bit, Linux 32-bit, Unix, DSM, macOS and Windows selections
with and without a legacy Raspberry Pi marker. The offline Dein fixture
records Black and UltiSnips declarations with the actual Vim version and with
versions 699, 700, 703 and 704 supplied to their two conditions. These
simulations cover platform precedence and declaration eligibility.

The direct-color and tmux RGB fixture tests report any Vim feature guard that
left a scenario unexercised. Set `DOTFILES_TEST_REPORT_RGB=1` when collecting
coverage counts to also report supported scenarios after their assertions and
fixture evidence checks pass. The tmux RGB fixture test uses a real Vim PTY
with simulated tmux and `ps` responses. The test checks both fixture
executables before the PTY cases and keeps their evidence separate. The
native tmux tests use a disposable tmux server.

Zsh startup tests source the installed files with `zsh -f` and an explicit
`PATH`, so host startup files and tools do not change the result. The installed
`runtime/environment/platform.zsh` reads a simulated `OSTYPE`, macOS unless a
test selects another, and fixture copies of `/etc/os-release` and the DSM
marker. The completion styles module reads a fixture X11 color table. A mock
Kervlo CLI at `~/.local/bin/kervlo` in the temporary home records its calls and
prints `shellenv` code, a failure, partial output or code that fails to
evaluate. Fixture Homebrew prefixes with the Apple Silicon and Intel
repository layouts, an unknown and a linked `brew`, a simulated `path_helper`,
mise hooks and MC installations with their wrappers cover the remaining
startup paths. The fixture `brew` follows Homebrew's Cellar rule and zsh
`shellenv` output, including `export FPATH`. Its modes print empty, partial
or inconsistent metadata, fail during evaluation or put another `brew` first,
and the tests check the final PATH, metadata, `fpath` entries, the `FPATH`
export state seen by a child process and the diagnostics. The MC fixtures
record the argument count and each argument separately. Kervlo cases set `OSTYPE` to simulate supported and unsupported
systems. The
temporary home contains a space, which checks Dotfiles' quoting. The mise
fixture prints the current and earlier activation layouts, with the `mise`
function that calls the fixture executable, activation failures and a layout
without known hooks. Copies of it are other files that report the same or
another version, complete differently or log elsewhere, and links to it,
through several files and directories, form Homebrew-, alternatives- and
user-style layouts as well as broken, circular, untrusted and file-as-directory
ones. It records which file runs, and tests replace it at the same path, change its
time stamps and make it untrusted to check the executable identity. Its hook
selects the tools or the mise shims, links to the fixture, listed in the
current directory, composes `MANPATH` there, restoring its recorded value first
as mise does, and registers a completion itself where a project asks for it,
as mise does for packslip tools. It lists installations from a custom data
directory whose path has a space, fails on request and generates its own
completion, or fails, prints another header, invalid syntax, a valid
script with a failing status, nothing, only the header, a script that does
nothing or defines the bootstrap again, a completion without candidates, or
a script whose body uses a word that a test aliases. It rejects supplemental queries that are not
offline, installation-free and confirmation-free, and logs each call, so the
tests count the processes of each prompt, also while installations,
directories and completion files disappear. A script in the temporary
`~/.local/bin` runs the host Python as the trusted JSON parser, and links to
a project file, a mise shim, a root-owned file and malformed JSON check the
parser rules. The trust checks use files and directories with group and
world write in the temporary tree. A separate acceptance test runs the real
mise with tools linked into isolated mise directories, real `man` and GNU
`info` lookups, the `MANPATH` entries that dotfiles adds, real mise shims made
by `mise reshim` with the installations off `PATH`, the executable named by a
real earlier activation, and Tab completion in a private tmux server. It is
skipped when mise, `man` or tmux is missing, and its `info` check is skipped
without GNU `info`. The fixture's own completion registration stands in for
mise's, so native completions are verified only with the fixture.
The hook recovery fixture uses a private tmux PTY to exercise real `precmd`
and `chpwd` dispatch. It records the current dispatch and the next one after
same-executable reactivation and equal-length reordering. Two shells on one
private server compare the next prompts and directory changes with and
without maintenance for all four event layouts. The real mise
acceptance check also reactivates in the private terminal and checks paths,
completions and hook placement before any manual refresh.
The fixture also covers repair of the other event in both directions and an
in-flight callback removed from the live array. Additional cases verify
read-only diagnosis of missing hook definitions, repeat checks of empty and
ambiguous arrays, and completion precedence before and after fresh native
environment evidence.
The `show-mise-status` checks change recorded facts in the test shell to show
that one classifier orders inactive, failed, degraded and pending discovery,
and also start shells whose `compinit` fails, so that `compdef` is really
missing. A failed executable identity is simulated by replacing the identity
function in the test shell, including a first-use failure that would pass if
retried. A separate fixture fails the trust check immediately before discovery
or completion generation and counts checks, queries, parser and generator
calls. Real trust failures use file permissions and an untrusted file at the
same path. Other tests remove
`compdef` after startup, also before `refresh-mise --force`, map `mise` to
missing, removed and autoloaded functions, remove a mapping of the user while
dotfiles still owns `_mise`, make the executable fail its check before the
first Tab, and use empty, open and unreadable completion directories.
Package completion checks cover defined, autoloaded and missing user mapping
targets, stale owned functions, and mappings outside the active direct-PATH
completion candidates.
Process completion presses Tab in a private tmux server with `ps` fixtures in
the BSD, procps and BusyBox formats and without `ps`. Two shells in a private
tmux server share ordinary commands through a temporary history file and
exclude leading spaces with and without hstr. `test_zsh_completion.py`
uses the same installed startup fixture for cache checks, refresh, locks,
signals and live registration preservation.
These tests
are hosted regressions. They do not cover the real Kervlo CLI, its HOME
validation, native Homebrew, `man` lookup, Intel or Rosetta macOS, or DSM.
Under Phase 4, the required hosted checks govern integration and DT01–DT36
remain unverified. See the [migration verification record](../docs/kervlo-migration.md#verification-status).

Native checks are conditional on the host platform and available commands.
The Ubuntu root and ownership test uses an already available `ubuntu:26.04`
image and the local Docker socket. It creates a uniquely named and labeled
container with networking disabled and a read-only checkout mount. The Ubuntu
CI job preloads the image and checks the release and amd64 userspace inside
the same container that exercises system-mode installation, ownership, and
production locking. The container creates two foreign-owned cache fixtures
in a private test mount. The regular user on the runner executes Zsh to verify
that a foreign dump or compiled dump selects uncached completion. The container
shares the host kernel. Coverage is
limited to the Ubuntu 26.04 userspace and excludes kernel-specific behavior,
systemd, and boot. Ubuntu 24.04 is outside the current CI coverage. Hosted
macOS verifies the real installer entry point and default lock in a separate
required step. The ordinary host suite, including local `--ci`, uses
test-scoped host locks.
The native Synology test requires DSM. Platform simulation checks the
Synology installer contract using the host's tools. Catalog fixtures cover every Vim
classification, including `other`, in the standalone scope, and separately
check the integrated macOS scope. The tree tests exercise NUL-delimited
`find` output, byte ordering with `LC_ALL=C`, paths with spaces and non-ASCII
characters, symlinks, unsupported file types, and failures from both `find`
and `sort`.

Platform simulations inject controlled facts into the test process and use the
production classifier. Native runs read the host facts. CI requires a passing
test in each core contract group and the applicable native installer checks. It
fails on discovery errors, missing groups, and unexpected skips. The allowed
CI skips are native tests for other operating systems. Discovery detects
missing groups and the named native checks. The module queue keeps the exact
discovered test IDs, including partial modules under `--native`. Fixture and
subtest outcomes feed the same coverage checks in both modes. Expected failures
have their own count and cannot supply passing coverage. Use the verification
watcher for longer runs. [Usage and recovery](../docs/codex-watch.md)

## tmux regressions

Use a regular account with tmux 3.2a or later, Vim, Bash, Python 3.9+,
`infocmp`, xterm-256color terminfo, PTYs and private Unix sockets.
`test_tmux.py` checks startup errors, TERM, options, titles, Vim RGB,
client widths, natural redraws and monitor output. `test_tmux_input.py`
checks PTY sequences, pane and window IDs, wheel targets and distances,
two reloads and selective rollback. Both use `tmux_support.py` with
disposable homes and independent server sockets. The owner file and
tested configuration load separately. If cleanup fails, keep the recovery
directory and verify the socket, PID and owner before taking action.
[Watcher recovery](../docs/codex-watch.md#input-validity-and-recovery)

Run `python3 -B -m unittest discover -s tests -p 'test_tmux*.py' -v`.
Both modules run in `--native` and are required by Darwin and Linux
`--ci`. For long runs use the [watcher](../docs/codex-watch.md).
Check the server version printed by the installed configuration test,
the module results and any skips. Report host runs separately from
simulated Darwin and DSM branches, actual DSM 3.6b and physical key or
SSH tests in iTerm2, GNOME Terminal, PuTTY and KiTTY. PTY injection
checks only what reaches tmux. [Bindings and recovery](../README.md#tmux-navigation-and-recovery)

Verify the minimum independently in Ubuntu 22.04 LTS with its official
tmux package. From the repository root run the following block. Require
the package revision in the log, both executable and private server at
exactly 3.2a and both modules passing without required skips.

```sh
/bin/sh -eu <<'CHECK_TMUX'
PATH=/usr/bin:/bin:$PATH
export PATH
. /etc/os-release
test "$ID" = ubuntu
test "$VERSION_ID" = 22.04
test "$(id -u)" -ne 0
tmux_bin=$(command -v tmux)
test "$tmux_bin" = /usr/bin/tmux
dpkg-query -L tmux | grep -Fx "$tmux_bin"
dpkg-query -W tmux
reported=$("$tmux_bin" -V)
printf '%s\n' "$reported"
test "$reported" = 'tmux 3.2a'
python3 -B -m unittest discover -s tests -p 'test_tmux*.py' -v
CHECK_TMUX
```

The installer regressions compare the shared file with macOS, Ubuntu user
and DSM copies and exercise preservation, backup and replacement. Standalone
Vim and Zsh exclude tmux. Run Ubuntu system checks only through the existing
disposable Ubuntu 26.04 container. They check previews and forced installation
with absent and pre-existing root configurations and a separate user file.

## Reading test timings

Job limits cover setup and subsequent checks. They cannot ensure faster
runner assignment. See [watcher diagnostics](../docs/codex-watch.md#hosted-runner-diagnostics)
for queue evidence and manual response.

Ordinary runs, including `--quick`, `--native` and `--mise-global`, add only
a line such as `Suite wall time: 42.125s` before `Discovered:`. Either `--ci`
or `--verbose` adds flushed progress and details on stderr. A parallel run
with one short test might print the following lines.

```text
[START] test_example
[END] test_example  3.100s
Module durations (parallel)
Module                            Worker wall     Test sum
test_example                           3.100s       2.000s
Slowest tests (top 10)
   2.000s  test_example.Example.test_install
Suite wall time: 3.120s
```

- Suite wall time runs from after selection through result collection for
  one invocation. Separate serial checks have independent totals.
- Parallel worker wall runs from launch to observed exit. END indicates exit
  only. Worker times overlap. The gap versus test sum can include Python
  startup, imports, shared fixtures, result writes and exit detection.
  Use separate evidence to attribute any gap to the installer.
- Serial span covers first test start through last stop in a contiguous
  module segment. A switch reveals the previous end. Recurring spans add
  together. Fixtures outside the span are excluded.
- Test sum includes valid individual start-to-stop durations including
  setup, subtests, teardown and cleanup. Per-test installer setup is already
  counted. Class and module setup and discovery skips are excluded from
  individual rankings. Discovery skips still count toward the verdict.
- Each process measures monotonic elapsed seconds. Rankings use unrounded
  durations and ascending names or full IDs for ties across all workers.
  `N/A` means no measurement. `incomplete` flags partial results.
  Timing warnings leave verdicts unchanged. Cleanup takes priority on
  cancellation. Unfinished workers may show up to ten unprinted lines from
  the last 4 KiB each. Buffering or a forced stop may hide the last test or
  summary. Treat the last visible test as a clue only.

### Post-merge evaluation

After merge, verify main CI and record the merge SHA, checks and limitations
on the implementation issue. Check for automatic closure before closing it.
Then open a separate linked validation issue for the following work.
Sampling and targets never gate implementation or trigger retries. Close
validation after documenting evidence, limitations, decisions and any
follow-ups for missed targets.

Freeze the latest 20 distinct post-merge Installer tests run IDs by creation
time at cutoff with completed first attempts. Use both platforms from that
cohort, including distinct runs at one SHA. Exclude probes and carried-over
jobs. Keep pending first attempts separate and retries as recovery history.
Report cutoff, PR/main mix, UNKNOWN count and rate per platform, reasons and
valid denominators. Never backfill exclusions. Smaller cohorts are provisional.

- Assignment target ≥95%. Divide confirmed assignments (including failures)
  by assignments plus confirmed unassigned cancellations. Exclude intentional
  and superseded stops and unknowns from affected metrics. With 18 assigned,
  one unassigned and one unknown, report 18/19 (94.7%), valid 19/20, UNKNOWN
  1/20. Avoid target claims with insufficient data.
- Target median wait ≤60 seconds for confirmed assignments with valid ordered
  creation and start times. Exclude missing starts and false zero waits.
  Report unassigned time to completion separately.
- Aim for zero confirmed execution timeouts. Report count and rate among
  assigned jobs with execution evidence, main tests separately. Track ambiguous
  cancellations, first-attempt success, retry burden, successful job duration,
  suite wall and top ten from Actions history and logs.

Phase 1C requires separate approval. Use a temporary independent manual
`workflow_dispatch` check with minimum read permissions, no checkout and
identical short OS, ARM64 and step-start probes. Verify eligibility. Match
account, repo, SHA, trigger, steps and 25-minute limit. Compare macos-26 and
macos-15 in ten sequential pairs across at least two dates and multiple time
windows. Start 26 first on odd pairs and 15 first on even pairs. Keep a
fixed gap after completion and flag shifted windows. Before and after each
attempt record incidents, concurrency and overlapping macOS work across
account repositories, marking unavailable data unknown. Report all outcomes
and the no-overlap subset, assignment rates, wait medians and ranges,
unassigned cancellations, execution failures, unknowns and paired differences.
Keep unsuccessful samples and label replacements. Remove the temporary
workflow afterwards. Ten attempts each are exploratory. Retain macos-26 for
small or confounded differences. Require separate approval and same-SHA full
installer, native mise, Homebrew, Python, SDK, platform and skip-policy
validation before changing the required image.

For Phase 2, investigate ZR06 splitting if a module repeatedly consumes ≥60%
of suite wall or finishes ≥2 minutes after all others. Consider ZR15 fixture
reuse only after separately measuring shared preparation at ≥50% of duration
across multiple tests and checking isolation. Investigate repeated top-ten
tests, large worker gaps and recurring interruption points individually.
Defer optimization for consistently short runs. Use separate issues and PRs.

## Theme checks

```sh
PYTHONPATH=tests python3 -B -m unittest -v test_themes
```

Theme tests use synthetic plist, TOML, INI and Git config data, a mocked curl, and
a saved-profile API fixture. The Zsh regressions exercise explicit vivid
refresh, final PATH selection, cache fallback, user overrides and maintenance
exit status in the test home. The standard suite and `--native` include them.
No test downloads upstream themes or edits a live iTerm2 profile.
Installer fixtures assert the private `~/.local/libexec/dotfiles/` scope
and check that installation and dry-run leave the XDG data and cache roots
untouched. Read and write checks cover independent default and custom
`$XDG_DATA_HOME/dotfiles/themes/` and `$XDG_CACHE_HOME/dotfiles/capabilities/`
paths, including HOME aliases, unsafe overrides and earlier cache paths.

The MC fixtures exercise native directory report parsing, XDG and profile
root overrides, old paths, rejected shims, validated ANSI and Unicode, safe
publication, ownership conflicts, exact config edits and verified backups.
They cover the same MC selection policy through both maintenance commands,
`MC_SKIN`, native defaults,
ambiguous settings, known running processes, and concurrent changes to `ini`.

The Atuin config regressions cover byte-exact managed selection, an explicit
empty environment override, independent native paths, verified backup,
repeat no-op, unsafe links and errors after preparing an asset. Installer
fixtures exercise new, force and dry-run plans with and without a verified
asset, including later PATH candidates after custom shims and mise links.
Vim uses a disposable PTY with a compiled terminfo fixture, direct VTE
metadata and scoped tmux clients. Theme fallback tests cover Vim errors,
custom exceptions and interrupt propagation, alongside plugin and local
override checks.
On macOS, the hosted suite requires uv and uses a local wheel fixture with a
transitive dependency. The actual uv binary exercises setup, repeat,
project isolation, read-only failures with missing or damaged script
environments, and recovery through explicit setup. File snapshots check
the cache, packages and config, allowing only transient lock bookkeeping.
The API fixture explicitly models a verified environment. The Zsh
launcher fixture tests interpreter compatibility before invoking the helper.
The saved-profile fixture queues RPC replies and requires the public runner
to dispatch them. It checks that a direct connection leaves the reply queued,
and verifies deadlines, signal exits, recovery with the connection still
open, and task and loop cleanup. Run the focused fixtures with
`PYTHONPATH=tests python3 -B -m unittest -v test_themes.ItermProfiles test_themes.ItermScriptEnvironment`.

With the SDK and its dependencies already available in an isolated Python
environment, run `python3 -B tests/iterm_sdk_acceptance.py -v` to exercise the
real SDK's protobuf requests over an in-memory WebSocket. It compares the
direct connection with the helper's list and dry-run paths and verifies
reply delivery and cleanup. The standard suite does not require the SDK.
Neither fixture contacts iTerm2 or reads live saved profiles.

Run native Atuin and MC rendering and delta/bat acceptance with binaries already
available in the test environment. The commands use disposable HOME, XDG,
Git configuration and pseudo terminals.

```sh
python3 -B tests/atuin_theme_acceptance.py /absolute/path/to/atuin
python3 -B tests/mc_theme_acceptance.py /absolute/path/to/mc /absolute/path/to/catppuccin.ini
python3 -B tests/pager_theme_acceptance.py --delta /absolute/path/to/delta \
    --bat /absolute/path/to/bat --benchmark --baseline REVIEWED_GIT_REVISION
```

The pager check traces the full supported option set and compares actual
`git diff`, `git show` and `git log -p` rendering with explicit native
delta options. Pass `--official-asset /absolute/path/to/catppuccin.gitconfig`
to check an official asset fetched separately for native acceptance. The
default test uses an offline synthetic feature.

For MC, supply the official upstream skin fetched separately. The run uses
native MC with an isolated HOME and an existing test ini. It checks the
selected skin's ANSI output, Unicode borders, CLI and environment priority,
and deferral while a test MC instance is running. It requires working process
inspection and a PTY on the test host.

The pager check also records Git's actual managed filter input and output,
requires Mocha options and RGB output in `git add -p`, and inspects the
staged hunk. It also exercises the existing line-number fallback and
compares terminated and unterminated input with native delta. The benchmark
compares disposable copies of the baseline and current helpers using each
revision's supported data layout. It reports
direct, first automatic, repeated automatic, opt-out and user-override
timings, plus separate probe counts and observed theme application. The fzf
measurement times the preview child command. Add `--planner-failures` to measure
immediate failures and the production deadline with a deliberately delayed
planner. The offline suite checks the output limit with a shortened fixture
deadline. It also verifies safe `TMPDIR` selection and cancellation by
SIGHUP, SIGINT and SIGTERM at the launcher, supervisor, planner and their
process groups. Fixtures cover both raw signal termination and conventional
interrupt exit codes, including a probe that keeps the planner pipe open.

The Atuin GitHub workflow acquires official historical releases for applicable
pull requests and manual runs. Weekly runs resolve and test the latest stable.
The test checks a rendered RGB color, environment selection, missing and
malformed theme fallback, automatic managed selection without a shell export, and whether preparation altered history
data. Use `--file-priority` for the historical 18.18.0, 18.23.0 and 18.24.0
releases, which give an explicit TOML value precedence over the environment.
The latest stable check requires the environment to override the file.
CLI startup or TOML parsing alone does not supply acceptance.

For a local test run that must avoid native `mise reshim`, use a controlled
PATH without mise. Keep the tools needed by the other selected native tests
available. Record the native mise acceptance as a skip.

## Zsh startup benchmark

Run this on an idle host from a clean checkout of the candidate:

```sh
python3 -B tests/benchmark_zsh.py origin/main
```

Use `--mise absent` or `--mise shims` for absence and simulated shims.
Use `--mise native --binary /absolute/path/to/mise` with a checksum-verified
2026.12.14 standalone release for offline native activation with dummy tools.
This copies the binary and uses isolated data and configuration directories.
The trace prints the Zsh PID separately. A comparison accepts verified
`--shell-pid` differences and the single leading `--dry-run` added to
installed-tool listing and completion generation. For older baselines it
also expects the fixture Python parser to gain `-B` and the two uv and uvx
Zsh completion calls to spell the same fixture executable as an absolute
path. Executable paths, parser code, ordering, phases and other arguments
must agree. On a Mac, use `--os macos` to run the
macOS branch with a disposable Homebrew prefix and the system architecture
probe. Keep the default Linux branch as a control.

Add `--vivid /absolute/path/to/vivid` for missing, valid 8-bit and 24-bit,
and corrupt data cases. The 24-bit case uses controlled terminfo data. The
installed vivid generates both depths. The benchmark checks the selected mode
and verifies each revision's prepared file contents and timestamp. With vivid,
add `--loader` for 36 samples of 40 direct loader calls per applicable case.
Use `--default-paths` for default XDG roots and `--compatibility` to simulate
sysopen rejecting `nonblock` within the installed Zsh.

The command prints both commit SHAs, the host and Zsh versions, median and
observed range in milliseconds, and absolute and relative differences. It installs the
archived baseline and checked-out candidate into the same disposable HOME
using the test harness. Both use a matching loader, the same OS branch and the same tool fixtures. For each cache
condition it interleaves four warm-ups and then 24 measured samples per
revision. Warm samples reuse the completion dump. Cold samples remove the
disposable dump before each run.

It reports the median, nearest-rank p95 and observed range for interactive
initialization, startup through the first controlled
`precmd`, and the mean of ten subsequent `precmd` invocations per sample.
It also measures a changed profile and a directory transition through the
following prompt with sparse and populated mise resource fixtures.
The measurements exclude PTY prompt rendering. Separate traced runs compare
`compinit`, checksum and representative external command counts, hooks and
widgets, and check that sourcing startup again does not repeat registration.
The raw work records store the executable path, argv[0] and remaining
arguments in phase order. A separate verified trace shows the normalized
comparison. In trace runs only, the stock Zsh compdump uses a fixed private
scratch suffix so the full cold-cache mv arguments can be compared verbatim.
Fixture executables log their own argv on fd 9. Zsh xtrace supplies absolute
calls and shell spellings. A DEBUG trap records the original command operand
when ARGV0 masks the executable anywhere in the leading assignments.
For PATH calls it distinguishes a mise function from the external command,
including negated calls and simple command variables such as `command "$cmd"`.
DEBUG sees the shell's PATH before command-local assignments take effect.
For a traced lookup with a command-local PATH, comparison fails explicitly.
Absolute targets remain usable. Neither timing nor mise uses a wrapper.

The required ExecutionTrace test injects absolute commands, a PATH date
and a changed executable with an identical display name into real Zsh.
It also checks PATH probes and both unguarded mise queries. Linux hosts
probe strace once before checking execve. Only absence or an explicit
ptrace denial disables this cross-check. The shell controls still run.
The disposable Linux global test always requires strace. On macOS the
trace covers observed shell calls and the instrumented fixture paths.
It is not a system-wide trace of all descendants or arbitrary shell syntax.

## Issue #81 package coverage

| Issue #81 | Tests and evidence |
| --- | --- |
| T01–T03 | `test_manifests`, `test_platforms`, installer safety and application configuration cases cover initial files, alternate paths, dry runs and backups. |
| T04–T06 | `test_packages` and `test_zsh` cover pip exports. Compare effective pip cache, virtualenv enforcement and uv interpreter choices in disposable offline homes. `ItermScriptEnvironment` uses local wheels on macOS with and without uv.toml. |
| T07–T11 | PATH, Kervlo, simulated macOS login, optional modules, ownership, loader and suggestion cases in `test_zsh` and `test_packages`. |
| T12–T15 | `test_packages` compares filesystem snapshots and call logs, checks CLI usage, partial inventory, isolated parsers and absence versus damage. |
| T16–T18 | Manager doubles exercise status codes, interruptions, link changes, shared lock contention and scoped settings. Existing plugin, system, theme and mise tests check maintenance order. |
| T19 | Report actual host and available native tests separately from simulated platform checks and hosted CI. |
| T20 | `test_bun_tab_in_private_terminal` checks generation and direct queries using a private tmux PTY. Compare identical isolated baseline and candidate shells with and without Bun, separating startup, first prompt, project changes and first and repeated Tab. Use the revision benchmark only on a clean candidate with a different baseline. |

The package regressions include dual Brewfile overrides, npm user settings,
dangling links to future destinations and regular npm prefix links. They
exercise uv requirements, XDG receipt paths, cache overrides, real filesystem
hard links to synthetic registry and tarball cache entries, command shadowing
and live mise signatures with and without shims. Keep invalid receipts behind
recording doubles. Check both link counts and inode identity before treating
a native Bun run as hard-link coverage. The simulated archive layouts include
the Bun 1.5.0 sha512 form with exactly 32 hexadecimal digits. Test installed
names, scoped aliases and malformed requests with both Python and jq. Exercise
linked package directories independently from regular Bun links. An offline
uv cache check should use a private temporary directory for all six no-cache
and cache override combinations. Check both environment orders when comparing
conflicting npm user settings.

Read the PR82-R18 and PR82-R19 log lines to identify which volume behavior
was exercised. Tests probe actual directories with samefile and use separate
controls on case-sensitive volumes. Check both branches across runners.
Verify optional uv receipt fields against offline wheel metadata using
`uv tool list` only. For Bun, preserve the original JSON bytes across the
Python and jq runs. The parser trace identifies the actual reader. A jq-only
Bun check cannot establish that uv passed preflight.

The runtime tests use disposable homes, fixture account lookup, explicit
PATH entries and local command logs. No live registry or actual package upgrade
is needed. Do not use a personal HOME for the update or recovery cases.
