# Dotfiles

The default branch is `main`. These installers maintain configuration for macOS
(Apple Silicon and Intel), Ubuntu, Cygwin, Synology DSM, Vim, and Zsh.

Run the appropriate script from this checkout. An absolute script path also works
from another directory. Installation requires Bash 3.2 or later and the usual
platform file utilities, including `stat`, `cmp`, `mktemp`, and `ln`. Install optional
shell tools and plugins separately. Python is needed only to run tests.

| Installer | Scope |
| --- | --- |
| `install-mac-config.sh` | Shared macOS configuration, Vim, and Zsh in a single run |
| `install-ubuntu-config.sh` | User settings by default. Use `--system` on Ubuntu for system settings and the root pip/fontconfig copies |
| `install-cygwin-config.sh` | Bash, Readline, XWin, mintty, Git, and tmux on Cygwin |
| `install-synology-config.sh` | Git, wget, curl, and the Synology tmux configuration on Synology DSM |
| `install-vim-config.sh` | Vim loader, runtime, and initial local templates |
| `install-zsh-config.sh` | Auto-detected platform settings, keyboard maps, Atuin, and bat |

## Options

| Option | Behavior |
| --- | --- |
| `-h`, `--help` | Show help without running platform checks |
| `-f`, `--force` | Back up and replace every differing managed target in scope |
| `-n`, `--dry-run` | Report the plan without writing files, backups, or locks. Combine with `--force` to preview replacement |
| `-v`, `--verbose` | Include sources, absolute targets, and decisions |
| `-q`, `--quiet` | Hide routine output and retain warnings and errors. Incompatible with `--verbose` |
| `--no-color` | Disable terminal colors. A set `NO_COLOR` variable has the same effect |
| `--backup` | Compatibility alias for `--force` |
| `--skip-existing` | Explicitly select the default policy. Incompatible with `--force` and `--backup` |
| `--macos` | Zsh compatibility option that requires macOS |
| `--change-shell` | Zsh only. Request a login shell change through `chsh`. The Zsh executable must be listed in `/etc/shells` |
| `--system` | Ubuntu only. Require root privileges and include system settings |

```sh
./install-mac-config.sh --force --dry-run
./install-vim-config.sh --force
sudo ./install-ubuntu-config.sh --system --dry-run
```

Zsh auto-detects macOS, Linux, Synology DSM, and Cygwin. Both the standalone Zsh
installer and the macOS installer preserve the current login shell by default.
Synology retains its login profile for accounts that start in a different shell.
Ubuntu validates the sudo account and installs its user files under that account
via `runuser`. Both Ubuntu scopes require Ubuntu as identified by `/etc/os-release`.
The Synology installer requires Linux with the DSM marker. A sudo run validates
both plans before backing up or applying either scope. Its user process checks
again when it acquires its own lock. For a sudo dry-run, `runuser` performs
read-only user checks. System writes use fixed paths under `/etc` and the root
account's home. Use a trusted checkout and pass `--system` explicitly to include
those files. `--force` stays within the selected scope. The two privilege scopes
can fail independently after preflight and use separate backups.

On macOS, both entry points leave `.zkbd` to the user and preserve an existing
`~/.zshenv` symlink with a warning during default installation. Force refuses
that symlink before any writes. Non-macOS Zsh installation manages the shipped
keyboard maps and aliases. [Zsh startup and keyboard policy](zsh/README.md)

## File policy

| Type | Default | With `--force` |
| --- | --- | --- |
| Managed regular files and links | Install missing files and links. Skip exact matches and preserve existing differences | Back up differences before replacing them. Skip exact matches |
| Initialize-only `~/.vimrc.local` and `~/.vim/coc-settings.json` | Create from the template if absent | Preserve existing paths |
| Unmanaged data | Installer leaves these paths alone | Same policy |

The regular-file policy uses mode `0644`, the installing account's UID, and its
effective primary GID. Symbolic links are compared by their literal destination
and ownership. A permission or ownership difference is handled like a content
difference. History, credentials, databases, caches, plugins, user overrides, and
earlier backups are outside the install plan. Reviewed, intentional changes to a
managed file can be kept by running without `--force`. Review preserved loaders
and runtimes for compatibility after an upgrade.

Zsh and the macOS installer manage the Atuin TOML and bat options. Atuin takes
an absolute `ATUIN_CONFIG_DIR` first. Atuin 18.24 and newer also accepts
`ATUIN_HOME`. Without an override, modern Atuin looks first at
`~/.atuin/config.toml`. An existing XDG or default legacy config keeps the XDG
layout. Older Atuin uses `${XDG_CONFIG_HOME:-$HOME/.config}/atuin/config.toml`.
Without an executable, a fresh install uses the legacy location and a single
existing layout is kept. Atuin is queried for its version only when the possible
layouts differ. A missing, broken or stalled probe keeps the install bounded to
three seconds for that query. Dry-run only permits a read-only sandboxed probe.
If automatic resolution fails, default installation warns and skips Atuin.
Force requires an active path. Use `ATUIN_CONFIG_DIR` to resolve uncertainty.

bat checks `BAT_CONFIG_PATH`, then `BAT_CONFIG_DIR/config`, then
`${XDG_CONFIG_HOME:-$HOME/.config}/bat/config`. Custom destinations must be
absolute, with real parent directories and a regular, single-link file if the
destination exists. External paths require an installer-owned directory
protected from other writers. All entry points reserve the other installers'
managed paths, Vim user templates, known data and credential locations,
repository sources, backups, locks and staging paths. A conflicting or unsafe
explicit path fails preflight in any mode. An arbitrary pathname cannot prove
a file's intended purpose. Point overrides at files you intend to manage.
Full Atuin TOML replacement can change the database, credential paths, and
sync settings used by Atuin. The underlying data files stay in place.
[Atuin configuration](https://docs.atuin.sh/latest/configuration/config/) · [bat configuration](https://github.com/sharkdp/bat#configuration-file)

## Recovering files and locks

Backups are created lazily in `~/.dotfiles-backup/run.XXXXXXXX/`. macOS uses one
run directory for all its components. Ubuntu system files are backed up under
`/var/backups/dotfiles/run.XXXXXXXX/` with root-only access. Each private run
directory has a tab-delimited `manifest.txt` containing the original and backup
paths in shell-quoted form. Home backups retain their relative paths. Custom
external files have separate entries under `external/`.

To restore a file, stop the application using it and inspect the manifest and
the original target's parent. Copy the backup with `cp -pP -- "$backup" "$target"`
after moving the current target out of the way. For a link, moving the current
target first prevents copying through the link during recovery. Perform system
restoration from a privileged shell using the root backup.

Actual runs use an atomic directory lock at
`/tmp/.dotfiles-install-<effective UID>.lock`. An existing lock can mean a
standalone or combined installation is in progress. If a run was killed without
cleanup, confirm that no installer for that UID is running and inspect the
lock's owner before removing the empty directory with `rmdir`.
SIGINT and SIGTERM run cleanup for the lock and staging files.

Dry-run reads the same plan and checks permissions and paths, without acquiring
locks or running login-shell changes. Real runs check paths again under the
lock, verify backups before replacement, and stage files on the target
filesystem. Unexpected symlinks, special files, and directory targets fail
preflight. For a managed symlink, a link at the target is expected and the
backup copies the link itself. New files are installed with a no-clobber
operation. Replacements use the platform's rename and are rechecked before and
after publication. External writers, filesystem semantics, and the gap between
Bash path checks and publication still allow some races. Use a local filesystem
with working hard links. A later failure can leave earlier files installed.
Use the file-level output and backup manifest for recovery.

| Exit code | Meaning |
| --- | --- |
| 0 | Successful installation, preview, or help |
| 1 | Required operation or installation failed |
| 2 | Invalid CLI options |
| 130 | Interrupted by SIGINT |
| 143 | Terminated by SIGTERM |

## Testing

```sh
./tests/run.sh --quick
./tests/run.sh
./tests/run.sh --native --verbose
python3 -B -m unittest discover -s tests -v
```

See the test guide for dependencies, isolation, and skips. GitHub Actions runs
Bash syntax checks, ShellCheck, and the suite in mandatory coverage mode on Ubuntu and macOS (Apple
Silicon and Intel) for pushes to `main` and PRs targeting `main`. Ubuntu
privileged checks use a disposable container. Cygwin and Synology entry points
are simulated in CI. [Test guide](tests/README.md)

## Updating an existing clone

For a clone whose `master` is the old default and which has no local `main`:

```sh
git branch -m master main
git fetch origin
git branch -u origin/main main
git remote set-head origin -a
git remote prune origin
```

Adapt these steps if local branches have diverged, are used in another
worktree, or already include a `main`. Review local commits before advancing
the renamed branch.
