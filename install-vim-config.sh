#!/usr/bin/env bash

set -euo pipefail

script_path=${BASH_SOURCE[0]}
[[ $script_path == */* ]] || script_path=./$script_path
repo_dir=$(CDPATH='' cd -- "${script_path%/*}" && pwd -P)
readonly repo_dir
# shellcheck source=lib/install-common.sh
source "$repo_dir/lib/install-common.sh"


main() {
    installer_init vim 'Installing Vim configuration' "$@"
    installer_setup && plan_vim plan && installer_execute ''
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main "$@"; fi
