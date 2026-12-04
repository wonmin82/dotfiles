platform_facts() {
    local kernel variant=''
    kernel=$(uname -s) || return 1
    if [[ $kernel == Linux ]]; then
        if [[ -f /etc/synoinfo.conf ]]; then
            variant=synology
        elif ubuntu_os_release /etc/os-release; then
            variant=ubuntu
        fi
    fi
    printf '%s %s\n' "$kernel" "$variant"
}

classify_platform() {
    case "$1:${2-}" in
        Darwin:*) printf 'macos\n' ;;
        CYGWIN*:*) printf 'cygwin\n' ;;
        Linux:ubuntu|Linux:synology) printf '%s\n' "$2" ;;
        Linux:*) printf 'linux\n' ;;
        *) printf 'other\n' ;;
    esac
}

detect_platform() {
    local facts kernel variant
    facts=$(platform_facts) || { install_log ERROR 'Cannot identify the operating system.'; return 1; }
    read -r kernel variant <<< "$facts"
    platform=$(classify_platform "$kernel" "$variant")
}

zsh_platforms=(macos ubuntu linux synology cygwin)
# All possible classifier results, including the fallback used by standalone Vim.
known_platforms=("${zsh_platforms[@]}" other)

require_platform() {
    case "$1:$platform" in
        macos:macos|ubuntu:ubuntu|cygwin:cygwin|synology:synology) return 0 ;;
    esac
    if [[ $1 == zsh ]]; then
        local supported
        for supported in "${zsh_platforms[@]}"; do
            if [[ $platform == "$supported" ]]; then return 0; fi
        done
    fi
    install_log ERROR "This installer requires $1 (detected $platform)."
    return 1
}

installer_identity() {
    local account=()
    if (( system_scope )); then account=(root); fi
    install_gid=$(id -g ${account[@]+"${account[@]}"}) ||
        { install_log ERROR 'Cannot determine the installation group.'; return 1; }
    local resolved
    if [[ ${HOME-} != /* || ! -d $HOME ]] ||
        ! resolved=$(CDPATH='' cd -- "$HOME" && pwd -P) ||
        [[ $resolved == / ]] || ! read_metadata "$resolved" || [[ $meta_uid != "$EUID" ]]; then
        install_log ERROR 'HOME must be an existing absolute directory owned by the installing user.'
        return 1
    fi
    HOME=$resolved
}

root_account_home() {
    local account ignored uid home
    IFS=: read -r account ignored uid ignored ignored home ignored < <(/usr/bin/getent passwd 0) || return 1
    [[ $account == root && $uid == 0 ]] && absolute_path "$home" || return 1
    printf '%s\n' "$home"
}

prepare_ubuntu_scope() {
    if (( system_scope )); then
        if (( EUID != 0 )); then
            install_log ERROR 'Run the Ubuntu installer with sudo for system configuration.'
            return 1
        fi
        export PATH=/usr/sbin:/usr/bin:/sbin:/bin
        unset -f uname id stat mkdir mktemp cp cmp mv ln rm rmdir chmod chgrp readlink
        HOME=$(root_account_home) || { install_log ERROR 'Cannot resolve the root account home.'; return 1; }
    elif (( EUID == 0 )); then
        install_log ERROR 'Run the Ubuntu user installer as your regular user.'
        return 1
    fi
}

ubuntu_os_release() {
    local line
    [[ -r $1 ]] || return 1
    while IFS= read -r line || [[ -n $line ]]; do
        case $line in 'ID=ubuntu'|'ID="ubuntu"'|"ID='ubuntu'") return 0 ;; esac
    done < "$1"
    return 1
}
