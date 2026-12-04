detect_platform() {
    local kernel
    kernel=$(uname -s) || { install_log ERROR 'Cannot identify the operating system.'; return 1; }
    case $kernel in
        Darwin) platform=macos ;;
        CYGWIN*) platform=cygwin ;;
        Linux)
            if [[ -f /etc/synoinfo.conf ]]; then
                platform=synology
            elif ubuntu_os_release /etc/os-release; then
                platform=ubuntu
            else
                platform=linux
            fi
            ;;
        *) platform=other ;;
    esac
}

require_platform() {
    case "$1:$platform" in
        macos:macos|ubuntu:ubuntu|cygwin:cygwin|synology:synology) return 0 ;;
        zsh:macos|zsh:linux|zsh:ubuntu|zsh:synology|zsh:cygwin) return 0 ;;
    esac
    install_log ERROR "This installer requires $1 (detected $platform)."
    return 1
}

installer_identity() {
    install_uid=$EUID
    install_gid=$(id -g) || { install_log ERROR 'Cannot determine the effective group.'; return 1; }
    local resolved
    if [[ ${HOME-} != /* || ! -d $HOME ]] ||
        ! resolved=$(CDPATH='' cd -- "$HOME" && pwd -P) ||
        [[ $resolved == / ]] || ! read_metadata "$resolved" || [[ $meta_uid != "$install_uid" ]]; then
        install_log ERROR 'HOME must be an existing absolute directory owned by the installing user.'
        return 1
    fi
    HOME=$resolved
    user_backup_root="$HOME/.dotfiles-backup"
}

# Root only uses home directories and identities from the system account database.
ubuntu_account() {
    local identity=$1 record actual_uid actual_gid
    local ignored
    record=$(getent passwd "$identity") || { install_log ERROR "Cannot resolve account $identity."; return 1; }
    if [[ $record == *$'\n'* ]]; then
        install_log ERROR 'Account lookup returned more than one record.'
        return 1
    fi
    IFS=: read -r account_name ignored account_uid account_gid ignored account_home ignored <<< "$record"
    if [[ ! $account_uid =~ ^[0-9]+$ || ! $account_gid =~ ^[0-9]+$ ||
            $account_home != /* || $account_home == / ]] ||
        ! actual_uid=$(id -u -- "$account_name") || ! actual_gid=$(id -g -- "$account_name") ||
        [[ $actual_uid != "$account_uid" || $actual_gid != "$account_gid" ]]; then
        install_log ERROR 'Account identity or home directory is invalid.'
        return 1
    fi
}

prepare_ubuntu_identity() {
    if (( system_scope && EUID != 0 )); then
        install_log ERROR 'Run the Ubuntu installer with sudo to include system configuration.'
        return 1
    fi
    if (( EUID != 0 )); then return 0; fi

    # Do not use the sudo caller's environment for privileged path or tool selection.
    export PATH=/usr/sbin:/usr/bin:/sbin:/bin
    unset -f uname id getent runuser env stat mkdir mktemp cp cmp mv ln rm rmdir chmod chgrp readlink || return 1
    ubuntu_account 0 || return 1
    root_home=$account_home
    HOME=$root_home
    if [[ -n ${SUDO_USER-}${SUDO_UID-}${SUDO_GID-} ]]; then
        if [[ -z ${SUDO_USER-} || ! ${SUDO_UID-} =~ ^[0-9]+$ || ! ${SUDO_GID-} =~ ^[0-9]+$ ]]; then
            install_log ERROR 'Incomplete or invalid sudo account information.'
            return 1
        fi
        ubuntu_account "$SUDO_UID" || return 1
        if [[ $account_uid != "$SUDO_UID" || $account_name != "$SUDO_USER" || $account_gid != "$SUDO_GID" ]]; then
            install_log ERROR 'The sudo account does not match the system identity.'
            return 1
        fi
        if (( account_uid != 0 )); then ubuntu_user=$account_name; fi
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
