# shellcheck source=lib/install-probe.sh
source "$repo_dir/lib/install-probe.sh"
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
    local section='Zsh configuration' terminal mapping loader=file
    if [[ $platform == macos ]]; then
        plan_user_file "$section" zsh/homebrew.zsh .zsh/homebrew.zsh &&
            plan_user_file "$section" zsh/.zprofile.macos .zsh/.zprofile &&
            plan_user_file "$section" zsh/iterm2.zsh .zsh/iterm2.zsh || return 1
        loader=loader
    else
        for terminal in xterm-256color screen-256color tmux-256color; do
            for mapping in ubuntu-linux-gnu pc-linux-gnu apple-darwin26.0; do
                plan_user_file "$section" "zsh/.zkbd/$terminal-$mapping" ".zsh/.zkbd/$terminal-$mapping" || return 1
            done
            plan_symlink "$section" "$HOME/.zsh/.zkbd/$terminal-ubuntu-linux-gnu" \
                ".zsh/.zkbd/$terminal-unknown-linux-gnu" || return 1
        done
    fi
    plan_user_file "$section" zsh/cli-tools.zsh .zsh/cli-tools.zsh &&
        plan_user_file "$section" zsh/.zshrc .zsh/.zshrc &&
        plan_app_configs &&
        plan_shell_change &&
        plan_entry "$section" "$loader" "$repo_dir/zsh/.zshenv" "$HOME/.zshenv" user
}

probe_zdotdir() {
    local phase=$1 shell_path result pattern
    shell_path=$(type -P zsh) || shell_path=/bin/zsh
    observed_dir='' observed_rcs=''
    # The diagnostic record uses a separate descriptor from startup output.
    # shellcheck disable=SC2016
    if result=$(bounded_probe readonly-report "$shell_path" -dc '
        dotdir=${ZDOTDIR-$HOME}
        print -ru3 -- "DOTFILES:$options[rcs]:${${dotdir:-/}:A}"
    '); then
        pattern='^DOTFILES:(on|off):(/[^[:cntrl:]]*)$'
        if [[ $result =~ $pattern ]]; then
            observed_rcs=${BASH_REMATCH[1]} observed_dir=${BASH_REMATCH[2]}
            install_log INFO "Observed ZDOTDIR ($phase): $observed_dir (RCS $observed_rcs)"
            if [[ $observed_rcs == off ]]; then
                install_log WARN "Early Zsh startup ($phase) disabled RCS."
            fi
            if [[ $observed_dir != "$HOME/.zsh" && ! $observed_dir -ef $HOME/.zsh ]]; then
                install_log WARN "Observed ZDOTDIR ($phase) is $observed_dir; the managed files are in $HOME/.zsh."
            fi
            return 0
        fi
    fi
    install_log WARN "Zsh startup state ($phase) could not be safely verified. Check ZDOTDIR and RCS in the affected shell."
}

install_observe_startup() {
    observed_dir='' observed_rcs=''
    if [[ $platform == macos ]] && (( dry_run || verbose )); then probe_zdotdir current; fi
}

report_zdotdir() {
    local effective=${ZDOTDIR-$HOME} loader=$((plan_size - 1))
    if [[ $platform == macos ]] && (( ! dry_run )); then
        probe_zdotdir installed
        return
    fi
    if [[ $effective != "$HOME" && ! $effective -ef $HOME ]]; then
        install_log WARN "ZDOTDIR is set to '$effective'. Early Zsh startup may bypass $HOME/.zshenv."
    fi
    if [[ $platform == macos ]] && (( dry_run )); then
        if [[ ${actions[loader]} == SKIP && ${reasons[loader]} != 'already matches' ]]; then
            install_log INFO "Predicted ZDOTDIR after installation: ${observed_dir:-unverified} (existing startup file preserved)"
        else
            install_log INFO "Predicted ZDOTDIR after installation: $HOME/.zsh if the managed loader runs; early startup and user hooks may override it."
        fi
    elif (( verbose )); then
        install_log INFO "The managed loader sets ZDOTDIR to $HOME/.zsh."
    fi
}

install_after_files() {
    report_zdotdir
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
