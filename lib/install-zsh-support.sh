# shellcheck source=lib/install-app-config.sh
source "$repo_dir/lib/install-app-config.sh"

zsh_login_shell() {
    local name=$1 record
    if [[ $platform == macos ]]; then
        dscacheutil -q user -a name "$name" | awk '$1 == "shell:" { print $2; exit }'
    elif command -v getent >/dev/null 2>&1; then
        record=$(getent passwd "$name") || return 1
        printf '%s\n' "${record##*:}"
    else
        awk -F: -v name="$name" '$1 == name { print $7; exit }' /etc/passwd
    fi
}

plan_shell_change() {
    local name current entry
    requested_shell=''
    if (( ! change_shell )) && [[ $platform != synology ]]; then return 0; fi
    name=$(id -un) && current=$(zsh_login_shell "$name") && [[ -n $current ]] ||
        { install_log ERROR 'Cannot identify the current login shell.'; return 1; }
    if [[ ${current##*/} == zsh ]]; then
        if (( change_shell )); then install_log INFO 'The login shell is already Zsh.'; fi
        return 0
    fi
    if [[ $platform == synology ]]; then
        install_profile=1
    fi
    if (( change_shell )); then
        if ! command -v chsh >/dev/null 2>&1 || [[ ! -r /etc/shells ]]; then
            install_log ERROR 'Changing the login shell requires chsh and a readable /etc/shells.'
            return 1
        fi
        while IFS= read -r entry; do
            if [[ $entry == /*/zsh && -x $entry ]]; then
                requested_shell=$entry
                if [[ $entry == /bin/zsh ]]; then break; fi
            fi
        done < /etc/shells
        if [[ -z $requested_shell ]]; then
            install_log ERROR 'No executable Zsh was found in /etc/shells.'
            return 1
        fi
    fi
}

finish_zsh() {
    if [[ ${ZDOTDIR-$HOME} != "$HOME" && ! ${ZDOTDIR-$HOME} -ef $HOME ]]; then
        install_log WARN "ZDOTDIR is set to '$ZDOTDIR'. Check startup paths in your Zsh session before using $HOME/.zsh."
    fi
    if [[ -n $requested_shell ]]; then
        if (( dry_run )); then
            install_log DRY-RUN "Change the login shell to $requested_shell"
        else
            install_log INFO "Changing the login shell to $requested_shell"
            if ! chsh -s "$requested_shell"; then
                install_log ERROR 'Could not change the login shell.'
                return 1
            fi
        fi
    fi
}
