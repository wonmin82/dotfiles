# Catppuccin colors

Dotfiles uses Catppuccin Mocha and Mauve where the application has an accent.
Install the updated configuration with the usual Dotfiles installer. Preview
with `--dry-run --verbose` and review any differing files before using
`--force`. Installation creates no theme cache and retrieves no themes.
The [software inventory](software.md) lists optional tools and compatibility.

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
| `update-lscolors` | Generate both vivid color depths locally, without network access |
| `update-themes` | Refresh applicable iTerm2, Atuin and delta assets independently, then run `update-lscolors` once |
| `update-themes iterm2` | Refresh the validated preset when iTerm2 is installed in an Applications directory or running locally on macOS |
| `update-themes atuin` | Prepare the managed TOML in Atuin's active theme search directory |
| `update-themes delta` | Prepare the validated Mocha feature for use with supported delta |

The commands run in interactive Dotfiles Zsh. Standalone updates report updated,
unchanged, skipped or failed targets. A failed refresh returns a nonzero status
even when a previous copy still works. `update-user` refreshes themes after the
plugin and Vim steps and before local cleanup. `update-system` reaches the same
step through `update-user`. Optional failures are reported on stderr and
cleanup continues. Interruptions and failures in required work retain their
failure status.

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
  installation. The default selects Mocha when the scheme is available and
  Vim is a GUI or has enabled `termguicolors`. Enable `termguicolors` in
  `~/.vimrc.local` only in terminals you know support it. A local colorscheme
  or airline theme stays in effect. Without usable RGB support or the plugin,
  the established terminal and airline themes apply.
- **tmux.** Reload the managed configuration in your tmux server or start a new
  server. Existing decorations use Mocha values. tmux translates style colors
  for each client's advertised capabilities. The existing terminal overrides,
  passthrough, keyboard mappings and pane terminal remain in place.

## iTerm2 saved profiles

The command uses the official Python SDK with an already running local macOS
iTerm2 and a usable, authorized Python API. It works with the installed
`python3` that can import `iterm2`. Run these commands from interactive Zsh.

```sh
iterm2-apply-colors --help
iterm2-apply-colors --list
iterm2-apply-colors --profile "Default" --dry-run
iterm2-apply-colors --profile "Local" --profile "Remote"
iterm2-apply-colors --guid "YOUR-PROFILE-GUID"
iterm2-apply-colors --all --dry-run
```

Selectors are exact. Use a GUID if names are ambiguous. `--all` explicitly
selects all eligible ordinary saved profiles. Dynamic Profiles, split
light/dark profiles, session overrides and profiles whose eligibility cannot
be established are excluded. A selected parent or default profile can change
what Dynamic Profiles inherit. The command reports known relationships and
calls out uncertainty.

List and dry-run do not download, write cache files or change profiles.
Actual apply validates every target first and reuses the verified local
preset if it is available. It writes differing supported colors and reads
them back. If a write or verification fails, it attempts to restore only
the touched colors. Concurrent changes can limit recovery. Check the affected
profiles when recovery reports a failure. You can export a previous preset
from the profile's Colors settings and reapply it if needed.

For manual setup, import the cached
`~/.zsh_data/cache/themes/iterm2/catppuccin-mocha.itermcolors`
or the official Mocha file in **Settings → Profiles → Colors → Color Presets**,
then select it for the intended profile or mode. Theme refresh only prepares
the preset. The existing `itp` command still switches session profiles.
[Official Mocha preset](https://github.com/catppuccin/iterm) ·
[iTerm2 profile colors](https://iterm2.com/documentation-preferences-profiles-colors.html)

## Select Atuin, delta and bat themes

**Atuin.** Run `update-themes atuin` with an Atuin 18.18–18.29 release
and Python 3.11 or later. It prints the location of the published theme.
On legacy releases the theme directory uses `ATUIN_THEME_DIR`, then the
`themes` subdirectory of the active legacy config directory. In 18.24–18.29
the theme search uses `ATUIN_HOME/themes` when set. Otherwise it uses an
existing `~/.atuin/themes`, the theme directory override, or the supported
legacy paths in Atuin's search order. Atuin's config file has its own
[installer path selection](../README.md#file-policy).
Keep your existing settings and merge the following into that config after
preparation, unless you already select a theme through your environment.

```toml
[theme]
name = "dotfiles-catppuccin-mocha-mauve"
```

The next Atuin invocation reads the selected theme. Update refreshes a
recognized, unchanged-by-the-user managed file in place. If you edit it,
keep it under your own theme name. A same-name file with missing ownership
evidence or edited content blocks publication. A refresh never changes
Atuin's theme selection. To restore your earlier style, restore the previous
`theme.name` or select `default` in your personal file.
[Atuin theming](https://docs.atuin.sh/main/guide/theming/)

**delta.** Run `update-themes delta` with a delta whose
`delta --no-gitconfig --list-syntax-themes` includes `Catppuccin Mocha`.
Add an include to your own Git configuration once, using the printed
absolute path. Add this feature to your existing enabled list, keeping your
explicit features and colors.

```gitconfig
[include]
    path = ~/.zsh_data/cache/themes/delta/catppuccin-mocha.gitconfig
[delta]
    features = catppuccin-mocha
```

The Git setup cannot safely apply or clear a global theme for every delta
selected by PATH. Use the manual selection only in a Git configuration
shared by compatible delta installations. Remove the feature from your
configuration before switching to an incompatible delta. Remove the include
as well if you want to stop consuming the cached asset. The existing Git
pager and interactive filter continue to select their executable at invocation.
The feature leaves paging, navigation, side-by-side mode and line numbers
under the existing user and Git configuration. Old releases that would need
separate bat syntax data can use their existing theme.
[delta features](https://dandavison.github.io/delta/features-named-groups-of-settings.html)

**bat or batcat.** Check `bat --list-themes` or `batcat --list-themes` for
`Catppuccin Mocha`. If your installations support it, add
`--theme="Catppuccin Mocha"` once to your own bat configuration, or set
`BAT_THEME` in your local shell configuration. Keep using the existing bat
settings on PATHs that contain older releases. Remove your theme line or
unset your override to restore your earlier theme. The default preview and
paging integration leave bat's selection to its own configuration and options.
[bat theme documentation](https://github.com/sharkdp/bat#highlighting-theme)

## Manual terminal and file manager themes

- In GNOME Terminal, choose a profile and set the Mocha palette in that profile's
  Colors settings using the Catppuccin palette reference.
  [GNOME Terminal colors](https://help.gnome.org/users/gnome-terminal/stable/app-colors.html)
  · [Catppuccin palette](https://catppuccin.com/palette/)
- In Midnight Commander, follow the upstream skin instructions and select the
  skin in MC after checking the terminal supports the intended colors. The
  existing Dotfiles MC wrapper continues to handle directory changes.
  [Catppuccin for Midnight Commander](https://github.com/catppuccin/mc)
