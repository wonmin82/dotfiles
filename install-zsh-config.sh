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
    installer_init zsh 'Installing Zsh configuration' "$@"
    installer_setup && require_platform zsh || return 1
    if (( macos_requested )); then require_platform macos || return 1; fi
    plan_zsh && installer_execute
}

main "$@"
