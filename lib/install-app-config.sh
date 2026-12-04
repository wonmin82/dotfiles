app_internal_path() (
    local path="$1/"
    shopt -s nocasematch
    [[ $path == */.dotfiles-install-*/* || $path == */.dotfiles-stage.*/* ||
        $path == */.dotfiles-backup/* || $path == */.dotfiles-*-backup.*/* ||
        $path == */.dotfiles-*-install-lock/* || $path == */.dotvim-backup.*/* ||
        $path == */.dotvim-install-lock/* ]]
)

validate_app_destination() {
    local app=$1 reserved_candidate=$2 protected
    if ! absolute_path "$reserved_candidate" ||
        { (( EUID == 0 )) && [[ $reserved_candidate != "$HOME/"* ]]; }; then
        install_log ERROR "Unsafe $app configuration destination: $reserved_candidate"
        return 1
    fi

    # Reserve the normal installer plans, including absent targets and targets
    # of installers that are outside this run. Protect user runtime trees whole.
    plan_ubuntu_user && plan_cygwin_user && plan_synology_user || return 1
    for protected in "$repo_dir" "$user_backup_root" "$system_backup_root" \
            "$HOME"/{.vim,.vimrc,.vimrc.local,.vim_data,.zsh,.zshenv,.zshenv.path,.zsh_data} \
            "$HOME"/{.profile,.bash_login,.zprofile,.zshrc,.zlogin,.zlogout} \
            "$HOME"/{.ssh,.gnupg,.aws,.git-credentials,.netrc,.bash_history,.zsh_history,.zhistory} \
            "$HOME"/{.cache,.local/share,.local/state,.config/mise,.config/git} \
            "$HOME"/Library/{Caches,Keychains} \
            "$HOME/.atuin/data" "${ATUIN_HOME:-$HOME/.atuin}/data" \
            "${ATUIN_DATA_DIR-}" "${ATUIN_DB_PATH-}" "${ATUIN_KEY_PATH-}" "${ATUIN_RECORD_STORE_PATH-}" \
            "${HISTFILE-}" "${BAT_CACHE_PATH-}" "${XDG_CACHE_HOME-}" "${XDG_DATA_HOME-}" "${XDG_STATE_HOME-}"; do
        [[ $protected == /* ]] || continue
        reject_reserved_destination "${protected%/}" || return 1
    done
    if app_internal_path "$reserved_candidate"; then
        install_log ERROR "Application configuration overlaps an installer backup, lock or staging path: $reserved_candidate"
        return 1
    fi
    case ${reserved_candidate##*/} in
        *.[dD][bB]|*.[dD][bB]-*|*.sqlite|*.sqlite-*|*.sqlite3|*.sqlite3-*|history|key|session|token|credentials)
            install_log ERROR "$app configuration path looks like an application data or credential file: $reserved_candidate"
            return 1 ;;
    esac
    if ! inspect_target app "$reserved_candidate" user; then
        install_log ERROR "$file_error"
        return 1
    fi
}

app_path_entry() {
    local app=$1 source=$2 target=$3
    validate_app_destination "$app" "$target" &&
        plan_entry 'Application configuration' app "$repo_dir/$source" "$target" user
}

unresolved_atuin() {
    local message="Cannot determine the active Atuin configuration ($1). Set ATUIN_CONFIG_DIR to the active absolute directory."
    if (( force )); then install_log ERROR "$message"; return 1; fi
    install_log WARN "Skipping Atuin configuration. $message"
    skipped_files=$((skipped_files + 1))
}

atuin_layout() {
    local executable=$1 isolation=bounded version major minor
    local pattern='^atuin ([0-9]{1,4})\.([0-9]{1,4})\.[0-9]{1,4}([[:space:]]|[-+]|$)'
    if (( dry_run )) || [[ $platform == macos ]]; then isolation=readonly; fi
    version=$(MISE_OFFLINE=true MISE_AUTO_INSTALL=false bounded_probe "$isolation" "$executable" --version) ||
        return 1
    [[ $version != *$'\n'* && $version =~ $pattern ]] || return 1
    major=${BASH_REMATCH[1]} minor=${BASH_REMATCH[2]}
    atuin_modern=0
    if (( 10#$major > 18 || (10#$major == 18 && 10#$minor >= 24) )); then atuin_modern=1; fi
}

plan_atuin() {
    local xdg=$1 modern="$HOME/.atuin/config.toml" legacy="$1/atuin/config.toml"
    local default_legacy="$HOME/.config/atuin/config.toml" target executable modern_target atuin_modern
    local explicit_home=''
    if [[ -n ${ATUIN_CONFIG_DIR-} ]]; then
        atuin_candidates=("${ATUIN_CONFIG_DIR%/}/config.toml")
        app_path_entry Atuin common/.config/atuin/config.toml "${atuin_candidates[0]}"
        return
    fi

    if [[ -n ${ATUIN_HOME-} ]]; then
        explicit_home="${ATUIN_HOME%/}/config.toml"
        validate_app_destination Atuin "$explicit_home" || return 1
        modern_target=$explicit_home
    else
        modern_target=$modern
        # Atuin 18.24+ keeps the legacy XDG location when a legacy config
        # exists, including ~/.config when XDG_CONFIG_HOME has been changed.
        if [[ ! -e $modern && ! -L $modern ]] &&
            [[ -e $legacy || -L $legacy || -e $default_legacy || -L $default_legacy ]]; then
            modern_target=$legacy
        fi
    fi
    atuin_candidates=("$legacy" "$modern_target" "$default_legacy")
    if [[ $legacy == "$modern_target" ]]; then
        target=$legacy
    elif ! executable=$(type -P atuin); then
        target=${explicit_home:-$legacy}
        if [[ -z $explicit_home && ( -e $modern || -L $modern ) ]]; then
            if [[ -e $legacy || -L $legacy || -e $default_legacy || -L $default_legacy ]]; then
                unresolved_atuin 'conflicting legacy and current files'
                return
            fi
            target=$modern
        fi
    elif ! atuin_layout "$executable"; then
        unresolved_atuin 'the version probe failed, timed out, or could not run safely'
        return
    elif (( atuin_modern )); then
        target=$modern_target
    elif [[ -n $explicit_home ]]; then
        unresolved_atuin 'the installed version does not support ATUIN_HOME'
        return
    else
        target=$legacy
    fi
    app_path_entry Atuin common/.config/atuin/config.toml "$target"
}

plan_app_configs() {
    local xdg=${XDG_CONFIG_HOME:-$HOME/.config} target candidate
    local atuin_candidates=()
    xdg=${xdg%/}
    if [[ -n ${XDG_CONFIG_HOME-} ]] && ! absolute_path "$xdg"; then
        if [[ -z ${ATUIN_CONFIG_DIR-} || ( ! ${BAT_CONFIG_PATH+x} && ! ${BAT_CONFIG_DIR+x} ) ]]; then
            install_log ERROR "Unsafe XDG_CONFIG_HOME: $xdg"
            return 1
        fi
        # Both programs have higher-priority destinations.
        xdg="$HOME/.config"
    fi
    if [[ ${BAT_CONFIG_PATH+x} ]]; then
        target=$BAT_CONFIG_PATH
    elif [[ ${BAT_CONFIG_DIR+x} ]]; then
        if [[ -z $BAT_CONFIG_DIR ]]; then
            install_log ERROR 'BAT_CONFIG_DIR must be an absolute directory.'
            return 1
        fi
        target="${BAT_CONFIG_DIR%/}/config"
    else
        target="$xdg/bat/config"
    fi
    validate_app_destination bat "$target" && plan_atuin "$xdg" || return 1
    for candidate in "${atuin_candidates[@]}" "$HOME/.atuin/config.toml"             "$HOME/.config/atuin/config.toml" "$xdg/atuin/config.toml"; do
        if paths_overlap "$target" "$candidate"; then
            install_log ERROR "bat configuration overlaps an Atuin configuration path: $target"
            return 1
        fi
    done
    plan_entry 'Application configuration' app "$repo_dir/common/.config/bat/config" "$target" user
}
