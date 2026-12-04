collect_declared_targets() {
    local scope variant root_home=''
    if [[ $platform == ubuntu ]] && ! root_home=$(root_account_home); then
        install_log ERROR 'Cannot resolve the root account home for the Ubuntu system destinations.'
        return 1
    fi
    declared_targets=()
    for scope in ubuntu cygwin synology macos; do
        collect_targets catalog "$scope" "$scope" || return 1
    done
    for variant in "${zsh_platforms[@]}"; do
        collect_targets catalog zsh "$variant" || return 1
    done
    for variant in "${known_platforms[@]}"; do
        collect_targets catalog vim "$variant" || return 1
    done
    collect_targets catalog ubuntu-system ubuntu "$root_home"
}

validate_app_file() {
    local target=$1 declared
    validate_destination_path "$target" || return 1
    if (( EUID == 0 )) && [[ $target != "$HOME/"* ]]; then
        install_log ERROR "Application paths outside HOME require a regular user: $target"
        return 1
    fi
    for declared in "${declared_targets[@]}"; do
        if paths_overlap "$target" "$declared"; then
            install_log ERROR "Application configuration overlaps a declared destination: $target ($declared)"
            return 1
        fi
    done
}

plan_app_file() {
    validate_app_file "$2" && plan_entry 'Application configuration' app "$repo_dir/$1" "$2"
}

# Use the legacy location when both layouts select it. The presence of an
# executable alone cannot establish that it understands the newer layout.
atuin_config_path() {
    local legacy=$1 modern=$2 default_legacy="$HOME/.config/atuin/config.toml"
    local custom_home=$3 installed=0
    if [[ ${ATUIN_CONFIG_DIR+x} ]]; then
        printf '%s/config.toml\n' "${ATUIN_CONFIG_DIR%/}"
        return
    fi
    if type -P atuin >/dev/null; then installed=1; fi
    if [[ -n $custom_home ]]; then
        if (( installed )) && [[ $custom_home != "$legacy" ]]; then return 1; fi
        printf '%s\n' "$custom_home"
    elif [[ -e $modern || -L $modern ]]; then
        if (( installed )) || [[ -e $legacy || -L $legacy || -e $default_legacy || -L $default_legacy ]]; then
            return 1
        fi
        printf '%s\n' "$modern"
    elif (( ! installed )) || [[ -e $legacy || -L $legacy || -e $default_legacy || -L $default_legacy ]]; then
        printf '%s\n' "$legacy"
    else
        return 1
    fi
}

plan_app_configs() {
    local atuin_source=$1 bat_source=$2
    local xdg=${XDG_CONFIG_HOME:-$HOME/.config} atuin bat custom_home='' candidate
    if [[ ${ATUIN_CONFIG_DIR+x} && $ATUIN_CONFIG_DIR != /* ]]; then
        install_log ERROR 'ATUIN_CONFIG_DIR must be a non-empty absolute directory.'
        return 1
    fi
    xdg=${xdg%/}
    if ! absolute_path "$xdg"; then
        if [[ ! ${ATUIN_CONFIG_DIR+x} || ( ! ${BAT_CONFIG_PATH+x} && ! ${BAT_CONFIG_DIR+x} ) ]]; then
            install_log ERROR "Unsafe XDG_CONFIG_HOME: $xdg"
            return 1
        fi
        xdg="$HOME/.config"
    fi
    if [[ ${BAT_CONFIG_PATH+x} ]]; then
        if ! absolute_path "$BAT_CONFIG_PATH"; then
            install_log ERROR 'BAT_CONFIG_PATH must be a non-empty absolute file path.'
            return 1
        fi
        bat=$BAT_CONFIG_PATH
    elif [[ ${BAT_CONFIG_DIR+x} ]]; then
        if ! absolute_path "${BAT_CONFIG_DIR%/}"; then
            install_log ERROR 'BAT_CONFIG_DIR must be a non-empty absolute directory.'
            return 1
        fi
        bat="${BAT_CONFIG_DIR%/}/config"
    else
        bat="$xdg/bat/config"
    fi

    if ! collect_declared_targets; then
        declared_targets=()
        install_log ERROR "Cannot complete destination conflict checks for the $manifest_scope installation because its catalog could not be built."
        return 1
    fi
    validate_app_file "$bat" || return 1
    if [[ ! ${ATUIN_CONFIG_DIR+x} && ${ATUIN_HOME+x} ]]; then
        if ! absolute_path "${ATUIN_HOME%/}"; then
            install_log ERROR 'ATUIN_HOME must be a non-empty absolute directory.'
            return 1
        fi
        custom_home="${ATUIN_HOME%/}/config.toml"
        # Validate a supplied destination even when its use requires confirmation.
        validate_app_file "$custom_home" || return 1
        if ! inspect_target app "$custom_home"; then install_log ERROR "$file_error"; return 1; fi
    fi
    if atuin=$(atuin_config_path "$xdg/atuin/config.toml" "$HOME/.atuin/config.toml" "$custom_home"); then
        plan_app_file "$atuin_source" "$atuin" || return 1
        atuin_target=$atuin
    else
        if (( force )); then
            install_log ERROR 'Cannot determine a safe Atuin configuration path. Set ATUIN_CONFIG_DIR explicitly.'
            return 1
        fi
        install_log WARN 'Skipping Atuin because its active path is ambiguous. Set ATUIN_CONFIG_DIR explicitly.'
        skipped_files=$((skipped_files + 1))
    fi

    for candidate in "$HOME/.atuin/config.toml" "$HOME/.config/atuin/config.toml" "$xdg/atuin/config.toml"; do
        if paths_overlap "$bat" "$candidate"; then
            install_log ERROR "bat configuration overlaps an Atuin configuration path: $bat"
            return 1
        fi
    done
    if [[ -n $custom_home ]] && paths_overlap "$bat" "$custom_home"; then
        install_log ERROR "bat configuration overlaps ATUIN_HOME: $bat"
        return 1
    fi
    plan_entry 'Application configuration' app "$repo_dir/$bat_source" "$bat"
}
