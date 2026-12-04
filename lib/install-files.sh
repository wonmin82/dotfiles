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
        $1 != */./* && $1 != */../* && $1 != */. && $1 != */.. ]]
}

# Walk from the root before inspecting a descendant. Keep the deepest existing
# parent for preflight writability checks and require trusted system ancestors.
inspect_parents() {
    local path=$1 scope=$2 rest component parent=''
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
        if [[ $scope == system ]] &&
            { ! read_metadata "$parent" || [[ $meta_uid != 0 ]] || (( (8#$meta_mode & 022) != 0 )); }; then
            file_error="System directory must be root-owned and protected from other writers: $parent"
            return 1
        fi
        existing_parent=$parent
    done
}

inspect_target() {
    local kind=$1 target=$2 scope=$3
    inspect_parents "$target" "$scope" || return 1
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
    local path=$1 other=$2 ancestor
    shopt -s nocasematch
    [[ $path == "$other" || $path == "$other/"* || $other == "$path/"* ]] && return 0
    for ancestor in "$path" "$other"; do
        local peer=$other
        [[ $ancestor != "$other" ]] || peer=$path
        while [[ -n $ancestor ]]; do
            if [[ $ancestor -ef $peer ]]; then return 0; fi
            ancestor=${ancestor%/*}
        done
    done
    return 1
)

reject_reserved_destination() {
    if paths_overlap "$reserved_candidate" "$1"; then
        install_log ERROR "Application configuration overlaps a protected path: $reserved_candidate ($1)"
        return 1
    fi
}

plan_entry() {
    local section=$1 kind=$2 source=$3 target=$4 scope=$5 mode=${6:-644} index
    if [[ -n ${reserved_candidate-} ]]; then
        reject_reserved_destination "$target"
        return
    fi
    if ! absolute_path "$target" || [[ $target == "$repo_dir" || $target == "$repo_dir/"* ||
            $target == "$user_backup_root" || $target == "$user_backup_root/"* ||
            $target == "$system_backup_root" || $target == "$system_backup_root/"* ]]; then
        install_log ERROR "Unsafe installation target: $target"
        return 1
    fi
    for ((index = 0; index < plan_size; index++)); do
        if [[ $kind == app || ${kinds[index]} == app ]] && paths_overlap "$target" "${targets[index]}" ||
            [[ $target == "${targets[index]}" || $target == "${targets[index]}/"* ||
                ${targets[index]} == "$target/"* ]]; then
            install_log ERROR "Conflicting installation targets: $target and ${targets[index]}"
            return 1
        fi
    done
    sections[plan_size]=$section kinds[plan_size]=$kind sources[plan_size]=$source
    targets[plan_size]=$target scopes[plan_size]=$scope modes[plan_size]=$mode
    plan_size=$((plan_size + 1))
}

plan_file() { plan_entry "$1" file "$repo_dir/$2" "$3" user; }
plan_user_file() { plan_file "$1" "$2" "$HOME/$3"; }
plan_initial_file() { plan_entry "$1" initial "$repo_dir/$2" "$HOME/$3" user; }
plan_symlink() { plan_entry "$1" link "$2" "$HOME/$3" user; }
plan_system_file() { plan_entry "$1" file "$repo_dir/$2" "$3" system; }

matches_file() {
    local kind=$1 source=$2 target=$3 mode=$4 result
    [[ $target_state != missing && $meta_uid == "$install_uid" && $meta_gid == "$install_gid" ]] || return 1
    if [[ $kind == link ]]; then
        [[ $target_state == link ]] || return 1
        read_link_target "$target" || return 2
        [[ $link_target == "$source" ]]
        return
    fi
    [[ $target_state == file && $meta_mode == "$mode" ]] || return 1
    if cmp -s -- "$source" "$target"; then return 0; else result=$?; fi
    return "$result"
}

inspect_entry() {
    local index=$1 kind source target scope mode decision=NEW detail='missing'
    kind=${kinds[index]} source=${sources[index]} target=${targets[index]}
    scope=${scopes[index]} mode=${modes[index]}
    if [[ $kind != link ]]; then
        if [[ ! -f $source || -L $source || ! -r $source ]]; then
            file_error="Missing or unreadable source: $source"
            return 1
        fi
    fi
    inspect_target "$kind" "$target" "$scope" || return 1
    if [[ $target_state != missing ]]; then
        if [[ $kind == initial ]]; then
            decision=SKIP detail='user-managed'
        elif [[ $kind == loader && $target_state == link ]]; then
            decision=SKIP detail='existing startup symlink preserved'
        elif matches_file "$kind" "$source" "$target" "$mode"; then
            decision=SKIP detail='already matches'
        elif [[ $? != 1 ]]; then
            file_error="Cannot compare managed file: $target"
            return 1
        elif (( ! force )); then
            decision=SKIP detail='existing content or metadata differs'
        else
            decision=OVERWRITE detail='verified backup required'
        fi
    fi
    if [[ $decision != SKIP ]]; then
        if [[ $scope == user && $target != "$HOME/"* ]] &&
            { ! read_metadata "$existing_parent" || [[ $meta_uid != "$install_uid" ]] ||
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
    for ((index = 0; index < plan_size; index++)); do
        if ! inspect_entry "$index"; then
            install_log ERROR "$file_error"
            return 1
        fi
    done
    validate_backup_roots
}

validate_backup_roots() {
    local index scope root checked_user=0 checked_system=0
    for ((index = 0; index < plan_size; index++)); do
        [[ ${actions[index]} == OVERWRITE ]] || continue
        scope=${scopes[index]}
        if [[ $scope == system ]]; then
            (( checked_system == 0 )) || continue
            checked_system=1 root=$system_backup_root
        else
            (( checked_user == 0 )) || continue
            checked_user=1 root=$user_backup_root
        fi
        if ! inspect_parents "$root" "$scope"; then
            install_log ERROR "$file_error"
            return 1
        fi
        if [[ -L $root || ( -e $root && ! -d $root ) ]] ||
            { [[ -d $root ]] && { ! read_metadata "$root" ||
                [[ $meta_uid != "$install_uid" || $meta_mode != 700 || ! -w $root || ! -x $root ]]; }; } ||
            { [[ ! -d $root ]] && [[ ! -w $existing_parent ]]; }; then
            install_log ERROR "Backup directory must be writable, installer-owned, and mode 0700: $root"
            return 1
        fi
    done
}

verify_original() {
    local index=$1 target=${targets[$1]}
    inspect_target "${kinds[index]}" "$target" "${scopes[index]}" || return 1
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
    local root=$1 scope=$2
    inspect_parents "$root" "$scope" || return 1
    file_error="Cannot create a private backup directory under $root"
    if [[ ! -d $root ]]; then
        (umask 077; mkdir -p -- "$root") || return 1
    fi
    [[ ! -L $root ]] && read_metadata "$root" &&
        [[ $meta_mode == 700 && $meta_uid == "$install_uid" ]] || return 1
    backup_run=$(mktemp -d "$root/run.XXXXXXXX") || return 1
    (umask 077; printf 'type\toriginal (shell quoted)\tbackup (shell quoted)\n' > "$backup_run/manifest.txt") || return 1
    install_log INFO "Backup directory: $backup_run (see manifest.txt for recovery paths)"
}

backup_entry() {
    local index=$1 target=${targets[$1]} scope=${scopes[$1]} relative
    local run copy original_type
    [[ ${actions[index]} == OVERWRITE ]] || return 0
    verify_original "$index" || return 1
    original_type=$target_state
    if [[ $scope == system ]]; then
        if [[ -z $system_backup_run ]]; then
            open_backup "$system_backup_root" system || return 1
            system_backup_run=$backup_run
        fi
        relative="system${target}" run=$system_backup_run
    else
        if [[ -z $user_backup_run ]]; then
            open_backup "$user_backup_root" user || return 1
            user_backup_run=$backup_run
        fi
        run=$user_backup_run
        if [[ $target == "$HOME/"* ]]; then
            relative="home/${target#"$HOME"/}"
        else
            relative="external/$index/${target##*/}"
        fi
    fi
    copy="$run/$relative"
    file_error="Cannot back up $target to $copy"
    backup_files[index]=$copy
    if ! (umask 077; mkdir -p -- "${copy%/*}" && cp -pP -- "$target" "$copy") ||
        ! verify_backup "$index"; then
        if [[ -f $copy || -L $copy ]]; then
            rm -f -- "$copy" || install_log WARN "Could not remove unverified backup: $copy"
        fi
        return 1
    fi
    file_error="Cannot record backup in $run/manifest.txt"
    printf '%s\t%q\t%q\n' "$original_type" "$target" "$copy" >> "$run/manifest.txt" || return 1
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
    local scope=${scopes[$1]} action=${actions[$1]} dir mode=${modes[$1]}
    dir=${target%/*}
    [[ -n $dir ]] || dir=/
    verify_original "$index" || return 1
    file_error="Cannot stage $target"
    (umask 022; mkdir -p -- "$dir") || return 1
    inspect_parents "$target" "$scope" || return 1
    stage_dir=$(mktemp -d "$dir/.dotfiles-stage.XXXXXXXX") || return 1
    stage_file="$stage_dir/${target##*/}"
    if [[ $kind == link ]]; then
        ln -s -- "$source" "$stage_file" || return 1
    else
        cp -- "$source" "$stage_file" && chmod "$mode" "$stage_file" || return 1
    fi
    read_metadata "$stage_file" || return 1
    if [[ $meta_gid != "$install_gid" ]]; then chgrp -h "$install_gid" "$stage_file" || return 1; fi

    verify_original "$index" || return 1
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
    inspect_target "$kind" "$target" "$scope" && matches_file "$kind" "$source" "$target" "$mode"
}
