# Quote names here as global aliases can expand before the condition runs.
if __dotfiles_name_available 'show-completion-status'; then
	function 'show-completion-status'()
	{
		local usage='Usage: show-completion-status [--help]'
		if [[ $# == 1 && $1 == --help ]]; then
			print -r -- "$usage" 'Read startup and current disk state without making changes.'
			return 0
		fi
		if (( $# )); then
			print -ru2 -- "$usage"
			return 2
		fi
		if ! __dotfiles_same_data; then
			print -r -- "Startup: ${(q-)_dotfiles_completion_data:-unknown}" "Current: ${(q-)ZSHDATADIR:-unknown}"
			return 1
		fi
		__dotfiles_check_maintenance completion &&
			__dotfiles_run_maintenance completion status "$ZSHDATADIR" "${_dotfiles_completion_result-}" \
				"${_dotfiles_completion_mode-}" "${_dotfiles_completion_dump-}" "$#fpath"
	}
fi

if __dotfiles_name_available 'verify-completions'; then
	function 'verify-completions'()
	{
		local usage='Usage: verify-completions [--help]'
		if [[ $# == 1 && $1 == --help ]]; then
			print -r -- "$usage" 'Check initialization and cache safety without changing or testing registrations.'
			return 0
		fi
		if (( $# )); then
			print -ru2 -- "$usage"
			return 2
		fi
		__dotfiles_same_data && __dotfiles_check_maintenance completion &&
			__dotfiles_run_maintenance completion verify "$ZSHDATADIR" "${_dotfiles_completion_result-}" \
				"${_dotfiles_completion_mode-}"
	}
fi

if __dotfiles_name_available 'refresh-completions'; then
	function 'refresh-completions'()
	{
		local usage='Usage: refresh-completions [--help | --dry-run]' operation
		case $#:${1-} in
			(0:) operation=refresh ;;
			(1:--dry-run) operation=preview ;;
			(1:--help)
				print -rl -- "$usage" 'Delete managed completion caches for all search paths.' \
					'Preview without changes with --dry-run. Open a new interactive shell to rebuild.'
				return 0 ;;
			(*) print -ru2 -- "$usage"; return 2 ;;
		esac
		__dotfiles_same_data && __dotfiles_check_maintenance completion &&
			__dotfiles_run_maintenance completion "$operation" "$ZSHDATADIR"
	}
fi

return 0
