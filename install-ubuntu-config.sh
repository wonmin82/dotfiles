#!/usr/bin/env bash

set -euo pipefail

script_path=${BASH_SOURCE[0]}
[[ $script_path == */* ]] || script_path=./$script_path
repo_dir=$(CDPATH='' cd -- "${script_path%/*}" && pwd -P)
readonly repo_dir
# shellcheck source=lib/install-common.sh
source "$repo_dir/lib/install-common.sh"

plan_ubuntu_user() {
    local section='Ubuntu user configuration' file
    plan_common_user || return 1
    for file in .bash_aliases .inputrc .clang-format .axelrc; do
        plan_user_file "$section" "ubuntu/$file" "$file" || return 1
    done
    plan_user_file "$section" ubuntu/keyringrc.cfg .config/python_keyring/keyringrc.cfg &&
        plan_user_file "$section" ubuntu/fonts.conf .config/fontconfig/fonts.conf
}

plan_ubuntu_system() {
    local section='Ubuntu system configuration' file
    # The root-home copies are already in the user plan when root invoked directly.
    if [[ -n $ubuntu_user ]]; then
        plan_system_file "$section" common/.config/pip/pip.conf "$root_home/.config/pip/pip.conf" &&
            plan_system_file "$section" ubuntu/fonts.conf "$root_home/.config/fontconfig/fonts.conf" || return 1
    fi
    plan_system_file "$section" ubuntu/local.conf /etc/fonts/local.conf || return 1
    for file in preferences.d/{ppa,runit,docker,llvm} apt.conf.d/{99dpkg-options,99retries}; do
        plan_system_file "$section" "ubuntu/$file" "/etc/apt/$file" || return 1
    done
}

# The caller receives counts on stdout and ordinary child output on descriptor 3.
ubuntu_user_phase() {
    # shellcheck disable=SC2329  # Called by the shared EXIT trap.
    installer_report() {
        printf '%d %d %d %d %d %d\n' "$new_files" "$updated_files" "$skipped_files" "$backups" "$warnings" "$errors" >&4
    }
    exec 4>&1 1>&3
    installer_init ubuntu 'Installing Ubuntu user configuration' "$@"
    (( EUID != 0 && ! system_scope )) || return 1
    installer_setup && require_platform ubuntu && plan_ubuntu_user && installer_execute
}

install_before_files() {
    [[ -n $ubuntu_user ]] || return 0
    local counts status=0 child_new child_updated child_skipped child_backups child_warnings child_errors
    local args=(--no-color)
    if (( force )); then args+=(--force); fi
    if (( dry_run )); then args+=(--dry-run); fi
    if (( verbose )); then args+=(--verbose); fi
    if (( quiet )); then args+=(--quiet); fi

    counts=$(runuser -u "$ubuntu_user" -- env -i \
        PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME="$account_home" \
        /bin/bash -c 'source "$1"; shift; ubuntu_user_phase "$@"' \
        dotfiles-user "$repo_dir/install-ubuntu-config.sh" "${args[@]}") 3>&1 || status=$?
    if [[ $counts =~ ^[0-9]+\ [0-9]+\ [0-9]+\ [0-9]+\ [0-9]+\ [0-9]+$ ]]; then
        read -r child_new child_updated child_skipped child_backups child_warnings child_errors <<< "$counts"
        new_files=$((new_files + child_new))
        updated_files=$((updated_files + child_updated))
        skipped_files=$((skipped_files + child_skipped))
        backups=$((backups + child_backups))
        warnings=$((warnings + child_warnings))
        errors=$((errors + child_errors))
    elif (( status == 0 )); then
        install_log ERROR 'Could not read the user installation result.'
        return 1
    fi
    case $status in
        0|130|143) return "$status" ;;
        *) install_log ERROR "User installation failed for $ubuntu_user."; return 1 ;;
    esac
}

main() {
    installer_init ubuntu 'Installing Ubuntu configuration' "$@"
    prepare_ubuntu_identity && installer_setup && require_platform ubuntu || return 1
    if [[ -z $ubuntu_user ]]; then
        plan_ubuntu_user || return 1
    elif ! command -v runuser >/dev/null 2>&1; then
        install_log ERROR 'runuser is required to install user configuration from sudo.'
        return 1
    fi
    if (( system_scope )); then require_ubuntu_system && plan_ubuntu_system || return 1; fi
    installer_execute 3>&1
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main "$@"; fi
