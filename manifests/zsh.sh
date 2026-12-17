#!/usr/bin/env bash
# shellcheck disable=SC2154 # Platform is set by collect_targets.

file zsh/kervlo.zsh .zsh/kervlo.zsh
if [[ $manifest_platform == macos ]]; then
    file zsh/homebrew.zsh .zsh/homebrew.zsh
    file zsh/.zprofile.macos .zsh/.zprofile
    file zsh/iterm2.zsh .zsh/iterm2.zsh
else
    for terminal in xterm-256color screen-256color tmux-256color; do
        for mapping in ubuntu-linux-gnu pc-linux-gnu apple-darwin26.0; do
            file "zsh/.zkbd/$terminal-$mapping" ".zsh/.zkbd/$terminal-$mapping"
        done
        link ".zsh/.zkbd/$terminal-ubuntu-linux-gnu" ".zsh/.zkbd/$terminal-unknown-linux-gnu"
    done
fi

file zsh/cli-tools.zsh .zsh/cli-tools.zsh
file zsh/mise.zsh .zsh/mise.zsh
file zsh/plugin-bundles.zsh .zsh/plugin-bundles.zsh
file zsh/plugins.zsh .zsh/plugins.zsh
file zsh/.zshrc .zsh/.zshrc
app_files common/.config/atuin/config.toml common/.config/bat/config
if [[ $manifest_platform != synology ]]; then
    xdg_file common/.config/liquidpromptrc liquidpromptrc
fi
file zsh/.profile.synology .profile synology-login
file zsh/.zshenv .zshenv macos-loader
