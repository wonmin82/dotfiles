[[ -o interactive ]] || return 0

() {
	local bat_cmd fd_cmd init atuin_widget shortcut_keys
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

	if (( $+commands[atuin] || $+commands[fzf] )) && zmodload zsh/zleparameter 2>/dev/null; then
		local atuin_init fzf_init keymap sequence widget implementation atuin_status=0
		if (( $+commands[atuin] && ! ${_dotfiles_atuin_failed:-0} &&
				! $+widgets[atuin-search] && ! $+widgets[_atuin_search_widget] )); then
			atuin_init=$(ATUIN_NOBIND=true command atuin init zsh 2>/dev/null) || atuin_init=''
		fi
		if (( $+commands[fzf] && ! ${_dotfiles_fzf_failed:-0} &&
				! $+widgets[fzf-completion] && ! $+widgets[fzf-cd-widget] &&
				! $+widgets[fzf-file-widget] && ! $+widgets[fzf-history-widget] )); then
			fzf_init=$(command fzf --zsh 2>/dev/null) || fzf_init=''
		fi
		if [[ -n $atuin_init || -n $fzf_init ]]; then
			# Save the shared keys before evaluating either program's generated code.
			shortcut_keys=$(
				for keymap in emacs viins vicmd main; do
					for sequence in '^R' '^T' '^[c' '^I' '^Xd' '^[[A' '^[OA' '/' 'k'; do
						bindkey -L -M "$keymap" "$sequence" 2>/dev/null
					done
				done
			)
		fi
		if [[ -n $atuin_init ]]; then
			() {
				# Keep the existing autosuggestion strategies outside the generated code.
				local -a ZSH_AUTOSUGGEST_STRATEGY=("${ZSH_AUTOSUGGEST_STRATEGY[@]}")
				builtin eval "$atuin_init" 2>/dev/null
			} || atuin_status=$?
		fi
		if (( $+commands[atuin] && ! atuin_status && ! ${_dotfiles_atuin_failed:-0} )); then
			for widget in atuin-search _atuin_search_widget; do
				implementation=${widgets[$widget]-}
				if [[ $implementation == user:* ]] && (( $+functions[${implementation#user:}] )); then
					atuin_widget=$widget
					break
				fi
			done
		fi
		if [[ -n $atuin_init && -z $atuin_widget ]]; then
			typeset -gi _dotfiles_atuin_failed=1
			autoload -Uz add-zsh-hook
			add-zsh-hook -d preexec _atuin_preexec
			add-zsh-hook -d precmd _atuin_precmd
			add-zsh-hook -d zshaddhistory _atuin_zshaddhistory
			builtin eval "$shortcut_keys"
		fi
		if [[ -n $fzf_init ]]; then
			local -a fzf_widgets=(fzf-completion)
			[[ ${FZF_CTRL_T_COMMAND-x} == '' ]] || fzf_widgets+=(fzf-file-widget)
			[[ ${FZF_ALT_C_COMMAND-x} == '' ]] || fzf_widgets+=(fzf-cd-widget)
			[[ ${FZF_CTRL_R_COMMAND-x} == '' ]] || fzf_widgets+=(fzf-history-widget)
			() {
				builtin eval "$fzf_init" 2>/dev/null
			} || typeset -gi _dotfiles_fzf_failed=1
			for widget in $fzf_widgets; do
				implementation=${widgets[$widget]-}
				if [[ $implementation != user:* ]] || (( ! $+functions[${implementation#user:}] )); then
					typeset -gi _dotfiles_fzf_failed=1
					break
				fi
			done
			if (( ${_dotfiles_fzf_failed:-0} )); then
				builtin eval "$shortcut_keys"
			fi
		fi
	fi

	# Set optional defaults after the embedded integration has registered its widgets.
	if (( $+commands[fzf] && ! ${_dotfiles_fzf_failed:-0} && $+widgets[fzf-completion] )); then
		if (( $+commands[fd] )); then
			fd_cmd=fd
		elif (( $+commands[fdfind] )); then
			fd_cmd=fdfind
		fi
		if [[ -n $fd_cmd ]]; then
			# Inherited commands also need to work with a missing or incompatible fd.
			local fd_files="command $fd_cmd --type f --hidden --exclude .git 2>/dev/null"
			fd_files+=' || exec find . -name .git -prune -o -type f -print'
			local fd_dirs="command $fd_cmd --type d --hidden --exclude .git 2>/dev/null"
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
	fi
	if (( $+commands[fzf] && ! ${_dotfiles_fzf_failed:-0} )) &&
			[[ ${FZF_ALT_C_COMMAND-x} != '' && ${widgets[fzf-cd-widget]-} == user:* ]] &&
			(( $+functions[${widgets[fzf-cd-widget]#user:}] )); then
		function __dotfiles_fzf_directory_key()
		{
			local keymap bindings previous
			# Preserve the prefix, the exact key, and any longer sequence.
			for keymap in emacs viins vicmd; do
				bindings=$(bindkey -M "$keymap" '^X' 2>/dev/null &&
					bindkey -M "$keymap" '^Xd' 2>/dev/null &&
					bindkey -M "$keymap" -p '^Xd' 2>/dev/null)
				case $bindings in
					$'"^X" undefined-key\n"^Xd" undefined-key') ;;
					*)
						# Only replace the stock compinit binding when the key was free before Antigen.
						[[ ${widgets[_list_expansions]-} == completion:.list-choices:_expand_word ]] || continue
						previous=${_dotfiles_fzf_previous_chords[$keymap]-}
						[[ -n $previous ]] || continue
						if [[ $previous != *' undefined-key' ]]; then
							[[ $bindings == *$'\n"^Xd" _list_expansions'* ]] && builtin eval "$previous"
							continue
						fi
						[[ $bindings == $'"^X" undefined-key\n"^Xd" _list_expansions' ]] || continue
						;;
				esac
				bindkey -M "$keymap" '^Xd' fzf-cd-widget
			done
			unset _dotfiles_fzf_previous_chords
			if (( ${precmd_functions[(Ie)__dotfiles_fzf_directory_key]} )); then
				add-zsh-hook -d precmd __dotfiles_fzf_directory_key
			fi
			unfunction __dotfiles_fzf_directory_key
		}
		# A cached compinit can rebind the stock completion key at the first prompt.
		if (( ${precmd_functions[(Ie)_antigen_compinit]} )); then
			autoload -Uz add-zsh-hook
			add-zsh-hook precmd __dotfiles_fzf_directory_key
		else
			__dotfiles_fzf_directory_key
		fi
	else
		unset _dotfiles_fzf_previous_chords
	fi

	# Leave any existing z/zi pair in place, including external commands.
	if (( $+commands[zoxide] )) && ! whence z >/dev/null && ! whence zi >/dev/null &&
			init=$(command zoxide init zsh 2>/dev/null) && [[ -n $init ]]; then
		local previous_z_completion=${_comps[z]-}
		if ! () {
				builtin eval "$init" 2>/dev/null
			} || (( ! $+functions[z] || ! $+functions[zi] )); then
			unfunction z zi 2>/dev/null
			autoload -Uz add-zsh-hook
			add-zsh-hook -d chpwd __zoxide_hook
			add-zsh-hook -d precmd __zoxide_hook
			if (( $+_comps )); then
				if [[ -n $previous_z_completion ]]; then
					_comps[z]=$previous_z_completion
				else
					unset '_comps[z]'
				fi
			fi
		elif (( $+functions[__zoxide_z_complete] )) && [[ -z ${_comps[z]-} ]]; then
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

	if [[ -n $atuin_widget ]] && (( ! $+parameters[ATUIN_NOBIND] )); then
		bindkey -M emacs '^R' "$atuin_widget"
		bindkey -M viins '^R' "$atuin_widget"
		bindkey -M vicmd '^R' "$atuin_widget"
	fi
}
