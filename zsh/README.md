# macOS Zsh installation

The macOS installer keeps differing Zsh files by default. Review the file-level
output when upgrading. The `--force` option backs up differing regular files
before replacing them.

Interactive login and non-login shells initialize Homebrew for their running
architecture. The standard prefix for that architecture takes priority, followed
by the other prefix if its executable can provide the shell environment. The
initializer runs once per shell. Non-interactive startup keeps the inherited
Homebrew environment. The Linux and Synology install modes keep their existing
keymap files and aliases.

macOS Zsh first looks for the user's existing map in `.zkbd`, then uses the
current `$TERM`'s terminfo when there is no matching map. If a terminal profile
uses custom escape sequences, run `zkbd` in that terminal and keep its generated
map. Check the actual bindings with `bindkey` in each terminal profile and in
tmux. A keymap test for a `TERM` value exercises its terminfo capabilities.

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
