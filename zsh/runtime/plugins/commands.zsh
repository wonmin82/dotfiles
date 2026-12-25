function __dotfiles_plugin_command()
{
	__dotfiles_run_maintenance plugins "$1" "$ZSHDATADIR" "$_SYSENV_OS" "$_SYSENV_DIST"
}

function install-plugins()
{
	if (( $# )); then
		print -ru2 -- 'Usage: install-plugins'
		return 2
	fi
	__dotfiles_plugin_preflight && __dotfiles_plugin_command install
}

function update-plugins()
{
	if (( $# )); then
		print -ru2 -- 'Usage: update-plugins'
		return 2
	fi
	__dotfiles_plugin_preflight && __dotfiles_plugin_command update
}

return 0
