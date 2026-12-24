# Catppuccin colors

Dotfiles uses Catppuccin Mocha and Mauve where the application has an accent.
Install the updated configuration with the usual Dotfiles installer. Preview
with `--dry-run --verbose` and review any differing files before using
`--force`. Theme preparation and capability checks happen after installation.
The [software inventory](software.md) lists optional tools and compatibility.

## Helper and cache locations

The installer places the private helpers in `~/.local/libexec/dotfiles/`.
`theme_assets.py`, `pager_colors.py` and `pager-colors.sh` are shared by
the applicable Git and Zsh scopes. The macOS Zsh scope also installs
`iterm2_apply_colors.py`. The integrations invoke them through Python or
`/bin/sh` using their installed paths.

Prepared Dotfiles themes and regenerable capability evidence have independent
roots. MC and Atuin use their own native theme directories.

```text
~/.local/share/
├── dotfiles/themes/
│   ├── vivid/ls-colors
│   ├── delta/catppuccin-mocha.gitconfig
│   └── iterm2/catppuccin-mocha.itermcolors
└── mc/skins/dotfiles-catppuccin.ini

~/.cache/dotfiles/capabilities/
├── delta-pager.json
├── delta-filter.json
├── bat.json
└── batcat.json
```

Export `XDG_DATA_HOME` and `XDG_CACHE_HOME` from the parent environment shared
by Zsh, Git and preview processes to use protected absolute custom paths.
Unset, empty or relative values use `$HOME/.local/share` and `$HOME/.cache`,
respectively. An unsafe absolute path causes the applicable refresh to report
a failure or the reader to use its existing fallback. A verified HOME alias
is supported. `ZSHDATADIR` continues to hold Zsh history, completions and
plugin data.

Explicit refresh and eligible iTerm2 apply prepare their respective data files.
The first eligible pager, filter or bat invocation records capability evidence.
Clearing only `dotfiles/capabilities/` prompts new eligible checks and preserves
prepared themes and native selections. Clearing uv's own cache separately may
require `apply-iterm2-colors --setup`.

For an earlier trial installation, install the updated Dotfiles normally, open
a fresh Zsh, run `update-themes` and verify the new paths and theme selection.
Earlier `$XDG_CACHE_HOME/dotfiles/themes/` files stay where they are. Review and
remove those copies manually if desired. Readers use the new data path and the
usual application fallback if preparation fails.

## Prepare and refresh

Install optional applications independently with your platform's package manager
or the official installation method. For vivid, Homebrew offers
`brew install vivid` and mise users can use `mise use -g aqua:sharkdp/vivid@latest`
if their platform has that backend. Use `vivid themes` to confirm that the
installed release includes `catppuccin-mocha`. Dotfiles uses actual installations
on PATH and skips mise shims during theme resolution. If a tool is only
reachable through a shim, use a shell where mise has put its installed
executable on PATH or select an existing direct installation.

| Command | Effect |
| --- | --- |
| `refresh-ls-colors` | Generate both vivid color depths locally, without network access |
| `update-themes` | Refresh applicable iTerm2, Atuin, delta and MC assets independently, then refresh LS_COLORS once |
| `update-themes iterm2` | Refresh the validated preset when iTerm2 is installed in an Applications directory or running locally on macOS |
| `update-themes atuin` | Prepare the managed TOML and select it in an eligible Atuin configuration |
| `update-themes delta` | Prepare the validated Mocha feature for use with supported delta |
| `update-themes mc` | Prepare the native Catppuccin skin and activate it in eligible MC settings |

The commands run in interactive Dotfiles Zsh. Standalone updates report updated,
unchanged, skipped or failed targets. A failed refresh returns a nonzero status
even when a previous copy still works. `update-user` refreshes themes after the
Zsh plugin, Vim and global mise steps and before local cleanup. `update-system` reaches the same
step through `update-user`. Optional failures are reported on stderr and
cleanup continues. Interruptions and failures in required work retain their
failure status.

Explicit refresh checks the target first, then searches the current PATH
for a direct `python3` for that target. Atuin requires 3.11+ for TOML.
iTerm2, delta, MC and LS_COLORS require 3.9+. Missing files, shims and
links to mise are skipped, including other installations named `mise-*` or `mise.*`. Only a confirmed older Python permits trying
another interpreter after a probe. Exhaustion skips that target. Probe
errors, signals and helper failures do not trigger a retry. A completed batch
reports exactly five outcomes, for example
`update-themes: 1 updated, 3 unchanged, 1 skipped, 0 failed.`
A changed asset or managed selection counts as one update. Keeping a
user choice or deferring MC activation does not add another outcome.
Both LS_COLORS modes count together. A partial write followed by an error
counts once as failed. Successful skips are separate from unchanged assets.
Any failure returns 1 after the remaining targets run. An interruption
returns immediately without a summary. Single-target calls retain their
own output and exit status.

A compatible older runtime may remain first after an upgrade. To use a
new interpreter, run `update-themes` when it is active. No automatic
reactivation, cache rebuild on a later prompt, SDK repair or profile
reapplication follows. If the SDK loses its interpreter, run
`apply-iterm2-colors --setup` explicitly.

Explicit network refresh performs a full HTTPS GET from the corresponding
official Catppuccin repo. Dotfiles checks the file format and accepted settings,
compares the resulting consumer file and replaces it only when it differs.
Each app is updated independently. Upstream can change the files over time.
Validation checks that they are usable theme data. File contents are neither
pinned nor independently authenticated beyond verified HTTPS. If an update
fails, keep using the prior file or the application's fallback and retry after
resolving the reported error. No cache history is required. See the respective
upstream licenses for [iTerm2](https://github.com/catppuccin/iterm/blob/main/LICENSE),
[Atuin](https://github.com/catppuccin/atuin/blob/main/LICENSE) and
[delta](https://github.com/catppuccin/delta/blob/main/LICENSE).

## Shell, completion, Vim and tmux

- **LS_COLORS.** Start a new interactive Zsh after preparing the cache. Dotfiles
  selects the vivid cache only when an installed vivid is available on the final
  PATH. Direct-color terminfo and verified local iTerm2 sessions use the 24-bit
  entry. Other terminfo entries with at least 256 colors use the 8-bit entry.
  Ordinary tmux panes and SSH sessions with 256-color terminfo use the 8-bit
  entry, even if an inherited variable declares truecolor. Limited or unknown
  terminals keep the existing behavior. With no viable vivid cache, the
  Antidote-managed trapd00r bundle supplies its existing 256-color fallback.
  Removing vivid leaves the cache available for reuse after reinstallation.
  Reading uses the same path and ownership checks as maintenance. A verified
  HOME alias is supported. Links below HOME or along an external cache path,
  unprotected directories and unsafe cache files leave the fallback in use.
  When a cache is eligible, Zsh probes `sysopen` on `/dev/null` using builtins.
  With `nonblock` support, it opens the cache with `nofollow,nonblock,cloexec`.
  Zsh 5.8.1 lacks `nonblock` upstream. If the basic probe succeeds, the reader
  checks the cache with `zstat -L` and verifies its identity against the open
  descriptor before reading. Both paths retain descriptor validation and the
  post-read file and directory checks, with no new processes or dependencies.
  On the compatibility path, a pre-existing FIFO is rejected, but a process
  with the same user ID or administrator access can still make startup block
  by replacing the verified file with a FIFO between the check and open.
- **Overrides.** Set `LS_COLORS` in `~/.zshenv.local`, or set
  `DOTFILES_LS_COLORS_MODE=preserve` there to keep the inherited value even when
  it is empty or unset. An inherited, explicitly empty `LS_COLORS` also opts
  out. An ordinary inherited nonempty value is reevaluated by the new shell.
  A local assignment identical to the inherited value cannot be distinguished
  from leaving it alone. Use preserve mode in that case. Ordinary Zsh
  completion reads the same final value as GNU ls and eza. eza's own
  `EZA_COLORS`/`EXA_COLORS` and BSD ls's `LSCOLORS` remain independent.
- **Zsh highlighting and fzf.** On verified truecolor, the installed
  highlighting and autosuggestion plugins use Mocha defaults. User style
  values supplied before startup keep precedence. Embedded fzf Zsh integration
  must load successfully. An explicitly set `FZF_DEFAULT_OPTS` or
  `FZF_DEFAULT_OPTS_FILE`, including an empty value, keeps its existing
  precedence. Existing previews and bindings use the same integration.
- **Vim.** Dein installs and updates `catppuccin/vim` using the existing plugin
  policy. Use the existing `dotvim_auto_install_plugins` opt-out and
  `:DotVimInstall` when managing plugin retrieval explicitly. Restart Vim after
  installation. Vim defaults to `termguicolors` with affirmative RGB evidence
  from Vim, direct-color terminfo or known local iTerm2 or VTE sessions.
  Ordinary 256-color TERM values alone are insufficient. In tmux, the
  current pane and session must match and every attached client must report
  RGB. Mixed clients, detached sessions, linked windows, nested terminals,
  and unverified SSH paths use the compatible fallback. The decision is made
  at startup. In `~/.vimrc.local`, use `set termguicolors` or
  `set notermguicolors` to override it. A local colorscheme or airline theme
  takes precedence. A GUI or usable RGB terminal can select Mocha when
  available. The established Vim and airline themes cover missing or broken
  Mocha files and limited terminals.
- **tmux.** Reload the managed configuration in your tmux server or start a new
  server. Existing decorations use Mocha values. tmux translates style colors
  for each client's advertised capabilities. The existing terminal overrides,
  passthrough, keyboard mappings and pane terminal remain in place.

## iTerm2 saved profiles

From interactive Zsh on macOS, run `apply-iterm2-colors --setup` with optional
uv 0.14 or later and a compatible installed Python 3.9 or later on PATH. uv
reads the PEP 723 dependencies from the installed script, isolates the SDK
and its dependencies in its script cache, and uses the selected Python
without downloading another interpreter. Setup verifies the SDK import and
can be repeated. It does not contact iTerm2 or fetch a preset.

For profile operations, start iTerm2, turn on **Enable Python API** under
**Settings → General → Magic**, and approve the connection if iTerm2 asks.
Review permissions there if access was denied. [iTerm2 API security](https://iterm2.com/python-api-auth.html)

```sh
apply-iterm2-colors --help
apply-iterm2-colors --setup
apply-iterm2-colors --list
apply-iterm2-colors --profile "Default" --dry-run
apply-iterm2-colors --profile "Local" --profile "Remote"
apply-iterm2-colors --guid "YOUR-PROFILE-GUID"
apply-iterm2-colors --all --dry-run
```

Selectors are exact. Use a GUID if names are ambiguous. `--all` explicitly
selects all eligible ordinary saved profiles. Dynamic Profiles, split
light/dark profiles, session overrides and profiles whose eligibility cannot
be established are excluded. A selected parent or default profile can change
what Dynamic Profiles inherit. The command reports known relationships and
calls out uncertainty.

Selection and revalidation accept a Boolean or exact integer `0` or `1`
from the iTerm2 API for the Light/Dark setting. `False` or `0` passes this
check. `True` or `1` identifies a split profile. Missing or other values
leave the setting unverified and the profile excluded.

List, dry-run and apply locate the prepared interpreter offline and execute
it directly with Python environment variables, user site packages and bytecode
writes disabled. The macOS lookup guard allows uv's cache lock bookkeeping.
It blocks network access and writes to SDK packages or the script environment.
List and dry-run inspect profiles and local preset data without changing them.
Run `--setup` again if uv's cache was cleaned, its location changed, the base
Python was removed or replaced, the script requirements changed, or the SDK
can no longer import. During explicit setup, an import failure after an
otherwise successful sync can trigger one reinstall in the script
environment. If setup still fails, check uv, the available Python and your
package source or use manual preset import.

Profile commands use the SDK's `Connection.run_until_complete(..., retry=False)`
to run the WebSocket receive loop while processing RPC replies. A 180-second
wall timer covers authentication, connection and profile work. Python can
interrupt an ordinary blocking authentication wait, though native code that
defers signal handling can delay the timer. Each profile request retains its
eight-second timeout. [iTerm2 SDK connection runner](https://iterm2.com/python-api/connection.html)

Actual apply validates every target first and reuses the verified local
preset if it is available. It writes differing supported colors and reads
them back. If a write or verification fails, it attempts to restore only
the touched colors. The overall deadline or HUP, INT or TERM also allows
recovery to finish before the SDK closes the connection. Recovery can extend
past the overall deadline, with the same timeout on each recovery request.
Concurrent changes can limit recovery. Check the affected
profiles when recovery reports a failure. You can export a previous preset
from the profile's Colors settings and reapply it if needed.

For manual setup, import the prepared
`~/.local/share/dotfiles/themes/iterm2/catppuccin-mocha.itermcolors` by default
or the official Mocha file in **Settings → Profiles → Colors → Color Presets**,
then select it for the intended profile or mode. Theme refresh only prepares
the preset. The existing `itp` command still switches session profiles.
[Official Mocha preset](https://github.com/catppuccin/iterm) ·
[iTerm2 profile colors](https://iterm2.com/documentation-preferences-profiles-colors.html)

## Atuin theme selection

Run `update-themes atuin` with Atuin 18.18 or later and Python 3.11 or later.
Atuin 18.18–18.23 uses its legacy theme directory. The modern search order
applies from 18.24 onward, including future major versions. Maintenance
validates the same schema for each version and prints the path it prepares.

| Release family | Theme lookup |
| --- | --- |
| 18.18–18.23 | `ATUIN_THEME_DIR`, `ATUIN_CONFIG_DIR/themes` or the XDG Atuin themes directory |
| 18.24 and later | `ATUIN_HOME/themes` when set, existing `~/.atuin/themes`, `ATUIN_THEME_DIR`, existing legacy config or XDG themes directory, then `~/.atuin/themes` |

Atuin finds its config file separately from the theme directory. A successful
refresh selects `dotfiles-catppuccin-mocha-mauve` in the exact Dotfiles base
template. It saves a verified copy under `~/.dotfiles-backup/` before
replacement and leaves an already selected config untouched. Custom
configs, including explicit selections of `default` or `(none)`, and any
exported `ATUIN_THEME__NAME` are preserved. Read the asset and activation
messages separately. An activation error can leave a valid new asset ready
for the next attempt.

For a custom config, choose the name under Atuin's `[theme]` table or use
`ATUIN_THEME__NAME` where the release gives it precedence. Current Atuin
prefers the environment. Releases 18.18.0, 18.23.0 and 18.24.0 prefer an
explicit file value. If a previously selected asset is removed, refresh it
or restore the prior exact config using the run's `manifest.txt`. When an
edited asset blocks refresh, preserve it in a separate location before
refreshing again, or select another theme in your own config. Existing
legacy paths, data, and authentication remain in place.
[Installer config path and force rules](../README.md#file-policy)
[Atuin theming](https://docs.atuin.sh/main/guide/theming/)

## Automatic delta and bat colors

**delta.** Run `update-themes delta` to prepare the asset. The shared Git
config uses it on supported invocations of its pager and interactive diff
filter. Dotfiles checks the actual first delta binary on PATH, its built-in
Mocha syntax theme, and the validated Mocha color options. With an unsupported
executable, a missing or unsafe cache, or a user theme, the selected delta
keeps its original command line. Git still uses less or cat when delta is
absent. Automatic pager colors work even without Zsh when the optional planner
tools are available. The launcher preserves the full validated style values,
including `line-number`, `map-styles` and `blame-palette`, as separate
arguments. Direct delta and a user-selected Git pager keep their own behavior.

The interactive filter applies a subset of colors only if the synthetic
diff preserves text and line endings after removing ANSI controls. An
effective setting such as line numbers can make the baseline filter add text.
For that combination the original `--color-only` invocation remains in use.
Dotfiles keeps the caller's line-number setting and delta's native
end-of-stream behavior.
Git system, personal, repository, worktree and included theme settings take
precedence. Ambiguous Git config environment, `git -c`, `DELTA_FEATURES`
and `BAT_THEME` variants keep the original invocation.
[delta configuration](https://dandavison.github.io/delta/configuration.html)

**bat and batcat.** Interactive Zsh commands, `bcat`, `bplain` and the
Dotfiles fzf file preview can use built-in Mocha. The helper verifies the
actual binary and checks for user theme, config and command-line options.
The binary's diagnostic can establish its build-time system config path,
including a custom prefix. Dotfiles rereads the known system and user config
paths when deciding whether to apply Mocha. A diagnostic that omits the path
or prints only existing file contents leaves native rendering in use. Dotfiles
retries unresolved paths on the first eligible invocation after five minutes,
or sooner when the executable identity changes. A known path is checked on
each eligible call.
Custom bat theme assets and ambiguous options keep bat's own rendering.
Other tools, explicit `command bat`, absolute-path calls, user functions
and user fzf previews use their original execution path. Bat has no theme
download or update target. The Zsh shortcuts expand to the command chosen at
startup, so later aliases or function definitions for that name retain their
normal precedence.
[bat configuration](https://github.com/sharkdp/bat#configuration-file)

Both integrations check capabilities at the first eligible invocation.
They reuse bounded local evidence for supported and unsupported behavior.
Executable identity or asset changes invalidate that evidence. The original
program still receives the input once when evidence is unavailable.
The optional planner uses Python 3.9+ and system Perl at `/usr/bin/perl`.
It reads no command input. The supervisor allows 16 seconds for the complete
plan and collects at most 8 KiB of protocol data. On timeout or excess output,
it stops the planner's process group. Missing tools, startup errors and invalid
results use the original shell invocation. The transient record uses a safe
absolute `TMPDIR` when available and otherwise uses `/tmp`. SIGHUP, SIGINT
and SIGTERM that interrupt the launcher, supervisor or planner cancel the
launch and clean up the planner group and its record. Cleanup triggered by
the supervisor's deadline or output limit still uses the original invocation.
Once the pager or viewer starts, it runs once and retains its
own exit status, including for executable shell scripts without a shebang.

## Personal settings and opt-out

The shared Git config reads `~/.gitconfig.local` after its defaults. When
missing, the installer creates a comment-only template. Default and forced
runs preserve the existing personal file. Review an existing file before
installing this change, since its contents become active. Use
`git config --file ~/.gitconfig.local` to edit the personal file with Git.
The native meaning of `git config --global` stays the same.

Preview installation with `--dry-run --verbose`. If a managed file differs,
review it before using `--force` and check the backup it creates. Move
intentional personal Git overrides to `~/.gitconfig.local` before replacing a
modified managed file. Set an explicit bat or Atuin selection in your
user-owned `~/.zshenv.local`.

```zsh
export BAT_THEME="TwoDark"
export ATUIN_THEME__NAME="dotfiles-catppuccin-mocha-mauve"
```

The two automatic integrations default to `auto` when unset. To disable the
Dotfiles theme while retaining the chosen application behavior, add these
to your local file or export them from the parent process of Git or Zsh.

```zsh
export DOTFILES_DELTA_THEME_MODE=off
export DOTFILES_BAT_THEME_MODE=off
```

Unknown values also leave application behavior unchanged. To resume automatic
selection, unset the corresponding variable or use `auto`.

## Midnight Commander skin

Exit MC and run `update-themes mc` or `update-themes`. Dotfiles asks the
installed MC to report its paths in an isolated diagnostic environment,
accounting for exported XDG paths, `MC_PROFILE_ROOT` and the older `MC_HOME`
override. It validates the
official ANSI skin and writes the single managed `dotfiles-catppuccin.ini` to
the native skin directory, usually `~/.local/share/mc/skins/`. MC uses your
terminal's ANSI palette and
can display the skin with other palettes as well. Dotfiles reports preparation
and activation separately and preserves edited or conflicting files.

Both refresh forms select the skin when the safe native `[Midnight-Commander]`
settings have no `skin` entry or use `skin=default`. They leave the ini as is
when it already selects `dotfiles-catppuccin`, selects another skin, or has an
explicitly empty `skin=`. Any exported `MC_SKIN`, including `default` or an empty
value, takes precedence over automatic selection.
MC still gives `-S` or `--skin` priority over `MC_SKIN` and the native ini.

Activation changes only the selected entry in the user's native `ini`, normally
`~/.config/mc/ini`. It verifies a backup of an existing file under
`~/.dotfiles-backup/` before replacement. For a missing ini, automatic selection
requires verifiable defaults. For recognized MC 4.8.24–4.8.33 builds, Dotfiles
checks `mc.ini` in the two reported system directories in MC's search order.
It copies a protected effective file, or creates a minimal ini when both
verify as absent. An unverified system path defers selection. The system files
remain available to MC. Other releases can still refresh the skin and activate
it in an existing eligible ini.

MC can save its settings on exit. If a running instance is detected, close it
and retry. On Linux, automatic selection is deferred when the executable name
exceeds the 15-byte limit for exact process-name checks. If process detection
is unavailable or native paths or settings are ambiguous, select
`dotfiles-catppuccin` in MC's **Options → Appearance**, or
use `mc -S dotfiles-catppuccin` for an individual run after skin preparation.
Choose `default` in that menu to return to the native skin. A later refresh can
select Catppuccin again. To retain the native default across refreshes, set
`export MC_SKIN=default` in your shell. Use `manifest.txt` in the verified backup
to restore a prior ini. Process checks and identity
revalidation narrow the window for concurrent changes. MC can still start or
save settings after the final check. The directory-changing Zsh wrapper uses
the same native invocation and arguments as before.
[Official Catppuccin skin](https://github.com/catppuccin/mc) ·
[MC manual](https://source.midnight-commander.org/man/mc.html)

## Manual terminal themes

- In GNOME Terminal, choose a profile and set the Mocha palette in that profile's
  Colors settings using the Catppuccin palette reference.
  [GNOME Terminal colors](https://help.gnome.org/users/gnome-terminal/stable/app-colors.html)
  · [Catppuccin palette](https://catppuccin.com/palette/)
