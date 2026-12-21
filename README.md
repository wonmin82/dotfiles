# Dotfiles

The default branch is `main`. These installers maintain configuration for macOS
(Apple Silicon and Intel), Ubuntu, Synology DSM, Vim, and Zsh.

Run the appropriate script from this checkout. An absolute script path also works
from another directory. Installation requires Bash 3.2 or later and the usual
platform file utilities, including `stat`, `cmp`, `mktemp`, and `ln`. Install optional
shell tools separately. After installing the Zsh files, open a new Zsh
session and run `install-plugins && exec zsh` for first-time plugin setup.
Antidote maintains the plugins and the full Oh My Zsh library bundle.
Python is used for tests and optional theme maintenance.
[Software inventory](docs/software.md) · [Catppuccin setup and recovery](docs/themes.md)
· [Zsh plugin maintenance](zsh/README.md#install-and-update-zsh-plugins)

| Installer | Scope |
| --- | --- |
| `install-mac-config.sh` | Shared macOS configuration, Vim, and Zsh in a single run |
| `install-ubuntu-config.sh` | Ubuntu user settings by default. `--system` selects only system settings, including the root pip and fontconfig copies |
| `install-synology-config.sh` | Git, wget, curl, and the Synology tmux configuration on Synology DSM |
| `install-vim-config.sh` | Vim loader, runtime, and initial local templates |
| `install-zsh-config.sh` | Auto-detected platform settings, keyboard maps, Atuin, and bat |

Native source builds are handled by [Kervlo](https://github.com/wonmin82/kervlo).
The legacy `buildpkg` installers have been removed, without a compatibility
mode. Dotfiles works without Kervlo. When the optional `~/.local/bin/kervlo`
link exists on macOS or Linux other than Synology DSM, Zsh adds Kervlo's
public paths through its `shellenv` command.
Startup no longer creates `~/.local` directories or sets global compiler and
library variables. Existing installations and user data stay in place.
[Kervlo migration](docs/kervlo-migration.md) ·
[Zsh search paths](zsh/README.md#shell-environment-and-search-paths)

## Options

| Option | Behavior |
| --- | --- |
| `-h`, `--help` | Show help without running platform checks |
| `-f`, `--force` | Back up and replace every differing managed target in scope |
| `-n`, `--dry-run` | Report the plan without writing files, backups, or locks. Combine with `--force` to preview replacement |
| `-v`, `--verbose` | Include sources, absolute targets, and decisions |
| `-q`, `--quiet` | Hide routine output and retain warnings and errors. Incompatible with `--verbose` |
| `--no-color` | Disable terminal colors. A set `NO_COLOR` variable has the same effect |
| `--change-shell` | Zsh only. Request a login shell change through `chsh`. The Zsh executable must be listed in `/etc/shells` |
| `--system` | Ubuntu only. Install system settings only, with root privileges |

```sh
./install-mac-config.sh --force --dry-run
./install-vim-config.sh --force
sudo ./install-ubuntu-config.sh --system --dry-run
```

Zsh auto-detects macOS, Linux, and Synology DSM. Both the standalone Zsh
installer and the macOS installer preserve the current login shell by default.
Synology retains its login profile for accounts that start in a different shell.
Ubuntu user installation requires a regular user. Ubuntu system installation
requires root and uses fixed paths under `/etc` and the root account's home.
Both scopes require Ubuntu. The Synology installer requires the DSM marker.
Use a trusted checkout for privileged commands. To update both scopes, run:

```sh
./install-ubuntu-config.sh --force &&
    sudo ./install-ubuntu-config.sh --system --force
```

Each command uses its own plan, lock and backups. A failure in the second
command can leave the first command's changes installed.

On macOS, both entry points leave `.zkbd` to the user and preserve an existing
`~/.zshenv` symlink with a warning during default installation. Force refuses
that symlink before any writes. Non-macOS Zsh installation manages the shipped
keyboard maps and aliases. [Zsh startup and keyboard policy](zsh/README.md)

## Maintaining installation manifests

The Bash files under `manifests/` define which files each installer manages.
The engine loads them to build the selected installation plan and to collect
declared destinations across installers for application-path conflict checks.
The plan evaluates the selected platform and checks its installation sources.
The catalog evaluates standalone Zsh for macOS, Ubuntu, Linux, and Synology DSM.
It evaluates standalone Vim for the same classifications plus
the classifier's fallback value `other`. The integrated
macOS installer is evaluated separately. The catalog reserves declared paths
even if their sources are missing and requires every deployment tree to be
enumerated safely. Exact static destinations and repeated instances of the same
XDG declaration are deduplicated. Distinct XDG declarations can conflict with
one another and with static destinations.
Atuin and bat resolution and login-shell checks run only for the selected plan.

| Manifest | Scope |
| --- | --- |
| `common.sh` | Shared settings for macOS and Ubuntu users, a subset for DSM, and pip configuration for the Ubuntu root user |
| `ubuntu.sh` | Ubuntu user files and the font configuration shared with the root scope |
| `ubuntu-system.sh` | Privileged Ubuntu files under `/etc` |
| `synology.sh` | DSM tmux configuration, alongside the DSM subset of `common.sh` |
| `vim.sh` | Vim templates, deployment tree, and final loader |
| `zsh.sh` | Standalone Zsh and the Zsh portion of the macOS installer, including platform-specific targets and Liquidprompt settings |

Place a new setting in the repository, then add a declaration to the manifest
for its scope. Quote paths with spaces. File sources are relative to the
checkout and user destinations are relative to the home selected by the engine.
Use `manifest_platform` for platform-specific declarations and
`manifest_scope` for installer-specific declarations. For example,
`[[ $manifest_scope == vim && $manifest_platform == synology ]]` selects
standalone Vim on Synology. The catalog supplies the scope and platform being
evaluated independently of the selected plan.

| Declaration | Use |
| --- | --- |
| `file SOURCE DESTINATION` | Install and maintain an ordinary file |
| `xdg_file SOURCE DESTINATION` | Manage an application file relative to `${XDG_CONFIG_HOME:-$HOME/.config}` using the application path checks |
| `initial SOURCE DESTINATION` | Install a template only when its destination is absent |
| `tree SOURCE_DIR DESTINATION_DIR` | Discover regular files recursively and preserve their relative paths |
| `link LINK_TARGET DESTINATION` | Install a symbolic link whose target is given relative to HOME and recorded as an absolute path |
| `system_file SOURCE ABSOLUTE_DESTINATION` | Manage a file under `/etc` in the root-only Ubuntu system scope |

For Vim, add deployable files or nested directories under
`vim/runtime/` and keep documentation and fixtures outside it. Tree
enumeration skips hidden entries, README and agent documentation, `docs/`,
`tests/`, `fixtures/`, and editor and patch artifacts such as `#name#`,
`*~`, `*.bak`, `*.tmp`, `*.swp`, `*.swo`, `*.orig`, and `*.rej`.
An empty or unreadable tree, unexpected symlink, unsupported file type, or
control character in a path fails preflight, including within excluded paths.
Deployable regular files are discovered in byte order regardless of Git tracking
and installed individually with the same validation and backup policy as explicit
files. Existing destination directories and unmanaged files are preserved.
An incomplete catalog stops installation before writes because app paths can
only be checked against a complete set of destinations. An invalid XDG base
blocks a selected `xdg_file` target. Catalog-only variants with an invalid XDG
base contribute no XDG destination.

Preview changes with the relevant installer, for example
`./install-vim-config.sh --dry-run --verbose`. Add `--force` to preview
replacement decisions. Keep the Vim and Zsh loaders last in their respective
manifests.

## File policy

| Type | Default | With `--force` |
| --- | --- | --- |
| Managed regular files and links | Install missing files and links. Skip exact matches and preserve existing differences | Back up differences before replacing them. Skip exact matches |
| Initialize-only `~/.vimrc.local`, `~/.vim/coc-settings.json` and `~/.gitconfig.local` | Create from the template if absent | Preserve existing paths |
| Unmanaged data | Installer leaves these paths alone | Same policy |

New regular files use mode `0644`. For existing user files, content determines
whether an update is needed. Replacement keeps safe existing permissions and
group ownership, including a restrictive mode such as `0600`. The installer
rejects managed files with foreign ownership, special mode bits or group/other
write access. Ubuntu system files use root ownership, the root group and mode
`0644`. Symlinks are compared by their literal destination.

The shared Git configuration reads `~/.gitconfig.local` last. Review any
pre-existing contents before updating the managed Git file. Git-only
installation includes private pager helpers in `~/.local/libexec/dotfiles/`.
Prepared vivid, delta and iTerm2 theme files live under
`${XDG_DATA_HOME:-$HOME/.local/share}/dotfiles/themes`. The delta and bat
capability records live under `${XDG_CACHE_HOME:-$HOME/.cache}/dotfiles/capabilities`.
Export protected absolute XDG paths to share custom locations between Git and
Zsh. Both `update-themes` and `update-themes mc` prepare the Midnight Commander
skin and select it when a safe native configuration leaves `skin` unset or
sets `skin=default`. Close MC before refreshing.
[Theme preparation, activation and opt-out](docs/themes.md)

The Zsh and macOS installers manage the Atuin TOML and bat options. On
Liquidprompt platforms they also manage `${XDG_CONFIG_HOME:-$HOME/.config}/liquidpromptrc`,
including when the plugin is absent. Synology DSM uses Risto and omits
that file. [Prompt styles and configuration](zsh/README.md#prompt-styles)

Set `ATUIN_CONFIG_DIR` to an absolute directory to select its `config.toml` for any
Atuin version. This takes precedence over `ATUIN_HOME` for the config file.
Otherwise, the installer applies the following rules.

| Atuin release family | Configuration path |
| --- | --- |
| Before 18.24 | `${XDG_CONFIG_HOME:-$HOME/.config}/atuin/config.toml` (legacy). `ATUIN_HOME` is ignored for selection. |
| 18.24 and later | `$ATUIN_HOME/config.toml` if set, then `~/.atuin/config.toml` if it exists, then legacy if the legacy file or `~/.config/atuin/config.toml` exists. Otherwise, use `~/.atuin/config.toml`. |
| Executable absent | `$ATUIN_HOME/config.toml` if set. Otherwise, use legacy when `~/.atuin/config.toml` is absent and use modern when only `~/.atuin/config.toml` is present. A modern file alongside either legacy file is ambiguous. These checks count dangling symlinks as present. |
| Executable found, version unknown | Use the path if the pre-18.24 and 18.24+ rules agree. Otherwise, the path is ambiguous. |

The 18.24+ rules include prereleases in the 18.24 family and future major
versions. If `XDG_CONFIG_HOME` differs from the default and only the default
legacy file exists, the 18.24+ rules still select the current XDG legacy path.
The 18.24+ existence checks follow Atuin and treat dangling symlinks as missing.
The installer rejects symlinks at the actual installation target. [Atuin configuration paths](https://github.com/atuinsh/atuin/blob/v18.24.0/crates/atuin-common/src/dirs.rs)

The installer can query `atuin --version` while planning, including during
dry-run. It accepts version output with optional prerelease and build suffixes
and a parenthesized Git SHA or `NO_GIT`. A failed or unrecognized response uses
the unknown-version rules. Running as root does not execute Atuin or select
a theme. Dry-run applies the same checks without installer writes, backups,
locks, or login-shell changes. Use a trusted PATH.

`update-themes atuin` automatically selects the Catppuccin theme in the exact
managed config after preparing a valid asset. An existing config is preserved
on ordinary installation. For new files and force replacements, an optional
Python 3.11+ validator can select a verified asset already in Atuin's active
theme directory. A valid selected variant is idempotent, including with
`--force`. Force uses the standard verified backup policy, including when it
restores the base template because the asset cannot be verified. Installation
never downloads themes. [Atuin activation and recovery](docs/themes.md#atuin-theme-selection)

An invalid applicable environment override or unsafe installation target stops
installation before any changes.
If the rules leave the path ambiguous, set an absolute
`ATUIN_CONFIG_DIR` to resolve it. Default execution warns and skips Atuin while
continuing with other targets. Force stops on ambiguity. Dry-run applies the
same checks in both modes. Existing settings are preserved by default, and
force verifies backups before replacing differing files.

bat uses `BAT_CONFIG_PATH`, then `BAT_CONFIG_DIR/config`, then
`${XDG_CONFIG_HOME:-$HOME/.config}/bat/config`. Applicable Atuin and bat overrides
must be non-empty and absolute. An unset or empty `XDG_CONFIG_HOME` uses
`$HOME/.config`. When the selected scope has a Liquidprompt target, XDG must
be safe and absolute. In other Zsh scopes, the installer accepts an invalid
XDG base only when both Atuin and bat have explicit configuration paths.
The installer checks bat for overlap with potential Atuin
paths even when Atuin is skipped, including a valid `ATUIN_HOME` under legacy
Atuin unless `ATUIN_CONFIG_DIR` is set.

Choose paths with real parent directories. Existing app configuration files
must be regular and single-link. External directories must be installer-owned
and protected from other writers. Root can install app configuration only
inside HOME. Declared destinations across installers,
repository sources and installer backup, lock and staging paths are protected.
With a custom override, you designate the file to manage. An incorrectly chosen
path to an otherwise eligible file can be backed up and replaced by force.
Preview the path before applying. Replacing the entire Atuin TOML can affect
the database, credential paths and sync configuration selected at runtime.
[bat configuration](https://github.com/sharkdp/bat#configuration-file)

## Migrating installer commands

| Previous command or feature | Current usage |
| --- | --- |
| `--backup` | Use `--force` |
| `--skip-existing` | Run with the default options |
| `--macos` | Run the Zsh installer with automatic platform detection |
| `--apply-atuin-config` | Use `--force` and specify `ATUIN_CONFIG_DIR` if needed |
| Combined Ubuntu installation using `--system` | Run user and system installation separately |
| Zsh startup diagnosis | Check Zsh from an active session |

The removed CLI options return exit code 2. See the Zsh guide for the manual
startup checks. [Zsh startup checks](zsh/README.md#startup-directory-check)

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
./tests/run.sh --ci --parallel 4
python3 -B -m unittest discover -s tests -v
python3 -B -m unittest discover -s scripts/tests -v
```

GitHub Actions runs Bash syntax checks, ShellCheck, and the suite with required
contract groups for pushes to `main` and PRs targeting `main`. The stable check
`Tests (Ubuntu)` uses an Ubuntu 26.04 x64 hosted runner for native user-mode
installer and host-side tests. A disposable Docker container tests privileged
system-mode installation, ownership, and production locking in Ubuntu 26.04
userspace. Ubuntu 24.04 is outside the current CI matrix and container coverage.
The supported-platform policy remains in effect. `Tests (macOS ARM64)` uses a
macOS 26 ARM64 hosted runner for native installer, system Bash 3.2, runtime,
and production-lock checks. Each job runs the installer
suite with up to four workers and has a 15-minute timeout. Intel macOS
compatibility is best-effort and direct tests are available. CI simulates the
Synology entry point. [Test guide](tests/README.md)

Use the verification watcher for longer local tests and to wait for a pinned
Actions run. Windows Native CI watching and job management are implemented
and await native validation. Local watcher jobs require Linux or macOS.
[Watcher guide](docs/codex-watch.md)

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
