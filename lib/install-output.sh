install_log() {
    local label=$1 message=$2 fd=1 color=36 prefix='' suffix=''
    case $label in
        WARN) warnings=$((warnings + 1)); fd=2; color=33 ;;
        ERROR) errors=$((errors + 1)); fd=2; color=31 ;;
        NEW|OVERWRITE|OK) color=32 ;;
    esac
    if (( quiet && fd == 1 )); then return 0; fi
    if (( ! no_color )) && [[ -t $fd ]]; then
        printf -v prefix '\033[%sm' "$color"
        printf -v suffix '\033[0m'
    fi
    printf '%s[%s]%s %s\n' "$prefix" "$label" "$suffix" "$message" >&"$fd"
}

install_heading() {
    if (( ! quiet )); then printf '\n==> %s\n' "$1"; fi
}

file_log() {
    local label=$1 path=$2 detail=$3 display
    if (( ! verbose )) && [[ $path == "$HOME/"* ]]; then
        printf -v display '%q' "${path#"$HOME"}"
        display="~$display"
    else
        printf -v display '%q' "$path"
    fi
    if (( dry_run )); then
        install_log DRY-RUN "[$label] $display ($detail)"
    else
        install_log "$label" "$display ($detail)"
    fi
}

install_summary() {
    local status=$1
    if [[ -n $report_fd ]]; then
        printf '%d %d %d %d %d %d\n' \
            "$new_files" "$updated_files" "$skipped_files" "$backups" "$warnings" "$errors" >&"$report_fd"
        return
    fi
    if (( status != 0 && errors == 0 )); then
        install_log ERROR "Installation stopped with exit code $status."
    fi
    if (( ! quiet )); then
        if (( dry_run )); then
            install_heading 'Installation preview'
            printf 'Planned new: %d\nPlanned replacements: %d\nPlanned backups: %d\n' \
                "$new_files" "$updated_files" "$backups"
        else
            install_heading 'Installation summary'
            printf 'New: %d\nOverwritten: %d\nBacked up: %d\n' "$new_files" "$updated_files" "$backups"
        fi
        printf 'Skipped: %d\nWarnings: %d\nErrors: %d\n' "$skipped_files" "$warnings" "$errors"
    fi
    if (( status == 0 )); then
        if (( dry_run )); then
            install_log OK 'Preview completed. No changes made.'
        else
            install_log OK 'Installation completed successfully.'
        fi
    fi
}
