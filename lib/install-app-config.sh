app_path_entry() {
    local app=$1 source=$2 target=$3 protected
    if (( EUID == 0 )) && [[ $target != "$HOME/"* ]]; then
        install_log ERROR "$app config outside HOME must be installed by a regular user: $target"
        return 1
    fi
    # Explicit overrides designate configuration files. Reject known data and
    # credential paths even when supplied as an override by mistake.
    for protected in "${HISTFILE-}" "${ATUIN_DB_PATH-}" "${ATUIN_KEY_PATH-}" "${ATUIN_RECORD_STORE_PATH-}" \
            "${ATUIN_DATA_DIR-}" "${ATUIN_HOME:-$HOME/.atuin}/data" "$HOME/.atuin/data" "$HOME/.ssh" "$HOME/.gnupg" "$HOME/.aws" "$HOME/.zsh_data" "$HOME/.vim_data" \
            "$HOME/.zsh_history" "$HOME/.bash_history" "$HOME/.zhistory" "$HOME/.git-credentials" \
            "${XDG_DATA_HOME:-$HOME/.local/share}" "${XDG_CACHE_HOME:-$HOME/.cache}" \
            "${XDG_STATE_HOME:-$HOME/.local/state}"; do
        if [[ -n $protected && ( $target == "$protected" || $target == "$protected/"* ||
                ( $protected == /* && $target == /* && $target -ef $protected ) ) ]]; then
            install_log ERROR "$app configuration path overlaps a data or credential path: $target"
            return 1
        fi
    done
    case ${target##*/} in
        *.db|*.db-*|*.sqlite|*.sqlite-*|*.sqlite3|*.sqlite3-*|history|key|session|token|credentials)
            install_log ERROR "$app configuration path looks like an application data or credential file: $target"
            return 1 ;;
    esac
    plan_file 'Application configuration' "$source" "$target"
}

plan_atuin() {
    local xdg=$1 modern="$HOME/.atuin/config.toml" legacy="$1/atuin/config.toml"
    local default_legacy="$HOME/.config/atuin/config.toml" target version
    local pattern='^atuin ([0-9]+)\.([0-9]+)\.[0-9]+'
    if [[ -n ${ATUIN_CONFIG_DIR-} ]]; then
        target="${ATUIN_CONFIG_DIR%/}/config.toml"
    else
        local layout=uninstalled major minor
        if command -v atuin >/dev/null 2>&1; then
            if ! version=$(MISE_OFFLINE=true MISE_AUTO_INSTALL=false command atuin --version </dev/null 2>/dev/null) ||
                [[ ! $version =~ $pattern ]]; then
                install_log ERROR 'Cannot verify the Atuin version. Set ATUIN_CONFIG_DIR to the active absolute config directory.'
                return 1
            fi
            major=${BASH_REMATCH[1]} minor=${BASH_REMATCH[2]}
            layout=legacy
            if (( 10#$major > 18 || (10#$major == 18 && 10#$minor >= 24) )); then layout=modern; fi
        fi

        target=$legacy
        if [[ -n ${ATUIN_HOME-} ]]; then
            if [[ $layout == legacy ]]; then
                install_log ERROR 'This Atuin version does not support ATUIN_HOME. Set ATUIN_CONFIG_DIR to the active absolute config directory.'
                return 1
            fi
            target="${ATUIN_HOME%/}/config.toml"
        elif [[ $layout == modern ]]; then
            if [[ -e $modern || -L $modern ]]; then
                target=$modern
            elif [[ -e $legacy || -L $legacy ]]; then
                target=$legacy
            elif [[ -e $default_legacy || -L $default_legacy ]]; then
                target=$default_legacy
            else
                target=$modern
            fi
        elif [[ $layout == uninstalled && ( -e $modern || -L $modern ) ]]; then
            if [[ -e $legacy || -L $legacy || -e $default_legacy || -L $default_legacy ]]; then
                install_log ERROR 'Atuin config is ambiguous. Set ATUIN_CONFIG_DIR to the active absolute directory.'
                return 1
            fi
            target=$modern
        fi
        if [[ $target == "$xdg/"* ]] && [[ $xdg != "$HOME/.config" ]] && ! absolute_path "$xdg"; then
            install_log ERROR "Unsafe XDG_CONFIG_HOME: $xdg"
            return 1
        fi
    fi
    app_path_entry Atuin common/.config/atuin/config.toml "$target"
}

plan_app_configs() {
    local xdg=${XDG_CONFIG_HOME:-$HOME/.config} target
    xdg=${xdg%/}
    # An absolute XDG base is required when it selects either app's path.
    if [[ -z ${ATUIN_CONFIG_DIR-} && -z ${ATUIN_HOME-} ]] && ! absolute_path "$xdg"; then
        install_log ERROR "Unsafe XDG_CONFIG_HOME: $xdg"
        return 1
    fi
    plan_atuin "$xdg" || return 1
    if [[ ${BAT_CONFIG_PATH+x} ]]; then
        target=$BAT_CONFIG_PATH
    elif [[ ${BAT_CONFIG_DIR+x} ]]; then
        if [[ -z $BAT_CONFIG_DIR ]]; then
            install_log ERROR 'BAT_CONFIG_DIR must be an absolute directory.'
            return 1
        fi
        target="${BAT_CONFIG_DIR%/}/config"
    else
        if ! absolute_path "$xdg"; then
            install_log ERROR "Unsafe XDG_CONFIG_HOME: $xdg"
            return 1
        fi
        target="$xdg/bat/config"
    fi
    app_path_entry bat common/.config/bat/config "$target"
}
