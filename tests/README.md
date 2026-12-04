# Installer tests

The suite uses Python 3.9+ and its standard `unittest` library. Bash and the
standard platform utilities are still required. Bash syntax checks and
ShellCheck run separately in CI.

| Command | Coverage |
| --- | --- |
| `./tests/run.sh --quick` | CLI, file policy, backups, application paths, concurrency, and failure contracts |
| `./tests/run.sh` | Quick suite, all six simulated entry points, and available native regressions |
| `./tests/run.sh --ci --verbose` | Require the applicable tests recorded in `required-tests.txt` and fail unexpected skips |
| `./tests/run.sh --native` | Native installer checks and available Vim, Zsh, and tmux runtime regressions |
| `./tests/run.sh --verbose` | Report individual tests and skip reasons |
| `python3 -B -m unittest discover -s tests -v` | Standard discovery for the complete suite |

Each test uses a temporary home and a controlled command path. Installer race
tests use command fixtures and FIFOs. The test harness blocks real `chsh`, sudo,
and network tools, and application integration tests use local, deterministic
fixtures. Vim tests run without retrieving plugins. Zsh uses temporary Antigen,
Homebrew, and CLI fixtures. tmux uses a disposable socket and server. An
environment that blocks Unix-domain sockets needs to run the tmux tests outside
that restriction. The tests report failures if the socket can't be created.

Native checks are conditional on the host platform and available commands.
The Ubuntu root and ownership test uses an already available `ubuntu:24.04`
image and the local Docker socket. It starts a disposable container with
networking disabled and a read-only checkout mount. The Ubuntu CI job prepares
the image. Cygwin and Synology require their native environments for native
coverage. Their installer contracts are also tested with simulated platform
identification.


Platform simulations use disposable checkouts with controlled release and DSM
marker files. The native macOS startup checks exercise the sandbox. Run those
checks outside a surrounding sandbox that prevents invoking the native sandbox.
On CI, `--ci` verifies discovered test IDs and fails if any applicable test is
missing, skipped, or fails. The only allowed CI skips are the native tests for
other operating systems. When adding mandatory tests, record their IDs in
`required-tests.txt` so their future discovery is checked too.
