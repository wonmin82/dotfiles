[[ -o interactive && $OSTYPE == darwin* && -z ${_dotfiles_homebrew_checked-} ]] || return 0
typeset -g _dotfiles_homebrew_checked=1

() {
    emulate -L zsh
    local prefix other selected shellenv manpath_value infopath_value
    local -i index manpath_set infopath_set
    local -a prefixes original_path order
    # The matching .zshenv provides the PATH insertion rule.
    (( $+functions[__dotfiles_path_insert] )) || return 0
    # Match the running shell, including x86_64 shells under Rosetta.
    case "$(/usr/bin/uname -m)" in
        arm64) prefixes=(/opt/homebrew /usr/local) ;;
        x86_64) prefixes=(/usr/local /opt/homebrew) ;;
        *) return 0 ;;
    esac
    if (( ${+_dotfiles_path_override} )); then
        # An explicit PATH selects the installation. Evaluate only an official brew.
        selected=$(whence -p brew) || return 0
        for prefix in "${prefixes[@]}"; do
            if [[ $selected -ef $prefix/bin/brew ]]; then
                prefixes=("$prefix")
                break
            fi
        done
        (( $#prefixes == 1 )) || return 0
    fi

    for prefix in "${prefixes[@]}"; do
        [[ -f "$prefix/bin/brew" && -x "$prefix/bin/brew" ]] || continue
        if [[ ${HOMEBREW_PREFIX-} != "$prefix" || ${HOMEBREW_CELLAR-} != "$prefix/Cellar" ||
              -z ${HOMEBREW_REPOSITORY-} || $(whence -p brew) != "$prefix/bin/brew" ]]; then
            # Ask for the full environment even when the parent already set PATH.
            shellenv=$(PATH="/usr/bin:$PATH" "$prefix/bin/brew" shellenv zsh 2>/dev/null) || continue
            original_path=("${path[@]}")
            manpath_set=${+MANPATH} infopath_set=${+INFOPATH}
            manpath_value=${MANPATH-} infopath_value=${INFOPATH-}
            if ! eval "$shellenv"; then
                print -ru2 -- "dotfiles: could not evaluate the Homebrew environment from $prefix. PATH and related variables may be partly updated."
                return 1
            fi
            # Keep the existing order instead of the order from Homebrew's path_helper.
            path=("${original_path[@]}")
            # Keep the MANPATH text. A trailing colon in the default already
            # includes the system search, and a leading one would put the system
            # manuals ahead of Kervlo's. Homebrew may extend only the Info default.
            if (( manpath_set )); then MANPATH=$manpath_value; else unset MANPATH; fi
            if (( ! ${+_dotfiles_infopath_default} )); then
                if (( infopath_set )); then INFOPATH=$infopath_value; else unset INFOPATH; fi
            fi
        fi
        (( ! ${+_dotfiles_path_override} )) || return 0

        # Place a missing bin or sbin directory before the other Homebrew and
        # the system directories, behind project, Kervlo and user entries.
        if [[ $prefix == "${prefixes[1]}" ]]; then other=${prefixes[2]}; else other=${prefixes[1]}; fi
        order=("$prefix/bin" "$prefix/sbin" "$other/bin" "$other/sbin" /usr/bin /bin /usr/sbin /sbin)
        if [[ -f "$other/bin/brew" && -x "$other/bin/brew" ]]; then
            # Move only this installation ahead of another one that precedes it.
            index=${path[(ie)$other/bin]}
            (( ${path[(ie)$other/sbin]} >= index )) || index=${path[(ie)$other/sbin]}
            if (( index < ${path[(ie)$prefix/bin]} )); then
                path=("${(@)path:#$prefix/bin}")
                path=("${(@)path:#$prefix/sbin}")
            fi
        fi
        __dotfiles_path_insert "$prefix/bin" "${order[@]}"
        __dotfiles_path_insert "$prefix/sbin" "${order[@]}"
        return 0
    done
}
unset _dotfiles_path_override _dotfiles_infopath_default
