# macOS Zsh installation

The macOS installer keeps differing Zsh files by default. Review the file-level
output when upgrading. The `--force` option backs up differing regular files
before replacing them.

Interactive login and non-login shells initialize Homebrew for their running
architecture. The standard prefix for that architecture takes priority, followed
by the other prefix if its executable can provide the shell environment. The
initializer runs once per shell. Non-interactive startup keeps the inherited
Homebrew environment.

## tmux terminal types and color

The macOS and Ubuntu installers use `common/.tmux.conf`. It sets `TERM` for
new panes to `tmux-256color` on tmux 3.2 and later when `infocmp` can find its
terminfo entry. On macOS, `/usr/bin/infocmp` must also find it so that software
using the system database can read it. Older tmux, a missing lookup command,
or a failed lookup leaves `screen-256color` in use. Synology and Cygwin use
their platform configs with `screen-256color`.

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
detection misses it, use the client flag available in tmux 3.2 and later.
Use `new-session` in place of `attach` when starting a session.

```sh
tmux -T RGB attach
tmux display-message -p '#{client_termfeatures}'
```

Check the feature list from the attached client. Applications may also need
their own True Color setting, such as Vim's `termguicolors`. On older tmux that
supports `Tc`, an optional `terminal-overrides` entry with `Tc` is appropriate
when the exact outer `TERM` uniquely identifies an RGB-capable profile for
that server. Leave shared values such as `xterm-256color` to normal detection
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
selects it for new panes until the next config load or server restart. You can
restore the previous config from your installer backup and reload it to roll
back the full change.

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
the existing `--dry-run`, `--skip-existing`, and `--backup` options. Use
`--skip-existing` to retain conflicting user maps. Previously installed Darwin
maps remain available to shells whose exact suffix matches them.

The macOS installer uses `--macos`, which leaves `.zkbd` management to the
user and uses the terminfo fallback when appropriate. GNU Screen, PuTTY, and
other terminals keep their exact-match maps for the TERM they use. Test physical
keys in the relevant terminal profile, since a terminfo lookup only describes
the sequences in that database.

## Startup directory check

On macOS the installer uses a time-limited, read-only Zsh startup probe when
the host sandbox supports it. The probe uses Zsh from `PATH`, falling back to
`/bin/zsh`, and evaluates early startup with system profile and interactive
files omitted. `--dry-run` reports the current result and the expected result
after installation. The prediction uses the managed `.zshenv` default if that
file will be installed, or the current startup result if it will be preserved.
User hooks and full login or interactive startup can affect the final result.

A different startup directory, disabled startup files, or an unavailable probe
leaves the installed files in `~/.zsh` and reports how to check the affected
shell. Run `print -r -- "${ZDOTDIR-$HOME}"` there and reconcile its startup
files with the installed paths. A symlinked `~/.zshenv` is preserved in the
macOS skip-existing mode. Incompatible destination types, missing sources,
lock failures and file I/O errors stop the installation with an error.

On Apple Silicon, check the native and Rosetta shells separately when both
are in use. In each interactive shell, run `/usr/bin/uname -m`,
`print -r -- "$HOMEBREW_PREFIX"`, and `command -v brew`.

## Developer tools and autosuggestions

Interactive Zsh activates `mise` when it finds the executable on `PATH`,
including Homebrew and `~/.local/bin` installations. mise updates the tool
versions and environment for the current project as you change directories.
To keep the existing `PATH` order, the shell defaults `MISE_ACTIVATE_SHIMS` to
`false` and lets mise add the active tool directories directly. Set
`MISE_ACTIVATE_SHIMS=true` in your startup environment if you use mise shims.

At the first prompt, Zsh enables completions for `uv` and `uvx` independently
when each executable is on `PATH`, including tools made available by mise at
startup. It reuses completions already registered by Zsh or a package manager.
On macOS, you can optionally install both tools with Homebrew.

```zsh
brew install mise uv
```

Where Antigen loads zsh-autosuggestions, it tries history first and falls back
to shell completion. Suggestions are enabled for input up to 80 characters
and retain the existing `fg=8` style.

## Optional CLI tools

Interactive Zsh gives Ctrl-R to Atuin when its history widget is available,
then falls back to fzf's history widget, the existing hstr binding where
installed, or Zsh's history search. Set `ATUIN_NOBIND=1` before startup to
leave Ctrl-R with the fallback. Ctrl-T and Alt-C remain fzf's file and
directory bindings. The shell keeps its arrow keys and completion, including
fzf's existing completion trigger.

The fzf integration requires a binary with `fzf --zsh`. When available,
`fd` or `fdfind` supplies hidden-aware search that excludes `.git` and keeps
normal ignore rules. `bat` or `batcat` previews up to 300 lines of regular
files in Ctrl-T. Explicit fzf search commands and preview options take
precedence, including a global options file. Without fd or bat, fzf uses its
own search and any user-configured preview. An inherited fd search command
falls back to `find` if fd is no longer on `PATH`. [fzf documentation](https://github.com/junegunn/fzf#setting-up-shell-integration)

`zoxide` adds `z` and `zi` when both names are free. `z` and directory
tracking work on their own, while `zi` and interactive completion need a
compatible fzf (zoxide currently requires fzf 0.51 or later). eza provides
`ell`, `ela`, `elt` and `elta`. bat provides `bcat` and `bplain`. Existing
commands and aliases take precedence over these shortcuts. [zoxide documentation](https://github.com/ajeetdsouza/zoxide#installation)

The Zsh installer copies missing Atuin and bat settings into
`${XDG_CONFIG_HOME:-$HOME/.config}`. It preserves existing app configs, even
when updating managed shell files with backups. Atuin also honors the newer
`~/.atuin/config.toml` location. For setups that use `ATUIN_HOME`,
`ATUIN_CONFIG_DIR`, `BAT_CONFIG_PATH` or `BAT_CONFIG_DIR`, apply the relevant
settings from `common/.config` to the custom config if desired. [Atuin configuration](https://docs.atuin.sh/latest/configuration/config/) · [bat configuration](https://github.com/sharkdp/bat#configuration-file)

The supplied Atuin config uses local history with sync, update checks, the
daemon, output capture and AI threads disabled. Enter returns the selected
command to Zsh for review. The privacy filters apply to Atuin's own history
and cover common credential patterns. Existing Zsh history retains its own
settings and Atuin starts recording from normal shell use without importing
previous commands.

The shared Git config selects Delta, less, or cat at invocation time. Its
interactive staging filter uses Delta's color-only mode when available and
otherwise passes the patch through cat. Install optional packages separately
using the package manager for your system.

## iTerm2 profiles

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

The macOS tmux configuration enables `allow-passthrough on` on versions that
support it. This also lets other terminal programs in visible panes pass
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

Run `python3 -B tests/verify_installers.py` from the checkout for the isolated
installer tests. Set `DOTFILES_TEST_HOMEBREW_ZSH` to test a specific Homebrew
Zsh executable. `DOTFILES_REQUIRE_PROBE=1` and `DOTFILES_REQUIRE_TMUX=1` make
the corresponding tests fail when the local sandbox blocks them.
