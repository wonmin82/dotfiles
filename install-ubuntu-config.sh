#!/usr/bin/env bash

set -euo pipefail

script_path=${BASH_SOURCE[0]}
[[ $script_path == */* ]] || script_path=./$script_path
repo_dir=$(CDPATH='' cd -- "${script_path%/*}" && pwd -P)
readonly repo_dir
# shellcheck source=lib/install-common.sh
source "$repo_dir/lib/install-common.sh"

main() {
    installer_init ubuntu 'Installing Ubuntu configuration' "$@"
    prepare_ubuntu_scope && installer_setup && require_platform ubuntu || return 1
    if (( system_scope )); then
        collect_targets plan ubuntu-system "$HOME" || return 1
    else
        collect_targets plan ubuntu || return 1
    fi
    installer_execute ''
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main "$@"; fi
