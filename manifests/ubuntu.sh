#!/usr/bin/env bash
# shellcheck disable=SC2154 # Scope is set by collect_targets.

if [[ $manifest_scope != ubuntu-system ]]; then
    file ubuntu/.bash_aliases .bash_aliases
    file ubuntu/.inputrc .inputrc
    file ubuntu/.clang-format .clang-format
    file ubuntu/.axelrc .axelrc
    file ubuntu/keyringrc.cfg .config/python_keyring/keyringrc.cfg
fi
file ubuntu/fonts.conf .config/fontconfig/fonts.conf
