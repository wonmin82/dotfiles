# Parse the standalone script only when a management operation is requested.
function __dotfiles_check_plugin_maintenance()
(
	local maintenance_script=$1
	if [[ ! -f $maintenance_script || ! -r $maintenance_script || ! -s $maintenance_script ]]; then
		print -ru2 -- "dotfiles: plugin maintenance script $maintenance_script is missing, unreadable or empty. Restore it with the dotfiles installer."
		return 1
	fi
	builtin typeset +x FPATH
	if ! \command \zsh -dfn "$maintenance_script"; then
		print -ru2 -- "dotfiles: could not validate syntax of plugin maintenance script $maintenance_script with Zsh. Check the interpreter and restore the script with the dotfiles installer."
		return 1
	fi
)

function __dotfiles_plugin_command()
(
	local maintenance_script=${ZDOTDIR:-$HOME}/runtime/plugins/maintenance.zsh
	__dotfiles_require_plugin_config && __dotfiles_check_plugin_maintenance "$maintenance_script" || return $?
	# Do not propagate interactive autoload paths, aliases, functions or options.
	builtin typeset +x FPATH
	\command \zsh -df "$maintenance_script" "$1" "$ZSHDATADIR" "$_SYSENV_OS" "$_SYSENV_DIST"
)

function install-plugins()
{
	if (( $# )); then
		print -ru2 -- 'Usage: install-plugins'
		return 2
	fi
	__dotfiles_plugin_command install
}

function update-plugins()
{
	if (( $# )); then
		print -ru2 -- 'Usage: update-plugins'
		return 2
	fi
	__dotfiles_plugin_command update
}

return 0
