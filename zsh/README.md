# Zsh installation

Run `./install-zsh-config.sh` to install the settings for the detected platform.
The default preserves existing files. `--force` backs up and replaces differing
managed files, including application settings. Preview sources and resolved
paths with `--dry-run --verbose`.

The [Zsh manifest](../manifests/zsh.sh) serves both installers and declares
each managed runtime file. It installs supporting files before the entry points
and places `~/.zshenv` last.

| Repository source | Installed destination |
| --- | --- |
| `startup/zshenv.zsh` | `~/.zshenv` |
| `startup/zprofile.macos.zsh` | `~/.zsh/.zprofile` on macOS |
| `startup/zshrc.zsh` | `~/.zsh/.zshrc` |
| `startup/profile.synology.sh` | `~/.profile` on Synology DSM |
| `runtime/` | `~/.zsh/runtime/`, with Homebrew and iTerm2 modules on macOS |
| `keymaps/` | `~/.zsh/.zkbd/` outside macOS |

The modules cover environment, plugins, completion, terminal, shell,
integrations, maintenance and commands. Interactive startup uses a fixed
order and defers maintenance scripts until a command needs them.
History, completion dumps and Antidote data remain in `~/.zsh_data/`.

The installer checks Liquidprompt, Atuin and bat destinations against the
catalog of all supported Zsh variants and other installers, including Vim.
Zsh can proceed when a required
Vim file is missing and its destination is still reserved. An unreadable or
unsafe Vim tree stops Zsh preflight because the other destinations cannot be
enumerated safely.

The standalone installer changes the login shell only with `--change-shell`.
The macOS installer includes Zsh in its combined plan without changing the
login shell. Synology retains its profile-based login initialization.

## Shell environment and search paths

`.zshenv` prepares the base environment once per shell, in this order:

1. Read the inherited `PATH`. Remove empty components, which would search the
   current directory, and later duplicates. Keep relative entries and
   directories that do not exist yet in their order.
2. Add `~/.local/bin` and `~/.local/go/bin` when they are missing, before the
   first known user, Homebrew or system directory, or at the end. Existing
   entries keep their positions. Snap's `/snap/bin` and DSM's
   `/usr/local/git/bin` are appended as before.
3. Set `MANPATH` to `~/.local/share/man:` and `INFOPATH` to
   `~/.local/share/info:` only when they are unset or empty. The trailing colon
   keeps the system's default search. Set `GOPATH` to
   `~/.local/go:~/work/go` only when it is unset.
4. Source `~/.cargo/env` when it exists.
5. Add the optional Kervlo paths, as described below.
6. Append `~/.local/share/bun/bin` once if absent. Its inherited position stays
   intact. This directory is outside the standard maintenance and parser list.
7. Source the optional user-managed `~/.zshenv.local` once.

A non-exported variable records that this shell finished these steps.
Sourcing `.zshenv` again in the same shell keeps later changes, including
entries you removed, and does not run Cargo, Kervlo or your file again. A new
Zsh process initializes on its own. These steps create no directories, files
or caches, use no network, and install nothing. Your own Cargo environment and
`~/.zshenv.local` can still have side effects. The legacy `buildpkg`
directory creation, `uname` probe, `manpath` call, existence filtering and
global compiler and library variables are gone. Dotfiles neither sets nor
removes `LD_LIBRARY_PATH`, `LD_RUN_PATH`, `LIBRARY_PATH`, `CPATH` or
`PKG_CONFIG_PATH`. [Kervlo migration](../docs/kervlo-migration.md)

The default precedence is explicit project tools, then Kervlo, then existing
user tools and Homebrew in their current order, then system tools. Dotfiles
does not try to classify arbitrary inherited directories. Entries you inherit
keep their relative order, and explicit overrides take precedence.

| Inherited `PATH` | Result, with K for Kervlo and U for the missing user paths |
| --- | --- |
| Project, System | Project, K, U, System |
| Project, User, System | Project, K, User, System |
| Project, System, K | Unchanged order |
| System, Project | K and U before System, then Project |
| Custom directories only | Custom directories, K, U |

### Kervlo

Install Kervlo's optional CLI link with `kervlo install-cli`. Startup runs
`~/.local/bin/kervlo shellenv zsh` once when that link is an executable file
and either `~/.local/kervlo/active/bin` or `~/.local/kervlo/active/share/man`
is missing from `PATH` or `MANPATH`. It evaluates the output only if the
command succeeded. Another `kervlo` on `PATH` is never run automatically.
The integration runs only on macOS and Linux, as reported by Zsh's `OSTYPE`,
and Synology DSM skips it. On other systems, inherited Kervlo entries stay
where they are. The check runs no extra commands and does not mean that
Kervlo supports every Linux distribution or architecture. Without the link,
startup continues without Kervlo. Dotfiles never installs, links or updates
Kervlo.

A Kervlo entry that is already present keeps its position. A newly added entry
moves before the first standard user, Cargo, Homebrew or system directory. The
default `MANPATH` becomes
`~/.local/kervlo/active/share/man:~/.local/share/man:`. A failed command
leaves `PATH` and `MANPATH` unchanged. A failed evaluation can leave them
partly updated, and Dotfiles does not roll that back. Interactive shells
report either failure on stderr. Non-interactive shells stay silent. Startup
does not retry in the same shell, even if you source `.zshenv` again or remove
a Kervlo entry. Run `kervlo shellenv zsh` yourself for details or to retry.
If `~/.zshenv.local` removes a Kervlo directory, each new Zsh process runs the
command once more before your file removes it again.

### Your PATH override

`~/.zshenv.local` runs once per shell after the steps above. Dotfiles compares
`PATH` and `INFOPATH` before and after it, including whether each is set. A
changed `PATH` becomes the final base `PATH`. Dotfiles then leaves it as you
set it and does not restore Kervlo, Homebrew, user or system directories. A
changed `INFOPATH` and the final `MANPATH` keep their exact text, including an
unset or empty value. An unset or empty `PATH` also stays unset or empty after
macOS login and Homebrew initialization. Adding a single directory counts as a
change. Later changes by mise or by tools you activate are unaffected.

After an override, Homebrew does not add its directories, and a macOS login
shell does not add the directories that `path_helper` reads from `/etc/paths`
and `/etc/paths.d`. Include the directories you need in your file, for
example:

```zsh
path=("$HOME/project/bin" "${path[@]}" /opt/homebrew/bin /opt/homebrew/sbin)
```

### macOS login and Homebrew

macOS runs `/etc/zprofile` and `path_helper` after `.zshenv` in login shells.
`~/.zsh/.zprofile` then restores the `PATH` from the end of `.zshenv`, and
those entries keep their order. Directories that login added are kept once.
Known user, Homebrew and system directories, such as `/usr/local/bin`, are
inserted by the same rule as in `.zshenv`, so they stay behind project and
Kervlo entries and ahead of system directories. Others are appended in their
current order. After a `PATH` override it restores your `PATH` exactly,
including an unset or empty `PATH`, and adds nothing. It restores the exact
`MANPATH` text or unset value, so manual paths that system login files add
explicitly can be dropped. Kervlo is not run again.

| Shell | Login restoration | Homebrew |
| --- | --- | --- |
| Interactive login | Yes | Yes |
| Non-interactive login | Yes | No |
| Interactive non-login | No | Yes |
| Non-interactive non-login | No | No |

Interactive shells initialize Homebrew once for the running architecture. Apple
Silicon prefers `/opt/homebrew` and then `/usr/local`. Intel and Rosetta
shells prefer `/usr/local` and then `/opt/homebrew`. Dotfiles first arranges
`PATH` for the preferred installation:

- A missing `bin` or `sbin` is added next to the installation's other
  directory. If both are missing, they are added before the other Homebrew
  installation and the system directories, behind project, Kervlo and user
  entries.
- If an entry of the other installation comes before the selected
  installation's last entry, the selected installation's entries move just
  ahead of the other installation. This happens only when every entry from the
  other installation's first entry to the selected installation's last entry,
  including duplicates, belongs to one of the two installations, so no moved
  entry crosses a project, Kervlo, user, system or unknown directory. Each
  installation keeps the order of its own entries, and other entries keep
  their positions. Otherwise nothing moves. Moving ahead of `/usr/local/bin`
  also affects programs there that Homebrew did not install.

The `brew` that the arranged `PATH` selects must be that installation's
`bin/brew`, possibly through a symbolic link. Otherwise, for example with your
own `brew` wrapper or with the other installation still first, Dotfiles keeps
`PATH` and the Homebrew variables unchanged and initializes nothing. It never
runs a `brew` that is not an official installation's.

Dotfiles runs that installation's `brew shellenv zsh` when `HOMEBREW_PREFIX`,
`HOMEBREW_CELLAR` or `HOMEBREW_REPOSITORY` does not describe it. It applies
the rules of Homebrew's
[`bin/brew`](https://github.com/Homebrew/brew/blob/792ffcb301b226982615f96d85ddd0e1badb2343/bin/brew#L81-L110)
and
[`brew.sh`](https://github.com/Homebrew/brew/blob/792ffcb301b226982615f96d85ddd0e1badb2343/Library/Homebrew/brew.sh#L31-L40):
the repository is the directory above the real `brew` file, which is the
prefix on Apple Silicon and `/usr/local/Homebrew` on Intel. The Cellar is
the repository's `Cellar` directory when it exists, and otherwise the
prefix's `Cellar`, even if that does not exist yet. Any other Cellar does not
match.

| Installation | `HOMEBREW_REPOSITORY` | `HOMEBREW_CELLAR` |
| --- | --- | --- |
| Apple Silicon | `/opt/homebrew` | `/opt/homebrew/Cellar` |
| Intel | `/usr/local/Homebrew` | `/usr/local/Cellar` |
| Intel with `/usr/local/Homebrew/Cellar` | `/usr/local/Homebrew` | `/usr/local/Homebrew/Cellar` |

Dotfiles evaluates the whole output and then restores the arranged `PATH`.
It then checks the result with the same rules, including that `PATH` still
selects the installation's `brew`. Generator and evaluation success alone are
not enough. If the command fails, the other installation is tried. If the
evaluation fails or the result does not match, Dotfiles reports it once,
restores `PATH`, `MANPATH`, `INFOPATH` and `fpath`, and does not try the other
installation or retry in that shell. Homebrew variables and anything else the
generated code changed can remain partly updated.

Because `FPATH` is normally not exported, every new shell adds the
installation's `share/zsh/site-functions` to `fpath` once, before completion
starts, also when inherited values need no command. Only `homebrew.zsh` adds
Homebrew completions, and only for the installation that it initialized.
`.zshrc` no longer adds `$HOMEBREW_PREFIX/share/zsh/site-functions` for an
inherited `HOMEBREW_PREFIX`, so a failed or skipped initialization, an
unknown `brew`, Linuxbrew and other systems add none; add such a directory to
`fpath` yourself, for example in `~/.zshenv.local`. The other installation's
completions are not added, and an entry that you placed yourself, including
another installation's, stays. Homebrew's
[zsh code](https://github.com/Homebrew/brew/blob/792ffcb301b226982615f96d85ddd0e1badb2343/Library/Homebrew/cmd/shellenv.sh#L62-L66)
moves the directory first and exports `FPATH`, so Dotfiles restores the
`fpath` order, keeps an entry that is already present in its position and
restores the export state that `FPATH` had before. It stays unexported by
default and exported if you exported it, for example in `~/.zshenv.local`.

The Oh My Zsh `brew` plugin provides aliases such as `bi`, `bu`, `bup`,
`bubo` and `bcin` and the `brews` function. `install-plugins` installs it on
macOS, but a new shell loads it only when `homebrew.zsh` initialized an
installation in that shell and `PATH`, `HOMEBREW_PREFIX`, `HOMEBREW_CELLAR`
and `HOMEBREW_REPOSITORY` still describe it when the plugin would load. The
plugin then finds `brew` and its prefix and never runs `brew shellenv` or
`brew --prefix` itself, and Dotfiles restores `PATH` and `fpath` afterwards,
including whether they are set and exported, so the plugin cannot add an
`sbin` that your `PATH` leaves out or another completion directory. After a
failed or skipped initialization, with your own `brew` wrapper first, with
another installation or when the environment changed, the aliases and
`brews` are unavailable. Your own commands and aliases of the same names are
not removed. Use `brew` directly in that case.

With a `PATH` override, Dotfiles moves nothing. It only initializes the
official installation whose `brew` your `PATH` already selects, and keeps your
`PATH`, including an unset or empty one. `MANPATH` keeps its exact text,
including leading, trailing and repeated colons, because the trailing colon of
the default already includes the system search and a leading colon from
Homebrew would place system manuals ahead of Kervlo's. Homebrew may add its
Info directory only to the `.zshenv` `INFOPATH` default. Explicit values are
restored. [Startup directory check](#startup-directory-check)

## Prompt styles

macOS and Linux use Liquidprompt Original Refined+ with the default theme.
The managed palette uses yellow for repository changes and bold red for failed
commands. `LP_COLOR_CHANGES` applies to the dirty branch, untracked indicator,
and special repository state across the default theme's VCS providers. Clean
branches, added and deleted line counts, path emphasis, blue SSH hosts, and
root warnings keep their upstream colors. The existing path-shortening method
uses a 35% terminal-width target. Liquidprompt continues to show its existing
VCS, command, and system information. [Liquidprompt VCS formatting](https://github.com/liquidprompt/liquidprompt/blob/master/liquidprompt#L2901-L2979)

Liquidprompt 2.3.0-rc.1 (`_LP_VERSION=(2 3 0 rc.1)`) was observed to leave
paths unsplit under Zsh's default expansion rules. A temporary workaround
enables `SH_WORD_SPLIT` during `_lp_path_format` and its helper calls, then
restores the caller's options on return. The version guard limits the change
because future formatters and helpers may rely on Zsh's default expansion
rules. [Upstream path-splitting change](https://github.com/liquidprompt/liquidprompt/commit/48c64220807a28f4d3f7ace596b01908fb8826b1)

Start a new shell after updating Liquidprompt. The wrapper is installed once
per shell, so manually re-sourcing the plugin can replace it for that session.
Reevaluate the workaround on every Liquidprompt update, including upstream
changes that retain the same internal version. Check whether the updated
formatter and its helpers are compatible with the workaround. Once upstream
path shortening works with `SH_WORD_SPLIT` disabled, remove the wrapper,
version guard, and their comments, documentation, and dedicated tests. If
another version still exhibits the issue, review its implementation before
changing the guard.

Synology DSM uses Risto Original Refined+ Lite. The single-line
`[user@host:path]` prompt uses the default foreground for regular users, local
hosts, and paths. Privileged user names are bold yellow and SSH hosts are
blue. The path shortens from the left with `…` at 32 display columns.

After the path, Risto shows a bold yellow job count when jobs exist, then the
Git branch, then a bold red exit code on failure. Clean branches are green.
Dirty branches and their `*` are yellow. The prompt ends with a bold `❯` or
`±` in the default foreground, or a bold red `#` for privileged shells. When
Oh My Zsh has no Git information, including while an asynchronous result is
pending, Risto uses the regular or privileged marker. Git line counts,
ahead/behind and stash counts, other VCS, timing, virtualenv, VCS-root
highlighting, and system monitoring are outside the Lite display.

```text
[user@nas:~/work] ❯
[user@nas:~/work/dotfiles] main ±
[user@nas:~/work/dotfiles] main* ±
[user@nas:~/work/dotfiles] J:2 main* 127 ±
[user@nas:~/work] 127 ❯
[root@nas:/repo] main* 127 #
```

The only managed Liquidprompt settings file is installed at
`${XDG_CONFIG_HOME:-$HOME/.config}/liquidpromptrc`. Liquidprompt sources the
first existing file in this order.

1. `~/.liquidpromptrc`
2. `${XDG_CONFIG_HOME:-$HOME/.config}/liquidpromptrc`
3. `liquidpromptrc` in each `XDG_CONFIG_DIRS` directory in order, defaulting to `/etc/xdg`
4. `/etc/liquidpromptrc`

An existing legacy user file takes precedence over the managed file. When the
managed file is absent, Liquidprompt uses the first available configuration
in its search order or its defaults. For rollback, restore the affected files
from the installer's verified backup. [Liquidprompt configuration search order](https://liquidprompt.readthedocs.io/en/stable/config.html#config-options) · [Recovering files and locks](../README.md#recovering-files-and-locks)

## Terminal and tmux titles

Oh My Zsh sets idle window and pane titles to `user@host: path` and idle tab
titles to the last two path components. During commands it uses its built-in
running-command titles, which can expose command arguments in the title.
`DISABLE_AUTO_TITLE=true` disables these Oh My Zsh updates. The managed
Liquidprompt file disables its own title updates. A separate active Liquidprompt
configuration that enables titles can also update them. Set `LP_ENABLE_TITLE=0`
in that file to delegate to Oh My Zsh, or use `DISABLE_AUTO_TITLE=true` to
delegate shell titles to Liquidprompt.

tmux names windows from their active processes and blocks application sequences
that rename windows by default. Applications can set individual pane titles,
which appear on the top border. `tmux rename-window` and `tmux select-pane -T`
still set names and titles explicitly. Existing per-window options override
global defaults, and manually named windows keep their names. tmux sets the
outer terminal title to `session:window-index:window-name`.

The shared top border uses one row of pane space. To reclaim that row,
put this setting after the existing title settings.

```tmux
set -wg pane-border-status off
```

## Install and update Zsh plugins

The dotfiles installer deploys the Zsh configuration and plugin declarations.
After running it, open a fresh terminal or SSH login session and run the
following in Zsh for first-time setup or to migrate from Antigen.

```zsh
install-plugins && exec zsh
```

For an existing installation, preview and apply the dotfiles changes using the
installer's `--force --dry-run` and `--force` options. Review the resolved
application paths before replacing their settings. The installer backs up
differing managed files. The Antigen checkouts and its completion dump remain
under `$ZSHDATADIR`, along with history and other user data.

Plugin maintenance requires Zsh 5.4.2 or later and Git 2.29 or later on `PATH`,
including on Synology DSM. Check with `zsh --version` and `git --version`.
SynoCommunity publishes Zsh and Git packages for supported DSM devices.
Match the packages to the DSM version and the NAS architecture.
[Antidote installation](https://github.com/mattmc3/antidote#installation) ·
[SynoCommunity Zsh](https://synocommunity.com/package/zsh) ·
[SynoCommunity Git](https://synocommunity.com/package/git)

`install-plugins` initializes Antidote when needed, prepares missing applicable
plugins, and rebuilds the loader. Run it again after installing a supported CLI,
changing the plugin declarations, or recovering a missing or incompatible loader.
It reuses existing healthy repositories. New shells check the command and platform
conditions again, including for completion paths. Repositories for tools removed
from `PATH` are retained and can still receive updates.

```zsh
update-plugins && exec zsh
```

`update-plugins` uses Antidote's full update to advance the manager and previously
cloned repositories, then prepares newly applicable plugins and publishes a
validated loader. Both manager and plugins follow their upstream branches, with
Ollama's explicit `main` selection. On Linux systems where the tmux metrics helper
is applicable, the command prepares its source checkout. Install its binary
separately if your tmux configuration uses it. The helper's upstream shell
installer requires a build and elevated installation.

Normal shell startup reads the published loader and runs completion initialization
once with Zsh's security checks. Completion selects a safe native cache even
when plugin configuration or the loader is unavailable. A missing or mismatched
loader leaves a usable shell and prints installation guidance.

Each loader records the declarations that generated it. On every platform,
including Linux and DSM where some declarations do not apply, a new shell
rejects a loader generated from other declarations, loads none of its
plugins and prints `plugin loader missing or incompatible. Run
install-plugins`. Run `install-plugins && exec zsh` to regenerate the loader
from the existing checkouts when the declarations in
`~/.zsh/runtime/plugins/bundles.zsh` differ. Startup performs no loader
regeneration or downloads.

Declarations separate installation from loading. The maintenance command runs
in a clean Zsh and installs a plugin for the platform and the commands it
finds, while the loader checks at startup whether it loads. The Oh My Zsh
`brew` plugin is installed on macOS even when the maintenance shell has no
Homebrew environment, and loads only for the installation that the new shell
verified, as described in [macOS login and Homebrew](#macos-login-and-homebrew).

Antidote manages `trapd00r/LS_COLORS` through `install-plugins` and `update-plugins`
regardless of the maintenance terminal. Normal shell startup does not download
the repository. A compatible loader sources its upstream `lscolors.sh` before
completion color setup when the current terminal's terminfo reports at least
256 colors. After optional PATH setup, the shell reads the prepared vivid
data or keeps the fallback and updates ordinary completion colors. With
fewer or unknown colors, the shell keeps any inherited `LS_COLORS` value.

After installing the updated dotfiles, run `install-plugins && exec zsh` to
rebuild an older loader. `update-plugins` maintains the fallback checkout.
`refresh-ls-colors` prepares both vivid modes in
`~/.local/share/dotfiles/themes/vivid/ls-colors` by default. The reader and refresh
use the same exported `XDG_DATA_HOME` when it names a protected absolute
directory. Vivid availability does not require rebuilding the loader.
Private theme helpers are installed under `~/.local/libexec/dotfiles/`.
[Theme preparation and cache paths](../docs/themes.md#helper-and-cache-locations)
The legacy `$ZSHDATADIR/LS_COLORS` checkout stays in place
for reference. Antidote prepares a separate checkout, and local customizations
from the legacy checkout are not carried over automatically.

The upstream script orders rules differently from `dircolors`. For names that
match multiple rules, such as `Cargo.toml`, `*.lagda.md`, and `*.warc`, GNU
`ls` or Zsh completion may select a different color after the migration.

Antidote prepares the repositories and generates the three loader stages for
completion paths, plugins, and ZLE. The plugin stage uses Antidote's `path:lib`
directory bundle to load the full Oh My Zsh library set and then loads the
selected plugins and prompt. Dotfiles owns `compinit`, option precedence, and
the final key bindings. It sources the libraries directly so the Oh My Zsh
bootstrap, including its update check and completion setup, stays out of startup.
The Oh My Zsh libraries expose their own commands. Use `install-plugins` and
`update-plugins` for this configuration. Direct commands such as `omz update`
and `omz plugin load` use Oh My Zsh's separate management behavior and fall
outside the supported workflow.

### Completion on GNU and BSD systems

Process completion for `kill`, `pkill`, `killall` and similar commands uses
Zsh's own `ps` commands, which work with BSD `ps` on macOS, procps on Ubuntu
and restricted implementations such as BusyBox on DSM. Dotfiles no longer sets
the procps-only `--forest` and `axho` commands, so the process tree view and
the kernel-thread filter for `sudo kill` are gone. The red process IDs in the
`kill` list stay. Commands that have no completion of their own, such as
`nproc`, `sleep` or `dirname`, complete file names; dotfiles no longer maps
coreutils to `_gnu_generic`, which suggested options from GNU `--help` output.
Completions that Zsh, Homebrew, Oh My Zsh's `gnu-utils`, mise or you provide
are unchanged, and startup runs no `--help` or `--version` probe. X11 color
names use `/etc/X11/rgb.txt` when it exists and otherwise Zsh's own search.
To restore the option suggestions for a command, run for example
`compdef _gnu_generic nproc` in the shell.

### Inspect and refresh completion caches

```zsh
show-completion-status
verify-completions
refresh-completions --dry-run
refresh-completions
```

The first three invocations are read-only. Status distinguishes initialization,
the startup cache choice and the selected dump's current presence. Successful
initialization can leave no dump. The fpath count is live. Verification checks
initialization, lock conflicts and cache safety. It accepts uncached startup
and missing caches. Storage problems and orphaned compiled files can produce
warnings. It does not run completions, audit fpath or check freshness. A
changed `#compdef` can leave stale registrations even after verification passes.

Preview estimates paths and counts without testing writes. Refresh checks
again under the shared lock, then removes only direct children matching
`.zcompdump-dotfiles.<digits>.<digits>` and their `.zwc` variants, including
orphans and other search paths. It leaves plain `.zcompdump`, plugin caches,
checkouts and the current shell's registrations alone. Open a **new interactive
shell** for normal regeneration. No Git or Antidote installation is needed.

Use an absolute, non-root data directory. Keep it, the lock parent and cache
files user-owned, accessible and free of group or other write permission.
Final symlinks, nonregular cache files and multiple hard links block deletion.
If `ZSHDATADIR` changed, start a new shell. Deletion is not atomic across files.
ACLs and concurrent changes can defeat a preview. Inspect reported paths and
locks after errors, resolve the cause, then preview and retry. Restore damaged
modules together using the installer and restart Zsh.

Each command accepts `--help` alone. Status 0 means success (including warnings),
1 means failure or an incomplete query, and 2 means invalid arguments.
HUP, INT and TERM return 129, 130 and 143 respectively.

### Recover a loader, checkout, or completion dump

- The managed area is `$ZSHDATADIR/antidote`. It contains the Git checkout
  `manager`, plugin checkouts under `repos`, and the published `loader.zsh`.
  Restore missing or incomplete management configuration with the dotfiles
  installer before running system or user updates. For a missing, incompatible,
  or invalid loader, run `install-plugins && exec zsh`.
- If a checkout is incomplete, inspect its Git status and recover any local
  work. With maintenance stopped, move the damaged checkout to a unique
  backup location and run `install-plugins && exec zsh`. For an update error,
  inspect the reported checkout and fix the cause before retrying.
- The `maintenance.lock` directory blocks plugin changes and cache refresh.
  Its presence alone does not prove a process is active. If the command terminated abnormally, check that it and any
  Antidote or Git child processes have stopped. Move that directory to a
  unique backup location, then retry. A new shell can start while maintenance
  is running.

Plugin maintenance validates caches under the lock before bootstrap. It
preserves them if Antidote initialization fails, then rechecks and clears
them immediately before plugin changes and again on exit. A failure before
publication leaves the old loader in place. Manager installation, cache
deletion or checkout changes can remain. A cleanup failure after publication
leaves the new loader in place and reports failure.

The compatibility check
compares its format and declarations. Generation checks Antidote's result,
Zsh syntax, and declared paths before publication. It also checks the tracked
Ollama completion file and the tmux metrics source checkout when applicable.
Docker completion can use the upstream plugin's generated cache.
Later changes to a repository can break a previously validated loader or cause
errors while a plugin runs.
The published loader can still point to those changed plugin files. Antidote
automatic snapshots are disabled.

If a required dotfiles startup step fails, the shell reports the step and
continues with the features it can initialize. Correct the reported problem
and start a new Zsh session. Re-sourcing the configuration in the same session
returns the original startup status.

For manual version recovery, use `git -C <checkout> status` and
`git -C <checkout> reflog` in the affected checkout. Save local changes, then
check out the known-good revision if it is present and rebuild with
`install-plugins`. A shallow checkout may need more history to reach the
revision. Restore the original tracking branch with Git before resuming
`update-plugins`.

To return to Antigen, restore the previous Zsh configuration from a verified
installer backup, or use the installer from a checkout of the pre-migration
revision. Review the dry-run before restoring either configuration. Start a
new shell. The restored configuration reuses the preserved Antigen data.
[Recovering files and locks](../README.md#recovering-files-and-locks)

## Update and clean the environment

```zsh
update-user && exec zsh
update-system && exec zsh
update-system --greedy && exec zsh  # macOS
```

| Previous command | Current command | Platform |
| --- | --- | --- |
| `system-refresh` | `update-system` | macOS, Ubuntu, DSM |
| `local-refresh` | `update-user` | All supported Zsh platforms |
| `package-refresh` | `update-packages` | macOS, Ubuntu |
| `lscolors-refresh`, `update-lscolors` | `refresh-ls-colors` | All supported Zsh platforms |
| `kernel-cleanup` | `clean-kernels` | Ubuntu |
| `docker-clean-unused` | `clean-docker-unused` | When Docker is available |
| `docker-clean-all` | `clean-docker-all` | When Docker is available |
| `mise-status` | `show-mise-status` | When the mise integration loads and the name is available |
| `iterm2-apply-colors` | `apply-iterm2-colors` | macOS |
| `package-cleanup` | `clean-packages` | macOS, Ubuntu |
| | `install-plugins` | All supported Zsh platforms |
| | `update-plugins` | All supported Zsh platforms |
| `python-package-refresh` | Removed | |

Update personal scripts and shortcuts to use the current names. There are no
compatibility aliases or wrappers. After installation, open a new terminal or
run `exec zsh` to replace the functions loaded in the current session.

`update-themes` updates theme files and also regenerates the vivid LS_COLORS
cache. Use `refresh-ls-colors` to regenerate just that cache locally.
On macOS, `update-themes iterm2` prepares the preset. Use
`apply-iterm2-colors` separately to assign its colors to saved profiles.

Python user-pip and Rust-specific updates have been removed from these commands.

Zsh identifies the platform without starting a process. It uses its own
`OSTYPE`: `darwin` is macOS and `linux` is Linux. On Linux, the Synology DSM
marker `/etc/synoinfo.conf` comes first. Otherwise Zsh reads the `ID` line of
`/etc/os-release` as text, with or without quotes, and never sources or
evaluates the file. A missing or unreadable file and an `ID` that is not a
lowercase identifier leave the distribution empty. Only exactly `ID=ubuntu`
enables the Ubuntu features: the package commands above and
`clean-kernels`, the Ubuntu plugins, the `command-not-found` workaround, the
GNOME Terminal `TERM` fix and the Ubuntu MC wrapper. `ID_LIKE` and Debian
ancestry do not count. Debian, Ubuntu derivatives that set their own `ID`,
Raspberry Pi OS and other distributions use the generic Linux behavior:
`update-user`, plugin maintenance, completion, mise and Kervlo as usual, but
no package or aggregate update commands. Dotfiles no longer
supports Raspbian specifically. It ignores `/etc/rpi-issue`, and Raspbian lost
`clean-packages`, `update-packages`, `update-system` and the
distribution MC wrapper. Run `apt` or `aptitude` directly there. Your own
functions and aliases are unaffected.

`clean-kernels`, `clean-docker-unused` and `clean-docker-all` accept no arguments.
Even `--dry-run` and `--help` return 2 before queries or prompts. Without
arguments, kernel deletion and Docker pruning (including volumes) still apply.

Remove calls to retired `optimize-btrfs` and `reconfigure-vmware-tools`
(also formerly `btrfs-optimize` and `vmware-tools-reconfigure`) from scripts.
Remove `clean-system` (formerly `system-clean`) calls too. Startup and updates
leave `~/.wget-hsts` and `~/.xsession-errors.old` alone.
Existing sessions can retain these functions until you start a new shell.

`_SYSENV_OS` and `_SYSENV_DIST` keep their values and are read-only. To
override the detection, set both read-only before `.zshrc`, for example
`readonly _SYSENV_OS=linux _SYSENV_DIST=ubuntu` in `~/.zshenv.local`. The
unused `_SYSENV_KERNEL`, `_SYSENV_MACH`, `_SYSENV_OSSTR`,
`_SYSENV_DISTROBASEDON`, `_SYSENV_PSEUDONAME` and `_SYSENV_REV` are gone, as is
the misspelled read-only `SYSENV_PSEUDONAME`. Local configuration that read
them now sees them unset; use `$OSTYPE`, `uname -r` or `uname -m` instead.

`update-user` updates Antidote and its plugins (including LS_COLORS), updates Vim
plugins, updates standard global mise requests and finally calls `update-themes`.
Required failures stop the sequence. Theme statuses 1–127 warn and return success.
Statuses 128 and higher propagate. [Theme commands and lifecycle](../docs/themes.md)

If Antidote has never been installed, it prints installation guidance and continues. Plugin management
checks the configuration files and parses its maintenance script with clean Zsh
before any update. A failed check stops `update-system` before package updates
and `update-user` before the plugin check, Vim or mise updates. With valid
configuration, `update-system` runs the supported package update before the
user updates. DSM runs only the user updates.

On macOS, `update-packages` runs `brew update`, `brew outdated`, `brew upgrade`,
and `brew cleanup` in order. `update-packages` and `update-system` accept a
single optional `--greedy` flag. It applies to `outdated` and `upgrade` and
can include self-updating casks and casks whose version is `:latest`. It can
download more installers and quit a running application during an upgrade.
Both package update and cleanup report a skip when Homebrew is unavailable.
[Homebrew manual](https://docs.brew.sh/Manpage#outdated-options-formulacask-)

Ubuntu updates package metadata, downloads upgrades, and applies them
before package cleanup. `clean-packages` purges `deinstall` selections and
runs `aptitude autoclean`. Ubuntu refreshes Snap packages afterward when
Snap is installed. Unsupported arguments return status 2 before work starts.
A failed step stops the enclosing update.

### Update global mise tools

```zsh
update-mise --dry-run
update-mise --dry-run python node uv
update-mise
update-mise python node
```

Choose one routine entry point, `update-user` or `update-system`. Both
run the same internal update once. Standalone `update-mise` never runs
themes or explicit prune. An existing command named `update-mise` or
`clean-mise` keeps its name. The aggregate does not invoke it.

Both update forms require mise 2026.12.14 or later. This is the reference
release for native global re-execution, locking, preview and safeguards.
The activation minimum is unchanged. Run `update-mise --help` for syntax.
Use simple tool names beginning with an ASCII letter or digit, followed by
letters, digits, dots, underscores, plus signs or hyphens. Invalid arguments
return 2. Use mise directly for backend or version syntax.

One `mise upgrade --global` delegates request selection to mise. This
includes default user and system files and fragments. An uninstalled
request may be installed. An unfiltered upgrade may also update declared
global skills. Naming tools filters requests. Dotfiles adds no requests,
`--bump`, forced approval or prune flags. Multiple Python requests such
as `["latest", "3.14"]`, exact pins and Node LTS keep their native meanings.
Global lockfiles may change. Tool backends and global hooks can run code.
This is not a sandbox for those scripts.

Preview does not install, replace or remove tools, process scheduled
removals, replace mise or edit configuration or lockfiles. It may use the
network, write metadata or cache records and migrate internal state. It
does not list every scheduled removal that can precede a real upgrade.
Mise controls retention, including `upgrade.auto_prune`, `upgrade.prune_after`
and `prune.exclude`. In-place updates may leave no old copy. Check external
scripts and virtual environments that depend on fixed paths.

**Scope and recovery.** From the first probe, updates run at `/` with the
verified effective account home, trusted standard PATH entries, automatic
self-update off, system dependencies set to warn and package elevation
off. Only the version probe adds offline mode, disables auto-install and
sets automatic confirmation to false. Project PATH, activation records,
`MISE_CD`, tool overrides and virtual environments stay outside. Certificates
and proxy settings are not copied. Review native warnings even on status 0.

- A nested update, unverifiable account (`dscacheutil` or `getent`),
  conflicting executable or root profile (`/.miserc.toml` or
  `/.miserc.local.toml`) stops the operation. Check ownership, permissions,
  `DOTFILES_MISE_BIN`, activation and the first standard PATH mise. Both
  launcher and target must have a mise name for native re-execution.
- The [55 export rules](https://github.com/wonmin82/dotfiles/issues/59)
  protect standard locations, profiles, tool and backend filters, safe,
  offline and hook restrictions, Rust homes, retention and release age.
  Even empty exports can matter. Standard `CARGO_HOME` and `RUSTUP_HOME`
  work. On refusal check the named setting. Retry in a standard session
  or manage an intentional custom environment directly with mise.
  Changing directories alone may leave an export in place.
- Absence returns 1 directly and skips only the aggregate step. After
  installing mise, start a fresh session. Verification failures return 1.
  Native failures and interruptions stop the aggregate before themes.
  Completed steps are not rolled back.
- During explicit updates the verified Homebrew repository Cellar takes
  precedence over the prefix Cellar, including on Intel Macs. After replacement, a shell pinned to the old Cellar file needs
  a new session even if that file still exists. A verified replacement can
  be followed during the same `update-system`. If verification fails, check
  the installation and use `update-user` in a fresh shell to retry the user
  steps. Successful updates need no repeat. Normal hooks reconcile resources
  when a change becomes visible. `refresh-mise` cannot rewrite an activation.


### Clean unused mise tool versions

`clean-mise --dry-run` previews unused user-installed versions.
`clean-mise` requests their removal and follows mise's confirmation policy.
These commands run only when requested in interactive Zsh and require mise
2026.12.14 or later. This requirement applies to cleanup. The shell
integration continues to support older mise versions. If you install mise
after startup, start a new Zsh session to load executable verification. An
outdated mise should be updated through its original installation method.

Both commands use native `mise prune --tools` in your current directory,
ignoring `MISE_CD` for the invocation. Mise may read the current project and
other tracked configurations to protect versions they still use. The command
blocks mise's automatic self-update, system dependency installation and
automatic elevation. User-configured uninstall hooks still follow native policy.

A real run can process overdue scheduled removals before asking for
confirmation, including writable system installations from prior operations.
Dry-run removes nothing and may omit some of those scheduled removals from
its preview. It can update native cache and metadata. Cancelling the explicit
prune leaves any removals already completed in place.

Review fixed install paths used by IDEs, scripts and inactive virtual
environments before pruning. You can keep versions selected in mise
configuration or use mise's retention settings. Existing hooks synchronize
shell resources when they observe a change. `refresh-mise` can reconcile
manual pages, Info paths and completions. PATH version selection depends on
mise's activation.

### Retry transient failures

`retry command [arguments...]` runs a command up to 20 times, including the
first attempt, and waits three seconds between failed attempts. It returns
immediately on success. On exhaustion it returns the last command status and
leaves the shell running. Statuses 130 and 143 stop retries immediately, and
a failed wait returns the sleep status. A missing command argument prints
usage and returns status 2.

## tmux terminal types and color

The macOS, Ubuntu user and Synology DSM installers share `common/.tmux.conf`.
Standalone Zsh and Vim and Ubuntu `--system` leave `~/.tmux.conf` untouched.
Use tmux 3.2a or later. Each load resets the default for new panes to
`screen-256color`, then selects `tmux-256color` if `infocmp tmux-256color`
succeeds. macOS also requires a successful `/usr/bin/infocmp tmux-256color`
for system applications. A missing or failed lookup keeps the fallback.
See [navigation, verification and recovery](../README.md#tmux-navigation-and-recovery).

The tmux server uses its host's bindings. The terminal must deliver distinct
sequences for Ctrl+Alt+Arrow (pane) and Ctrl+Shift+Left/Right (window).
SSH and outer tmux sessions can intercept input. Use Ctrl+a twice to send
the inner prefix, then h/j/k/l for panes or p/n for windows.

- On macOS use Option as Meta. The old horizontal shortcuts have switched
  roles. Use Ctrl+Option instead of Ctrl+Shift for vertical pane movement.
  Option+Left/Right moves by word. VoiceOver may consume Control+Option
  before iTerm2. Use the prefix shortcuts and keep accessibility settings.
- GNOME can take Ctrl+Alt+Arrow for workspaces. GNOME Terminal can use
  Ctrl+Shift+Left/Right for command scrolling, with different behavior on
  the alternate screen. Ubuntu and DSM retain Alt+Arrow, Alt+h/j/k/l and
  Shift+Left/Right.
- PuTTY's default arrows may collapse modifiers, including in application
  cursor mode. Use retained keys if distinct or the prefix shortcuts.
  KiTTY's transparency shortcuts can consume Ctrl+Alt+Up/Down even when
  normal arrows are distinct. Use Alt+Up/Down or Alt+k/j on Ubuntu and DSM.
  Leave plain arrows and OS and terminal settings unchanged.

The Oh My Zsh plugin retains `ZSH_TMUX_FIXTERM` for its legacy compatibility
path, including terminals with fewer than 256 colors when no config supplies a
default. With `ZSH_TMUX_CONFIG` set to `~/.tmux.conf`, the plugin's wrapper loads
that file after setting its fallback. Direct tmux startup loads the same file.
The shared config is the final authority for the pane's `TERM` in both cases.

The outer `TERM` describes the client terminal and is independent of the pane's
`TERM`. The existing Ubuntu GNOME Terminal workaround applies only outside tmux.
tmux uses the attached client's terminfo and its own feature detection
for 24-bit color. iTerm2 can be detected by tmux. GNOME Terminal and other VTE
terminals, PuTTY, and other emulators depend on the client version, terminal
profile, and available terminfo. Clients that share a `TERM` can have different
features. An unrecognized RGB capability leaves the client's existing color
handling in effect. [tmux RGB FAQ](https://github.com/tmux/tmux/wiki/FAQ#how-do-i-use-rgb-colour)

If you have confirmed that your terminal profile supports RGB and automatic
detection misses it, use the RGB client flag.
Use `new-session` in place of `attach` when starting a session.

```sh
tmux -T RGB attach
tmux display-message -p '#{client_termfeatures}'
```

Check the feature list from the attached client. Applications may also need
their own True Color setting, such as Vim's `termguicolors`. Leave shared values such as `xterm-256color` to normal detection
when RGB support varies. [tmux manual](https://github.com/tmux/tmux/blob/3.2a/tmux.1)

### Compatibility and rollback

For an application with a different terminfo database, a custom map for the
older TERM, or a nested multiplexer that needs the compatibility type, append
this line to `~/.tmux.conf`.

```tmux
set -g default-terminal screen-256color
```

Run `tmux source-file ~/.tmux.conf` and open a new pane to use the selected
type. Existing processes and shells retain the TERM they started with. Without
a config edit, `tmux set-option -g default-terminal screen-256color` also
selects it for new panes until the next config load or server restart. For full rollback,
[restore the saved bindings and options](../README.md#preview-apply-and-roll-back-tmux)
after loading the previous file.

When starting an interactive SSH connection inside tmux, the local pane's
TERM becomes the remote terminal type if SSH allocates a PTY. A remote host
can lack the local terminfo entry. In that case, use the compatibility type
for that connection if the remote host supports it.

```sh
TERM=screen-256color ssh user@host
```

A remote tmux server still selects its own pane TERM from its config and
local terminfo. The same distinction applies to nested tmux. Color support
depends on the attached client at each layer.

## Zsh keymaps

Zsh first reads an exact match in `$ZDOTDIR/.zkbd/$TERM-<suffix>`. The suffix is
the final component of `DISPLAY` when present, or Zsh's `$VENDOR-$OSTYPE`
otherwise. Zsh's build can determine `OSTYPE`, so check it in the shell that
will load the file. On macOS, a missing match uses the current TERM's terminfo.
To record a profile's keys yourself, run `zkbd` in that terminal or pane and
inspect the resulting bindings with `bindkey`.

The bundled `screen-256color` and `xterm-256color` Darwin maps moved from
`apple-darwin18.0` to `apple-darwin26.0` with the original key values. The
`tmux-256color` maps cover `apple-darwin26.0`, `pc-linux-gnu`, and
`ubuntu-linux-gnu`. They use the application-mode arrow sequences tmux emits.
The Darwin tmux map includes the standard Insert sequence and leaves Menu unset.
The Linux install aliases point `unknown-linux-gnu` to the corresponding Ubuntu
maps. The generic Zsh installer copies these maps and creates the aliases with
the usual installation policy. Default execution retains conflicting user maps.
Previously installed Darwin
maps remain available to shells whose exact suffix matches them.

On macOS, both the standalone and combined installers leave `.zkbd` management
to the user, including with `--force`.
The runtime uses the terminfo fallback when appropriate. GNU Screen, PuTTY, and
other terminals keep their exact-match maps for the TERM they use. Test physical
keys in the relevant terminal profile, since a terminfo lookup only describes
the sequences in that database.

## Shell history

Interactive shells keep 10,000 entries in `$ZSHDATADIR/.zsh_history`, with
timestamps. `share_history` writes each command when it runs and lets other
open shells read it, and `append_history` appends on exit instead of
replacing the file. `inc_append_history` and `inc_append_history_time` are
turned off, because `share_history` already writes each command. Duplicates
are removed from the list and not saved, blanks are reduced, and history
expansion is verified before it runs. With or without hstr, a leading ASCII
space excludes a command from persistent and shared Zsh history. It can
briefly appear locally until the next command. Atuin has separate storage
and filters. Neither store is purged. Use secure prompts for secrets.
Dotfiles no longer sets the
Bash variable `HISTCONTROL`, which Zsh ignores, and keeps a value that you
inherit. The existing history file, Atuin's database and hstr are unchanged.
Non-interactive shells do not read `.zshrc` and keep Zsh's defaults.

## Manual pages and grep colors

After mise initialization and before uv, interactive startup sets
`MANPAGER="vim --not-a-term -M +MANPAGER -"` only if unset and Vim is on
PATH. An empty or custom value is preserved. When man starts Vim, its PATH
can select a different executable after Kervlo activation or a mise project
change. Global and project installs, shims, Homebrew and system Vim follow
the same PATH order. Use trusted directories or set an explicit path. A shim
can fail or an older Vim may lack the options. Later PATH changes neither
set nor clear MANPAGER. Inherited GREP_COLOR and GREP_COLORS are preserved.

## Startup directory check

The installer warns if the current `ZDOTDIR` points away from the managed
layout. The default managed `.zshenv` selects `~/.zsh`. To verify the startup
directory and RCS state, run these commands in the Zsh session you actually use:

```zsh
print -r -- "${ZDOTDIR-$HOME}"
print -r -- "$options[rcs]"
```

Startup diagnosis is now manual. In macOS default mode, an existing
`~/.zshenv` symlink is preserved with a warning. Force rejects it before any
writes. Review effective startup paths if you use custom startup files.

On Apple Silicon, check the native and Rosetta shells separately when both
are in use. In each interactive shell, run `/usr/bin/uname -m`,
`print -r -- "$HOMEBREW_PREFIX"`, and `command -v brew`.

## Personal package commands

Use one owner per personal CLI. Homebrew can supply macOS apps, libraries,
system tools and mise. Use mise for chosen runtimes, uv and Bun binaries and
explicit long-lived Node CLIs. Keep npm with Node for npm projects. Respect the
project lockfile. Use uv for Python projects, environments and personal Python
tools, and Bun for its projects and global CLIs. Keep pip for existing workflows.
All six managers are optional. Coexisting versions may still have consumers.

After setup or a partial deployment, restore missing modules with the installer,
open a **new** shell and inspect the effective lookup and configuration.

```zsh
whence -va brew mise uv uvx bun npm pip python3 node
show-package-status
update-tools --help
```

Status reads local metadata without taking the lock, running managers, loading
project code or evaluating the Brewfile. It reports shell resolution, paths,
provider and version evidence, file presence, uv receipts, Bun direct dependencies,
package links, conflicts and a known npm global tree. A present settings file
does not prove that a manager uses every setting. Missing, empty and unknown
are distinct. Incomplete or changing metadata can leave only part of a row
known. Python with `tomllib` (normally 3.11+) handles TOML. Trusted Python or jq
can read JSON. Known template settings need no TOML parser. Manager diagnostics
such as `uv tool dir --bin`, `uv tool list`, `bun pm bin -g`, `npm prefix -g`
and `python3 -m pip config debug` can initialize state or display private values.
Run them deliberately and redact their output before sharing.

For each verified CLI, compare the active command with same-file aliases,
shadowed commands, dangling links and entries missing from PATH. A shell alias
can take precedence even when the package link is intact. A current mise Node
installation can identify a standard npm link without implying an npm version.
Automatic probes skip commands passing through node_modules, including
custom global bins and linked packages whose final targets are in projects.
A shared `BUN_INSTALL` prefix alone does not identify every command as a
package. Dedicated global bins, including `BUN_INSTALL_BIN`, and intermediate
package directories are checked by identity, even on case-insensitive volumes.
Manual shell lookup keeps its normal order. A directory alias or trailing slash
counts as the same bin. A separate link to one executable does not put the
original bin on PATH. Check the named link when a report says it is dangling.

Status considers both npm_config_userconfig and NPM_CONFIG_USERCONFIG.
Conflicting values give an unknown path because npm can depend on environment
order. No npmrc contents are read.

The normal uv tool store is `~/.local/share/uv/tools`. Check `UV_TOOL_DIR` and
`XDG_DATA_HOME`. Executable destination precedence is `UV_TOOL_BIN_DIR`,
`XDG_BIN_HOME`, the sibling `bin` of `XDG_DATA_HOME`, then `~/.local/bin`.
A standalone uv or uvx, Kervlo or a personal script in that last directory can
make it unsafe to upgrade tools there. **Before the first tool install on a new
host** you can choose a dedicated bin in `~/.zshenv.local` and consistently use
it for all tool operations, including outside Zsh.

```zsh
export UV_TOOL_BIN_DIR="$HOME/.local/share/uv/bin"
(( ${path[(Ie)$UV_TOOL_BIN_DIR]} )) || path+=("$UV_TOOL_BIN_DIR")
```

Keep Bun package links separate from both uv and the runtime in `~/.bun/bin`.
Review `BUN_INSTALL`, `BUN_INSTALL_GLOBAL_DIR`, `BUN_INSTALL_BIN`,
`BUN_INSTALL_CACHE_DIR`, and `install.globalDir`, `install.globalBinDir` and
`install.cache.dir` in the active bunfig. Dotfiles adds no global path overrides,
npmrc, prefix or registry settings. It leaves existing environments and links
where they are. An older managed startup file can remain after a normal install.
Review its diff and the backup plan before choosing force.

Bun completion is optional. The first direct completion generates a definition
from verified Bun once per session. Later requests verify it again before dynamic
queries. Autosuggestions skip this work. User mappings and bunx keep their own
grammar. A changed executable, invalid generator or partial installation can
leave generic completion until you start a new shell.

| Invocation | Effect |
| --- | --- |
| `update-tools` | Check both first, then run eligible uv and Bun in order. |
| `update-tools uv` | Only `uv tool upgrade --all --no-python-downloads`. |
| `update-tools bun` | Only `bun update --global --no-env-file`. |

These explicit updates can use the network, build packages, run permitted
scripts and change the global Bun dependency graph and lockfile. They leave
registry, proxy and authentication policy to the manager. Neither `update-user`
nor `update-system` calls them. They perform no project, runtime, pip or npm
upgrades. Both commands accept `--help`. Usage errors return 2. A valid report
returns 0 and a failed report returns 1. Updates return 0 for success, verified
empty stores and aggregate absences, 1 for a targeted absence, refusal or failed
postcheck, and preserve native failures and signal status. Check each step for
`OK`, `SKIP`, `EMPTY`, `FAIL` or `NOT RUN`.

Updates require the verified account HOME and a verified standalone installation
(`~/.local/bin/uv` or `~/.bun/bin/bun`), standard Homebrew link or current direct
mise installation. Shims, shell overrides, stale snapshots, unverifiable paths,
project folders, redirected stores, missing parsers and mixed bins can block
updates. Keep storage, settings and caches in protected directories under HOME.
Each manager runs from / with a system PATH. The supervisor retains the
original directory for provider checks. A targeted absence is FAIL, an
aggregate absence is SKIP. Two verified empty stores can share an empty bin.
Otherwise, keep stores, bins and caches separate across all selected managers.
Checks compare directory identities and ancestors. Under the same existing
parent, avoid relying on case alone to distinguish paths yet to be created.

A uv receipt needs structured requirements naming the tool. The isolated
reader accepts numeric release comparisons (including comma-separated
constraints) and simple quoted numeric comparisons for Python version markers.
It checks syntax even for inactive markers and applies the same checks to
optional constraints and overrides, which can name unrelated dependencies.
Supported Python requests include simple numeric versions such as 3.13,
cpython@3.13, pypy@3.10 and standard python or pypy executable names with an
optional version and absolute directory. Unsupported expressions leave
the receipt unverified and block an upgrade. Only the verified XDG data sibling
form of ../bin is accepted. Use an absolute uv cache path because a leading
~/ in uv.toml can be relative to the working directory. With no-cache enabled,
uv can choose temporary storage even with UV_CACHE_DIR set. Status reports an
unknown cache and updates stop before invoking uv.

Bun can expand ~/ in its configuration. Python and jq reject duplicate JSON
keys, including escaped equivalents. Leave devDependencies, optionalDependencies
and peerDependencies absent or empty objects in the global manifest.
Each installed package must match the
dependency name or the explicit npm alias target. Simple tags and numeric
ranges are supported for aliases. Dependency hard links must match a protected
Bun cache inode at the same relative path. Unsupported archive cache names,
unverifiable matches and extra links block updates.

All forms share `~/.local/state/dotfiles/update-tools.lock`. Check for a running
operation before inspecting an abandoned lock, its owner and contents. Leave
foreign or replaced locks alone.

For a mixed bin, keep using and inspecting your existing commands. Compare
each original receipt's `install-path` or Bun package bin declaration with the
real link and owner. Never switch directories just for an upgrade. Plan any
migration separately, preserve private files and inspect interpreter references
before pruning runtimes. After a failure inspect both completed and failed steps,
restore only affected managed settings from verified backups, keep modified
initial files and repair only identified packages with their manager. Restoring
configuration does not undo upgrades. There is no automatic rollback. Package
scripts and concurrent external commands can change files outside these checks.

## Developer tools and autosuggestions

Interactive Zsh activates `mise` when it finds the executable on `PATH`, for
example from Homebrew, MacPorts, an OS package, Cargo or the official
installer in `~/.local/bin`, or when `DOTFILES_MISE_BIN` names it. mise updates
the tool versions and environment for the current project as you change
directories. To keep the existing `PATH` order, the shell defaults
`MISE_ACTIVATE_SHIMS` to `false` and lets mise add the active tool directories
directly. Set `MISE_ACTIVATE_SHIMS=true` in your startup environment if you use
mise shims. [mise integration](#mise-integration) describes the selection and
the manual, Info and completion directories that dotfiles adds.

mise activates after the base paths, Kervlo and Homebrew, so its tool
directories come first for the current project. Dotfiles does not add Kervlo
again after mise and leaves `MISE_ACTIVATE_AGGRESSIVE` unchanged.

Zsh sets `VIRTUALENV_PYTHON` and `VIRTUALENVWRAPPER_PYTHON` to the `python3`
on `PATH` only when they are unset, using a single lookup, and leaves them
unset when Python is missing. A value that is set, including an empty one,
stays unchanged, so virtualenvwrapper applies its own handling of an empty
`VIRTUALENVWRAPPER_PYTHON`, such as its own Python lookup. This runs during
startup, after mise has selected the initial tools, when mise is absent or its
activation selects them itself, as mise 2025.3 and later do. With an older
mise, or one that was activated before `.zshrc`, and either variable unset, it
runs once at the first prompt instead. virtualenvwrapper loads in the same
step, so in that case it is not available in `zsh -ic` commands unless both
variables are set beforehand. Changing projects does not select Python or load
virtualenvwrapper again. virtualenvwrapper is sourced inside a
function, so its hooks must use `typeset -g` for variables they want to keep
global. Values inherited from a parent shell count as set. Unset them before
starting a shell to select again. `WORKON_HOME` stays at `~/.virtualenvs`.
Zsh exports the default `PIP_CONFIG_FILE` only if unset, the regular
`~/.config/pip/pip.conf` is readable and no alternate XDG path applies.
Explicit values, including empty and `/dev/null`, survive. Virtualenv protection
depends on the effective pip settings.

Explicit or empty `GOPATH` and any `GOBIN` stay unchanged. Dotfiles does not
create Go directories. Rust continues to use your `~/.cargo/env`.

Zsh enables completions for `uv` and `uvx` independently when each executable
is on `PATH`, with or without mise, at the same point as the Python selection.
It reuses completions already registered by Zsh or a package manager. On
macOS, you can optionally install both tools with Homebrew.

```zsh
brew install mise uv
```

The managed zsh-autosuggestions plugin tries history first and falls back
to shell completion. Suggestions are enabled for input up to 80 characters
and retain the existing `fg=8` style.

## mise integration

Interactive Zsh loads `~/.zsh/runtime/integrations/mise.zsh` when mise is active,
`DOTFILES_MISE_BIN` is set, or mise is on `PATH`. It runs after the
completion system, Oh My Zsh, the key settings and the options, and before the
optional CLI tools, autosuggestions and syntax highlighting. Without mise,
nothing of it is loaded and no hook, variable, cache, command or process is
added. A missing module leaves mise inactive and prints a diagnostic.
Non-interactive shells never activate mise, and Synology DSM behaves as before
unless you install mise there.

Dotfiles selects the executable from `DOTFILES_MISE_BIN`, an absolute path to
the executable or to a link to it, or else the `mise` found on `PATH`, and
runs `mise activate zsh` with it, as before. An invalid or untrusted
`DOTFILES_MISE_BIN` prints an error and leaves mise inactive instead of falling
back to another executable.

An activation that ran before `.zshrc`, or that you run by hand later, takes
precedence over `DOTFILES_MISE_BIN` and `PATH` and is never repeated. mise
names the executable of an activation only in the activation code: the
`mise` function that it defines runs `command EXECUTABLE`. Dotfiles reads that
absolute path with Zsh's own word splitting, without interpreting the rest of
the activation, and runs its queries and the completion for mise with that
executable, so they match the activation even when another mise comes first
on `PATH`. When `DOTFILES_MISE_BIN` is set, it must name the same file.
Executables are compared as files, so two links to one executable match, and
a copy that reports the same version does not; dotfiles never asks for a
version. When the function names no single absolute executable, the
executable is not trusted, or `DOTFILES_MISE_BIN` names another file, mise
keeps working, dotfiles adds no manual pages, Info files or completions,
prints one diagnostic and reports the shell as degraded. Dotfiles still
places its hooks around mise's, so it notices when the `mise` function
changes, but while no executable is verified it runs no mise query, JSON
parser or completion generation, starts no process at a prompt and keeps no
resource from an earlier executable; its own entries and completions are
removed, and yours and mise's stay. A new activation selects and checks the
executable again at the next prompt, and only one that passes reconciles the
resources, once. A failed check keeps the restricted state without another
diagnostic. The same restricted state follows when an executable that was
already selected fails its identity check during reconciliation or first
completion use, or fails the trust check immediately before a supplemental
command. Dotfiles records the failed check and stops that request immediately
without rechecking the executable or running a query, parser or generator.
It clears the executable selection and the last successful discovery record
and releases its own resources, including the completion for mise. With mise
still active, `show-mise-status` reports `degraded`, an unknown executable and
unavailable discovery (`disabled` when all three features are off). Your
own completions still take precedence, and a function shared with another
command stays. Unchanged prompts check nothing until `refresh-mise` or a new
activation verifies the executable again. Changing only `DOTFILES_MISE_BIN`
requires `refresh-mise`. It selects from the activation, checks the current
setting and its links, and recovers when they agree. `--force` also requires
these checks. Neither activates mise again.

Dotfiles runs only executables that untrusted users cannot change or redirect:
mise and the JSON parser below. Trusted are root and you, and for group write
also the root group and your groups, as in a Homebrew prefix. The path must be
absolute, and the system must resolve it to an executable regular file, so a
file used as a directory, as in `mise/` or `mise/../mise`, fails. Dotfiles
then follows it one name at a time, as the system does, through every link,
relative or absolute, to a file or a directory, such as Homebrew's `bin/mise`
to `../Cellar/mise/VERSION/bin/mise` or a Linux alternatives link. Every
directory on the way and the file must belong to a trusted user and must not
be writable by another group or by everyone, except a root-owned sticky
directory such as `/tmp`. Every link must belong to a trusted user. The file
must be an executable regular file. A broken link, a link cycle and more than
40 links fail. Reading a link needs Zsh's `zsh/stat` module, which standard
Zsh builds include and `compinit` already loads. Dotfiles then runs the file
that it checked, with links resolved, under the selected name, because mise
decides by that name whether it acts as a shim. `mise activate zsh` therefore
still writes the selected path, such as `/opt/homebrew/bin/mise`, into the
activation, which keeps working when a package manager moves that link to a
new version. Each run checks again, but a check describes one moment and does
not rule out a later change or a race.

mise keeps tool installation, version selection, `PATH`, trust, project
environments, shims and its own resources, such as the man pages and
completions of packslip tools. Dotfiles adds the standard resource
directories of the tools that are currently active and installed:

| Resource | Directories in each installation and nested prefix |
| --- | --- |
| Manual pages | `share/man`, `man` |
| GNU Info | `share/info`, `info` |
| Zsh completion | `share/zsh/site-functions`, `share/zsh/vendor-completions`, `completions` |

It asks `mise --dry-run ls --current --installed --json` once for the active
installations and uses the result for all three resources. It parses the JSON
with a trusted `jq` or, failing that, a trusted `python3` from the standard
user, Homebrew or system directories on `PATH` (`~/.local/bin`,
`$HOMEBREW_PREFIX/bin`, `/usr/bin` and the others listed in `.zshenv`), never
from another directory. The file that a parser's links lead to must not be
mise, as it is for a mise shim, and unless root owns it, it must stay inside
the prefix of that standard directory, such as Homebrew's Cellar for
`/opt/homebrew/bin/jq` or `~/.local/share/uv` for `~/.local/bin/python3`. A
link into a project or another tree is skipped, and the next candidate is
tried.

It uses the exact installation paths that mise reports, also for custom data
directories and linked installations, and orders them by actual `PATH`
precedence. An installation counts when an entry on `PATH` lies inside it,
which confirms that the native environment uses it, or when every command of
its `bin` directory that the shell finds is a mise shim, a link to the
selected mise, which runs the active version, as when only the shims are on
`PATH` or they come first. Otherwise, for example after a configuration
change before mise updates `PATH`, or when another installation's command
comes first, its resources are not used and `show-mise-status` reports it.
System versions, missing installations and inactive or uninstalled versions
are skipped. Besides each installation path, the nested prefixes are its
`usr` directory and the parent of every active `bin` directory on `PATH`
inside it, such as `.deno` for `.deno/bin`. Directories are deduplicated,
must stay inside the installation, and are never searched recursively. Other
layouts are not supported. Without a trusted parser, the active tools are not
discovered and the shell works as before.

### Manual and Info paths

The directories are added after the existing explicit entries of `MANPATH` and
`INFOPATH`, before a trailing empty element. A trailing empty element stands
for the default search, so system manuals and Info files still follow. Without
one, the directories go at the end and no default search is added. Leading and
interior empty elements, the order of user, Kervlo, Homebrew and native mise
entries, and an unset or empty value keep their meaning; an unset value becomes
the directories followed by an empty element while they are present. A
directory that is already present is neither added nor removed. Dotfiles does
not interpret the search algorithm of `man` or `info`, does not run
`install-info`, and changes nothing in an installation, so a package without
an Info `dir` index is found only by file name, for example
`info --file=NAME`. Existing entries keep their precedence, so a manual of the
same name elsewhere can still come first.

The exported `__DOTFILES_MISE_MANPATH` and `__DOTFILES_MISE_INFOPATH` record
the entries that dotfiles added and the exact value afterwards. Before mise
updates the environment at a prompt or directory change, and when a child
shell starts, dotfiles removes exactly those entries, but only while the
variable still has the recorded value. mise then restores and composes its own
values without seeing them, and dotfiles adds the current entries afterwards.
If you or another program change the variable in between, the entries stay and
dotfiles no longer manages them in that shell. An invalid record is ignored.

### Completions

Dotfiles never replaces an existing completion mapping or function, whether
it comes from Zsh, a package manager, mise or you.

- **mise:** without an existing completion, dotfiles registers `_mise`, which
  runs `mise --dry-run completion zsh` on first use. Only when the command succeeds and
  its output starts with exactly `#compdef mise` and parses does it run like
  an autoloaded completion file, and it must then replace the bootstrap with
  the real `_mise` function. Aliases are off while the output is parsed, for
  the check and for the definition that runs alike, so your aliases cannot
  change it, and your aliases and options stay as they were. Output with only
  the header, a script that does nothing or defines the bootstrap again, and
  one that removes `_mise` count as failures. A completion that finds no
  candidates or returns a nonzero status is no failure. Other output never
  runs. These checks cover the format and the definition, not what the
  script does when it runs.
  Nothing is written to disk and `--install` is not used. A failure removes
  the mapping that dotfiles made until `refresh-mise --force` or a new shell,
  and `show-mise-status` reports it. The completion and a failure belong to the
  executable file, identified by its device, inode, size, modification time
  and change time after the trust check. When it becomes another file, as
  after mise was activated with another executable or a package manager
  replaced the file at the same path, or when its metadata changed, the next
  reconciliation or `refresh-mise` registers `_mise` again as `--force`
  does. Another symbolic or hard link to the same unchanged file changes
  nothing. The first use checks the file again and records the result for
  the file that actually ran, so a file replaced between registration and the
  first Tab is not run again after a failure, and not registered again after
  a success. A file that cannot be verified does not run and is no failed
  generation: the shell becomes restricted as described in
  [Limitations and recovery](#limitations-and-recovery), while a verified
  file whose generation fails keeps the discovery and its package
  resources. Unchanged prompts
  check nothing. The identity describes one moment: a change within the same
  second that keeps the size, or a reused inode, can go unnoticed, and it is
  no protection against a race. Use `refresh-mise --force` or a new shell
  then.
- **Packages:** a file is registered on its own, with `autoload` by absolute
  path and `compdef`, when its directory passes the same `compaudit` checks as
  `compinit`, the file is a readable regular file inside the installation that
  not everyone can write, its first line is `#compdef` followed only by plain
  command names, and each command runs an executable of that installation.
  Pattern, key binding and service declarations are skipped, and so is a
  directory with `#autoload` helper files. Earlier installations on `PATH`
  come first. A command that runs through a mise shim gets no package
  completion, and the completion directories of such an installation are not
  read, while its manual and Info directories are still added.
  An existing mapping to a defined or autoloaded function takes precedence.
  If an eligible package command is mapped to a missing function, dotfiles
  leaves the mapping in place and reports the command and function under
  `skipped`. The integration is `degraded` while completions are enabled.
  Fix or remove the mapping, then run `refresh-mise` to reconcile it.

`fpath`, `compinit` and the completion dump stay unchanged. When the active
version changes, a feature is turned off, the executable changes or mise
registers the command itself, dotfiles removes what it still owns, so the new
version's file loads next time. The function and the mapping are owned
separately, for `_mise` as for package completions. A function is
dotfiles' while it is still the one that dotfiles defined or autoloaded from
the recorded file; dotfiles unloads it unless another mapping uses it, such as
after `compdef _mise my-mise`, also when you mapped the command to something
else. A mapping is dotfiles' when its own `compdef` succeeded and the
command still uses the function; dotfiles removes it while that function is
still its own or gone, so a mapping to a function that you replaced stays. A
mapping that you change, or register again after dotfiles released its own,
is yours. A registration that is identical to the one dotfiles made cannot be
told apart. `refresh-mise --force` registers again only what dotfiles still
owns and applies the same checks. Without `compdef`, for example after
`compinit` failed, dotfiles registers nothing new and reports it while
completions are on, but it still releases what it owns and no longer wants,
such as after a failed query in another environment or with completions
turned off: it removes the mapping's `_comps` entry as `compdef -d` does and
unloads an unused function. Without `_comps` it cannot check a mapping and
removes nothing. Without `compdef`, `refresh-mise --force` cannot register
anything again, so it works like `refresh-mise`: the completion for mise of
the same executable and the package completions of the current or kept
discovery stay, while those of another executable, another environment,
turned-off completions or an unverified executable go. It returns 1, and
`show-mise-status` shows that nothing was registered again. A `_mise` that another
command still uses stays and is replaced at the first reconciliation with
`compdef`. Once `compdef` is back, `refresh-mise --force` registers again as
usual. While completions are off or no executable is verified,
`_mise` generates nothing, also for another command that still uses it.

mise registers the completions of packslip tools itself, in its own hook.
Dotfiles adds package completions after there is evidence that mise applied
an environment and had an opportunity to register its completions. A
correctly placed hook alone only shows where an update can occur. Where that
order cannot be confirmed, dotfiles adds no package completion and
`show-mise-status` reports it, while the completion for mise still works.

The completions that mise registers and those that dotfiles adds are
independent:

- `DOTFILES_MISE_COMPLETIONS` turns off only what dotfiles adds: `_mise` for
  mise itself, when nothing else completes mise, and the package completions
  from the standard directories. It does not affect mise's own packslip
  completions, completions that you, Zsh or a package manager registered, or
  the `uv` and `uvx` support, which stays independent of mise.
- mise 2026.12.7, the release validated here, has no setting that turns shell
  completions off: it reports a `[completions]` table as an unknown field and
  `mise settings get completions` as an unknown setting. Its only completion
  setting, `packslip.compinit` (default `true`), lets the activation run
  `compinit -i` when `compdef` is not defined yet. Dotfiles runs `compinit`
  before mise activates, so the setting changes nothing here, and dotfiles does
  not read it.
- Dotfiles does not read mise configuration files. Should a later mise
  release add a setting that turns completions off, dotfiles would not honor
  it for its own additions; this is not verified, and mise's own
  registrations would still come first. Use `DOTFILES_MISE_COMPLETIONS` then.

Completions generated by other tools are not supported.

### Settings

Set these before startup, for example in `~/.zshenv.local`. For the three
feature settings, `false`, `0`, `no` and `off` turn the feature off and any
other value, or no value, leaves it on. A change takes effect at the next
prompt. They control only what dotfiles adds, not mise, Kervlo or Homebrew.
`refresh-mise` checks a changed `DOTFILES_MISE_BIN`.

| Variable | Default | Controls |
| --- | --- | --- |
| `DOTFILES_MISE_BIN` | unset | The mise executable to use |
| `DOTFILES_MISE_MANPATH` | on | Manual directories |
| `DOTFILES_MISE_INFOPATH` | on | Info directories |
| `DOTFILES_MISE_COMPLETIONS` | on | The completions that dotfiles adds for mise and its packages |

With all three features off, dotfiles does not query the active tools.

### Updates and commands

Dotfiles places one hook immediately before and one immediately after each
mise prompt and directory hook, `_mise_hook_precmd` and `_mise_hook_chpwd` in
mise 2026.1 and later and `_mise_hook` in earlier releases. The before hook
restores the manual and Info paths that dotfiles supplemented. The after
hook reconciles those paths and the completions with the active tools.

Reactivating mise can move its hooks even when the executable stays the
same. When an observer detects the change, it moves only the dotfiles hooks
around each unique, defined native callback. Zsh can already be dispatching
the old order, so the first event can temporarily leave paths or completions
out of sync. The same deferral applies when only the other event needs
repair. Both events call the same observer without identifying themselves,
and a callback removed from the live array can still be running from
Zsh's copy. The new order applies to the next dispatch. Resource changes
follow the native environment when mise reevaluates it. For example, mise
may skip the first prompt update after a directory change. Dotfiles leaves
native invocations and skips to mise.

Dotfiles queries the active tools again only when `PATH`, `MISE_ENV` or a setting changes, when an
installation, a resource directory or a completion file in use disappears, or
when the directory changes after a failed query, while an installation runs
through mise shims, or while mise's shims directory is on `PATH`, also next to
installations that run from `PATH`. A shim can start another tool in any
directory, so with the shims directory on `PATH` each directory change costs
one query even when the tools stay the same. Without it, a directory change
that leaves `PATH` unchanged queries nothing. The shims directory is the one that mise derives from
`MISE_SHIMS_DIR`, `MISE_DATA_DIR` or `XDG_DATA_HOME` (by default
`~/.local/share/mise/shims`), or its system shims directory from
`MISE_SYSTEM_DATA_DIR` (by default `/usr/local/share/mise/shims`). A directory
change followed by a prompt queries once, and an unchanged prompt starts no
supplemental process. Not detected are a tool reinstalled in the same directory and a
configuration change that leaves `PATH` and, for installations that run
through shims, the directory unchanged; run `refresh-mise` or start a new
shell. Changes that mise makes outside its hooks, such as after installing a
missing tool, are reconciled at the next prompt. After `mise deactivate`, the
next prompt removes the package resources, while the completion for mise
stays. Reactivating before that prompt leaves the observers available for
automatic repair. If cleanup has already removed them, reactivate mise and
run `refresh-mise` once to restore the integration.

| Command | Effect |
| --- | --- |
| `refresh-mise` | Repair the dotfiles hook placement where possible, query the active tools again and update the paths and completions |
| `refresh-mise --force` | Also register the completions that dotfiles owns again, including the one for mise |
| `show-mise-status` | Inspect live hook arrays and function definitions and report the last resource reconciliation, using only shell state |

Both commands derive the state from the same facts of the shell:

| State | Meaning |
| --- | --- |
| `active` | mise is active and every enabled feature works. Until the first prompt of a shell whose activation did not select the initial tools, `show-mise-status` shows `active (initial discovery pending)` |
| `degraded` | mise is active with a limitation such as an unverified executable, an incomplete hook boundary or unavailable parser while a feature is on, an installation that could not be verified or that the shell does not run, or a completion that could not be added |
| `failed` | Activation failed, no trusted executable exists for a new activation, or the last query of the active tools failed, also when the verified installations were kept |
| `inactive` | mise was deactivated |

The update boundary is `verified` when both `precmd` and `chpwd` have a
unique, defined native callback bracketed by defined dotfiles hooks, `partial`
when only one does, and `unavailable` when neither does. An incomplete
boundary reports each event as `verified`, `missing`, `duplicate` or
`misplaced`. A callback without a function definition counts as missing.
`show-mise-status` distinguishes missing definitions from absent registrations.
Start a new Zsh session to restore a removed dotfiles hook function.
Multiple supported registrations, including a mixture of legacy and modern
callbacks, count as duplicates. Dotfiles preserves those native registrations.
A duplicate outside the checked positions can go unnoticed until a full
inspection, such as `show-mise-status` or `refresh-mise`. If there is no usable
prompt hook at startup, dotfiles reconciles resources with the environment
already present instead of waiting for a prompt callback it cannot receive.

When an incomplete boundary leaves native completion precedence unconfirmed,
dotfiles waits for a changed mise environment record at an observer that can
only run after the native callback. An ambiguous event that still contains an
after observer can prevent this confirmation. `refresh-mise` can restore
placement. When that restores reliable observation, dotfiles uses the
environment record at recovery as its reference. A later native update that
changes the record can enable package completions. A skipped hook or a
successful hook with an identical record leaves them pending. The `--force`
option still registers owned completions again where possible and follows the
same evidence requirement. A fresh interactive session also restores the
normal activation path. Existing native and user completions keep precedence.

A requested package completion that could not be added is one that
`compaudit` rejects with its directory, a file that everyone can write, that
cannot be read or that leads out of its installation, an unsupported
declaration or a directory with helper files, a function name that is already
taken while nothing else completes the command, or a failed `autoload` or
`compdef`, and a completion directory that cannot be listed. A directory
that lists no file with a completion name offers nothing, so it is neither
audited nor a limitation, whatever its permissions; only the names are read
for that. `show-mise-status` lists them under `skipped`, and each refresh checks
again, so a fixed problem clears at the next reconciliation or
`refresh-mise`. Settings that you turn off, tools without resources,
valid completions that you, Zsh, a package manager or mise already provide, other
file names, and commands that run through shims or outside the installation
are no limitation. With all three features off, a missing parser or hook
boundary is no limitation either, while an unverified executable still is.

The completion for mise follows the current mapping of `mise`, which
`show-mise-status` shows as `mise completion`:

| Value | Meaning |
| --- | --- |
| `dotfiles` | `mise` uses the `_mise` that dotfiles registered |
| `existing (FUNCTION)` | `mise` uses another function that the shell defines or autoloads, or a `_mise` that dotfiles does not own; no limitation |
| `invalid (FUNCTION)` | `mise` is mapped to a function that the shell neither defines nor autoloads; dotfiles leaves the mapping alone, and while completions are on this is a limitation |
| `failed` | A generation failed and nothing else completes `mise`; a limitation |
| `blocked` | Completions are on, but a `_mise` that dotfiles does not own exists and nothing completes `mise` with it; dotfiles keeps it, and this is a limitation |
| `unmapped` | Completions are on and the `_mise` of dotfiles is still valid, but nothing maps `mise`, as after you removed a mapping of yours; a limitation until the next reconciliation or `refresh-mise` maps it again without generating anything |
| `none` | Nothing completes `mise`, for example with completions off |

`show-mise-status` checks only that the mapped name is a defined or autoloaded
function; it neither loads nor runs it. A function that dotfiles owns does not
make your mapping its own: after
`compdef _other mise` the value is `existing (_other)`. The function and the
mapping are separate facts: when you remove your mapping again, dotfiles maps
its own `_mise` at the next reconciliation or `refresh-mise`, but only after
a successful `compdef` does it count the mapping as its own, and a failed
generation is never mapped again this way. A failed generation
stays recorded while your mapping serves `mise`, so the same file is not run
again when you remove the mapping; another file or `refresh-mise --force`
tries again. A missing `compdef` while completions are on, a `blocked`
completion for mise and an unverified executable are read from the shell
itself, so they count already while the initial discovery is pending, which
never hides a failure or limitation.
`refresh-mise` prints the state and returns 0 when it is `active`, 1 otherwise
with the reasons, and 2 for invalid arguments. It selects the executable again
from the activation and checks `DOTFILES_MISE_BIN`. It never installs or
updates anything or switches native PATH versions, and leaves mise
settings, caches, trust and the checks above unchanged. `show-mise-status` prints
the state, the executable and where it came from, the activation, the active
installations with their `PATH` rank and whether mise shims run them, the
entries and completions that dotfiles added, the settings, the last refresh,
limitations, ownership events and skipped files. It reads in-memory data and
leaves the filesystem, hooks and resource state untouched. The two commands
are defined only when no command, alias or function
already uses the name.

Supplemental mise commands run with `MISE_OFFLINE=true`,
`MISE_AUTO_INSTALL=false` and `MISE_YES=false`, stdin from `/dev/null` and
their output captured, so mise neither auto-installs, downloads, prompts nor
trusts a project for them. A leading root `--dry-run` protects only the two
supplemental calls from scheduled removals. Offline mode alone cannot do
this. The calls can still read receipts, update metadata or caches, and
perform internal migrations. In 2026.12.7 native cache pruning can precede
the dry-run check. Version 2026.12.14 skips that pruning.

Activation support is independent of these queries. The root option was
absent in 2024.11.31 and declared in 2024.11.32. Its presence alone does
not establish usable output. If either query fails, manual pages, Info
files or completions may be missing. Dotfiles never retries without the
flag. Check `show-mise-status`, update mise through its original manager if
necessary and start a fresh shell.

Native activation and hooks can process removals on 2026.8.15 through
2026.9.0. Use 2026.9.1 or later for the native exclusion. Pressing Tab can
still run native commands such as `mise ls -i` or `mise tasks --usage`
that process overdue removals. Generating the script safely does not
change the commands it runs. These protections do not cover direct use
or real maintenance.

A query run by a verified executable can fail, for example in a directory
whose mise configuration is untrusted. Dotfiles then prints one diagnostic
per shell. If `PATH`,
`MISE_ENV`, the settings and, where the directory counts as described above,
the directory are as at the last successful query, and the executable passes
the trust check and has the identity of the file that ran that query, the
installations that it verified and that still exist stay, with the resource
directories and completion files that still exist. If the query fails with a
different executable identity or environment, dotfiles removes the manual
and Info entries and package completions that it added. Your own entries and
mise's registrations stay, and the completion for mise follows its own rule
above. An executable verification failure clears the discovery record and
releases all dotfiles-owned resources as described above. A failed query
keeps the record of the last successful one. Deactivation or turning all
features off clears it. The same failure is not queried again at later prompts. A
change of `PATH`, `MISE_ENV`, a setting or the directory, or `refresh-mise`,
queries again, and `refresh-mise --force` also registers the kept completions
again. The state is `failed` until a query succeeds, and `show-mise-status` shows
how many installations were kept.

### Limitations and recovery

| Situation | Behavior |
| --- | --- |
| mise 2025.3 or later | Activation selects the initial tools, so Python, `uv` and the optional CLI tools see them during startup |
| mise 2024.12 or earlier | The first prompt selects the tools, and dotfiles adds the resources then |
| Missing or ambiguous native hooks | `show-mise-status` reports the affected event. Correct the external registration and run `refresh-mise` if the observers were removed |
| Native `hook-env` fails with no output | Its Zsh wrapper can return success from an empty `eval`. Dotfiles uses observable shell state to reconcile resources and cannot reliably diagnose failures hidden by the wrapper |
| mise activated before `.zshrc` | Dotfiles keeps the activation and uses the executable that its `mise` function runs. `DOTFILES_MISE_BIN`, when set, must name the same file. A `mise` function that names no single absolute executable leaves the supplemental features off |
| Order of native completions unknown | No package completions; the completion for mise still works |
| No trusted `jq` or `python3` in a standard directory, or a mise without the JSON listing | No discovery. Activation and the completion for mise still work |
| A mise executable that untrusted users can change or redirect | Not used, and mise is not activated by dotfiles |
| Links without `zsh/stat` | A path through a link cannot be checked, so it is not used |
| Shims | Manual and Info directories are added when every command of a tool that the shell finds is a mise shim. A directory change queries mise once while such a tool or mise's shims directory is on `PATH`, also when other tools run from `PATH`; with shims in another directory and no tool that runs through them yet, run `refresh-mise`. Such commands get no package completion |
| Zsh before 5.4 | No package completions, because ownership needs `functions_source` |
| The executable of an activation fails its check | Hooks still observe the activation; nothing runs and no earlier resource is kept until a new activation passes the check at a prompt, or `refresh-mise` accepts a corrected `DOTFILES_MISE_BIN` |
| mise replaced at the same path | The next reconciliation or `refresh-mise` sees another identity, keeps no stale resources after a failed query and registers `_mise` again. A change within the same second that keeps the size can go unnoticed; use `refresh-mise --force` or a new shell |

To check the state, run `show-mise-status`. To remove the additions from one shell,
set the three feature settings to `false` and press Enter.

## Midnight Commander

Interactive Zsh defines an `mc` function when an `mc` executable is on `PATH`
and you have not defined an `mc` alias or function yourself. Each call finds
the executable on `PATH` again and sources the wrapper installed with it, so
leaving MC changes the shell's directory. The wrapper file can have mode 0644.

| Selected `mc` | Wrapper |
| --- | --- |
| `~/.local/kervlo/active/bin/mc` | The path printed by `~/.local/kervlo/active/bin/kervlo-mc-wrapper-path` |
| Homebrew | `libexec/mc/mc-wrapper.sh` in the same `opt/midnight-commander` prefix, under `HOMEBREW_PREFIX`, `/opt/homebrew` or `/usr/local` |
| `/usr/bin/mc` on Ubuntu | `/usr/lib/mc/mc-wrapper.sh` or `/usr/share/mc/bin/mc-wrapper.sh` |
| Anything else, including Synology DSM, Raspbian and other Linux distributions | None. `mc` runs directly |

The Kervlo helper must succeed and print one absolute path to a readable file.
If the active profile's `mc` changes while the helper runs, `mc` runs
directly. When a wrapper cannot be confirmed, the function runs the selected
executable directly, which keeps working but does not change the directory.
With a wrapper, it passes `-a`, plus `-x` and `TERM=screen` in
`screen-256color` terminals, followed by your arguments. Your arguments are
passed unchanged in both cases, including empty arguments, spaces and glob
characters. It returns the wrapper's status. A failed wrapper is not retried, and a wrapper that calls
`mc` by name runs the executable directly. Profile switches during a call are
detected only where they are visible. The function does not lock Kervlo.
After installing MC for the first time, open a new interactive shell to get
the function.

Close MC and run `update-themes mc` or `update-themes` to prepare the official
Catppuccin ANSI skin. Both commands select it for an absent `skin` entry or
`skin=default` in a safe native ini. Custom skins and exported `MC_SKIN` retain
their priority. Use `export MC_SKIN=default` to keep the native default across
refreshes. The skin file is usually `~/.local/share/mc/skins/dotfiles-catppuccin.ini`.
[Native MC settings, fallback and recovery](../docs/themes.md#midnight-commander-skin)

## Optional CLI tools

Interactive Zsh gives Ctrl-R to Atuin when its history widget is available,
then falls back to fzf's history widget, the existing hstr binding where
installed, or Zsh's history search. Set `ATUIN_NOBIND=1` before startup to
leave Ctrl-R with the fallback.

| Shortcut | Function |
| --- | --- |
| Ctrl-R | History search |
| Ctrl-T | fzf file search |
| Ctrl-X followed by d | fzf directory search and navigation |
| Alt-C | Existing fzf directory search and navigation |

Press Ctrl-X, release Ctrl, then press lowercase `d`. Use this sequence if
Option-C types `ç` in iTerm2. It works with the current Option key setting.
The shell adds it to available Emacs and Vi maps when the sequence, its
prefix and longer sequences leave room for it. It takes the place of
compinit's stock `_list_expansions` binding when the key was free before
completion initialization. If `FZF_ALT_C_COMMAND` is
explicitly empty, the directory shortcuts stay disabled. The terminal and
any intermediate multiplexer must pass the sequence through to Zsh.

The fzf integration requires a binary with `fzf --zsh`. Older standalone
fzf versions can still be run directly, and the shell keeps its regular
completion and history search when generated initialization fails. When available,
`fd` or `fdfind` supplies hidden-aware search that excludes `.git` and keeps
normal ignore rules. `bat` or `batcat` previews up to 300 lines of regular
files in Ctrl-T. Explicit fzf search commands and preview options take
precedence, including a global options file. Without fd or bat, fzf uses its
own search and any user-configured preview. An fd search command falls back
to `find` if fd is missing or exits with an error. [fzf documentation](https://github.com/junegunn/fzf#setting-up-shell-integration)

`zoxide` adds `z` and `zi` when both names are free. `z` and directory
tracking work on their own, while `zi` and interactive completion need a
compatible fzf (zoxide currently requires fzf 0.51 or later). eza provides
`ell`, `ela`, `elt` and `elta`. bat provides `bcat` and `bplain`. Existing
commands and aliases take precedence over these shortcuts. The aliases and
preview use the listing, paging and line-range options of current eza and
bat versions. A zoxide initialization failure leaves regular directory
navigation available. [zoxide documentation](https://github.com/ajeetdsouza/zoxide#installation)

These integrations work the same way for tools from mise, Homebrew, OS
packages, Kervlo or anywhere else on `PATH`. They start once during startup,
after mise has selected the initial tools when its activation does so.
Changing projects creates or removes no alias, widget, key binding or hook. If
a project no longer provides eza or bat, its shortcuts report that the command
is missing, while `ls`, `cat` and the fzf commands keep working. Start a new
shell after a tool appears, changes or disappears.

### Atuin and bat settings

Installers preserve existing configurations by default and back up differing
configurations when applying `--force`. The installer selects the Atuin
configuration path using the installed release family. If the path cannot be
determined, set `ATUIN_CONFIG_DIR` to an absolute directory. The root installation
guide covers path precedence, environment overrides, and restoration using the
backup manifest. After a valid `update-themes atuin` refresh, an eligible
managed config selects Mocha automatically. Existing assets can also be
verified during install. [Root installation guide](../README.md) ·
[Theme activation and recovery](../docs/themes.md#atuin-theme-selection)

```sh
./install-zsh-config.sh --force --dry-run
./install-zsh-config.sh --force
```

Replacing the Atuin configuration may change its database location, credential
paths, and sync policy. Use `--dry-run` to confirm that any custom destination
points to the config file you intend to replace.

The supplied Atuin config uses local history with sync, update checks, the
daemon, output capture and AI threads disabled. Enter returns the selected
command to Zsh for review. The supplied configuration was checked on Atuin
18.26.0. Older releases can ignore newer keys, and shell integration needs
a working generated search widget. The filters cover common credential
patterns in new Atuin records. Existing records and Zsh history keep their
own state, and other credential formats can still be recorded.

The shared Git config selects Delta, less, or cat at invocation time. Its
interactive staging filter uses Delta's color-only mode when available and
otherwise passes the patch through cat. Install optional packages separately
using the package manager for your system.

## iTerm2 profiles

Use `apply-iterm2-colors --setup` once to prepare the isolated official SDK
with uv and an installed Python. The command can then inspect or apply Mocha
to eligible saved profiles. [Setup, API permissions and manual import](../docs/themes.md#iterm2-saved-profiles)

`itp` switches the profile of the iTerm2 session running your interactive
macOS Zsh shell. By default it requests the profile's saved Rows and Columns
after applying the profile. Set the default grid under
**Settings → Profiles → Window → Settings for New Windows → Columns / Rows**.
To allow resize requests, enable **A session may cause the window to resize**
under **Settings → Profiles → Terminal** for the profiles you use.

Use the official iTerm2 `it2` on `PATH`, with API access and support for
`profile list --json`, `session list --json`, and explicit `--session` on
profile apply and variable lookup. The bundled CLI in iTerm2 3.7.9 provides
these commands. `jq` on `PATH` (available through Homebrew) decodes the
CLI's JSON. Grid lookup uses macOS `defaults` and `plutil`.

```zsh
itp
itp next
itp prev
itp Default
itp Development
itp "Large Screen"
itp current
itp list
itp resize
itp next --no-resize
itp Development --no-resize
itp --help
```

`itp` and `itp next` cycle forward in the order returned by `it2 profile list`.
`itp prev` cycles backward. Both wrap at the ends. If the current profile is
absent, they start at the first and last entries, respectively. A name selects
an exact match. `itp current` prints the current name, `itp list` prints the
available names, and `itp resize` requests the current profile's grid size.
`--no-resize` switches profiles without looking up the grid size or requesting
a resize. Zsh tab completion offers commands, options, and live profile names.

After installing or updating the dotfiles, open a new interactive Zsh shell.
For tmux, reload the installed configuration from an attached client.

```zsh
tmux source-file ~/.tmux.conf
```

On macOS, tmux 3.2a quietly skips `allow-passthrough`. Version 3.3 and
later enable it. This also lets other terminal programs in visible panes pass
sequences through tmux. `itp` matches the TTY of the client displaying its
pane to an iTerm2 session and checks the pane's effective passthrough setting
before requesting a resize. Keep that client attached and the pane visible
until the command returns.

SSH sessions, nested tmux, iTerm2 tmux control mode (`tmux -CC`), non-iTerm2
terminals, and windows displayed by multiple tmux clients are unsupported.
The CLI's profile output omits the grid settings, so `itp` reads the standard
iTerm2 preferences domain and matches the profile by GUID. Dynamic Profiles
and custom preference locations may require `--no-resize` if the grid is
unavailable there.

Full screen, split panes, display size limits, and iTerm2 settings can affect
the resulting size. A successful resize request means the sequence was sent
to the controlling terminal. The actual grid size can differ.

## Verification

Run `./tests/run.sh --native --verbose` from the root checkout. The Zsh
regressions use an isolated home with controlled Antidote, CLI, and Homebrew
fixtures. Kervlo, MC, mise, Homebrew and `path_helper` fixtures are mocks, so
they do not replace native acceptance on each platform, including Intel and
Rosetta Homebrew layouts and real manual lookup. When mise, `man` and tmux are
available, a separate acceptance test also runs the real mise with linked
fixture tools, real `man` and GNU `info` lookups and real Tab completion in a
private tmux server. Hosted CI installs them. Native tmux tests use a
separate socket and server.

### Automatic CLI colors

Interactive `bat`, `batcat`, `bcat`, `bplain` and the managed fzf preview
can select the installed built-in Mocha theme at invocation time. An existing
user alias, function or preview keeps precedence. Git uses the optional
pager helper from the common installation, including Git-only shells.
Color capability checks run on demand and keep the selected executable's
original invocation when compatibility or user priority is unclear.
[Theme preparation, personal settings and opt-out](../docs/themes.md)
