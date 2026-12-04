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
HELP
    case $1 in
        zsh) printf '%s\n' '      --change-shell   Change your login shell to Zsh' ;;
        ubuntu) printf '%s\n' '      --system         Install system configuration only (requires root)' ;;
    esac
}

installer_init() {
    local installer=$1
    title=$2
    shift 2
    force=0 dry_run=0 verbose=0 quiet=0 no_color=0
    local help=0
    change_shell=0 system_scope=0
    warnings=0 errors=0 new_files=0 updated_files=0 skipped_files=0 backups=0
    [[ ! ${NO_COLOR+x} ]] || no_color=1
    while (( $# )); do
        case $1 in
            -h|--help) help=1 ;;
            -f|--force) force=1 ;;
            -n|--dry-run) dry_run=1 ;;
            -v|--verbose) verbose=1 ;;
            -q|--quiet) quiet=1 ;;
            --no-color) no_color=1 ;;
            --change-shell) [[ $installer == zsh ]] && change_shell=1 || invalid_option "$1" ;;
            --system) [[ $installer == ubuntu ]] && system_scope=1 || invalid_option "$1" ;;
            *) invalid_option "$1" ;;
        esac
        shift
    done
    (( ! (quiet && verbose) )) || invalid_option '--quiet conflicts with --verbose'
    if (( help )); then installer_help "$installer"; exit 0; fi

    plan_size=0
    sections=() kinds=() sources=() targets=() declared_targets=()
    actions=() reasons=() stamps=() backup_files=()
    stage_dir='' stage_file='' lock='' lock_identity=''
    backup_run=''
    readonly system_backup_root=/var/backups/dotfiles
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
    backup_root="$HOME/.dotfiles-backup"
    if (( system_scope )); then backup_root=$system_backup_root; fi
}

acquire_lock() {
    local path="/tmp/.dotfiles-install-$EUID.lock"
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
    install_summary "$status"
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
    local finish=$1 index section=''
    trap installer_cleanup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    install_heading "$title"
    refresh_plan || return 1
    if (( ! dry_run )); then acquire_lock && refresh_plan || return 1; fi
    for ((index = 0; index < plan_size; index++)); do
        if [[ ${reasons[index]} == 'existing startup symlink preserved' ]]; then
            install_log WARN "Preserving existing startup symlink: ${targets[index]}"
        fi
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
            if ! inspect_target "${kinds[index]}" "${targets[index]}" ||
                ! matches_file "${kinds[index]}" "${sources[index]}" "${targets[index]}"; then
                install_log ERROR "Final verification failed: ${targets[index]}"
                return 1
            fi
        done
    fi
    if [[ -n $finish ]]; then "$finish" || return 1; fi
}

plan_common_user() {
    local collection=$1 file
    for file in .gitconfig .tmux.conf .curlrc .wgetrc .config/flake8 .config/pip/pip.conf; do
        declare_user_file "$collection" 'Common configuration' "common/$file" "$file" || return 1
    done
}

# These plan functions also supply the reserved home destinations for app overrides.
plan_cygwin_user() {
    local collection=$1 file
    for file in .bash_profile .bashrc .inputrc .startxwinrc .minttyrc .gitconfig .tmux.conf; do
        declare_user_file "$collection" 'Cygwin configuration' "cygwin/$file" "$file" || return 1
    done
}

plan_synology_user() {
    local collection=$1 file
    for file in .gitconfig .wgetrc .curlrc; do
        declare_user_file "$collection" 'Synology configuration' "common/$file" "$file" || return 1
    done
    declare_user_file "$collection" 'Synology configuration' synology/.tmux.conf .tmux.conf
}

plan_ubuntu_user() {
    local collection=$1 section='Ubuntu user configuration' file
    plan_common_user "$collection" || return 1
    for file in .bash_aliases .inputrc .clang-format .axelrc; do
        declare_user_file "$collection" "$section" "ubuntu/$file" "$file" || return 1
    done
    declare_user_file "$collection" "$section" ubuntu/keyringrc.cfg .config/python_keyring/keyringrc.cfg &&
        declare_user_file "$collection" "$section" ubuntu/fonts.conf .config/fontconfig/fonts.conf
}

plan_vim() {
    local collection=$1 LC_ALL=C section='Vim configuration' file directory count
    declare_target "$collection" "$section" initial vim/.vimrc.local "$HOME/.vimrc.local" &&
        declare_target "$collection" "$section" initial vim/coc-settings.json "$HOME/.vim/coc-settings.json" || return 1

    if [[ $collection == plan ]]; then
        if [[ -L $repo_dir/vim || -L $repo_dir/vim/autoload ]]; then
            install_log ERROR 'Vim source directories must be real directories.'
            return 1
        fi
        if [[ ! -f $repo_dir/vim/config/clang-format/legacy.vim ]]; then
            install_log ERROR 'Missing required Vim formatter defaults.'
            return 1
        fi
    fi
    for directory in config config/clang-format autoload/dotvim autoload/xolox; do
        if [[ ! -d $repo_dir/vim/$directory || -L $repo_dir/vim/$directory ]]; then
            [[ $collection == plan ]] || continue
            install_log ERROR "Missing or unsafe Vim runtime directory: $repo_dir/vim/$directory"
            return 1
        fi
        count=0
        for file in "$repo_dir/vim/$directory/"*.vim; do
            [[ -e $file || -L $file ]] || continue
            case ${file##*/} in
                *.bak.vim|*.tmp.vim|*~.vim) continue ;;
            esac
            declare_user_file "$collection" "$section" "vim/${file#"$repo_dir/vim/"}" ".vim/dotvim/${file#"$repo_dir/vim/"}" || return 1
            count=$((count + 1))
        done
        if [[ $collection == plan ]] && (( ! count )); then
            install_log ERROR "No Vim runtime files found in $repo_dir/vim/$directory."
            return 1
        fi
    done
    declare_user_file "$collection" "$section" vim/coc.vim .vim/dotvim/coc.vim &&
        declare_user_file "$collection" "$section" vim/.vimrc .vimrc
}


plan_ubuntu_system() {
    local collection=$1 home=$2 section='Ubuntu system configuration' file
    if [[ -n $home ]]; then
        declare_target "$collection" "$section" file common/.config/pip/pip.conf "$home/.config/pip/pip.conf" &&
            declare_target "$collection" "$section" file ubuntu/fonts.conf "$home/.config/fontconfig/fonts.conf" || return 1
    fi
    declare_target "$collection" "$section" file ubuntu/local.conf /etc/fonts/local.conf || return 1
    for file in preferences.d/{ppa,runit,docker,llvm} apt.conf.d/{99dpkg-options,99retries}; do
        declare_target "$collection" "$section" file "ubuntu/$file" "/etc/apt/$file" || return 1
    done
}
