# shellcheck source=lib/install-output.sh
source "$repo_dir/lib/install-output.sh"
# shellcheck source=lib/install-files.sh
source "$repo_dir/lib/install-files.sh"
# shellcheck source=lib/install-platform.sh
source "$repo_dir/lib/install-platform.sh"

installer_help() {
    printf 'Usage: %s [options]\n\n%s\n\n' "${0##*/}" "$title"
    cat <<'HELP'
  -h, --help           Show this help
  -f, --force          Back up and replace differing managed files
  -n, --dry-run        Preview actions without making changes
  -v, --verbose        Show sources, absolute targets, and decisions
  -q, --quiet          Suppress routine output
      --no-color       Disable ANSI colors
      --backup         Alias for --force
      --skip-existing  Preserve existing files (default, conflicts with --force)
HELP
    case $installer in
        zsh) printf '%s\n' '      --macos          Require macOS (auto-detected by default)' \
            '      --change-shell   Change your login shell to Zsh' ;;
        ubuntu) printf '%s\n' '      --system         Include system-wide configuration (requires root)' ;;
    esac
}

installer_init() {
    installer=$1 title=$2
    shift 2
    force=0 dry_run=0 verbose=0 quiet=0 no_color=0
    local help=0 preserve=0
    macos_requested=0 change_shell=0 system_scope=0
    warnings=0 errors=0 new_files=0 updated_files=0 skipped_files=0 backups=0
    [[ ! ${NO_COLOR+x} ]] || no_color=1
    while (( $# )); do
        case $1 in
            -h|--help) help=1 ;;
            -f|--force|--backup) force=1 ;;
            -n|--dry-run) dry_run=1 ;;
            -v|--verbose) verbose=1 ;;
            -q|--quiet) quiet=1 ;;
            --no-color) no_color=1 ;;
            --skip-existing) preserve=1 ;;
            --macos) [[ $installer == zsh ]] && macos_requested=1 || invalid_option "$1" ;;
            --change-shell) [[ $installer == zsh ]] && change_shell=1 || invalid_option "$1" ;;
            --system) [[ $installer == ubuntu ]] && system_scope=1 || invalid_option "$1" ;;
            *) invalid_option "$1" ;;
        esac
        shift
    done
    (( ! (quiet && verbose) )) || invalid_option '--quiet conflicts with --verbose'
    (( ! (force && preserve) )) || invalid_option '--skip-existing conflicts with --force/--backup'
    if (( help )); then installer_help; exit 0; fi

    plan_size=0
    sections=() kinds=() sources=() targets=() scopes=() modes=()
    actions=() reasons=() stamps=() backup_files=()
    stage_dir='' stage_file='' lock='' lock_identity=''
    user_backup_run='' system_backup_run='' ubuntu_user=''
    system_backup_root=/var/backups/dotfiles
    stat_style=gnu
}

invalid_option() {
    install_log ERROR "Invalid options: $1. See --help."
    exit 2
}

installer_setup() {
    detect_platform || return 1
    if stat -f '%OLp' / >/dev/null 2>&1; then stat_style=bsd; fi
    installer_identity || return 1
}

acquire_lock() {
    local path="/tmp/.dotfiles-install-$install_uid.lock"
    if ! (umask 077; mkdir -- "$path") 2>/dev/null; then
        install_log ERROR "Cannot acquire installation lock: $path. See README.md for recovery."
        return 1
    fi
    lock=$path
    if ! read_metadata "$lock"; then
        install_log ERROR "Cannot identify newly acquired lock: $lock"
        return 1
    fi
    lock_identity="$meta_device $meta_inode"
}

installer_cleanup() {
    local status=$?
    trap - EXIT
    if ! clear_stage; then
        install_log ERROR "Could not clean up staging directory: $stage_dir"
        if (( status == 0 )); then status=1; fi
    fi
    if [[ -n $lock ]]; then
        if [[ -L $lock ]] || ! read_metadata "$lock" ||
            [[ "$meta_device $meta_inode" != "$lock_identity" ]] || ! rmdir -- "$lock"; then
            install_log ERROR "Could not safely release installation lock: $lock"
            if (( status == 0 )); then status=1; fi
        fi
    fi
    if declare -F installer_report >/dev/null; then
        installer_report "$status"
    else
        install_summary "$status"
    fi
    exit "$status"
}

report_entry() {
    local index=$1 action=${actions[$1]} detail=${reasons[$1]}
    if (( verbose )); then
        install_log INFO "Source: ${sources[index]} -> ${targets[index]} ($detail)"
    fi
    file_log "$action" "${targets[index]}" "$detail"
    case $action in
        NEW) new_files=$((new_files + 1)) ;;
        OVERWRITE) updated_files=$((updated_files + 1)) ;;
        SKIP) skipped_files=$((skipped_files + 1)) ;;
    esac
}

installer_execute() {
    local index section=''
    trap installer_cleanup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    install_heading "$title"
    if ! refresh_plan; then return 1; fi
    if (( ! dry_run )); then
        acquire_lock && refresh_plan || return 1
    fi
    for ((index = 0; index < plan_size; index++)); do
        if [[ ${actions[index]} == OVERWRITE &&
            ${sources[index]} == "$repo_dir/common/.config/atuin/config.toml" ]]; then
            install_log WARN 'Replacing the full Atuin TOML can change active database, credential paths, and sync policy. Atuin data files are untouched.'
        fi
        if (( dry_run )); then
            if [[ ${actions[index]} == OVERWRITE ]]; then backups=$((backups + 1)); fi
        elif ! backup_entry "$index"; then
            install_log ERROR "$file_error"
            return 1
        fi
    done
    if declare -F install_before_files >/dev/null; then install_before_files || return $?; fi

    for ((index = 0; index < plan_size; index++)); do
        if [[ $section != "${sections[index]}" ]]; then
            section=${sections[index]}
            install_heading "$section"
        fi
        if (( ! dry_run )) && [[ ${actions[index]} != SKIP ]] && ! publish_entry "$index"; then
            install_log ERROR "$file_error"
            return 1
        fi
        report_entry "$index"
    done
    if (( force && ! dry_run )); then
        for ((index = 0; index < plan_size; index++)); do
            if [[ ${kinds[index]} == initial ]]; then continue; fi
            if ! inspect_target "${kinds[index]}" "${targets[index]}" "${scopes[index]}" ||
                ! matches_file "${kinds[index]}" "${sources[index]}" "${targets[index]}" "${modes[index]}"; then
                install_log ERROR "Final verification failed: ${targets[index]}"
                return 1
            fi
        done
    fi
    if declare -F install_after_files >/dev/null; then install_after_files || return 1; fi
}

plan_common_user() {
    local file
    for file in .gitconfig .tmux.conf .curlrc .wgetrc .config/flake8 .config/pip/pip.conf; do
        plan_user_file 'Common configuration' "common/$file" "$file" || return 1
    done
}

plan_vim() {
    local section='Vim configuration' file major
    plan_initial_file "$section" vim/.vimrc.local .vimrc.local &&
        plan_initial_file "$section" vim/coc-settings.json .vim/coc-settings.json || return 1

    for file in config/{appearance,coc,editing,explorer,filetypes,formatting,git,languages,mappings,navigation,options,paths,plugins,project,search,sessions,tags}.vim \
            config/clang-format/legacy.vim autoload/dotvim/{format,session}.vim autoload/xolox/session.vim coc.vim; do
        plan_user_file "$section" "vim/$file" ".vim/dotvim/$file" || return 1
    done
    for major in {14..23}; do
        file="config/clang-format/v$major.vim"
        plan_user_file "$section" "vim/$file" ".vim/dotvim/$file" || return 1
    done
    plan_user_file "$section" vim/.vimrc .vimrc
}
