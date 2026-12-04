#!/usr/bin/env bash

set -euo pipefail

script_path=${BASH_SOURCE[0]}
[[ $script_path == */* ]] || script_path=./$script_path
repo_dir=$(CDPATH='' cd -- "${script_path%/*}" && pwd -P)
readonly repo_dir
# shellcheck source=lib/install-common.sh
source "$repo_dir/lib/install-common.sh"


main() {
    installer_init synology 'Installing Synology configuration' "$@"
    installer_setup && require_platform synology || return 1
    local file
    for file in .gitconfig .wgetrc .curlrc; do
        plan_user_file 'Synology configuration' "common/$file" "$file" || return 1
    done
    plan_user_file 'Synology configuration' synology/.tmux.conf .tmux.conf && installer_execute
}

main "$@"
