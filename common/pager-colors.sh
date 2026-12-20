#!/bin/sh
# Entry point for managed Git, interactive bat, and the fzf preview child.
# This file is invoked with /bin/sh and need not be executable.
if [ "$1" = bat-preview ]; then
    shift
    if command -v bat >/dev/null 2>&1; then
        set -- bat "$@"
    else
        set -- batcat "$@"
    fi
fi

case $1 in
    delta) mode=${DOTFILES_DELTA_THEME_MODE-auto} ;;
    bat|batcat) mode=${DOTFILES_BAT_THEME_MODE-auto} ;;
    *) exit 2 ;;
esac

theme_plan()
{
    [ -r "$HOME/.dotfiles/pager_colors.py" ] && [ -r "$HOME/.dotfiles/theme_assets.py" ] || return 1
    case $1 in
        /*) ;;
        *) return 1 ;;
    esac
    python=$(command -v python3) || return 1
    mise=$(command -v mise) || mise=
    case $python in
        */shims/*) return 1 ;;
        /*) ;;
        *) return 1 ;;
    esac
    shims=${MISE_SHIMS_DIR:-${MISE_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mise}/shims}
    system_shims=${MISE_SYSTEM_DATA_DIR:-/usr/local/share/mise}/shims
    [ -f "$python" ] && [ -x "$python" ] &&
        [ "${python%/*}" != "$shims" ] && [ "${python%/*}" != "$system_shims" ] &&
        { [ -z "$mise" ] || ! [ "$python" -ef "$mise" ]; } || return 1
    MISE_AUTO_INSTALL=false MISE_OFFLINE=true "$python" -IBS -c '
import sys
if sys.version_info < (3, 9):
    sys.exit(1)
sys.path.insert(0, sys.argv[1])
from pager_colors import plan
sys.exit(plan(sys.argv[2:]))
' "$HOME/.dotfiles" "$@"
}

if [ "$mode" = auto ] && target=$(command -v "$1") &&
        plan=$(theme_plan "$target" "$@" </dev/null 2>/dev/null); then
    newline='
'
    case $plan in
        "dotfiles-mocha-v1${newline}"*"${newline}end")
            options=${plan#*"$newline"}
            options=${options%"$newline"end}
            original_ifs=$IFS
            IFS=$newline
            set -f
            valid=true
            seen=':'
            # The protocol has one argument per line. Spaces are literal.
            for option in $options; do
                key=${option%%=*}
                case $seen in
                    *":$key:"*) valid=false ;;
                esac
                seen=$seen$key:
                case $1:$option in
                    delta:--dark|delta:'--syntax-theme=Catppuccin Mocha'|\
                    bat:'--theme=Catppuccin Mocha'|batcat:'--theme=Catppuccin Mocha') ;;
                    delta:--commit-decoration-style=*|delta:--file-decoration-style=*|\
                    delta:--file-style=*|delta:--hunk-header-decoration-style=*|\
                    delta:--hunk-header-file-style=*|delta:--hunk-header-line-number-style=*|\
                    delta:--hunk-header-style=*|delta:--line-numbers-left-style=*|\
                    delta:--line-numbers-minus-style=*|delta:--line-numbers-plus-style=*|\
                    delta:--line-numbers-right-style=*|delta:--line-numbers-zero-style=*|\
                    delta:--minus-emph-style=*|delta:--minus-style=*|\
                    delta:--plus-emph-style=*|delta:--plus-style=*|\
                    delta:--map-styles=*|delta:--blame-palette=*)
                        case ${option#*=} in
                            ''|*[!a-zA-Z0-9\ \#\,=\>]*) valid=false ;;
                        esac ;;
                    *) valid=false ;;
                esac
            done
            case $1 in
                delta)
                    for key in --dark --syntax-theme --minus-style --plus-style; do
                        case $seen in
                            *":$key:"*) ;;
                            *) valid=false ;;
                        esac
                    done ;;
                *) [ "$seen" = ':--theme:' ] || valid=false ;;
            esac
            if [ "$valid" = true ] &&
                    [ "$(command -v "$1")" = "$target" ]; then
                program=$1
                shift
                # shellcheck disable=SC2086 # Newline-delimited validated argv.
                set -- "$program" $options "$@"
            fi
            IFS=$original_ifs
            set +f
            ;;
    esac
fi

exec "$@"
