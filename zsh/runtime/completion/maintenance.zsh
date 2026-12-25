# The caller supplies a local candidates array for each validation phase.
function __dotfiles_collect_caches()
{
	candidates=("$ZSHDATADIR"/.zcompdump-dotfiles.<->.<->(N)
		"$ZSHDATADIR"/.zcompdump-dotfiles.<->.<->.zwc(N))
}

function __dotfiles_validate_caches()
{
	local file
	local -i invalid=0
	for file in "${candidates[@]}"; do
		if ! __dotfiles_cache_object "$file" file; then
			print -ru2 -- "Unsafe or inaccessible completion cache: ${(q)file}"
			(( ++invalid ))
		fi
	done
	if [[ ${1-} != verify ]] && (( $#candidates )) && [[ ! -w $ZSHDATADIR ]]; then
		print -ru2 -- "Cannot delete caches in ${(q)ZSHDATADIR}."
		return 1
	fi
	REPLY=$invalid
	(( ! invalid ))
}

function __dotfiles_check_caches()
{
	if ! __dotfiles_owns_lock; then
		print -ru2 -- "Cannot confirm ownership of ${(q)lock}."
		return 1
	fi
	__dotfiles_collect_caches && __dotfiles_validate_caches
}

function __dotfiles_invalidate_completion()
{
	local -a candidates
	local file
	local -i removed=0
	__dotfiles_check_caches || return 1
	for file in "${candidates[@]}"; do
		if ! __dotfiles_owns_lock || ! command rm -- "$file"; then
			print -ru2 -- "Failed: ${(q)file}. Removed: $removed, failed: 1, unprocessed: $(( $#candidates - removed - 1 ))."
			for file in "${(@)candidates[removed+2,-1]}"; do
				print -ru2 -- "Unprocessed: ${(q)file}"
			done
			return 1
		fi
		(( ++removed ))
	done
	REPLY=$removed
}

function __dotfiles_completion_status()
{
	local result=$1 mode=$2 dump=$3 count=$4 exists=no locked=no
	local -a compiled=("${(@M)candidates:#*.zwc}")
	if [[ -n $dump ]]; then
		if [[ $dump != "$ZSHDATADIR"/.zcompdump-dotfiles.<->.<-> ]]; then
			print -ru2 -- 'Cannot confirm startup dump path.'
			return 1
		fi
		if ! __dotfiles_absent "$dump"; then
			[[ -L $dump || -e $dump ]] || return 1
			exists=yes
		fi
	fi
	__dotfiles_absent "$lock" || locked=yes
	print -rl -- "Initialization: ${result:-unknown}" "Cache: ${mode:-unknown}" \
		"Data: ${(q-)ZSHDATADIR}" "Startup dump: ${(q-)dump:-none}" "Dump present: $exists" \
		"fpath entries: $count" "Managed dumps: $(( $#candidates - $#compiled )), .zwc: $#compiled" "Lock present: $locked"
	[[ $result == (ready|failed) && ( $mode == uncached || ( $mode == managed && -n $dump ) ) ]]
}

function __dotfiles_verify_completion()
{
	local file
	local -i errors=0 warnings=0
	print -r -- "Initialization: ${1:-unknown}, cache: ${2:-unknown}"
	if [[ $1 != ready || $2 != (managed|uncached) ]]; then
		print -ru2 -- 'Completion initialization failed or state unavailable.'
		(( ++errors ))
	fi
	__dotfiles_lock_available || (( ++errors ))
	__dotfiles_validate_caches verify || (( errors += REPLY ))
	if [[ ! -w $ZSHDATADIR ]]; then
		print -ru2 -- 'Warning: cannot save completion caches.'
		(( ++warnings ))
	fi
	for file in "${candidates[@]}"; do
		if [[ $file == *.zwc ]] && __dotfiles_absent "${file%.zwc}"; then
			print -ru2 -- "Warning: orphaned compiled cache ${(q)file}"
			(( ++warnings ))
		fi
	done
	print -r -- "Checked: $#candidates, warnings: $warnings, errors: $errors"
	(( ! errors ))
}

# Only defer exit while recording the result of mkdir or the loader rename.
# The first signal also takes precedence if the external command fails.
function __dotfiles_maintenance_interrupt()
{
	[[ -n $pending_signal ]] || pending_signal=$1
	(( defer_signal )) || exit "$pending_signal"
}

function __dotfiles_maintenance_traps()
{
	pending_signal='' defer_signal=0
	trap '__dotfiles_maintenance_interrupt 129' HUP
	trap '__dotfiles_maintenance_interrupt 130' INT
	trap '__dotfiles_maintenance_interrupt 143' TERM
}

function __dotfiles_refresh_completion()
{
	local file
	__dotfiles_lock_available && __dotfiles_validate_caches || return 1
	if (( $#candidates )) && [[ -d $root && ! -w $root ]]; then
		print -ru2 -- "Cannot create lock in ${(q)root}."
		return 1
	fi
	if [[ $1 == preview ]]; then
		for file in "${candidates[@]}"; do
			print -r -- "Would remove: ${(q-)file}"
		done
		print -r -- "Planned: $#candidates. No changes made."
		return 0
	fi
	if (( ! $#candidates )); then
		print -r -- 'Removed: 0, failed: 0. No managed caches.'
		return 0
	fi
	__dotfiles_acquire_lock || return 1
	__dotfiles_invalidate_completion || return 1
	removed_count=$REPLY
}

function __dotfiles_finish_refresh()
{
	local -i primary=$1
	trap '' HUP INT TERM
	trap - EXIT
	if [[ -n $lock_id ]]; then
		if ! __dotfiles_release_lock && (( ! primary )); then
			primary=1
		fi
		if (( ! primary )); then
			print -r -- "Removed: $removed_count, failed: 0. Open a new interactive shell to rebuild completions."
		fi
	fi
	exit "$primary"
}

function __dotfiles_completion_main()
{
	local operation=$1
	local REPLY
	local -a candidates
	shift 2
	if [[ $ZSHDATADIR != /* ]] || ! __dotfiles_cache_metadata; then
		print -ru2 -- "Cannot validate absolute data path: ${(q)ZSHDATADIR}"
		return 1
	fi
	if __dotfiles_absent "$ZSHDATADIR"; then
		candidates=()
	elif __dotfiles_cache_directory "$ZSHDATADIR" &&
			{ __dotfiles_absent "$root" || __dotfiles_cache_directory "$root"; }; then
		__dotfiles_collect_caches || return 1
	else
		print -ru2 -- "Unsafe or inaccessible completion data or lock parent: ${(q)ZSHDATADIR}"
		return 1
	fi
	case $operation in
		(preview|refresh) __dotfiles_refresh_completion "$operation" ;;
		(status) __dotfiles_completion_status "$@" ;;
		(verify) __dotfiles_verify_completion "$@" ;;
		(*) return 2 ;;
	esac
}

if [[ $ZSH_EVAL_CONTEXT == toplevel ]]; then
	ZSHDATADIR=$2 root=$2/antidote lock=$2/antidote/maintenance.lock
	lock_id='' removed_count=0
	__dotfiles_maintenance_traps
	trap '__dotfiles_finish_refresh "${pending_signal:-$?}"' EXIT
	builtin source "${0:A:h}/cache.zsh" && builtin source "${0:A:h:h}/maintenance/lock.zsh" ||
		{ print -ru2 -- 'Restore maintenance modules with the dotfiles installer.'; exit 1; }
	__dotfiles_completion_main "$@"
	exit $?
fi

return 0
