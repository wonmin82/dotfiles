if [[ -o interactive ]]; then
	function __dotfiles_uv_completions()
	{
		add-zsh-hook -d precmd __dotfiles_uv_completions
		unfunction __dotfiles_uv_completions
		(( $+functions[compdef] && $+_comps && $+functions[__dotfiles_auto_tool] )) || return 0

		local completion REPLY
		# Keep completion generation offline and prevent installs through mise shims.
		local -x MISE_AUTO_INSTALL=false MISE_OFFLINE=true
		if (( ! $+_comps[uv] )) && __dotfiles_auto_tool uv &&
				completion=$(command "$REPLY" generate-shell-completion zsh 2>/dev/null); then
			eval "$completion" 2>/dev/null || :
		fi
		if (( ! $+_comps[uvx] )) && __dotfiles_auto_tool uvx &&
				completion=$(command "$REPLY" --generate-shell-completion zsh 2>/dev/null); then
			eval "$completion" 2>/dev/null || :
		fi
	}

	autoload -Uz add-zsh-hook
	if (( $+functions[_mise_hook] && ! ${_dotfiles_mise_initial_env:-0} )); then
		# mise can add tool directories in its first precmd hook.
		add-zsh-hook precmd __dotfiles_uv_completions
	else
		__dotfiles_uv_completions
	fi
fi

return 0
