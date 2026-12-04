#!/usr/bin/env bash

set -euo pipefail

script_path=${BASH_SOURCE[0]}
[[ $script_path == */* ]] || script_path=./$script_path
repo_dir=$(CDPATH='' cd -- "${script_path%/*}" && pwd -P)
readonly repo_dir
# shellcheck source=lib/install-common.sh
source "$repo_dir/lib/install-common.sh"

# shellcheck source=lib/install-zsh-support.sh
source "$repo_dir/lib/install-zsh-support.sh"

main() {
    installer_init macos 'Installing macOS configuration' "$@"
    installer_setup && require_platform macos || return 1
    if (( EUID == 0 )); then
        install_log ERROR 'Run the macOS installer as your regular user.'
        return 1
    fi
    plan_common_user plan && plan_vim plan && plan_zsh && installer_execute finish_zsh
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main "$@"; fi
