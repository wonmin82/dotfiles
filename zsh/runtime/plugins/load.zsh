# OMZ registers these widgets directly. Preserve a user's existing
# registration, including a function named like the special widget itself.
function __dotfiles_save_omz_widgets()
{
	zmodload zsh/zleparameter || return $?
	local widget saved
	for widget in zle-line-init zle-line-finish self-insert bracketed-paste; do
		[[ -n ${widgets[$widget]-} && $widgets[$widget] != builtin ]] || continue
		saved="_dotfiles_saved_$widget"
		if [[ $widgets[$widget] == "user:$widget" ]]; then
			functions -c "$widget" "$saved" || return 1
			if ! zle -N "$saved"; then
				unfunction "$saved"
				return 1
			fi
		else
			zle -A "$widget" "$saved" || return 1
		fi
	done
}

function __dotfiles_restore_omz_widgets()
{
	local widget saved
	local -i failed=0
	for widget in zle-line-init zle-line-finish self-insert bracketed-paste; do
		saved="_dotfiles_saved_$widget"
		# The dotfiles keypad hook will take over from OMZ's direct widget.
		if [[ $1 == loaded ]]; then
			if [[ ${widgets[$saved]-} == "user:$saved" ]]; then
				if ! { functions -c "$saved" "$widget" && zle -N "$widget"; }; then
					failed=1
					continue
				fi
			elif (( $+widgets[$saved] )); then
				if ! zle -A "$saved" "$widget"; then
					failed=1
					continue
				fi
			elif [[ $widget == zle-line-* ]] && (( ${+terminfo[smkx]} && ${+terminfo[rmkx]} && $+widgets[$widget] )); then
				zle -D "$widget" || failed=1
			fi
		fi
		if (( $+widgets[$saved] )); then
			if [[ $widgets[$saved] == "user:$saved" ]]; then
				unfunction "$saved" || failed=1
			fi
			zle -D "$saved" || failed=1
		fi
	done
	return $failed
}

if [[ ${_SYSENV_DIST} == "ubuntu" ]]; then
	# Workaround for issue described in following link.
	# https://bugs.launchpad.net/ubuntu/+source/command-not-found/+bug/1766068
	# TODO: Should be removed when the issue is resolved. {{{
	if [[ $ZSH_VERSION == 5.<3->* || $ZSH_VERSION == <6->* ]]; then
		if [[ -s /etc/zsh_command_not_found ]]; then
			function command_not_found_handler {
				[[ -x /usr/lib/command-not-found ]] || return 1
				/usr/lib/command-not-found -- ${1+"$1"} && :
			}
		fi
	fi
	#}}}
fi

if (( $+functions[compdef] )) && [[ -n ${_dotfiles_bundle_plugins-} ]]; then
	# Antidote's directory bundle adds lib to fpath while sourcing it.
	# Load it only if compinit accepted that directory in the first place.
	if [[ -d $ZSH/lib ]] && (( ${fpath[(Ie)$ZSH/lib]} )); then
		if [[ ! -d $ZSH_CACHE_DIR ]] && ! command mkdir -p -- "$ZSH_CACHE_DIR"; then
			print -ru2 -- "dotfiles: could not prepare Oh My Zsh cache at $ZSH_CACHE_DIR. Check the path and start a new Zsh session."
			_dotfiles_startup_error=1
		fi
		if __dotfiles_save_omz_widgets; then
			builtin eval "$_dotfiles_bundle_plugins" || :
			if ! __dotfiles_restore_omz_widgets loaded; then
				print -ru2 -- 'dotfiles: could not restore user ZLE widgets after loading Oh My Zsh. Check the startup errors and start a new Zsh session.'
				_dotfiles_startup_error=1
			fi
		else
			__dotfiles_restore_omz_widgets skipped
			print -ru2 -- 'dotfiles: could not preserve user ZLE widgets before loading Oh My Zsh. Check the startup errors and start a new Zsh session.'
			_dotfiles_startup_error=1
		fi
	else
		print -ru2 -- 'dotfiles: Oh My Zsh lib is missing or was excluded by completion security checks. Check the checkout and start a new Zsh session.'
		_dotfiles_startup_error=1
	fi
fi
unset _dotfiles_omz_root _dotfiles_bundle_plugins

return 0
