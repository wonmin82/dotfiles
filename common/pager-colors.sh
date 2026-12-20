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

if [ "$mode" = auto ] && [ -r "$HOME/.dotfiles/pager_colors.py" ] &&
        [ -r "$HOME/.dotfiles/theme_assets.py" ]; then
    python=$(command -v python3) || python=
    mise=$(command -v mise) || mise=
    case $python in
        */shims/*|"") ;;
        /*)
            shims=${MISE_SHIMS_DIR:-${MISE_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mise}/shims}
            system_shims=${MISE_SYSTEM_DATA_DIR:-/usr/local/share/mise}/shims
            if [ -f "$python" ] && [ -x "$python" ] &&
                [ "${python%/*}" != "$shims" ] && [ "${python%/*}" != "$system_shims" ] &&
                { [ -z "$mise" ] || ! [ "$python" -ef "$mise" ]; }; then
                exec "$python" -IBS -c '
import os, sys
directory, command = sys.argv[1], sys.argv[2:]
if sys.version_info >= (3, 9):
    sys.path.insert(0, directory)
    try:
        import pager_colors
    except (ImportError, OSError, SyntaxError):
        pass
    else:
        sys.exit(pager_colors.main(command))
os.execvp(command[0], command)
' "$HOME/.dotfiles" "$@"
            fi
            ;;
    esac
fi

exec "$@"
