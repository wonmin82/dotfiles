#!/usr/bin/env bash
# shellcheck disable=SC2154 # Scope is set by collect_targets.

if [[ $manifest_scope != ubuntu-system ]]; then
    file common/.gitconfig .gitconfig
    if [[ $manifest_scope == synology ]]; then
        transfer_configs=(wget curl)
    else
        file common/.tmux.conf .tmux.conf
        transfer_configs=(curl wget)
    fi
    for config in "${transfer_configs[@]}"; do
        file "common/.${config}rc" ".${config}rc"
    done
    if [[ $manifest_scope != synology ]]; then
        file common/.config/flake8 .config/flake8
    fi
fi

if [[ $manifest_scope != synology ]]; then
    file common/.config/pip/pip.conf .config/pip/pip.conf
fi
