collect_declared_targets() {
    local scope variant root_home=''
    if [[ $platform == ubuntu ]] && ! root_home=$(root_account_home); then
        install_log ERROR 'Cannot resolve the root account home for the Ubuntu system destinations.'
        return 1
    fi
    declared_targets=() declared_target_ids=()
    for scope in ubuntu synology macos; do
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

ensure_declared_targets() {
    if (( catalog_built )); then return 0; fi
    if ! collect_declared_targets; then
        install_log ERROR "Cannot complete destination conflict checks for the $manifest_scope installation because its catalog could not be built."
        return 1
    fi
    catalog_built=1
}

validate_app_file() {
    local target=$1 declaration=${2-} index declared
    validate_destination_path "$target" && validate_package_destination app "" "$target" || return 1
    if (( EUID == 0 )) && [[ $target != "$HOME/"* ]]; then
        install_log ERROR "Application paths outside HOME require a regular user: $target"
        return 1
    fi
    for index in "${!declared_targets[@]}"; do
        declared=${declared_targets[index]}
        if [[ -n $declaration ]] && [ "$declaration" = "${declared_target_ids[index]}" ] &&
            [ "$target" = "$declared" ]; then
            continue
        fi
        if paths_overlap "$target" "$declared"; then
            install_log ERROR "Application configuration overlaps a declared destination: $target ($declared)"
            return 1
        fi
    done
}

plan_app_file() {
    validate_app_file "$2" "${3-}" && plan_entry 'Application configuration' app "$repo_dir/$1" "$2"
}

atuin_direct_tool() (
    local name=$1 excluded=${2-} search=${PATH-}: directory tool parent relative depth mise
    local configured_mise=${DOTFILES_MISE_BIN-}
    local user_shims=${MISE_SHIMS_DIR:-${MISE_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mise}/shims}
    local system_shims=${MISE_SYSTEM_DATA_DIR:-/usr/local/share/mise}/shims
    local CDPATH=''
    # Match the direct executable policy in zsh/runtime/terminal/colors.zsh.
    [[ -d $user_shims ]] && user_shims=$(cd -P -- "$user_shims" 2>/dev/null && pwd -P) || user_shims=''
    [[ -d $system_shims ]] && system_shims=$(cd -P -- "$system_shims" 2>/dev/null && pwd -P) || system_shims=''
    mise=$(builtin type -P mise) || mise=''
    [[ $configured_mise == /* && -f $configured_mise && -x $configured_mise ]] || configured_mise=''

    while [[ -n $search ]]; do
        directory=${search%%:*} search=${search#*:}
        [[ $directory == /* && ${directory%/} != */shims ]] || continue
        tool="${directory%/}/$name"
        [[ -f $tool && -x $tool ]] || continue
        walk_package_path command "$tool" || continue
        depth=0
        while :; do
            parent=${tool%/*}
            parent=$(cd -P -- "${parent:-/}" 2>/dev/null && pwd -P) || continue 2
            [[ $parent != "$user_shims" && $parent != "$system_shims" ]] || continue 2
            tool="${parent%/}/${tool##*/}"
            case $tool in
                */shims/*|*/mise|*/mise-*|*/node_modules/*|"$HOME/.local/share/bun/bin/"*|"${BUN_INSTALL_BIN:-$HOME/.bun/bin}/"*|"${BUN_INSTALL_GLOBAL_DIR:-$HOME/.bun/install/global}/"*) continue 2 ;;
            esac
            [[ $tool != "$excluded" && ( -z $mise || ! $tool -ef $mise ) ]] || continue 2
            [[ -z $configured_mise || ! $tool -ef $configured_mise ]] || continue 2
            [[ -L $tool ]] || break
            (( depth < 20 )) || continue 2
            depth=$((depth + 1))
            relative=$(readlink "$tool") || continue 2
            case $relative in /*) tool=$relative ;; *) tool="${parent%/}/$relative" ;; esac
        done
        if [[ -f $tool && -x $tool ]]; then
            printf '%s\n' "$tool"
            return
        fi
    done
    return 1
)

atuin_install_selection() {
    (( EUID != 0 )) || return 1
    local python excluded='' helper="$repo_dir/zsh/runtime/commands/theme_assets.py"
    inspect_source "$helper" file || return 1
    # The macOS system stub can request Command Line Tools installation.
    if [[ $platform == macos ]]; then excluded=/usr/bin/python3; fi
    python=$(atuin_direct_tool python3 "$excluded") || return 1
    MISE_AUTO_INSTALL=false MISE_OFFLINE=true "$python" -IB "$helper" atuin \
        --tool "$atuin_tool" --install-atuin-config "$atuin_target" </dev/null 2>/dev/null
}

atuin_config_layout() {
    local executable=$1 version major minor
    local LC_ALL=C
    # Limit each numeric component to nine decimal digits before arithmetic.
    local version_pattern='^atuin[[:blank:]]+([0-9]{1,9})\.([0-9]{1,9})\.[0-9]{1,9}(-[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?(\+[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?([[:blank:]]+\(([0-9a-fA-F]+|NO_GIT)\))?[[:blank:]]*$'
    if [[ -z $executable ]]; then
        printf '%s\n' absent
    elif (( EUID == 0 )) || ! version=$(
        set -o pipefail
        MISE_AUTO_INSTALL=false MISE_OFFLINE=true "$executable" --version </dev/null 2>/dev/null | {
            # Command substitution would silently strip NUL bytes on Bash 3.2.
            if IFS= read -r -d '' version; then exit 1; fi
            printf '%s' "$version"
        }
    ) || [[ ! $version =~ $version_pattern ]]; then
        printf '%s\n' unknown
    else
        major=${BASH_REMATCH[1]} minor=${BASH_REMATCH[2]}
        if (( 10#$major > 18 || (10#$major == 18 && 10#$minor >= 24) )); then
            printf '%s\n' modern
        else
            printf '%s\n' legacy
        fi
    fi
}

atuin_modern_config_path() {
    local legacy=$1 modern=$2 default_legacy=$3 custom_home=$4
    if [[ -n $custom_home ]]; then
        printf '%s\n' "$custom_home"
    elif [[ -e $modern ]]; then
        printf '%s\n' "$modern"
    elif [[ -e $legacy || -e $default_legacy ]]; then
        # A default legacy file keeps Atuin on XDG even when XDG has moved.
        printf '%s\n' "$legacy"
    else
        printf '%s\n' "$modern"
    fi
}

atuin_config_path() {
    local legacy=$1 modern=$2 default_legacy=$3 custom_home=$4 executable=$5
    local layout modern_path
    layout=$(atuin_config_layout "$executable") || return 2
    if [[ $layout != legacy && ${ATUIN_HOME+x} && -z $custom_home ]]; then
        install_log ERROR 'ATUIN_HOME must be a non-empty absolute directory.'
        return 2
    fi
    case $layout in
        legacy) printf '%s\n' "$legacy" || return 2 ;;
        modern) atuin_modern_config_path "$legacy" "$modern" "$default_legacy" "$custom_home" || return 2 ;;
        absent)
            if [[ -n $custom_home ]]; then
                printf '%s\n' "$custom_home" || return 2
            elif [[ -e $modern || -L $modern ]]; then
                if [[ -e $legacy || -L $legacy || -e $default_legacy || -L $default_legacy ]]; then
                    return 1
                fi
                printf '%s\n' "$modern" || return 2
            else
                printf '%s\n' "$legacy" || return 2
            fi
            ;;
        unknown)
            # Validate a custom destination even when the layouts disagree.
            if [[ -n $custom_home ]]; then
                validate_app_file "$custom_home" || return 2
                if ! inspect_target app "$custom_home"; then install_log ERROR "$file_error"; return 2; fi
            fi
            modern_path=$(atuin_modern_config_path "$legacy" "$modern" "$default_legacy" "$custom_home") || return 2
            # Both paths have already been normalized without following links.
            [ "$legacy" = "$modern_path" ] || return 1
            printf '%s\n' "$legacy" || return 2
            ;;
        *) install_log ERROR 'Atuin configuration path resolution failed.'; return 2 ;;
    esac
}

plan_app_configs() {
    local atuin_source=$1 bat_source=$2
    local xdg=${XDG_CONFIG_HOME:-$HOME/.config} atuin='' bat executable custom_home='' candidate status=0
    local legacy modern="$HOME/.atuin/config.toml" default_legacy="$HOME/.config/atuin/config.toml"
    if [[ ${ATUIN_CONFIG_DIR+x} ]]; then
        if ! absolute_path "${ATUIN_CONFIG_DIR%/}"; then
            install_log ERROR 'ATUIN_CONFIG_DIR must be a non-empty absolute directory.'
            return 1
        fi
        atuin="${ATUIN_CONFIG_DIR%/}/config.toml"
    elif [[ ${ATUIN_HOME+x} ]] && absolute_path "${ATUIN_HOME%/}"; then
        custom_home="${ATUIN_HOME%/}/config.toml"
    fi
    xdg=${xdg%/}
    if ! absolute_path "$xdg"; then
        if [[ ! ${ATUIN_CONFIG_DIR+x} || ( ! ${BAT_CONFIG_PATH+x} && ! ${BAT_CONFIG_DIR+x} ) ]]; then
            install_log ERROR "Unsafe XDG_CONFIG_HOME: $xdg"
            return 1
        fi
        xdg="$HOME/.config"
    fi
    legacy="$xdg/atuin/config.toml"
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

    ensure_declared_targets || return 1
    validate_app_file "$bat" || return 1
    for candidate in "$modern" "$default_legacy" "$legacy"; do
        if paths_overlap "$bat" "$candidate"; then
            install_log ERROR "bat configuration overlaps an Atuin configuration path: $bat"
            return 1
        fi
    done
    if [[ -n $custom_home ]] && paths_overlap "$bat" "$custom_home"; then
        install_log ERROR "bat configuration overlaps ATUIN_HOME: $bat"
        return 1
    fi
    if [[ -z $atuin ]]; then
        executable=$(atuin_direct_tool atuin) || executable=''
        if [[ -n $executable ]] && (( EUID != 0 )); then
            # Inspect the unconditional entries and a temporary bat entry
            # before probing. Keep the final plan in declaration order.
            if ! inspect_source "$repo_dir/$atuin_source" file; then
                install_log ERROR "$file_error"
                return 1
            fi
            (plan_entry 'Application configuration' app "$repo_dir/$bat_source" "$bat" && refresh_plan) || return 1
        fi
        atuin=$(atuin_config_path "$legacy" "$modern" "$default_legacy" "$custom_home" "$executable") || status=$?
    fi
    case $status in
        0)
            plan_app_file "$atuin_source" "$atuin" || return 1
            atuin_target=$atuin
            if [[ ${ATUIN_CONFIG_DIR+x} ]]; then
                atuin_tool=$(atuin_direct_tool atuin) || atuin_tool=''
            else
                atuin_tool=$executable
            fi
            ;;
        1)
            if (( force )); then
                install_log ERROR 'Cannot determine a safe Atuin configuration path. Set ATUIN_CONFIG_DIR explicitly.'
                return 1
            fi
            install_log WARN 'Skipping Atuin because its active path is ambiguous. Set ATUIN_CONFIG_DIR explicitly.'
            skipped_files=$((skipped_files + 1))
            ;;
        2) return 1 ;;
        *) install_log ERROR 'Atuin configuration path resolution failed.'; return 1 ;;
    esac
    plan_entry 'Application configuration' app "$repo_dir/$bat_source" "$bat"
}
