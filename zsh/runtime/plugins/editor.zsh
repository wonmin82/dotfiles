# Autosuggestions and highlighting see the final widgets and bindings.
if (( ! ${+ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE} )); then
	ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE='fg=8'
	if [[ -n ${_dotfiles_bundle_editor-} ]] && __dotfiles_truecolor; then
		ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE='fg=#6c7086'
	fi
fi
if [[ -n ${_dotfiles_bundle_editor-} ]]; then
	if __dotfiles_truecolor; then
		typeset -gA ZSH_HIGHLIGHT_STYLES
		: ${ZSH_HIGHLIGHT_STYLES[unknown-token]=fg=#f38ba8,bold}
		: ${ZSH_HIGHLIGHT_STYLES[reserved-word]=fg=#cba6f7}
		: ${ZSH_HIGHLIGHT_STYLES[comment]=fg=#7f849c}
		: ${ZSH_HIGHLIGHT_STYLES[command]=fg=#a6e3a1}
		: ${ZSH_HIGHLIGHT_STYLES[builtin]=fg=#89b4fa}
		: ${ZSH_HIGHLIGHT_STYLES[single-quoted-argument]=fg=#f9e2af}
		: ${ZSH_HIGHLIGHT_STYLES[double-quoted-argument]=fg=#f9e2af}
	fi
	builtin eval "$_dotfiles_bundle_editor" || :
fi
unset _dotfiles_bundle_editor

return 0
