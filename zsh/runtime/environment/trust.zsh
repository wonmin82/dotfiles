# function: __dotfiles_mise_trusted
# $1: path
# $2: directory for a searchable PATH entry, otherwise an executable file
# Succeed when $1 is an absolute path to the requested object that only
# trusted users can change or redirect, and set REPLY to the file with links
# resolved. The system must resolve $1 to that file, so a file used as a
# directory, as in FILE/ or FILE/../NAME, fails. The path is then followed one
# name at a time, as the system follows it. Every directory on the way and the
# file need a trusted owner, no group write by another group and no write by
# others, except a root-owned sticky directory such as /tmp, and every link
# needs a trusted owner. Trusted are root and the current user, and for group
# write also the root group and the groups of the current user, as in a
# Homebrew prefix. A broken link or more than 40 links fail. This checks one
# moment and cannot rule out later changes.
function __dotfiles_mise_trusted()
{
	emulate -L zsh
	setopt extended_glob
	local rest=$1 entry=/ name gid
	local -i links=0
	local -a match target
	REPLY=''
	[[ $rest == /* ]] || return 1
	if [[ ${2-} == directory ]]; then
		[[ -d $rest && -x $rest ]] || return 1
	else
		[[ -f $rest && -x $rest ]] || return 1
	fi
	while :; do
		# entry exists and is no link.
		match=($entry(N^u0U))
		(( ! $#match )) || return 1
		match=($entry(Nf:o+w:))
		if (( $#match )); then
			match=($entry(N/u0t))
			(( $#match )) || return 1
		fi
		match=($entry(Nf:g+w:))
		if (( $#match )); then
			for gid in 0 $GID ${(v)usergroups}; do
				match=($entry(Ng$gid))
				(( ! $#match )) || break
			done
			(( $#match )) || return 1
		fi
		# Go on to the next name that is no link. Directories above entry
		# and / are checked already.
		# Some systems accept FILE/../NAME in the initial file test.
		[[ -z $rest || -d $entry ]] || return 1
		while :; do
			rest=${rest##/#}
			[[ -n $rest ]] || break 2
			name=${rest%%/*} rest=${rest:$#name}
			if [[ $name == . ]]; then
				continue
			elif [[ $name == .. ]]; then
				entry=${entry:h}
			elif [[ -L ${entry%/}/$name ]]; then
				(( ++links <= 40 )) || return 1
				match=(${entry%/}/$name(N^u0U))
				(( ! $#match )) || return 1
				zmodload -F zsh/stat b:zstat 2>/dev/null &&
					zstat -L -A target +link -- "${entry%/}/$name" 2>/dev/null || return 1
				[[ $target[1] != /* ]] || entry=/
				rest=$target[1]$rest
			else
				entry=${entry%/}/$name
				[[ -e $entry ]] || return 1
				break
			fi
		done
	done
	if [[ ${2-} == directory ]]; then
		[[ -d $entry && -x $entry ]] || return 1
	else
		[[ -f $entry && -x $entry ]] || return 1
	fi
	REPLY=$entry
}

# function: __dotfiles_mise_identity
# $1: path
# With a second argument, also set the caller's local mise_file to the
# trusted, resolved path.
# Succeed when __dotfiles_mise_trusted accepts the path, and set REPLY to the
# identity of the file with links resolved: device, inode, size, modification
# and change time. Another link to the same unchanged file has the same
# identity. A replaced file or one whose metadata changed has another, but a
# change within the same second that keeps the size can go unnoticed. Like
# the trust check, it describes one moment.
function __dotfiles_mise_identity()
{
	emulate -L zsh
	local -A stat
	__dotfiles_mise_trusted "$1" && zmodload -F zsh/stat b:zstat 2>/dev/null &&
		zstat -H stat -- "$REPLY" 2>/dev/null || { REPLY=''; return 1; }
	(( $# < 2 )) || mise_file=$REPLY
	REPLY=$stat[device]:$stat[inode]:$stat[size]:$stat[mtime]:$stat[ctime]
}

# Ask the platform account database by effective UID. Neither USER nor a
# named directory (which the shell can redefine) establishes that binding.
function __dotfiles_mise_account()
{
	local REPLY record
	local -a fields homes ids
	if [[ $_SYSENV_OS == macos ]]; then
		__dotfiles_mise_trusted /usr/bin/dscacheutil || return 1
		record=$(exec -c /usr/bin/dscacheutil -q user -a uid "$EUID") || return $?
		fields=("${(@f)record}")
		homes=("${(@M)fields:#dir: *}")
		ids=("${(@M)fields:#uid: *}")
		[[ $#homes == 1 && $#ids == 1 && $ids[1] == "uid: $EUID" ]] || return 1
		account_home=${homes[1]#dir: }
	else
		__dotfiles_mise_trusted /usr/bin/getent || return 1
		record=$(exec -c /usr/bin/getent passwd "$EUID") || return $?
		[[ $record != *$'\n'* ]] || return 1
		fields=("${(@s.:.)record}")
		[[ $#fields == 7 && $fields[3] == "$EUID" ]] || return 1
		account_home=$fields[6]
	fi
	[[ $account_home == /* && $account_home != *[:[:cntrl:]]* &&
	   $account_home == "$HOME" && -d $account_home && -x $account_home ]]
}

# function: __dotfiles_mise_parser_file
# $1: parser path
# Succeed when $1 is a JSON parser that dotfiles may run, and set REPLY to the
# file to run. It must be a trusted executable in a standard user, Homebrew or
# system directory, and not mise, as a mise shim is. A file that is not owned
# by root must lie in the prefix of that directory, such as Homebrew's Cellar
# or ~/.local/share, never in a project or another tree.
function __dotfiles_mise_parser_file()
{
	emulate -L zsh
	local -a reply standard match
	# .zshenv provides the standard directories.
	(( $+functions[__dotfiles_path_order] && $+functions[__dotfiles_bun_package] )) || return 1
	__dotfiles_path_order
	standard=("${reply[@]}")
	[[ ${HOMEBREW_PREFIX-} != /* ]] || standard+=("$HOMEBREW_PREFIX/bin")
	(( ${standard[(Ie)${1:h}]} )) && __dotfiles_mise_trusted "$1" || return 1
	! __dotfiles_bun_package "$1" || return 1
	# mise runs as itself under these names.
	[[ ${REPLY:t} != mise(|-*) && ( -z ${_dotfiles_mise+x} || ! $REPLY -ef $_dotfiles_mise[exe] ) ]] || return 1
	match=($REPLY(Nu0))
	(( $#match )) || [[ $REPLY == ${${1:h:h:A}%/}/* ]]
}

# Classify only a live installation. A PATH entry or a previous discovery
# record in isolation cannot authorize running an executable.
function __dotfiles_tool_provider()
{
	emulate -L zsh
	setopt extendedglob
	local name=$1 exe=$2 REPLY mise_file record prefix version_id
	local -a fields
	local -i npm_link=0
	[[ $name == npm && ${3-} == status && -L $exe ]] && npm_link=1
	provider=unknown version=unknown identity=''
	(( $+functions[__dotfiles_mise_identity] && $+functions[__dotfiles_mise_trusted] &&
	   $+functions[__dotfiles_bun_package] )) || return 1
	[[ $exe == /* && $exe != */shims/* ]] &&
		{ (( npm_link )) || [[ $exe == "$HOME/.local/bin/uv" && ! -L $exe ]] || ! __dotfiles_bun_package "$exe"; } &&
		__dotfiles_mise_identity "$exe" resolve || return 1
	identity=$REPLY
	[[ $mise_file != */shims/* && ( $npm_link == 1 || $mise_file != */node_modules/* ) &&
	   ( $name == mise || -z ${_dotfiles_mise+x} || ! $exe -ef $_dotfiles_mise[exe] ) ]] || return 1
	# Script entry points such as npm can have a different resolved basename.
	[[ $name != (uv|bun|mise) || ${mise_file:t} == "$name" ]] || return 1
	if [[ $exe == "$HOME/.local/bin/uv" || $exe == "$HOME/.bun/bin/bun" ||
		  $exe == "$HOME/.local/bin/mise" ]]; then
		if [[ $mise_file == "${HOME:A}/${exe#"$HOME/"}" && ! -L $exe ]]; then
			provider=standalone
			return 0
		fi
	fi
	prefix=${exe:h:h}
	if [[ $prefix == (/usr/local|/opt/homebrew) && $exe == "$prefix/bin/$name" ]] &&
			__dotfiles_mise_trusted "$prefix/bin/brew" && [[ ${REPLY:h:h} == "$prefix"(|/Homebrew) ]]; then
		if [[ $name == brew || $mise_file == "$prefix"(|/Homebrew)/Cellar/"$name"/[^/]##/bin/"$name" ]]; then
			provider=Homebrew
			[[ $name == brew ]] || version=${mise_file:h:h:t}
			return 0
		fi
	fi
	(( $+functions[__dotfiles_mise_signature] )) &&
		[[ ${_dotfiles_mise[discovery]-} == valid ]] &&
		__dotfiles_mise_identity "$_dotfiles_mise[exe]" || return 1
	version_id=$REPLY
	__dotfiles_mise_signature base
	[[ $_dotfiles_mise[good] == "$REPLY"$'\0'"$version_id" ]] || return 1
	for record in "${_dotfiles_mise_installs[@]}"; do
		fields=("${(@ps:\t:)record}")
		if [[ ( $fields[2] == "$name" || ${fields[2]}:$name == (node:npm|python:pip|python:python3|rust:rustc) ) &&
			  $fields[6] == PATH && ${fields[4]:A} == "$fields[5]" &&
			  $mise_file == "$fields[5]"/* && $exe == "$fields[4]"/* ]]; then
			if [[ $name == npm ]]; then
				(( npm_link )) && [[ $fields[2] == node && $exe == "$fields[4]/bin/npm" &&
					$mise_file == "$fields[5]/lib/node_modules/npm/bin/npm-cli.js" ]] || continue
				provider=mise
				return 0
			fi
			provider=mise version=$fields[3]
			return 0
		fi
	done
	return 1
}

return 0
