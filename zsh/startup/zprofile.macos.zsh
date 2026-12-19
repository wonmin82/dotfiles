# Restore the PATH and MANPATH that .zshenv finished with after the system login
# files, including path_helper, change them. Kervlo shellenv is not run again.
if (( ${+_dotfiles_login_path} )); then
    () {
        emulate -L zsh
        local entry
        local -a current added reply
        current=("${path[@]}")
        # Restore the exact PATH text, or keep PATH unset if it was.
        if [[ $_dotfiles_login_path == 1:* ]]; then
            PATH=${_dotfiles_login_path#1:}
        elif [[ $_dotfiles_login_path == 0: ]]; then
            unset PATH
        fi
        # Restore the exact MANPATH text, including colons and an unset value.
        if (( ${+_dotfiles_login_manpath} )); then
            MANPATH=$_dotfiles_login_manpath
        else
            unset MANPATH
        fi
        # An explicit PATH from ~/.zshenv.local stays exactly as the user left it.
        (( ! ${+_dotfiles_path_override} )) || return 0
        # Place known Homebrew, user and system directories that login added,
        # such as /usr/local/bin, with the base insertion rule. Append the
        # other added directories in their current order. Existing entries
        # keep their order.
        for entry in "${current[@]}"; do
            (( ${path[(Ie)$entry]} || ${added[(Ie)$entry]} )) || added+=("$entry")
        done
        __dotfiles_path_order
        for entry in "${added[@]}"; do
            if (( ${reply[(Ie)$entry]} )); then
                __dotfiles_path_insert "$entry"
            else
                path+=("$entry")
            fi
        done
    }
    unset _dotfiles_login_path _dotfiles_login_manpath
    [[ -o interactive ]] || unset _dotfiles_path_override
fi

# Initialize Homebrew before the interactive login configuration.
if [[ -o interactive && -r "${ZDOTDIR-$HOME}/runtime/integrations/homebrew.zsh" ]]; then
    source "${ZDOTDIR-$HOME}/runtime/integrations/homebrew.zsh"
fi
