function __dotfiles_plugins_metadata()
{
	local declarations=$1
	REPLY="# dotfiles loader v2 ${(qqqq)declarations}"
}

function __dotfiles_read_loader()
{
	local config=${ZDOTDIR:-$HOME}/runtime/plugins loader=$ZSHDATADIR/antidote/loader.zsh
	local declarations REPLY
	local -a loader_lines
	unset _dotfiles_omz_root _dotfiles_bundle_{completion,plugins,editor}
	if [[ -f $loader && ! -L $loader && -r $loader && -r $config/bundles.zsh ]]; then
		loader_lines=("${(@f)$(<"$loader")}")
		declarations=$(<"$config/bundles.zsh")
		__dotfiles_plugins_metadata "$declarations"
		if [[ ${loader_lines[1]-} == "$REPLY" ]] &&
				builtin eval "${(F)loader_lines[2,-1]}" &&
				[[ -n ${_dotfiles_omz_root-} && -n ${_dotfiles_bundle_completion-} &&
				   -n ${_dotfiles_bundle_plugins-} && -n ${_dotfiles_bundle_editor-} ]]; then
			return 0
		fi
	fi
	unset _dotfiles_omz_root _dotfiles_bundle_{completion,plugins,editor}
	print -ru2 -- 'dotfiles: plugin loader missing or incompatible. Run install-plugins and start a new Zsh session.'
	return 1
}

function __dotfiles_manager_missing()
{
	[[ ! -e $ZSHDATADIR/antidote/manager && ! -L $ZSHDATADIR/antidote/manager &&
	   ! -e $ZSHDATADIR/antidote/maintenance.lock && ! -L $ZSHDATADIR/antidote/maintenance.lock ]]
}

return 0
