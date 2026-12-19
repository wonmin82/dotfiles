ZSH_TMUX_AUTOSTART=false
ZSH_TMUX_AUTOSTART_ONCE=false
ZSH_TMUX_AUTOCONNECT=false
ZSH_TMUX_AUTOQUIT=false
# Keep the plugin's fallback for missing or custom configs. Its wrapper
# sources ZSH_TMUX_CONFIG after setting its own default-terminal.
ZSH_TMUX_FIXTERM=true

export ZSH_TMUX_CONFIG="$HOME/.tmux.conf"

typeset -g _dotfiles_failed_plugin_config=''

function __dotfiles_require_plugin_config()
{
	if [[ -n $_dotfiles_failed_plugin_config ]]; then
		print -ru2 -- "dotfiles: could not load $_dotfiles_failed_plugin_config. Restore it with the dotfiles installer and start a new Zsh session."
		return 1
	fi
	local config=${ZDOTDIR:-$HOME}/runtime/plugins file
	for file in "$config/state.zsh" "$config/commands.zsh" "$config/bundles.zsh"; do
		if [[ ! -f $file || ! -r $file || ! -s $file ]]; then
			print -ru2 -- "dotfiles: plugin management configuration is missing or incomplete: $file. Restore it with the dotfiles installer and start a new Zsh session."
			return 1
		fi
	done
	if (( $+functions[install-plugins] && $+functions[update-plugins] &&
		  $+functions[__dotfiles_manager_missing] && $+functions[__dotfiles_plugin_command] &&
		  $+functions[__dotfiles_check_plugin_maintenance] &&
		  $+functions[__dotfiles_bundles] && $+functions[__dotfiles_add_bundles] &&
		  $+functions[__dotfiles_read_loader] && $+functions[__dotfiles_plugins_metadata] )); then
		return 0
	fi
	print -ru2 -- 'dotfiles: plugin management configuration is missing or incomplete. Restore it with the dotfiles installer and start a new Zsh session.'
	return 1
}

# Plugin config and loader rejection must also discard any incoming bundle state.
unset _dotfiles_omz_root _dotfiles_bundle_{completion,plugins,editor}
_dotfiles_plugin_config=${ZDOTDIR:-$HOME}/runtime/plugins
if [[ -f $_dotfiles_plugin_config/state.zsh && -r $_dotfiles_plugin_config/state.zsh &&
	  -s $_dotfiles_plugin_config/state.zsh ]] &&
		! builtin source "$_dotfiles_plugin_config/state.zsh"; then
	_dotfiles_failed_plugin_config=$_dotfiles_plugin_config/state.zsh
fi
if [[ -f $_dotfiles_plugin_config/commands.zsh && -r $_dotfiles_plugin_config/commands.zsh &&
	  -s $_dotfiles_plugin_config/commands.zsh ]] &&
		! builtin source "$_dotfiles_plugin_config/commands.zsh"; then
	_dotfiles_failed_plugin_config=$_dotfiles_plugin_config/commands.zsh
fi
if [[ -f $_dotfiles_plugin_config/bundles.zsh && -r $_dotfiles_plugin_config/bundles.zsh &&
	  -s $_dotfiles_plugin_config/bundles.zsh ]] &&
		! builtin source "$_dotfiles_plugin_config/bundles.zsh"; then
	_dotfiles_failed_plugin_config=$_dotfiles_plugin_config/bundles.zsh
fi
unset _dotfiles_plugin_config
if ! __dotfiles_require_plugin_config; then
	_dotfiles_startup_error=1
	unset _dotfiles_omz_root _dotfiles_bundle_{completion,plugins,editor}
else
	__dotfiles_read_loader || :
fi
if ! __ensure_dir_exists "$ZSHDATADIR"; then
	print -ru2 -- "dotfiles: could not prepare $ZSHDATADIR. Check the Zsh data directory and start a new Zsh session."
	_dotfiles_startup_error=1
fi

ZSH_AUTOSUGGEST_STRATEGY=(history completion)
ZSH_AUTOSUGGEST_BUFFER_MAX_SIZE=80
# The generated completion bundle calls this before adding Docker's fpath.
function __dotfiles_docker_completion_cache()
{
	if [[ -n ${ZSH_CACHE_DIR-} && -d "$ZSH_CACHE_DIR/completions" ]]; then
		fpath=("$ZSH_CACHE_DIR/completions" "${fpath[@]}")
	fi
}

zmodload zsh/terminfo 2>/dev/null || :
if [[ -n ${_dotfiles_bundle_completion-} ]]; then
	ZSH=$_dotfiles_omz_root
	: ${ZSH_CACHE_DIR:=$ZSHDATADIR/antidote/omz-cache}
	: ${ZSH_CUSTOM:=$ZSH/custom}
	# Bundles can end on an upstream command or an inactive condition.
	__dotfiles_save_ls_colors
	builtin eval "$_dotfiles_bundle_completion" || :
	__dotfiles_restore_ls_colors
fi
unset _dotfiles_bundle_completion

return 0
