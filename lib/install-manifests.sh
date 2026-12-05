# Select an installer scope for either the live plan or the destination catalog.
collect_targets() {
    local manifest_collection=$1 manifest_scope=$2 manifest_platform=${3-$platform} manifest_home=$HOME
    case $manifest_scope in
        macos)
            load_manifest common 'Common configuration' &&
                load_manifest vim 'Vim configuration' &&
                load_manifest zsh 'Zsh configuration'
            ;;
        ubuntu)
            load_manifest common 'Common configuration' &&
                load_manifest ubuntu 'Ubuntu user configuration'
            ;;
        ubuntu-system)
            manifest_home=${4-$HOME}
            local section='Ubuntu system configuration'
            if [[ -n $manifest_home ]]; then
                load_manifest common "$section" && load_manifest ubuntu "$section" || return 1
            fi
            load_manifest ubuntu-system "$section"
            ;;
        cygwin) load_manifest cygwin 'Cygwin configuration' ;;
        synology)
            load_manifest common 'Synology configuration' && load_manifest synology 'Synology configuration'
            ;;
        vim) load_manifest vim 'Vim configuration' ;;
        zsh) load_manifest zsh 'Zsh configuration' ;;
    esac
}

load_manifest() {
    # Manifest loop variables stay local to this sourcing context.
    # shellcheck disable=SC2034
    local manifest_name=$1 manifest_section=$2 manifest_failed=0
    local config transfer_configs terminal mapping runtime_path runtime_source runtime_destination
    local script="$repo_dir/manifests/$manifest_name.sh" restore_errexit=0
    local app_index=-1 app_sources=() catalog_built=0
    if ! inspect_source "$script" file; then install_log ERROR "$file_error"; return 1; fi
    # Bash 3.2 can exit from a nested source before the catalog caller can
    # report failure. Declarations latch errors for this sourcing context.
    if [[ $- == *e* ]]; then restore_errexit=1; set +e; fi
    # Manifest files are also linted directly.
    # shellcheck source=/dev/null
    source "$script" || manifest_failed=1
    if (( ! manifest_failed && app_index >= 0 )); then
        # Resolve apps after static declarations, then retain publication order.
        local app_start=$plan_size following=$((plan_size - app_index))
        if plan_app_configs "${app_sources[@]}"; then
            sections=("${sections[@]:0:app_index}" "${sections[@]:app_start}" "${sections[@]:app_index:following}")
            kinds=("${kinds[@]:0:app_index}" "${kinds[@]:app_start}" "${kinds[@]:app_index:following}")
            sources=("${sources[@]:0:app_index}" "${sources[@]:app_start}" "${sources[@]:app_index:following}")
            targets=("${targets[@]:0:app_index}" "${targets[@]:app_start}" "${targets[@]:app_index:following}")
        else
            manifest_failed=1
        fi
    fi
    if (( restore_errexit )); then set -e; fi
    (( ! manifest_failed ))
}

manifest_error() {
    manifest_failed=1
    install_log ERROR "manifests/$manifest_name.sh: $*"
    return 1
}

file() { manifest_entry file "$@"; }
initial() { manifest_entry initial "$@"; }
link() { manifest_entry link "$@"; }
system_file() { manifest_entry system_file "$@"; }

catalog_target() {
    local destination=$1 declaration=${2-} index
    # Merge exact repeats from alternative scopes, retaining distinct XDG declarations.
    for index in ${declared_targets[@]+"${!declared_targets[@]}"}; do
        if [ "${declared_targets[index]}" = "$destination" ] &&
            [ "${declared_target_ids[index]}" = "$declaration" ]; then
            return 0
        fi
    done
    declared_targets+=("$destination")
    declared_target_ids+=("$declaration")
}

manifest_entry() {
    (( ! manifest_failed )) || return 1
    local kind=$1
    shift
    if [[ $kind == file ]]; then
        case $#:${3-} in
            2:|3:macos-loader|3:synology-login) ;;
            *) manifest_error 'Expected file SOURCE DESTINATION [macos-loader|synology-login].'; return 1 ;;
        esac
    elif (( $# != 2 )); then
        manifest_error "Expected $kind SOURCE DESTINATION."
        return 1
    fi
    local source=$1 destination=$2 policy=${3-}
    if ! absolute_path "/$source"; then
        manifest_error "Invalid repository-relative source or link target: $source"
        return 1
    fi
    if [[ $kind == system_file ]]; then
        if [[ $manifest_name != ubuntu-system || $destination != /etc/* ]] || ! absolute_path "$destination" ||
            { [[ $manifest_collection == plan ]] && (( ! system_scope )); }; then
            manifest_error "System file requires the Ubuntu system manifest and a destination under /etc: $destination"
            return 1
        fi
        kind=file
    else
        if ! absolute_path "/$destination"; then
            manifest_error "Invalid HOME-relative destination: $destination"
            return 1
        fi
        destination="$manifest_home/$destination"
    fi

    if [[ $kind == link ]]; then
        source="$manifest_home/$source"
        if [[ $source == "$destination" || $source == "$destination/"* ]]; then
            manifest_error "Link target must be outside the link destination: $source"
            return 1
        fi
    else
        source="$repo_dir/$source"
    fi

    if [[ -n $policy && $manifest_name != zsh ]]; then
        manifest_error "The $policy policy requires the Zsh manifest."
        return 1
    fi
    if [[ $manifest_collection == catalog ]]; then
        catalog_target "$destination"
        return 0
    fi

    if [[ $kind == link ]] && ! validate_destination_path "$source"; then
        manifest_failed=1
        return 1
    fi
    case $policy in
        macos-loader)
            if [[ $manifest_platform == macos ]]; then kind=loader; fi
            ;;
        synology-login)
            local install_profile=0
            if ! plan_shell_change; then manifest_failed=1; return 1; fi
            (( install_profile )) || return 0
            ;;
    esac
    if ! plan_entry "$manifest_section" "$kind" "$source" "$destination"; then
        manifest_failed=1
        return 1
    fi
}

xdg_file() {
    (( ! manifest_failed )) || return 1
    if (( $# != 2 )) || ! absolute_path "/${1-}" || ! absolute_path "/${2-}"; then
        manifest_error 'Expected xdg_file SOURCE DESTINATION with repository- and XDG-relative paths.'
        return 1
    fi
    local xdg=${XDG_CONFIG_HOME:-$manifest_home/.config}
    xdg=${xdg%/}
    if ! absolute_path "$xdg"; then
        # An alternate scope may have no usable XDG destination in this run.
        if [[ $manifest_collection == catalog ]]; then return 0; fi
        manifest_error "Unsafe XDG_CONFIG_HOME: $xdg"
        return 1
    fi
    # Match the same call site and source when its manifest is evaluated in other scopes.
    local destination="$xdg/$2" declaration="$manifest_name:${BASH_LINENO[0]}:$1"
    if [[ $manifest_collection == catalog ]]; then
        catalog_target "$destination" "$declaration"
    elif ! ensure_declared_targets || ! plan_app_file "$1" "$destination" "$declaration"; then
        manifest_failed=1
        return 1
    fi
}

app_files() {
    (( ! manifest_failed )) || return 1
    if (( $# != 2 )) || ! absolute_path "/${1-}" || ! absolute_path "/${2-}"; then
        manifest_error 'Expected app_files ATUIN_SOURCE BAT_SOURCE with repository-relative paths.'
        return 1
    fi
    if [[ $manifest_collection == plan ]]; then
        if (( app_index >= 0 )); then
            manifest_error 'Expected one app_files declaration per manifest.'
            return 1
        fi
        app_index=$plan_size
        app_sources=("$1" "$2")
    fi
}

require_source() {
    (( ! manifest_failed )) || return 1
    if (( $# < 1 || $# > 2 )) || ! absolute_path "/${1-}" ||
        { (( $# == 2 )) && ! absolute_path "/$2"; }; then
        manifest_error 'Expected require_source SOURCE [DESTINATION] with repository- and HOME-relative paths.'
        return 1
    fi
    if [[ $manifest_collection == catalog ]]; then
        # A required tree member can be reserved even in an incomplete checkout.
        if (( $# == 2 )); then manifest_entry file "$1" "$2"; fi
    elif ! inspect_source "$repo_dir/$1" file; then
        manifest_error "$file_error"
        return 1
    fi
}

tree() {
    (( ! manifest_failed )) || return 1
    if (( $# != 2 )) || ! absolute_path "/${1-}" || ! absolute_path "/${2-}"; then
        manifest_error 'Expected tree SOURCE_DIR DESTINATION_DIR with repository- and HOME-relative paths.'
        return 1
    fi
    local source=$1 destination=$2 root="$repo_dir/$1" entries relative path
    if ! inspect_source "$root" tree; then manifest_error "$file_error"; return 1; fi
    if [[ $manifest_collection == plan ]] && ! validate_destination_path "$manifest_home/$destination"; then
        manifest_failed=1
        return 1
    fi

    # Check the full traversal, including entries excluded from deployment.
    # Use newline sorting only after each NUL-delimited name has been validated.
    if ! entries=$(
        set -o pipefail
        export LC_ALL=C
        command find -P "$root" -print0 | while IFS= read -r -d '' path; do
            [[ $path != "$root" ]] || continue
            relative=${path#"$root/"}
            if ! absolute_path "/$relative"; then
                install_log ERROR "Unsupported path in deployment tree: $(printf '%q' "$path")"
                exit 1
            fi
            if [[ -L $path || ( ! -d $path && ! -f $path ) ]]; then
                install_log ERROR "Unexpected symbolic link or unsupported file type in deployment tree: $path"
                exit 1
            fi
            [[ -f $path ]] || continue
            case /$relative in
                (*/.*|*/README|*/README.*|*/AGENTS.md|*/docs/*|*/tests/*|*/fixtures/*) continue ;;
            esac
            case ${relative##*/} in
                (*~|*~.vim|*.bak|*.bak.vim|*.tmp|*.tmp.vim|*.orig|*.rej|*.swp|*.swo|'#'*'#') continue ;;
            esac
            printf '%s\n' "$relative"
        done | command sort
    ); then
        manifest_error "Could not scan deployment tree: $root"
        return 1
    fi
    if [[ -z $entries ]]; then manifest_error "Empty deployment tree: $root"; return 1; fi
    while IFS= read -r relative; do
        manifest_entry file "$source/$relative" "$destination/$relative" || return 1
    done <<< "$entries"
}
