# BSD and GNU stat both report the link itself unless explicitly asked to follow it.
read_metadata() {
    local path=$1 record
    if [[ $stat_style == bsd ]]; then
        record=$(stat -f '%d|%i|%u|%g|%OLp|%l|%m|%z|%c' "$path" 2>/dev/null) || return 1
    else
        record=$(stat -c '%d|%i|%u|%g|%a|%h|%y|%s|%z' -- "$path" 2>/dev/null) || return 1
    fi
    local ignored
    IFS='|' read -r meta_device meta_inode meta_uid meta_gid meta_mode meta_links meta_mtime ignored <<< "$record" || return 1
    [[ $meta_mode =~ ^[0-7]+$ ]] || return 1
    metadata=$record
}

absolute_path() {
    [[ $1 == /* && $1 != / && $1 != */ && $1 != *//* &&
        $1 != */./* && $1 != */../* && $1 != */. && $1 != */.. && $1 != *[[:cntrl:]]* ]]
}

# Walk from the root before inspecting a descendant. Keep the deepest existing
# parent for preflight writability checks and require trusted system ancestors.
inspect_parents() {
    local path=$1 rest component parent=''
    rest=${path#/}
    existing_parent=/
    while [[ $rest == */* ]]; do
        component=${rest%%/*}
        rest=${rest#*/}
        parent="$parent/$component"
        if [[ -L $parent || ( -e $parent && ! -d $parent ) ]]; then
            file_error="Unsafe parent directory: $parent"
            return 1
        fi
        if [[ ! -d $parent ]]; then break; fi
        if [[ ! -x $parent ]]; then
            file_error="Cannot traverse directory: $parent"
            return 1
        fi
        if (( system_scope )) &&
            { ! read_metadata "$parent" || [[ $meta_uid != 0 ]] || (( (8#$meta_mode & 022) != 0 )); }; then
            file_error="System directory must be root-owned and protected from other writers: $parent"
            return 1
        fi
        existing_parent=$parent
    done
}

inspect_target() {
    local kind=$1 target=$2
    inspect_parents "$target" || return 1
    target_state=missing
    target_stamp=''
    if [[ -L $target ]]; then
        if [[ $kind != link && $kind != initial && ( $kind != loader || $force == 1 ) ]]; then
            file_error="Expected a regular file, found a symbolic link: $target"
            return 1
        fi
        target_state='link'
    elif [[ -f $target ]]; then
        target_state='file'
    elif [[ -e $target ]]; then
        file_error="Expected a file, found an unsupported file type: $target"
        return 1
    fi
    if [[ $target_state != missing ]]; then
        if ! read_metadata "$target"; then
            file_error="Cannot inspect target metadata: $target"
            return 1
        fi
        if [[ $kind == app && $meta_links != 1 ]]; then
            file_error="Application configuration must be a single-link regular file: $target"
            return 1
        fi
        if [[ $kind != initial && ! ( $kind == loader && $target_state == link ) ]]; then
            if [[ $meta_uid != "$EUID" ]] ||
                { [[ $target_state == file ]] && (( (8#$meta_mode & 07022) != 0 )); }; then
                file_error="Unsafe owner or permissions on managed target: $target"
                return 1
            fi
        fi
        target_stamp="$target_state $metadata"
    fi
}

read_link_target() {
    # A sentinel keeps command substitution from dropping newlines in the link.
    local value
    value=$(readlink "$1" && printf '.') || return 1
    link_target=${value%$'\n.'}
}

# Case-fold the ASCII managed names even when a path is absent. Existing
# ancestors are compared by identity to catch equivalent filesystem spellings.
paths_overlap() (
    shopt -s nocasematch
    paths_overlap_folded "$@"
)

paths_overlap_folded() {
    local path=$1 other=$2 ancestor
    [[ $path == "$other" || $path == "$other/"* || $other == "$path/"* ]] && return 0
    for ancestor in "$path" "$other"; do
        local peer=$other
        [[ $ancestor != "$other" ]] || peer=$path
        [[ -e $peer ]] || continue
        while [[ $ancestor == /* && $ancestor != / ]]; do
            if [[ $ancestor -ef $peer ]]; then return 0; fi
            ancestor=${ancestor%/*}
        done
    done
    # Paths with the same remaining components can share a physical parent.
    while [[ $path == /* && $other == /* && ${path##*/} == "${other##*/}" ]]; do
        path=${path%/*} other=${other%/*}
        if [[ -n $path && -n $other && $path -ef $other ]]; then return 0; fi
    done
    return 1
}

internal_path() (
    local path="$1/"
    shopt -s nocasematch
    [[ $path == */.dotfiles-backup/* || $path == */.dotfiles-install-*/* ||
        $path == */.dotfiles-stage.*/* || $path == */.dotfiles-mac-backup.*/* ||
        $path == */.dotfiles-zsh-backup.*/* || $path == */.dotvim-backup.*/* ||
        $path == */.dotfiles-mac-install-lock/* || $path == */.dotfiles-zsh-install-lock/* ||
        $path == */.dotvim-install-lock/* ]]
)

validate_destination_path() {
    local target=$1
    if ! absolute_path "$target" || internal_path "$target" ||
        paths_overlap "$target" "$repo_dir" || paths_overlap "$target" "$system_backup_root"; then
        install_log ERROR "Unsafe installation target: $target"
        return 1
    fi
}

inspect_source() {
    local path=$1 kind=$2 relative=${1#"$repo_dir/"} parent=$repo_dir
    if [[ $path != "$repo_dir/"* ]] || ! absolute_path "/$relative"; then
        file_error="Source must be inside the checkout: $path"
        return 1
    fi
    while [[ $relative == */* ]]; do
        parent="$parent/${relative%%/*}"
        relative=${relative#*/}
        if [[ -L $parent || ! -d $parent || ! -x $parent ]]; then
            file_error="Missing or unsafe source directory: $parent"
            return 1
        fi
    done
    if [[ ! -L $path && -r $path ]] &&
        [[ ( $kind == tree && -d $path && -x $path ) || ( $kind == file && -f $path ) ]]; then
        return 0
    fi
    file_error="Missing or unreadable source: $path"
    return 1
}

plan_entry() {
    local section=$1 kind=$2 source=$3 target=$4 index case_sensitive=0
    validate_destination_path "$target" || return 1
    validate_package_destination "$kind" "$source" "$target" || return 1
    # Do not compare the identities of static links with their managed referents.
    if ! shopt -q nocasematch; then case_sensitive=1; shopt -s nocasematch; fi
    for ((index = 0; index < plan_size; index++)); do
        if [[ $kind == app || ${kinds[index]} == app ]] && paths_overlap "$target" "${targets[index]}" ||
            [[ $target == "${targets[index]}" || $target == "${targets[index]}/"* ||
                ${targets[index]} == "$target/"* ]]; then
            break
        fi
    done
    if (( case_sensitive )); then shopt -u nocasematch; fi
    if (( index < plan_size )); then
        install_log ERROR "Conflicting installation targets: $target and ${targets[index]}"
        return 1
    fi
    sections[plan_size]=$section kinds[plan_size]=$kind sources[plan_size]=$source
    targets[plan_size]=$target
    plan_size=$((plan_size + 1))
}

matches_file() {
    local kind=$1 source=$2 target=$3 result
    [[ $target_state != missing ]] || return 1
    if (( system_scope )) && [[ $meta_gid != "$install_gid" || $meta_mode != 644 ]]; then return 1; fi
    if [[ $kind == link ]]; then
        [[ $target_state == link ]] || return 1
        read_link_target "$target" || return 2
        [[ $link_target == "$source" ]]
        return
    fi
    [[ $target_state == file ]] || return 1
    if [[ $target == "$atuin_target" && -n $atuin_selection ]]; then
        cmp -s -- "$target" - < <(cat -- "$source" && printf '%s\n' "$atuin_selection")
        return
    fi
    if cmp -s -- "$source" "$target"; then return 0; else result=$?; fi
    return "$result"
}

inspect_entry() {
    local index=$1 kind source target decision=NEW detail='missing' selection_status=0
    kind=${kinds[index]} source=${sources[index]} target=${targets[index]}
    if [[ $kind != link ]]; then inspect_source "$source" file || return 1; fi
    inspect_target "$kind" "$target" || return 1
    if [[ $target == "$atuin_target" ]]; then
        atuin_selection=$(atuin_install_selection) || selection_status=$?
        if (( selection_status != 0 )) &&
            { (( selection_status != 3 || force )) || [[ $target_state != file ]]; }; then
            atuin_selection=''
        fi
    fi
    if [[ $target_state != missing ]]; then
        if [[ $kind == initial ]]; then
            decision=SKIP detail='user-managed'
        elif [[ $kind == loader && $target_state == link ]]; then
            decision=SKIP detail='existing startup symlink preserved'
        elif matches_file "$kind" "$source" "$target"; then
            decision=SKIP detail='already matches'
        elif [[ $? != 1 ]]; then
            file_error="Cannot compare managed file: $target"
            return 1
        elif [[ $target == "$atuin_target" && -n $atuin_selection ]] && (( ! force )) &&
            cmp -s -- "$source" "$target"; then
            decision=SKIP detail='managed base configuration'
        elif (( ! force )); then
            decision=SKIP detail='existing content or metadata differs'
        else
            decision=OVERWRITE detail='verified backup required'
        fi
    fi
    if [[ $target == "$atuin_target" && -n $atuin_selection && $decision != SKIP ]]; then
        detail="$detail; selects verified managed theme"
    fi
    if [[ $decision != SKIP ]]; then
        if (( ! system_scope )) && [[ $target != "$HOME/"* ]] &&
            { ! read_metadata "$existing_parent" || [[ $meta_uid != "$EUID" ]] ||
                (( (8#$meta_mode & 022) != 0 )); }; then
            file_error="External target requires an installer-owned directory protected from other writers: $target"
            return 1
        fi
        if [[ ! -w $existing_parent || ( $target_state == file && ! -r $target ) ]]; then
            file_error="Insufficient permissions to read or install: $target"
            return 1
        fi
    fi
    actions[index]=$decision reasons[index]=$detail stamps[index]=$target_stamp
}

refresh_plan() {
    local index
    package_paths_stable || { install_log ERROR 'Package configuration paths changed.'; return 1; }
    for ((index = 0; index < plan_size; index++)); do
        if ! inspect_entry "$index"; then
            install_log ERROR "$file_error"
            return 1
        fi
    done
    for ((index = 0; index < plan_size; index++)); do
        if [[ ${actions[index]} == OVERWRITE ]]; then
            validate_backup_root || { install_log ERROR "$file_error"; return 1; }
            break
        fi
    done
}

validate_backup_root() {
    local root=$backup_root
    inspect_parents "$root" || return 1
    file_error="Backup directory must be writable, installer-owned, and mode 0700: $root"
    if [[ -e $root || -L $root ]]; then
        [[ -d $root && ! -L $root && -w $root && -x $root ]] && read_metadata "$root" &&
            [[ $meta_uid == "$EUID" && $meta_mode == 700 ]]
    else
        [[ -w $existing_parent ]]
    fi
}

verify_original() {
    local index=$1 target=${targets[$1]}
    inspect_target "${kinds[index]}" "$target" || return 1
    if [[ $target_stamp != "${stamps[index]}" ]]; then
        file_error="Target changed after planning: $target"
        return 1
    fi
}

verify_backup() {
    local index=$1 target=${targets[$1]} copy=${backup_files[$1]}
    local original_mode original_uid original_gid original_mtime original_link
    verify_original "$index" || return 1
    original_mode=$meta_mode original_uid=$meta_uid original_gid=$meta_gid original_mtime=$meta_mtime
    file_error="Cannot verify backup against the original: $target"
    if [[ $target_state == link ]]; then
        [[ -L $copy ]] && read_link_target "$target" || return 1
        original_link=$link_target
        read_link_target "$copy" && [[ $link_target == "$original_link" ]] || return 1
    else
        [[ -f $copy && ! -L $copy ]] && cmp -s -- "$target" "$copy" || return 1
    fi
    read_metadata "$copy" &&
        [[ $meta_mode == "$original_mode" && $meta_uid == "$original_uid" && $meta_gid == "$original_gid" ]] &&
        [[ $target_state == link || $meta_mtime == "$original_mtime" ]]
}

open_backup() {
    local root=$backup_root
    validate_backup_root || return 1
    file_error="Cannot create a private backup directory under $root"
    if [[ ! -d $root ]]; then
        (umask 077; mkdir -p -- "$root") || return 1
    fi
    [[ ! -L $root ]] && read_metadata "$root" &&
        [[ $meta_mode == 700 && $meta_uid == "$EUID" ]] || return 1
    backup_run=$(mktemp -d "$root/run.XXXXXXXX") || return 1
    (umask 077; printf 'type\toriginal (shell quoted)\tbackup (shell quoted)\n' > "$backup_run/manifest.txt") || return 1
    install_log INFO "Backup directory: $backup_run (see manifest.txt for recovery paths)"
}

backup_entry() {
    local index=$1 target=${targets[$1]} relative copy original_type
    [[ ${actions[index]} == OVERWRITE ]] || return 0
    verify_original "$index" || return 1
    original_type=$target_state
    if [[ -z $backup_run ]]; then open_backup || return 1; fi
    if (( system_scope )); then
        relative="system${target}"
    elif [[ $target == "$HOME/"* ]]; then
        relative="home/${target#"$HOME"/}"
    else
        relative="external/$index/${target##*/}"
    fi
    copy="$backup_run/$relative"
    file_error="Cannot back up $target to $copy"
    backup_files[index]=$copy
    if ! (umask 077; mkdir -p -- "${copy%/*}" && cp -pP -- "$target" "$copy") ||
        ! verify_backup "$index"; then
        if [[ -f $copy || -L $copy ]]; then
            rm -f -- "$copy" || install_log WARN "Could not remove unverified backup: $copy"
        fi
        return 1
    fi
    file_error="Cannot record backup in $backup_run/manifest.txt"
    printf '%s\t%q\t%q\n' "$original_type" "$target" "$copy" >> "$backup_run/manifest.txt" || return 1
    backups=$((backups + 1))
    file_log BACKUP "$target" "$copy"
}

clear_stage() {
    if [[ -n $stage_file ]]; then rm -f -- "$stage_file" || return 1; fi
    if [[ -n $stage_dir ]]; then rmdir -- "$stage_dir" || return 1; fi
    stage_file='' stage_dir=''
}

publish_entry() {
    local index=$1 target=${targets[$1]} source=${sources[$1]} kind=${kinds[$1]}
    local action=${actions[$1]} dir selection mode=644 group=$install_gid
    dir=${target%/*}
    [[ -n $dir ]] || dir=/
    verify_original "$index" || return 1
    if (( ! system_scope )) && [[ $action == OVERWRITE ]]; then
        group=$meta_gid
        if [[ $target_state == file && $kind != link ]]; then mode=$meta_mode; fi
    fi
    file_error="Cannot stage $target"
    (umask 022; mkdir -p -- "$dir") || return 1
    inspect_parents "$target" || return 1
    stage_dir=$(mktemp -d "$dir/.dotfiles-stage.XXXXXXXX") || return 1
    stage_file="$stage_dir/${target##*/}"
    if [[ $kind == link ]]; then
        ln -s -- "$source" "$stage_file" || return 1
    else
        inspect_source "$source" file && cp -- "$source" "$stage_file" || return 1
        if [[ $target == "$atuin_target" && -n $atuin_selection ]]; then
            chmod u+w "$stage_file" && printf '%s\n' "$atuin_selection" >> "$stage_file" || return 1
        fi
        chmod "$mode" "$stage_file" || return 1
    fi
    read_metadata "$stage_file" || return 1
    if [[ $meta_gid != "$group" ]]; then chgrp -h "$group" "$stage_file" || return 1; fi

    if [[ $target == "$atuin_target" && -n $atuin_selection ]]; then
        file_error="Atuin theme or configuration path changed during installation: $target"
        selection=$(atuin_install_selection) && [[ $selection == "$atuin_selection" ]] || return 1
    fi
    verify_original "$index" || return 1
    package_paths_stable || { file_error="Package configuration paths changed during installation."; return 1; }
    if [[ $kind == initial && $source == "$repo_dir/common/"* ]] && skip_package_template "$target"; then
        file_error="Package layout changed during installation. Inspect your existing configuration."
        return 1
    fi
    if [[ $action == NEW ]]; then
        # Link by basename into the parent. An existing destination, including
        # a directory or a dangling symlink, makes ln fail without overwriting.
        file_error="Cannot publish new file (the target may now exist): $target"
        if [[ $stat_style == bsd ]]; then
            ln -P -- "$stage_file" "$dir/" || return 1
        else
            ln -- "$stage_file" "$dir/" || return 1
        fi
    else
        verify_backup "$index" && verify_original "$index" || return 1
        file_error="Cannot replace $target (backup: ${backup_files[index]})"
        if [[ $stat_style == bsd ]]; then
            # Passing the parent fixes the basename before rename. A directory
            # appearing at the destination cannot turn into a container.
            mv -fh -- "$stage_file" "$dir/" || return 1
        else
            mv -fT -- "$stage_file" "$target" || return 1
        fi
    fi
    file_error="Cannot remove temporary files for $target"
    clear_stage || return 1
    file_error="Installed file did not pass verification: $target"
    inspect_target "$kind" "$target" && [[ $meta_gid == "$group" ]] &&
        { [[ $kind == link ]] || [[ $meta_mode == "$mode" ]]; } &&
        matches_file "$kind" "$source" "$target"
}
