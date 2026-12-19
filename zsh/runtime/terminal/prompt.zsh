# Apply our title formats after Oh My Zsh sets its defaults.
ZSH_THEME_TERM_TITLE_IDLE="%n@%m: %~"
ZSH_THEME_TERM_TAB_TITLE_IDLE="%2~"

if [[ ${_SYSENV_DIST} == "synologydsm" ]]; then
	# Original Refined+ Lite for Risto.
	setopt PROMPT_SUBST
	ZSH_THEME_GIT_PROMPT_PREFIX=''
	ZSH_THEME_GIT_PROMPT_CLEAN=''
	# Oh My Zsh doubles percent signs in branch names, so only its dirty suffix ends in *%f.
	ZSH_THEME_GIT_PROMPT_DIRTY='*%f'
	ZSH_THEME_GIT_PROMPT_SUFFIX=''

	PROMPT='%b%f[%(!.%F{yellow}%B%n%b%f.%n)@'
	if [[ -n "${SSH_CONNECTION-}${SSH_CLIENT-}${SSH2_CLIENT-}${SSH_TTY-}" ]]; then
		PROMPT+='%F{blue}%m%f'
	else
		PROMPT+='%m'
	fi
	PROMPT+=':%32<…<%~%<<] %(1j.%F{yellow}%BJ:%j%b%f .)'

	# Keep the literal Git substitution for Oh My Zsh's async prompt detection.
	PROMPT+='$(git_info=${functions[git_prompt_info]:+$(git_prompt_info)} || :
		prompt_mark=❯
		if [[ -n $git_info ]]; then
			prompt_mark=±
			if [[ $git_info == *"$ZSH_THEME_GIT_PROMPT_DIRTY" ]]; then
				print -rn -- "%F{yellow}$git_info "
			else
				print -rn -- "%F{green}$git_info%f "
			fi
		fi
		print -rn -- "%(?..%F{red}%B%?%b%f )%B%(!.%F{red}#%f.$prompt_mark)%b "
	)'
	RPROMPT=''
else
	# Work around a path splitting issue observed in Liquidprompt 2.3.0-rc.1.
	# Reevaluate this workaround when upgrading Liquidprompt.
	# Remove it once the upstream fix is confirmed.
	if [[ ${(t)_LP_VERSION-} == array* && ${#_LP_VERSION[@]} == 4 &&
		"${(j: :)_LP_VERSION[@]}" == '2 3 0 rc.1' ]] &&
		(( $+functions[_lp_path_format] && ! $+functions[_dotfiles_lp_path_format_original] )) &&
		functions -c _lp_path_format _dotfiles_lp_path_format_original; then
		_lp_path_format() {
			setopt local_options sh_word_split
			_dotfiles_lp_path_format_original "$@"
		}
	fi
fi

return 0
