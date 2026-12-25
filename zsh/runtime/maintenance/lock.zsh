# Callers own traps and staging. Never adopt an existing lock.
function __dotfiles_lock_available()
{
	local REPLY
	__dotfiles_absent "$root" && return 0
	__dotfiles_cache_directory "$root" && __dotfiles_absent "$lock" && return 0
	print -ru2 -- "Cannot acquire ${(q)lock}. Check for an active plugin maintenance operation or unsafe lock path."
	return 1
}

function __dotfiles_owns_lock()
{
	local REPLY
	__dotfiles_cache_directory "$ZSHDATADIR" && __dotfiles_cache_directory "$root" &&
		__dotfiles_cache_directory "$lock" && [[ $REPLY == "$lock_id" && -n $lock_id ]]
}

function __dotfiles_acquire_lock()
{
	local REPLY
	umask 077
	__dotfiles_cache_directory "$ZSHDATADIR" || return 1
	__dotfiles_lock_available || return 1
	if __dotfiles_absent "$root"; then
		command mkdir -- "$root" || return 1
	fi
	__dotfiles_cache_directory "$root" || return 1
	# A path alone cannot prove ownership after a failed or interrupted mkdir.
	local -i defer_signal=1
	if command mkdir -- "$lock" && __dotfiles_cache_directory "$lock"; then
		lock_id=$REPLY
		defer_signal=0
		return "${pending_signal:-0}"
	fi
	print -ru2 -- "Cannot confirm lock acquisition. Inspect ${(q)lock} before retrying."
	return 1
}

function __dotfiles_release_lock()
{
	__dotfiles_owns_lock && command rmdir -- "$lock" && return 0
	print -ru2 -- "Cannot release lock. Inspect ${(q)lock} before retrying."
	return 1
}

return 0
