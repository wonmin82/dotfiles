[[ -o interactive ]] || return 0

() {
	local bat_cmd fd_cmd init atuin_widget
	local -x MISE_AUTO_INSTALL=false MISE_OFFLINE=true

	# Keep the existing listing shortcuts and standard commands available.
	if (( $+commands[eza] )); then
		whence ell >/dev/null || alias ell='eza -lh --group-directories-first'
		whence ela >/dev/null || alias ela='eza -lha --group-directories-first'
		whence elt >/dev/null || alias elt='eza --tree --level=2'
		whence elta >/dev/null || alias elta='eza --tree --level=2 --all'
	fi
	if (( $+commands[bat] )); then
		bat_cmd=bat
	elif (( $+commands[batcat] )); then
		bat_cmd=batcat
	fi
	if [[ -n $bat_cmd ]]; then
		whence bcat >/dev/null || alias bcat="$bat_cmd --paging=never"
		whence bplain >/dev/null || alias bplain="$bat_cmd --plain --paging=never"
	fi

	# Suppress Atuin's automatic key bindings and keep the plugin's strategies.
	if (( $+commands[atuin] )); then
		zmodload zsh/zleparameter
		if (( ! $+widgets[atuin-search] && ! $+widgets[_atuin_search_widget] )) &&
				init=$(ATUIN_NOBIND=true command atuin init zsh 2>/dev/null) && [[ -n $init ]]; then
			() {
				local -a ZSH_AUTOSUGGEST_STRATEGY=("${ZSH_AUTOSUGGEST_STRATEGY[@]}")
				eval "$init" 2>/dev/null || :
			}
		fi
		if (( ! $+parameters[ATUIN_NOBIND] )); then
			if (( $+widgets[atuin-search] )); then
				atuin_widget=atuin-search
			elif (( $+widgets[_atuin_search_widget] )); then
				atuin_widget=_atuin_search_widget
			fi
		fi
	fi

	# Use the existing embedded fzf integration when the binary provides it.
	if (( $+commands[fzf] && ! $+functions[fzf-completion] )) &&
			init=$(command fzf --zsh 2>/dev/null) && [[ -n $init ]]; then
		if (( $+commands[fd] )); then
			fd_cmd=fd
		elif (( $+commands[fdfind] )); then
			fd_cmd=fdfind
		fi
		if [[ -n $fd_cmd ]]; then
			# Exported commands can outlive the PATH on which they were set.
			local fd_check="command -v $fd_cmd >/dev/null 2>&1"
			local fd_files="$fd_check && exec $fd_cmd --type f --hidden --exclude .git"
			fd_files+=' || exec find . -name .git -prune -o -type f -print'
			local fd_dirs="$fd_check && exec $fd_cmd --type d --hidden --exclude .git"
			fd_dirs+=' || exec find . -name .git -prune -o ! -name . -type d -print'
			(( $+parameters[FZF_DEFAULT_COMMAND] )) || export FZF_DEFAULT_COMMAND="$fd_files"
			(( $+parameters[FZF_CTRL_T_COMMAND] )) || export FZF_CTRL_T_COMMAND="$fd_files"
			(( $+parameters[FZF_ALT_C_COMMAND] )) || export FZF_ALT_C_COMMAND="$fd_dirs"
		fi
		if [[ -n $bat_cmd && -z ${FZF_DEFAULT_OPTS-} && -z ${FZF_DEFAULT_OPTS_FILE-} ]] &&
				(( ! $+parameters[FZF_CTRL_T_OPTS] )); then
			local preview='file={}; [ -f "$file" ] && '
			preview+="command $bat_cmd --color=always --style=numbers --paging=never --line-range=:300"
			preview+=' -- "$file" 2>/dev/null'
			export FZF_CTRL_T_OPTS="--preview '$preview'"
		fi
		if [[ -n $atuin_widget ]]; then
			local FZF_CTRL_R_COMMAND=''
		fi
		eval "$init" 2>/dev/null || :
	fi

	# Leave any existing z/zi pair in place, including external commands.
	if (( $+commands[zoxide] )) && ! whence z >/dev/null && ! whence zi >/dev/null &&
			init=$(command zoxide init zsh 2>/dev/null) && [[ -n $init ]]; then
		eval "$init" || :
		if (( $+functions[__zoxide_z_complete] )) && [[ -z ${_comps[z]-} ]]; then
			# Cached Antigen startup may defer compinit to the first prompt.
			function __dotfiles_zoxide_completion()
			{
				add-zsh-hook -d precmd __dotfiles_zoxide_completion
				unfunction __dotfiles_zoxide_completion
				if (( $+_comps )) && [[ -z ${_comps[z]-} ]]; then
					compdef __zoxide_z_complete z
				fi
			}
			autoload -Uz add-zsh-hook
			add-zsh-hook precmd __dotfiles_zoxide_completion
		fi
	fi

	if [[ -n $atuin_widget ]]; then
		bindkey -M emacs '^R' "$atuin_widget"
		bindkey -M viins '^R' "$atuin_widget"
		bindkey -M vicmd '^R' "$atuin_widget"
	fi
}
