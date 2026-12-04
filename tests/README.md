# Installer tests

The suite uses Python 3.9+ and its standard `unittest` library. Bash and the
standard platform utilities are still required. Bash syntax checks and
ShellCheck run separately in CI.

| Command | Coverage |
| --- | --- |
| `./tests/run.sh --quick` | CLI, manifests and tree expansion, file policy, backups, application paths, concurrency, and failure contracts |
| `./tests/run.sh` | Quick suite, all six simulated entry points, and available native regressions |
| `./tests/run.sh --ci --verbose` | Require applicable test groups and fail unexpected skips |
| `./tests/run.sh --native` | Native installer checks and available Vim, Zsh, and tmux runtime regressions |
| `./tests/run.sh --verbose` | Report individual tests and skip reasons |
| `python3 -B -m unittest discover -s tests -v` | Standard discovery for the complete suite |

From the repository root, validate installer, manifest, and test shell scripts
with the same commands as CI.

```bash
for script in install-*-config.sh lib/*.sh manifests/*.sh tests/*.sh; do
    /bin/bash -n "$script" || exit 1
done
shellcheck -x install-*-config.sh manifests/*.sh tests/*.sh
git diff --check
```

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
identification, using the host's tools. Catalog fixtures cover every Vim
classification, including `other`, in the standalone scope, and separately
check the integrated macOS scope. The tree tests exercise NUL-delimited
`find` output, byte ordering with `LC_ALL=C`, paths with spaces and non-ASCII
characters, symlinks, unsupported file types, and failures from both `find`
and `sort`. On Cygwin, keep its tools ahead of Windows tools on `PATH`.

Platform simulations inject controlled facts into the test process and use the
production classifier. Native runs read the host facts. CI requires a passing
test in each core contract group and the applicable native installer checks. It
fails on discovery errors, missing groups, and unexpected skips. The allowed
CI skips are native tests for other operating systems. Discovery detects
missing groups and the named native checks. Deleting one ordinary test from
an existing group does not trigger a separate registry check.
