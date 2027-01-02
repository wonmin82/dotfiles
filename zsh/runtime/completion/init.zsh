function __dotfiles_compinit()
{
	local checksum dump
	local -a fields

	autoload -Uz compinit || return $?
	if (( _dotfiles_cache_ready )) && __dotfiles_startup_cache_safe 2>/dev/null && (( $+commands[cksum] )) &&
			checksum=$(command cksum <<< "${(j: :)${(@qqqq)fpath}}"); then
		fields=(${=checksum})
		if [[ $#fields == 2 && $fields[1] == <-> && $fields[2] == <-> ]]; then
			# Separate equally sized completion sets without modifying Zsh's
			# dump format. Zsh still checks file counts, version, and security.
			dump=$ZSHDATADIR/.zcompdump-dotfiles.$fields[1].$fields[2]
			if __dotfiles_cache_file "$dump" && __dotfiles_cache_file "$dump.zwc"; then
				_dotfiles_completion_mode=managed
				_dotfiles_completion_dump=$dump
				compinit -i -d "$dump"
				return $?
			fi
		fi
	fi
	compinit -i -D
}

# mise.zsh loads below when mise is active, configured or on PATH.
typeset -gi _dotfiles_mise_wanted=0
if (( $+functions[_mise_hook] )) || [[ -n ${DOTFILES_MISE_BIN-} ]] ||
		{ (( $+commands[mise] && $+functions[__dotfiles_auto_tool] )) &&
			() { local REPLY; __dotfiles_auto_tool mise; }; }; then
	_dotfiles_mise_wanted=1
fi

# Distinguish compinit's default Ctrl-X d from a key that was already in use.
# With mise, fzf may appear only after compinit, with the initial tools.
if [[ -o interactive ]] && (( $+commands[fzf] || _dotfiles_mise_wanted )); then
	typeset -gA _dotfiles_fzf_previous_chords=()
	() {
		local keymap
		for keymap in emacs viins vicmd; do
			_dotfiles_fzf_previous_chords[$keymap]=$(bindkey -L -M "$keymap" '^Xd' 2>/dev/null)
		done
	}
fi

zmodload -i zsh/complist 2>/dev/null || :
typeset -g _dotfiles_completion_data=$ZSHDATADIR _dotfiles_completion_dump=''
typeset -g _dotfiles_completion_mode=uncached _dotfiles_completion_result=failed
if ! __dotfiles_compinit || (( ! $+functions[compdef] )); then
	print -ru2 -- 'dotfiles: completion initialization failed. Check the startup errors and start a new Zsh session.'
	_dotfiles_startup_error=1
	unset _dotfiles_bundle_plugins
else
	_dotfiles_completion_result=ready
fi

return 0
