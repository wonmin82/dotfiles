[[ -o interactive && $OSTYPE == darwin* && -z ${_dotfiles_homebrew_checked-} ]] || return 0
typeset -g _dotfiles_homebrew_checked=1

# function: __dotfiles_homebrew_matches
# $1: Homebrew prefix
# Succeed when PATH selects the prefix's bin/brew, possibly through a link, and
# HOMEBREW_PREFIX, HOMEBREW_CELLAR and HOMEBREW_REPOSITORY describe that
# installation. As Homebrew's bin/brew and Library/Homebrew/brew.sh derive
# them, the repository is the directory above the real brew file, and the
# Cellar is the repository's Cellar directory when it exists, otherwise the
# prefix's. The condition of the Oh My Zsh brew plugin checks it again.
function __dotfiles_homebrew_matches()
{
    emulate -L zsh
    local prefix=$1 brew=$1/bin/brew repository cellar
    repository=${brew:A:h:h}
    cellar=$prefix/Cellar
    [[ ! -d $repository/Cellar ]] || cellar=$repository/Cellar
    ! __dotfiles_bun_package "$brew" && [[ ${commands[brew]-} -ef $brew && ${HOMEBREW_PREFIX-} == "$prefix" &&
       ${HOMEBREW_CELLAR-} == "$cellar" && ${HOMEBREW_REPOSITORY-} == /* &&
       $HOMEBREW_REPOSITORY -ef $repository ]]
}

() {
    emulate -L zsh
    local prefix other bin sbin brew shellenv manpath_value infopath_value failure
    local -i first last index manpath_set infopath_set fpath_exported
    local -a prefixes original_path original_fpath arranged span moved kept
    # The matching .zshenv provides the PATH insertion rule.
    (( $+functions[__dotfiles_path_insert] && $+functions[__dotfiles_bun_package] )) || return 0
    # Match the running shell, including x86_64 shells under Rosetta.
    case "$(/usr/bin/uname -m)" in
        arm64) prefixes=(/opt/homebrew /usr/local) ;;
        x86_64) prefixes=(/usr/local /opt/homebrew) ;;
        *) return 0 ;;
    esac

    original_path=("${path[@]}") original_fpath=("${fpath[@]}")
    for prefix in "${prefixes[@]}"; do
        bin=$prefix/bin sbin=$prefix/sbin brew=$prefix/bin/brew
        [[ -f $brew && -x $brew ]] && ! __dotfiles_bun_package "$brew" || continue
        if (( ${+_dotfiles_path_override} )); then
            # An explicit PATH selects the installation and stays unchanged.
            [[ ${commands[brew]-} -ef $brew ]] || continue
        else
            path=("${original_path[@]}")
            if [[ $prefix == "${prefixes[1]}" ]]; then other=${prefixes[2]}; else other=${prefixes[1]}; fi
            # When the other installation comes before this one's last entry,
            # move every entry of this installation ahead of the other one.
            # Do so only when all entries from the other one's first entry to
            # this one's last entry belong to the two installations, so that
            # no moved entry crosses any other entry. Each installation keeps
            # the order of its own entries.
            first=${path[(ie)$other/bin]}
            (( ${path[(ie)$other/sbin]} > first )) || first=${path[(ie)$other/sbin]}
            last=${path[(Ie)$bin]}
            (( ${path[(Ie)$sbin]} < last )) || last=${path[(Ie)$sbin]}
            if (( first < last )) && [[ -f $other/bin/brew && -x $other/bin/brew ]]; then
                span=("${(@)path[first,last]}")
                moved=("${(@M)span:#($bin|$sbin)}")
                kept=("${(@M)span:#($other/bin|$other/sbin)}")
                if (( $#moved + $#kept == $#span )); then
                    path[first,last]=("${moved[@]}" "${kept[@]}")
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

        # Matching inherited values need no brew call. Otherwise evaluate the
        # whole generated code and check the result in the same way.
        if ! __dotfiles_homebrew_matches "$prefix"; then
            # Ask for the full environment even when the parent already set PATH.
            if ! shellenv=$(PATH="/usr/bin:$PATH" "$brew" shellenv zsh 2>/dev/null); then
                path=("${original_path[@]}")
                continue
            fi
            arranged=("${path[@]}")
            manpath_set=${+MANPATH} infopath_set=${+INFOPATH}
            manpath_value=${MANPATH-} infopath_value=${INFOPATH-}
            [[ ${(t)FPATH} != *-export* ]] || fpath_exported=1
            eval "$shellenv" || failure='could not evaluate the Homebrew environment from'
            # Keep the arranged order instead of the order from Homebrew. Keep
            # the MANPATH text, because a trailing colon in the default already
            # includes the system search, and a leading one would put the system
            # manuals ahead of Kervlo's. Keep whether FPATH is exported, which
            # Homebrew's zsh code changes.
            path=("${arranged[@]}")
            if (( manpath_set )); then MANPATH=$manpath_value; else unset MANPATH; fi
            if (( fpath_exported )); then export FPATH; else typeset -g +x FPATH; fi
            if [[ -z $failure ]] && ! __dotfiles_homebrew_matches "$prefix"; then
                failure='did not get a consistent Homebrew environment from'
            fi
            if [[ -n $failure ]]; then
                # Restore what this step protects. Other variables can remain
                # partly updated, and nothing is retried in this shell.
                path=("${original_path[@]}") fpath=("${original_fpath[@]}")
                if (( infopath_set )); then INFOPATH=$infopath_value; else unset INFOPATH; fi
                print -ru2 -- "dotfiles: $failure $prefix. PATH, MANPATH, INFOPATH and completions are unchanged, but Homebrew variables may be partly updated."
                return 1
            fi
            # Homebrew may extend only the Info default.
            if (( ! ${+_dotfiles_infopath_default} )); then
                if (( infopath_set )); then INFOPATH=$infopath_value; else unset INFOPATH; fi
            fi
        fi
        # FPATH is normally not exported, so each shell adds the installation's
        # completions once, before compinit. Only this file adds them. Keep
        # the fpath order, which Homebrew's code changes, and an entry that is
        # already present in its position.
        fpath=("${original_fpath[@]}")
        (( ${fpath[(Ie)$prefix/share/zsh/site-functions]} )) || fpath[1,0]=("$prefix/share/zsh/site-functions")
        # Record the initialized installation for this shell.
        typeset -g _dotfiles_homebrew_prefix=$prefix
        return 0
    done
}
unset _dotfiles_path_override _dotfiles_infopath_default
