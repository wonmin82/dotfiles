# HISTFILE is set here again because some distros set this to other value.
HISTFILE="$ZSHDATADIR/.zsh_history"
HISTSIZE=10000
SAVEHIST=10000

setopt hist_ignore_all_dups
setopt hist_save_no_dups
setopt no_hist_ignore_space

# Shells share one history file. share_history writes each command as it
# runs and reads those of other shells, so the incremental options stay off.
setopt append_history
setopt share_history
setopt extended_history
unsetopt inc_append_history
unsetopt inc_append_history_time

setopt hist_reduce_blanks
setopt hist_verify
setopt bang_hist

if (( $+commands[hstr] )); then
	alias hh=hstr                    # hh to be alias for hstr
	setopt histignorespace           # skip cmds w/ leading space from history
	export HSTR_CONFIG=hicolor,raw-history-view
	# Keep fzf's history binding when this file is sourced again.
	if (( ! $+commands[fzf] || ${_dotfiles_fzf_failed:-0} )) || ! zle -l fzf-history-widget >/dev/null 2>&1; then
		bindkey -s "\C-r" "\C-a hstr -- \C-j"     # bind hstr to Ctrl-r (for Vi mode check doc)
	fi

	export HISTFILE
fi

return 0
