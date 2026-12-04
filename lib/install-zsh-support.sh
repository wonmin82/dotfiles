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
        plan_user_file 'Zsh configuration' zsh/.profile.synology .profile || return 1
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

plan_zsh() {
    local section='Zsh configuration' terminal mapping
    if [[ $platform == macos ]]; then
        plan_user_file "$section" zsh/homebrew.zsh .zsh/homebrew.zsh &&
            plan_user_file "$section" zsh/.zprofile.macos .zsh/.zprofile &&
            plan_user_file "$section" zsh/iterm2.zsh .zsh/iterm2.zsh || return 1
    fi
    for terminal in xterm-256color screen-256color tmux-256color; do
        for mapping in ubuntu-linux-gnu pc-linux-gnu apple-darwin26.0; do
            plan_user_file "$section" "zsh/.zkbd/$terminal-$mapping" ".zsh/.zkbd/$terminal-$mapping" || return 1
        done
        plan_symlink "$section" "$HOME/.zsh/.zkbd/$terminal-ubuntu-linux-gnu" \
            ".zsh/.zkbd/$terminal-unknown-linux-gnu" || return 1
    done
    plan_user_file "$section" zsh/cli-tools.zsh .zsh/cli-tools.zsh &&
        plan_user_file "$section" zsh/.zshrc .zsh/.zshrc &&
        plan_app_configs &&
        plan_shell_change &&
        plan_user_file "$section" zsh/.zshenv .zshenv
}

install_after_files() {
    local effective=${ZDOTDIR-$HOME} loader=$((plan_size - 1))
    if [[ $effective != "$HOME" && ! $effective -ef $HOME ]]; then
        install_log WARN "ZDOTDIR is set to '$effective'. Early Zsh startup may bypass $HOME/.zshenv and $HOME/.zsh. Check it in the affected shell."
    elif [[ ${reasons[loader]} == 'existing content or metadata differs' ]]; then
        install_log WARN "The existing $HOME/.zshenv was preserved. Check ZDOTDIR in the affected shell if startup files are not loaded from $HOME/.zsh."
    elif [[ $platform == macos ]] || (( verbose )); then
        install_log INFO "The managed .zshenv sets ZDOTDIR to $HOME/.zsh. This diagnostic uses the installation plan and does not execute startup hooks."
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
