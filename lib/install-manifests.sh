# Select an installer scope for either the live plan or the destination catalog.
collect_targets() {
    local manifest_collection=$1 manifest_scope=$2 manifest_platform=${3-$platform} manifest_home=$HOME
    if [[ $manifest_collection == plan ]]; then
        package_settings || { install_log ERROR 'Cannot safely reserve package settings.'; return 1; }
    fi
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
        synology)
            load_manifest common 'Synology configuration'
            ;;
        vim) load_manifest vim 'Vim configuration' ;;
        zsh) load_manifest common 'Theme helpers' && load_manifest zsh 'Zsh configuration' ;;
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
    if [[ $kind == initial && $manifest_name == common ]] && skip_package_template "$destination"; then
        install_log INFO "Skipping $destination because of an alternate configuration or existing package layout."
        skipped_files=$((skipped_files + 1))
        return 0
    fi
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

# Resolve even a dangling final link. Remember every traversed component
# so a redirect introduced between planning and publication stops the run.
reserve_package_path() {
    walk_package_path reserve "$1" "$2"
}

# In probe modes, reject broken links and remember package components
# even when a later link resolves outside the package tree.
walk_package_path() {
    local mode=$1
    shift
    local rest=$1 current='' name next link_target links=0 npm_root=''
    absolute_path "$rest" || return 1
    while [[ -n $rest ]]; do
        rest=${rest#/}
        name=${rest%%/*}
        if [[ $rest == */* ]]; then rest=${rest#*/}; else rest=''; fi
        case $name in
            ''|.) continue ;;
            ..)
                [[ -z $npm_root && -d ${current:-/} ]] || return 1
                current=${current%/*}
                continue ;;
        esac
        next=$current/$name
        if [[ $mode != reserve ]]; then
            if [[ $mode == command && -z $rest &&
                ( $current -ef $HOME/.local/share/bun/bin || $current -ef "${BUN_INSTALL_BIN:-$HOME/.bun/bin}" ) ]]; then
                return 1
            fi
            # Check directory identity before a package link can leave the tree.
            if [[ $name == [Gg]* && $next -ef ${current%/*}/install/global ]]; then
                return 1
            fi
            if [[ $name == [Nn]* && $next -ef $current/node_modules ]]; then
                # Only allow direct npm PREFIX/bin links when seeding bunfig.
                [[ $mode == initial && $links == 1 && $next -ef "${1%/*/*}/lib/node_modules" &&
                    $rest == */* && -f $1 ]] || return 1
                npm_root=$next
            fi
        fi
        if [[ -L $next ]]; then
            [[ -z $npm_root ]] || return 1
            links=$((links + 1))
            (( links <= 40 )) && read_link_target "$next" &&
                [[ -n $link_target && $link_target != *[[:cntrl:]]* ]] || return 1
            if [[ $mode == reserve ]]; then
                if [[ -z $rest && $next != "$1" ]]; then
                    package_paths+=("$next") package_owners+=("$2")
                fi
                package_links+=("$next")
                package_link_values+=("$link_target")
            fi
            if [[ $link_target == /* ]]; then current=''; fi
            rest=$link_target${rest:+/$rest}
            continue
        fi
        if [[ -n $rest && -e $next && ( ! -d $next || ! -x $next ) ]]; then return 1; fi
        if [[ $mode == reserve ]]; then
            case $visited in
                *$'\n'"$next"$'\n'*) ;;
                *) package_nodes+=("$next"); visited+="$next"$'\n' ;;
            esac
        else
            [[ -e $next ]] || return 1
        fi
        current=$next
    done
    [[ -n $current ]] || return 1
    if [[ $mode != reserve ]]; then
        [[ $current -ef $1 ]]
        return
    fi
    package_paths+=("$1") package_owners+=("$2")
    if [[ $current != "$1" ]]; then package_paths+=("$current") package_owners+=("$2"); fi
}

package_paths_stable() {
    local node i link_target
    for node in ${package_nodes[@]+"${package_nodes[@]}"}; do
        [[ ! -L $node && ( ! -d $node || -x $node ) ]] || return 1
    done
    for i in ${package_links[@]+"${!package_links[@]}"}; do
        read_link_target "${package_links[i]}" && [[ $link_target == "${package_link_values[i]}" ]] || return 1
    done
}

# Selection controls initialization. Reservations also cover unused settings
# that another installer entry must never create or replace.
package_settings() {
    local visited=$'\n'
    local xdg=${XDG_CONFIG_HOME:-$HOME/.config} location i
    xdg=${xdg%/}
    if ! absolute_path "$xdg"; then xdg=$HOME/.config; fi
    package_defaults=("$HOME/.config/uv/uv.toml" "$HOME/.bunfig.toml" "$HOME/.config/mise/config.toml"
        "$HOME/.Brewfile" "$HOME/.config/pip/pip.conf")
    local mise_dir=${MISE_CONFIG_DIR:-$xdg/mise} brewfile=$HOME/.Brewfile alternate
    local alternates=("$HOME/.homebrew/Brewfile" "$xdg/homebrew/Brewfile")
    for alternate in "$HOME/.brewfile" "${alternates[@]}"; do
        if [[ -e $alternate || -L $alternate ]]; then brewfile=$alternate; fi
    done
    for location in "${HOMEBREW_BUNDLE_FILE_GLOBAL-}" "${HOMEBREW_BUNDLE_FILE-}"; do
        if [[ -n $location && $location != "$HOME/.Brewfile" && $location != "$HOME/.brewfile" ]]; then
            alternates+=("$location")
        fi
    done
    alternates+=("$HOME/.npmrc")
    for location in "${NPM_CONFIG_USERCONFIG-}" "${npm_config_userconfig-}"; do
        if [[ -n $location ]]; then alternates+=("$location"); fi
    done
    if [[ $xdg != "$HOME/.config" ]]; then
        alternates+=("$xdg/pip/pip.conf" "$HOME/.config/homebrew/Brewfile")
    fi
    package_active=("${UV_CONFIG_FILE-$xdg/uv/uv.toml}" "${XDG_CONFIG_HOME:+$xdg/}.bunfig.toml"
        "${MISE_GLOBAL_CONFIG_FILE-${mise_dir%/}/config.toml}"
        "${HOMEBREW_BUNDLE_FILE_GLOBAL-${HOMEBREW_BUNDLE_FILE-$brewfile}}"
        "${PIP_CONFIG_FILE:-$xdg/pip/pip.conf}")
    if [[ -z ${XDG_CONFIG_HOME-} ]]; then package_active[1]=$HOME/.bunfig.toml; fi
    for i in "${!package_defaults[@]}"; do
        if [[ $i != 3 && ${package_active[i]} != "${package_defaults[i]}" ]]; then alternates+=("${package_active[i]}"); fi
    done
    package_owners=() package_nodes=() package_links=() package_link_values=() package_paths=()
    for location in "${package_defaults[@]}"; do
        reserve_package_path "$location" "$location" || return 1
    done
    reserve_package_path "$HOME/.brewfile" "$HOME/.Brewfile" || return 1
    for location in "${alternates[@]}"; do
        if ! reserve_package_path "$location" ''; then
            install_log ERROR 'Cannot safely resolve a package configuration path.'
            return 1
        fi
    done
}

validate_package_destination() (
    local kind=$1 source=$2 target=$3 location i
    shopt -s nocasematch
    for i in ${package_paths[@]+"${!package_paths[@]}"}; do
        location=${package_paths[i]}
        if [ "$target" = "${package_owners[i]}" ] && [ "$source" = "$repo_dir/common/${target#"$HOME/"}" ] &&
            { [[ $kind == initial && $target != "$HOME/.config/pip/pip.conf" ]] ||
              [[ $kind == file && $target == "$HOME/.config/pip/pip.conf" ]]; }; then
            continue
        fi
        if paths_overlap_folded "$target" "$location"; then
            install_log ERROR "Installation target overlaps a declared destination for package settings: $target"
            return 1
        fi
    done
)

bun_layout_in_use() {
    local tree entry bin data=${XDG_DATA_HOME:-$HOME/.local/share}
    data=${data%/}
    absolute_path "$data" || return 0
    [[ ! ${BUN_INSTALL+x}${BUN_INSTALL_GLOBAL_DIR+x}${BUN_INSTALL_BIN+x}${BUN_INSTALL_CACHE_DIR+x} ]] || return 0
    for tree in "$HOME/.bun/install/global" "$HOME/.local/share/bun/install/global" "$data/bun/install/global"; do
        [[ ! -L $tree && ( ! -e $tree || ( -d $tree && -r $tree && -x $tree ) ) ]] || return 0
        for entry in "$tree"/* "$tree"/.[!.]* "$tree"/..?*; do
            if [[ $entry == "$tree/node_modules" && -d $entry && ! -L $entry && -r $entry && -x $entry ]]; then
                local member
                for member in "$entry"/* "$entry"/.[!.]* "$entry"/..?*; do
                    if [[ -e $member || -L $member ]]; then return 0; fi
                done
                continue
            fi
            if [[ -e $entry || -L $entry ]]; then return 0; fi
        done
    done
    local checked=$'\n'
    for bin in "$HOME/.bun/bin" "$HOME/.local/bin" "$HOME/.local/share/bun/bin" "$data/bun/bin" \
        "${XDG_BIN_HOME:-$HOME/.local/bin}" "${UV_TOOL_BIN_DIR:-$HOME/.local/bin}" "${data%/*}/bin"; do
        bin=${bin%/}
        case $checked in *$'\n'"$bin"$'\n'*) continue ;; esac
        absolute_path "$bin" && [[ ! -L $bin && ( ! -e $bin || ( -d $bin && -r $bin && -x $bin ) ) ]] || return 0
        checked+="$bin"$'\n'
        for entry in "$bin"/* "$bin"/.[!.]* "$bin"/..?*; do
            [[ -L $entry ]] || continue
            if ! walk_package_path initial "$entry"; then
                install_log INFO 'Preserving the current Bun layout because a bin link may belong to a global package or cannot be verified.'
                return 0
            fi
        done
    done
    for entry in "${UV_TOOL_BIN_DIR:-${XDG_BIN_HOME:-${data%/*}/bin}}" "${UV_TOOL_DIR:-$data/uv/tools}"; do
        entry=${entry%/}
        absolute_path "$entry" && ! paths_overlap "$entry" "$HOME/.local/share/bun" || return 0
    done
    return 1
}

skip_package_template() {
    if [[ -n ${XDG_CONFIG_HOME-} && $1 != "$HOME/.Brewfile" && $1 != "$HOME/.gitconfig.local" ]] && ! absolute_path "${XDG_CONFIG_HOME%/}"; then return 0; fi
    case $1 in
        "$HOME/.config/uv/uv.toml") [[ ${package_active[0]} != "$1" || ${UV_CONFIG_FILE+x} ]] ;;
        "$HOME/.bunfig.toml") [[ ${package_active[1]} != "$1" ]] || bun_layout_in_use ;;
        "$HOME/.config/mise/config.toml") [[ ${package_active[2]} != "$1" || ${MISE_CONFIG_DIR+x}${MISE_GLOBAL_CONFIG_FILE+x} ]] ;;
        "$HOME/.Brewfile") [[ ${package_active[3]} != "$1" ||
            -e $HOME/.brewfile || -L $HOME/.brewfile ||
            -e $HOME/.homebrew/Brewfile || -L $HOME/.homebrew/Brewfile ||
            -e ${XDG_CONFIG_HOME:-$HOME/.config}/homebrew/Brewfile ||
            -L ${XDG_CONFIG_HOME:-$HOME/.config}/homebrew/Brewfile ]] ;;
        *) return 1 ;;
    esac
}
