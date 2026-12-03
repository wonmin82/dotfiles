#!/usr/bin/env bash

set -euo pipefail

usage() {
    printf 'Usage: %s [--macos] [--backup | --skip-existing] [--apply-atuin-config] [--dry-run]\n' "${0##*/}"
    printf 'Use --macos to install macOS settings without changing the login shell.\n'
    printf 'Use --apply-atuin-config to back up and replace an existing Atuin config in full.\n'
}

macos=0
backup_requested=0
skip_existing=0
apply_atuin=0
dry_run=0
while (( $# )); do
    case "$1" in
        --macos) macos=1 ;;
        --backup) backup_requested=1 ;;
        --skip-existing) skip_existing=1 ;;
        --apply-atuin-config) apply_atuin=1 ;;
        --dry-run) dry_run=1 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
    shift
done
if (( backup_requested && skip_existing )); then
    usage >&2
    exit 2
fi
script_dir="$(cd -- "$(dirname -- "$0")" && pwd -P)"
source "$script_dir/lib/install-output.sh"
os="$(uname -s)"
terminals=(xterm-256color screen-256color tmux-256color)
entries=()
change_shell=0
if (( macos )); then
    if [[ $os != Darwin ]]; then
        printf 'The --macos option requires macOS.\n' >&2
        exit 1
    fi
    entries+=('file:homebrew.zsh:.zsh/homebrew.zsh' 'file:.zprofile.macos:.zsh/.zprofile')
    entries+=('file:iterm2.zsh:.zsh/iterm2.zsh')
else
    for terminal in "${terminals[@]}"; do
        for platform in ubuntu-linux-gnu pc-linux-gnu apple-darwin26.0; do
            entries+=("file:.zkbd/$terminal-$platform:.zsh/.zkbd/$terminal-$platform")
        done
        entries+=("link:.zsh/.zkbd/$terminal-ubuntu-linux-gnu:.zsh/.zkbd/$terminal-unknown-linux-gnu")
    done

    current_user="$(id -un)"
    if [[ $os == Darwin ]]; then
        current_shell="$(dscacheutil -q user -a name "$current_user" | awk '$1 == "shell:" { print $2 }')"
    else
        current_shell="$(awk -F: -v user="$current_user" '$1 == user { print $7; exit }' /etc/passwd)"
    fi
    if [[ -z "$current_shell" ]]; then
        printf 'Could not determine the login shell for %s\n' "$current_user" >&2
        exit 1
    fi
    if [[ ${current_shell##*/} != zsh ]]; then
        if [[ -e /etc/synoinfo.conf ]]; then
            entries+=('file:.profile.synology:.profile')
        else
            change_shell=1
        fi
    fi
fi

# Install ZDOTDIR and its configuration before enabling its loader.
entries+=('file:cli-tools.zsh:.zsh/cli-tools.zsh' 'file:.zshrc:.zsh/.zshrc' 'file:.zshenv:.zshenv')

lock="$HOME/.dotfiles-zsh-install-lock"
staged=''
app_stage_dir=''
backup=''
clear_app_stage() {
    if [[ -n "$app_stage_dir" ]]; then
        if [[ -n "$staged" ]]; then
            rm -f -- "$staged" || return 1
        fi
        rmdir -- "$app_stage_dir" || return 1
        staged=''
        app_stage_dir=''
    fi
}
cleanup() {
    local failed=0
    if [[ -n "$app_stage_dir" ]]; then
        clear_app_stage || failed=1
    elif [[ -n "$staged" ]]; then
        rm -f -- "$staged" || failed=1
    fi
    rmdir -- "$lock" || failed=1
    return "$failed"
}

if (( ! dry_run )); then
    if ! mkdir -- "$lock"; then
        printf 'Cannot acquire the Zsh configuration install lock at %s\n' "$lock" >&2
        exit 1
    fi
    trap cleanup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
fi

target_dirs=("$HOME/.zsh")
if (( ! macos )); then
    target_dirs+=("$HOME/.zsh/.zkbd")
fi
for dir in "${target_dirs[@]}"; do
    if [[ -L "$dir" || ( -e "$dir" && ! -d "$dir" ) ]]; then
        printf 'Expected a real directory at %s\n' "$dir" >&2
        exit 1
    fi
done

for entry in "${entries[@]}"; do
    kind="${entry%%:*}"
    paths="${entry#*:}"
    source_file="$script_dir/zsh/${paths%%:*}"
    target="$HOME/${paths#*:}"
    if [[ $kind != link && ! -f "$source_file" ]]; then
        printf 'Missing source file %s\n' "$source_file" >&2
        exit 1
    fi
    if [[ $kind == link && -L "$target" ]]; then
        continue
    fi
    if (( macos && skip_existing )) && [[ $target == "$HOME/.zshenv" && -L "$target" ]]; then
        continue
    fi
    if [[ -L "$target" || ( -e "$target" && ! -f "$target" ) ]]; then
        printf 'Expected a regular file at %s\n' "$target" >&2
        exit 1
    fi
done

would_install_zshenv=0
for entry in "${entries[@]}"; do
    kind="${entry%%:*}"
    paths="${entry#*:}"
    source_path="${paths%%:*}"
    relative="${paths#*:}"
    target="$HOME/$relative"
    action=NEW
    detail=''
    if (( macos && skip_existing )) && [[ $relative == .zshenv && -L "$target" ]]; then
        report_file SKIP "$target" 'existing symbolic link' "$dry_run"
        continue
    fi
    if [[ $kind != link ]]; then
        source_path="$script_dir/zsh/$source_path"
        if [[ -f "$target" ]] && cmp -s "$source_path" "$target"; then
            report_file SKIP "$target" 'already matches' "$dry_run"
            continue
        fi
    else
        source_path="$HOME/$source_path"
        if [[ -L "$target" && $(readlink "$target") == "$source_path" ]]; then
            report_file SKIP "$target" 'already matches' "$dry_run"
            continue
        fi
    fi

    if [[ -e "$target" || -L "$target" ]]; then
        if (( skip_existing )); then
            report_file SKIP "$target" 'existing file differs' "$dry_run"
            continue
        fi
        action=OVERWRITE
        if (( backup_requested )); then
            if (( dry_run )); then
                detail='backup planned'
            else
                if [[ -z "$backup" ]]; then
                    backup="$(mktemp -d "$HOME/.dotfiles-zsh-backup.XXXXXXXX")"
                    printf 'Saving previous configuration in %s\n' "$backup"
                fi
                backup_file="$backup/$relative"
                mkdir -p -- "$(dirname -- "$backup_file")"
                cp -pP -- "$target" "$backup_file"
                detail="backup at $backup_file"
            fi
        fi
    fi
    if (( dry_run )); then
        if [[ $relative == .zshenv ]]; then
            would_install_zshenv=1
        fi
        report_file "$action" "$target" "$detail" "$dry_run"
        continue
    fi

    dir="$(dirname -- "$target")"
    mkdir -p -- "$dir"
    if [[ $kind != link ]]; then
        staged="$(mktemp "$dir/.dotfiles-zsh.XXXXXXXX")"
        cp -- "$source_path" "$staged"
        chmod 644 "$staged"
        mv -f -- "$staged" "$target"
        staged=''
    else
        ln -sfn -- "$source_path" "$target"
    fi
    report_file "$action" "$target" "$detail"
done

install_app_config() {
    local source_file="$1" target="$2" preserve_detail="$3" replace="${4:-0}"
    local dir="${target%/*}" filename="${target##*/}" backup_file='' action=NEW detail=''

    app_error='managed config source is missing or unreadable'
    [[ -f "$source_file" && -r "$source_file" ]] || return 1
    if [[ -e "$target" || -L "$target" ]]; then
        app_error='config target is neither a regular file nor a symbolic link'
        [[ -f "$target" || -L "$target" ]] || return 1
        if [[ -f "$target" && ! -L "$target" ]] && cmp -s "$source_file" "$target"; then
            report_file SKIP "$target" 'already matches' "$dry_run"
            return
        fi
        if (( ! replace )); then
            report_file SKIP "$target" "$preserve_detail" "$dry_run"
            return
        fi
        app_error='target must be a regular file. Apply the settings at the confirmed path manually'
        [[ -f "$target" && ! -L "$target" ]] || return 1
        action=OVERWRITE
        detail='backup and full replacement planned'
    fi
    if (( dry_run )); then
        report_file "$action" "$target" "$detail" "$dry_run"
        return
    fi

    app_error='cannot create the config directory'
    mkdir -p -- "$dir" 2>/dev/null || return 1
    app_error='cannot create a temporary directory for the config'
    app_stage_dir=$(mktemp -d "$dir/.dotfiles-zsh.XXXXXXXX" 2>/dev/null) || return 1
    staged="$app_stage_dir/$filename"
    app_error='cannot stage the config file'
    cp -- "$source_file" "$staged" 2>/dev/null && chmod 644 "$staged" 2>/dev/null || return 1

    if [[ $action == OVERWRITE ]]; then
        app_error='cannot back up the existing Atuin config'
        if [[ -z "$backup" ]]; then
            backup=$(mktemp -d "$HOME/.dotfiles-zsh-backup.XXXXXXXX" 2>/dev/null) || return 1
        fi
        backup_file="$backup/atuin-config.toml"
        if [[ ! -f "$target" || -L "$target" ]] ||
                ! cp -pP -- "$target" "$backup_file" 2>/dev/null ||
                [[ ! -f "$backup_file" || -L "$backup_file" ]]; then
            rm -f -- "$backup_file" 2>/dev/null || printf 'Warning: could not remove incomplete backup %s.\n' "$backup_file" >&2
            return 1
        fi
        printf 'Saved previous Atuin config at %s\n' "$backup_file"

        app_error='the existing Atuin config changed during backup'
        [[ -f "$target" && ! -L "$target" ]] && cmp -s "$target" "$backup_file" || return 1
        app_error='cannot replace the Atuin config'
        mv -f -- "$staged" "$target" 2>/dev/null || return 1
        detail="backup at $backup_file"
    else
        # Link by basename into the parent so a concurrent creation cannot be overwritten.
        app_error='cannot publish the config file'
        if ! ln -- "$staged" "$dir/" 2>/dev/null; then
            if [[ -e "$target" || -L "$target" ]] && (( ! replace )); then
                report_file SKIP "$target" "$preserve_detail" "$dry_run"
                return
            fi
            return 1
        fi
    fi
    report_file "$action" "$target" "$detail"
}

install_atuin_config() {
    local modern="$HOME/.atuin/config.toml" legacy="$config_home/atuin/config.toml"
    local target="$legacy" version='' version_pattern='^atuin ([0-9]+)\.([0-9]+)\.[0-9]+'
    local layout=unknown

    if [[ -n ${ATUIN_CONFIG_DIR-} ]]; then
        target="$ATUIN_CONFIG_DIR/config.toml"
    elif [[ -n ${ATUIN_HOME-} || -e "$modern" || -L "$modern" ]]; then
        # The home layout appeared in 18.24. A version query avoids opening Atuin's databases.
        if ! command -v atuin >/dev/null 2>&1; then
            layout=uninstalled
        elif version=$(MISE_OFFLINE=true MISE_AUTO_INSTALL=false command atuin --version 2>/dev/null) &&
                [[ $version =~ $version_pattern ]]; then
            layout=legacy
            if (( BASH_REMATCH[1] > 18 || (BASH_REMATCH[1] == 18 && BASH_REMATCH[2] >= 24) )); then
                layout=modern
            fi
        fi
        if [[ -n ${ATUIN_HOME-} ]]; then
            app_error='cannot confirm ATUIN_HOME for this Atuin version. Set ATUIN_CONFIG_DIR to the confirmed absolute config directory or apply the settings manually'
            [[ $layout == modern || $layout == uninstalled ]] || return 1
            target="$ATUIN_HOME/config.toml"
        elif [[ $layout == modern || ( $layout == uninstalled && ! -e "$legacy" && ! -L "$legacy" ) ]]; then
            target="$modern"
        elif [[ $layout != legacy ]]; then
            app_error='cannot choose between Atuin config locations. Set ATUIN_CONFIG_DIR to the confirmed absolute config directory or apply the settings manually'
            return 1
        fi
    fi
    app_error='Atuin config directory must be absolute. Confirm the active path and apply the settings manually'
    [[ $target == /* ]] || return 1
    install_app_config "$script_dir/common/.config/atuin/config.toml" "$target" \
        'existing Atuin config preserved; recommended policy was not applied. See zsh/README.md' "$apply_atuin"
}

report_macos_zdotdir() {
    local shell_path result effective='' rcs='' phase='after installation' target_dir
    target_dir="$(cd -- "$HOME" && pwd -P)/.zsh"
    shell_path="$(type -P zsh || printf /bin/zsh)"
    if (( dry_run )); then
        phase='before installation'
    fi

    # Evaluate only early startup in a read-only sandbox, with no network or terminal.
    if [[ -x /usr/bin/sandbox-exec && -x /usr/bin/perl ]] &&
        result=$(/usr/bin/perl -e 'alarm 3; exec @ARGV or die $!;' /usr/bin/sandbox-exec -p \
            '(version 1) (deny default) (allow file-read* process-exec process-fork sysctl-read) (allow file-write-data (literal "/dev/null"))' \
            "$shell_path" -dc '
                dotdir=${ZDOTDIR-$HOME}
                print -ru3 -- "$options[rcs]" "${${dotdir:-/}:A}"
            ' \
            3>&1 </dev/null >/dev/null 2>&1); then
        case "$result" in
            'on /'*|'off /'*)
                rcs=${result%% *}
                effective=${result#* }
                ;;
        esac
    fi

    if [[ -n $effective ]]; then
        printf 'ZDOTDIR %s %s (early startup with %s)\n' "$phase" "$effective" "$shell_path"
    else
        printf 'ZDOTDIR %s could not be verified in read-only startup with %s\n' "$phase" "$shell_path"
    fi

    if (( dry_run )); then
        if (( would_install_zshenv )) && [[ ${ZDOTDIR-$HOME} -ef "$HOME" ]]; then
            printf 'ZDOTDIR after planned installation %s (managed default; user startup hooks may override it)\n' "$target_dir"
            return
        fi
        printf 'ZDOTDIR after planned installation %s (expected with the same early startup file)\n' "${effective:-unverified}"
    fi

    if [[ $rcs == off ]]; then
        printf 'Warning: Early startup disabled RCS, so Zsh may skip its .zprofile and .zshrc.\n' >&2
    elif [[ -n $effective && $effective != "$target_dir" ]]; then
        printf 'Warning: Zsh looks for .zprofile and .zshrc in %s, but the installer targets %s.\n' "$effective" "$target_dir" >&2
    elif [[ -n $effective ]]; then
        return
    fi
    printf 'In the affected Zsh, run %s to check its startup directory and adjust your ZDOTDIR or integrate the files in %s.\n' \
        'print -r -- "${ZDOTDIR-$HOME}"' "$target_dir" >&2
}

if (( macos )); then
    report_macos_zdotdir
fi

if (( change_shell )); then
    if (( dry_run )); then
        printf 'Would set the login shell for %s to /bin/zsh\n' "$current_user"
    else
        sudo chsh -s /bin/zsh "$current_user"
    fi
fi

config_home="${XDG_CONFIG_HOME:-$HOME/.config}"
if [[ $config_home != /* ]]; then
    config_home="$HOME/.config"
fi
optional_failures=0
atuin_apply_failed=0
app_error=''
if ! install_atuin_config; then
    printf 'Warning: Atuin config was skipped. %s.\n' "$app_error" >&2
    if (( apply_atuin )); then
        atuin_apply_failed=1
    else
        optional_failures=$((optional_failures + 1))
    fi
fi
if ! clear_app_stage; then
    printf 'Warning: could not clean up Atuin config staging.\n' >&2
    optional_failures=$((optional_failures + 1))
fi
if [[ -z ${BAT_CONFIG_PATH-} && -z ${BAT_CONFIG_DIR-} && -z $app_stage_dir ]]; then
    if ! install_app_config "$script_dir/common/.config/bat/config" "$config_home/bat/config" 'existing bat config preserved'; then
        printf 'Warning: bat config was skipped. %s.\n' "$app_error" >&2
        optional_failures=$((optional_failures + 1))
    fi
    if ! clear_app_stage; then
        printf 'Warning: could not clean up bat config staging.\n' >&2
        optional_failures=$((optional_failures + 1))
    fi
fi
if (( optional_failures )); then
    printf 'Zsh configuration completed with optional config warnings. See the warnings above.\n' >&2
fi
if (( atuin_apply_failed )); then
    printf 'Zsh configuration completed, but the requested Atuin config was not applied.\n' >&2
    exit 1
fi
