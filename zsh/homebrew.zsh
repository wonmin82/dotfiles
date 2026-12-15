[[ -o interactive && $OSTYPE == darwin* && -z ${_dotfiles_homebrew_checked-} ]] || return 0
typeset -g _dotfiles_homebrew_checked=1

() {
    emulate -L zsh
    local prefix other bin sbin brew shellenv manpath_value infopath_value
    local -i first own index manpath_set infopath_set
    local -a prefixes original_path arranged between moved
    # The matching .zshenv provides the PATH insertion rule.
    (( $+functions[__dotfiles_path_insert] )) || return 0
    # Match the running shell, including x86_64 shells under Rosetta.
    case "$(/usr/bin/uname -m)" in
        arm64) prefixes=(/opt/homebrew /usr/local) ;;
        x86_64) prefixes=(/usr/local /opt/homebrew) ;;
        *) return 0 ;;
    esac

    original_path=("${path[@]}")
    for prefix in "${prefixes[@]}"; do
        bin=$prefix/bin sbin=$prefix/sbin brew=$prefix/bin/brew
        [[ -f $brew && -x $brew ]] || continue
        if (( ${+_dotfiles_path_override} )); then
            # An explicit PATH selects the installation and stays unchanged.
            [[ ${commands[brew]-} -ef $brew ]] || continue
        else
            path=("${original_path[@]}")
            if [[ $prefix == "${prefixes[1]}" ]]; then other=${prefixes[2]}; else other=${prefixes[1]}; fi
            # When the other installation comes first, move this one's entries
            # just ahead of it, but only across the other one's own entries.
            first=${path[(ie)$other/bin]}
            (( ${path[(ie)$other/sbin]} > first )) || first=${path[(ie)$other/sbin]}
            own=${path[(ie)$bin]}
            (( ${path[(ie)$sbin]} > own )) || own=${path[(ie)$sbin]}
            if (( first < own && own <= $#path )) && [[ -f $other/bin/brew && -x $other/bin/brew ]]; then
                between=("${(@)path[first,own-1]}")
                between=("${(@)between:#$other/bin}")
                between=("${(@)between:#$other/sbin}")
                if (( ! $#between )); then
                    moved=()
                    (( ! ${path[(Ie)$bin]} )) || moved+=("$bin")
                    (( ! ${path[(Ie)$sbin]} )) || moved+=("$sbin")
                    path=("${(@)path:#$bin}")
                    path=("${(@)path:#$sbin}")
                    path=("${(@)path[1,first-1]}" "${moved[@]}" "${(@)path[first,-1]}")
                fi
            fi
            # Add a missing bin or sbin next to this installation's other
            # directory. Place a missing pair before the other Homebrew and the
            # system directories, behind project, Kervlo and user entries.
            if (( ! ${path[(Ie)$bin]} )); then
                index=${path[(ie)$sbin]}
                if (( index <= $#path )); then
                    path=("${(@)path[1,index-1]}" "$bin" "${(@)path[index,-1]}")
                else
                    __dotfiles_path_insert "$bin" "$bin" "$sbin" "$other/bin" "$other/sbin" \
                        /usr/bin /bin /usr/sbin /sbin
                fi
            fi
            if (( ! ${path[(Ie)$sbin]} )); then
                index=${path[(ie)$bin]}
                path=("${(@)path[1,index]}" "$sbin" "${(@)path[index+1,-1]}")
            fi
            # Another brew that still comes first, such as a user wrapper or the
            # other installation, keeps the environment unchanged.
            if [[ ! ${commands[brew]-} -ef $brew ]]; then
                path=("${original_path[@]}")
                return 0
            fi
        fi

        # Inherited values must describe this installation. The repository is
        # the directory above the real brew file, as Homebrew determines it.
        if [[ ${HOMEBREW_PREFIX-} != "$prefix" || ${HOMEBREW_CELLAR-} != "$prefix/Cellar" ||
              ${HOMEBREW_REPOSITORY-} != /* || ! $HOMEBREW_REPOSITORY -ef ${brew:A:h:h} ]]; then
            # Ask for the full environment even when the parent already set PATH.
            if ! shellenv=$(PATH="/usr/bin:$PATH" "$brew" shellenv zsh 2>/dev/null); then
                path=("${original_path[@]}")
                continue
            fi
            arranged=("${path[@]}")
            manpath_set=${+MANPATH} infopath_set=${+INFOPATH}
            manpath_value=${MANPATH-} infopath_value=${INFOPATH-}
            if ! eval "$shellenv"; then
                print -ru2 -- "dotfiles: could not evaluate the Homebrew environment from $prefix. PATH and related variables may be partly updated."
                return 1
            fi
            # Keep the arranged order instead of the order from Homebrew's path_helper.
            path=("${arranged[@]}")
            # Keep the MANPATH text. A trailing colon in the default already
            # includes the system search, and a leading one would put the system
            # manuals ahead of Kervlo's. Homebrew may extend only the Info default.
            if (( manpath_set )); then MANPATH=$manpath_value; else unset MANPATH; fi
            if (( ! ${+_dotfiles_infopath_default} )); then
                if (( infopath_set )); then INFOPATH=$infopath_value; else unset INFOPATH; fi
            fi
        fi
        # FPATH is not exported, so each shell adds this installation's completions.
        (( ${fpath[(Ie)$prefix/share/zsh/site-functions]} )) || fpath[1,0]=("$prefix/share/zsh/site-functions")
        return 0
    done
}
unset _dotfiles_path_override _dotfiles_infopath_default
