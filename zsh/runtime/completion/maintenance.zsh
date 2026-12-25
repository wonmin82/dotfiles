# The caller supplies a local candidates array for each validation phase.
function __dotfiles_collect_caches()
{
	candidates=("$ZSHDATADIR"/.zcompdump-dotfiles.<->.<->(N)
		"$ZSHDATADIR"/.zcompdump-dotfiles.<->.<->.zwc(N))
}

function __dotfiles_validate_caches()
{
	local file REPLY
	local -i errors=0
	for file in "${candidates[@]}"; do
		if ! __dotfiles_cache_object "$file" file; then
			print -ru2 -- "Unsafe or inaccessible completion cache: ${(q)file}"
			(( ++errors ))
		fi
	done
	if (( $#candidates )) && [[ ! -w $ZSHDATADIR ]]; then
		print -ru2 -- "Cannot delete caches in ${(q)ZSHDATADIR}."
		return 1
	fi
	(( ! errors ))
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
			return 1
		fi
		(( ++removed ))
	done
	REPLY=$removed
}

return 0
