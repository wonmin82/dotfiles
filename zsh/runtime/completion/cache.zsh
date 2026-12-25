# Use lstat even for absence. A failed access check is not a cache miss.
function __dotfiles_absent()
{
	local -i ERRNO=0
	[[ ! -L $1 ]] && [[ ${errnos[$ERRNO]-} == ENOENT ]]
}

function __dotfiles_cache_metadata()
{
	zmodload -F zsh/stat b:zstat && zmodload -F zsh/system p:errnos
}

# Leave device and inode in REPLY for lock identity checks.
function __dotfiles_cache_object()
{
	local -A info
	builtin zstat -L -H info -- "$1" 2>/dev/null &&
		(( info[uid] == EUID && !(info[mode] & 8#22) )) || return 1
	if [[ $2 == directory ]]; then
		(( (info[mode] & 8#170000) == 8#40000 )) && [[ -r $1 && -x $1 ]] || return 1
	else
		(( (info[mode] & 8#170000) == 8#100000 && info[nlink] == 1 )) && [[ -r $1 ]] || return 1
	fi
	REPLY=$info[device]:$info[inode]
}

function __dotfiles_cache_directory()
{
	local dir=$1
	# Strip only trailing separators and dots. Let the kernel resolve ..,
	# including paths with symlinked system ancestors such as macOS /var.
	while [[ $dir == (*/|*/.) ]]; do
		dir=${dir%/*}
	done
	[[ $dir == /* ]] && __dotfiles_cache_object "$dir" directory && [[ ! $dir -ef / ]]
}

function __dotfiles_startup_cache_safe()
{
	local REPLY parent=$ZSHDATADIR/antidote
	__dotfiles_cache_metadata && __dotfiles_cache_directory "$ZSHDATADIR" &&
		{ __dotfiles_absent "$parent" ||
			{ __dotfiles_cache_directory "$parent" && __dotfiles_absent "$parent/maintenance.lock"; }; }
}

function __dotfiles_cache_file()
{
	local REPLY
	__dotfiles_absent "$1" || __dotfiles_cache_object "$1" file
}

return 0
