#!/usr/bin/env bash

set -euo pipefail

script_path=${BASH_SOURCE[0]}
[[ $script_path == */* ]] || script_path=./$script_path
repo_dir=$(CDPATH='' cd -- "${script_path%/*}" && pwd -P)
readonly repo_dir
# shellcheck source=lib/install-common.sh
source "$repo_dir/lib/install-common.sh"


main() {
    installer_init cygwin 'Installing Cygwin configuration' "$@"
    installer_setup && require_platform cygwin || return 1
    local file
    for file in .bash_profile .bashrc .inputrc .startxwinrc .minttyrc .gitconfig .tmux.conf; do
        plan_user_file 'Cygwin configuration' "cygwin/$file" "$file" || return 1
    done
    installer_execute
}

main "$@"
