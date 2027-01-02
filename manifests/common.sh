#!/usr/bin/env bash
# shellcheck disable=SC2154 # Scope is set by collect_targets.

if [[ $manifest_scope != ubuntu-system ]]; then
    file zsh/runtime/commands/theme_assets.py .local/libexec/dotfiles/theme_assets.py
    file zsh/runtime/commands/pager_colors.py .local/libexec/dotfiles/pager_colors.py
    file common/pager-colors.sh .local/libexec/dotfiles/pager-colors.sh
fi

if [[ $manifest_scope != ubuntu-system && $manifest_scope != synology ]]; then
    initial common/.config/uv/uv.toml .config/uv/uv.toml
    initial common/.bunfig.toml .bunfig.toml
    initial common/.config/mise/config.toml .config/mise/config.toml
    if [[ $manifest_platform == macos ]]; then
        initial common/.Brewfile .Brewfile
    fi
fi

if [[ $manifest_scope == zsh ]]; then
    return 0
fi

if [[ $manifest_scope != ubuntu-system ]]; then
    initial common/.gitconfig.local .gitconfig.local
    file common/.gitconfig .gitconfig
    if [[ $manifest_scope == synology ]]; then
        transfer_configs=(wget curl)
    else
        transfer_configs=(curl wget)
    fi
    for config in "${transfer_configs[@]}"; do
        file "common/.${config}rc" ".${config}rc"
    done
    file common/.tmux.conf .tmux.conf
    if [[ $manifest_scope != synology ]]; then
        file common/.config/flake8 .config/flake8
    fi
fi

if [[ $manifest_scope != synology ]]; then
    file common/.config/pip/pip.conf .config/pip/pip.conf
fi
