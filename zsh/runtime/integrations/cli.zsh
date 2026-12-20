[[ -o interactive ]] || return 0

function __dotfiles_bat()
{
	if [[ -r $HOME/.dotfiles/pager-colors.sh ]]; then
		command /bin/sh "$HOME/.dotfiles/pager-colors.sh" "$@"
	else
		command "$@"
	fi
}

function __dotfiles_bat_shortcut()
{
	local bat_cmd=batcat
	whence -p bat >/dev/null && bat_cmd=bat
	if (( ${+functions[$bat_cmd]} )); then
		"$bat_cmd" "$@"
	else
		__dotfiles_bat "$bat_cmd" "$@"
	fi
}

() {
	local bat_cmd fd_cmd init atuin_widget shortcut_keys keymap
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
		# Retain normal Zsh alias expansion for an existing user alias.
		if (( ${+aliases[$bat_cmd]} )); then
			whence bcat >/dev/null || alias bcat="$bat_cmd --paging=never"
			whence bplain >/dev/null || alias bplain="$bat_cmd --plain --paging=never"
		else
			whence bcat >/dev/null || alias bcat='__dotfiles_bat_shortcut --paging=never'
			whence bplain >/dev/null || alias bplain='__dotfiles_bat_shortcut --plain --paging=never'
		fi
	fi
	if (( $+commands[bat] && ! $+aliases[bat] && ! $+functions[bat] )); then
		function bat { __dotfiles_bat bat "$@"; }
	fi
	if (( $+commands[batcat] && ! $+aliases[batcat] && ! $+functions[batcat] )); then
		function batcat { __dotfiles_bat batcat "$@"; }
	fi

	if (( $+commands[atuin] || $+commands[fzf] )) && zmodload zsh/zleparameter 2>/dev/null; then
		local atuin_init fzf_init sequence widget implementation atuin_status=0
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
		if [[ -n $bat_cmd ]] &&
				(( ! $+parameters[FZF_CTRL_T_OPTS] && ! $+parameters[FZF_DEFAULT_OPTS] &&
				   ! $+parameters[FZF_DEFAULT_OPTS_FILE] )); then
			local preview='file={}; [ -f "$file" ] && '
			preview+='{ if [ -r "$HOME/.dotfiles/pager-colors.sh" ]; then '
			preview+='/bin/sh "$HOME/.dotfiles/pager-colors.sh" bat-preview '
			preview+='--color=always --style=numbers --paging=never --line-range=:300 -- "$file"; '
			preview+='else if command -v bat >/dev/null 2>&1; then tool=bat; else tool=batcat; fi; '
			preview+='command "$tool" --color=always --style=numbers --paging=never --line-range=:300 -- "$file"; fi; } 2>/dev/null'
			export FZF_CTRL_T_OPTS="--preview '$preview'"
		fi
		# The successful --zsh integration already establishes support for
		# these long-standing fzf color keys and RGB values.
		if [[ -n $fzf_init ]] && (( ! ${+FZF_DEFAULT_OPTS} && ! ${+FZF_DEFAULT_OPTS_FILE} )) &&
				__dotfiles_truecolor; then
			export FZF_DEFAULT_OPTS='--color=fg:#cdd6f4,bg:#1e1e2e,hl:#f38ba8,fg+:#cdd6f4,bg+:#313244,hl+:#f38ba8,info:#cba6f7,prompt:#cba6f7,pointer:#f5e0dc,marker:#a6e3a1,spinner:#f5e0dc,header:#f38ba8'
		fi
	fi
	if (( $+commands[fzf] && ! ${_dotfiles_fzf_failed:-0} )) &&
			[[ ${FZF_ALT_C_COMMAND-x} != '' && ${widgets[fzf-cd-widget]-} == user:* ]] &&
			(( $+functions[${widgets[fzf-cd-widget]#user:}] )); then
		local bindings previous
		# Preserve the prefix, the exact key, and any longer sequence.
		for keymap in emacs viins vicmd; do
			bindings=$(bindkey -M "$keymap" '^X' 2>/dev/null &&
				bindkey -M "$keymap" '^Xd' 2>/dev/null &&
				bindkey -M "$keymap" -p '^Xd' 2>/dev/null)
			case $bindings in
				$'"^X" undefined-key\n"^Xd" undefined-key') ;;
				*)
					# Only replace the stock compinit binding when the key was free before compinit.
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
			if (( $+functions[compdef] )); then
				compdef __zoxide_z_complete z
			fi
		fi
	fi

	if [[ -n $atuin_widget ]] && (( ! $+parameters[ATUIN_NOBIND] )); then
		bindkey -M emacs '^R' "$atuin_widget"
		bindkey -M viins '^R' "$atuin_widget"
		bindkey -M vicmd '^R' "$atuin_widget"
	fi
}
