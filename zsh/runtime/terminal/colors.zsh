# Direct-color terminfo advertises RGB at this boundary. A tmux pane with
# ordinary 256-color terminfo does not establish what the attached client
# supports. For a local iTerm2 tty, use its session information as well.
function __dotfiles_truecolor()
{
	(( ${terminfo[colors]:-0} >= 16777216 )) && return 0
	(( ${terminfo[colors]:-0} >= 256 )) &&
		[[ -t 1 && -z ${TMUX-}${SSH_CONNECTION-}${SSH_CLIENT-}${SSH_TTY-} &&
		   ${TERM_PROGRAM-} == iTerm.app && -n ${ITERM_SESSION_ID-} ]]
}

# Do not invoke shims, including symlinks or hard links to the active mise.
# An installed executable later on PATH can still supply the optional feature.
function __dotfiles_theme_tool()
{
	emulate -L zsh
	local name=$1 directory tool real answer
	local user_shims=${MISE_SHIMS_DIR:-${MISE_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mise}/shims}
	local system_shims=${MISE_SYSTEM_DATA_DIR:-/usr/local/share/mise}/shims
	local mise=${_dotfiles_mise[exe]:-${commands[mise]-}}
	REPLY=
	for directory in "$path[@]"; do
		[[ $directory == /* && $directory != */shims(|/) ]] || continue
		tool=$directory/$name
		[[ -f $tool && -x $tool ]] || continue
		if (( $+functions[__dotfiles_bun_package] )) && __dotfiles_bun_package "$tool"; then continue; fi
		real=${tool:A}
		[[ ${directory:A} != ${user_shims:A} && ${directory:A} != ${system_shims:A} &&
		   $real != */shims/* && ${real:t} != mise(|-*|.*) ]] || continue
		[[ $real != "${2-}" && ( -z $mise || ! $real -ef $mise ) ]] || continue
		# Only explicit theme maintenance supplies a Python minor version.
		if [[ -n ${3-} ]]; then
			answer=$(command "$real" -IB -c 'import sys; print("ok" if sys.version_info >= (3, int(sys.argv[1])) else "old")' "$3") || return $?
			case $answer in
				(old) continue ;;
				(ok) ;;
				(*) print -ru2 -- 'update-themes: invalid Python version response.'; return 1 ;;
			esac
		fi
		REPLY=$real
		return 0
	done
	# A versioned search reports exhaustion with an empty REPLY.
	[[ -n ${3-} ]]
}

function __dotfiles_ls_colors_pattern()
{
	# vivid's built-in database also emits the literal suffix *Icon\r.
	local octet='(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[0-9][0-9]?)'
	local color="(38|48);2;$octet;$octet;$octet"
	[[ $1 != 8-bit ]] || color="(38|48);5;$octet"
	local sgr="([0-9]|$color)"
	local entry="([a-zA-Z0-9_.*+~/-]|\\\\r)+=$sgr(;$sgr)*"
	REPLY="^${entry}(:${entry})*$"
}

function __dotfiles_save_ls_colors()
{
	if [[ ${DOTFILES_LS_COLORS_MODE-} == preserve || ${_dotfiles_ls_colors_local-} == 1 ||
	      ${LS_COLORS-x} == '' ]]; then
		typeset -g _dotfiles_ls_colors_type=${(t)LS_COLORS-}
		typeset -g _dotfiles_ls_colors_value=${LS_COLORS-}
		typeset -g _dotfiles_ls_colors_preserve=1
	fi
}

function __dotfiles_restore_ls_colors()
{
	if [[ ${_dotfiles_ls_colors_preserve-} == 1 &&
	      ${+LS_COLORS}:${LS_COLORS-}:${(t)LS_COLORS-} != "1:$_dotfiles_ls_colors_value:$_dotfiles_ls_colors_type" ]]; then
		case $_dotfiles_ls_colors_type in
			('') unset LS_COLORS ;;
			(*-export*) export LS_COLORS=$_dotfiles_ls_colors_value ;;
			(*) typeset -g +x LS_COLORS=$_dotfiles_ls_colors_value ;;
		esac
	fi
	unset _dotfiles_ls_colors_type _dotfiles_ls_colors_value
}

function __dotfiles_ls_path()
{
	# The caller retains the identities for a second walk after opening.
	local current=$1 remainder=$2 aliases=$3 next target
	local -a pending=("${(@s:/:)remainder}")
	while (( ${#pending} )); do
		next=$pending[1]
		shift pending
		[[ -n $next && $next != . ]] || continue
		next=${current%/}/$next
		zstat -L -H info -- "$next" || return 1
		local identity="${info[device]}:${info[inode]}:${info[uid]}:${info[mode]}"
		(( info[uid] == 0 || info[uid] == EUID )) || return 1
		case $(( info[mode] & 8#170000 )) in
			($(( 8#120000 )))
				(( aliases > 0 )) && [[ -n $info[link] && $info[link] != *[[:cntrl:]]* ]] || return 1
				(( --aliases ))
				directories[$next]="$identity:$info[link]"
				target=$info[link]
				[[ $target == /* ]] || target=${current%/}/$target
				target=${target:a}
				pending=("${(@s:/:)target}" "${pending[@]}")
				current=/
				;;
			($(( 8#040000 )))
				(( !(info[mode] & 8#022) || (info[uid] == 0 && info[mode] & 8#1000) )) || return 1
				directories[$next]="$identity:"
				current=$next
				;;
			(*) return 1 ;;
		esac
	done
	zstat -L -H info -- "$current" || return 1
	(( info[uid] == EUID && !(info[mode] & 8#022) )) || return 1
	REPLY=$current
}

function __dotfiles_ls_file_identity()
{
	(( (info[mode] & 8#177777) == 8#100600 && info[uid] == EUID &&
	   info[nlink] == 1 && info[size] > 0 && info[size] <= max_size )) || return 1
	REPLY="${info[device]}:${info[inode]}:${info[uid]}:${info[mode]}:${info[nlink]}:${info[size]}:${info[mtime]}:${info[ctime]}"
}

function __dotfiles_read_ls_colors()
{
	emulate -L zsh
	local LC_ALL=C
	local cache home home_lexical home_identity data=${1:h} rgb indexed payload count fd REPLY path identity
	local probe_fd before_open open_options=nofollow,cloexec
	local -i max_size=131072
	local -A info directories
	local -a lines
	zmodload zsh/system && zmodload zsh/stat || return 1
	for path in "$HOME" "$data"; do
		[[ $path == /* && $path != //* && /$path/ != */../* && $path != *[[:cntrl:]]* ]] || return 1
	done
	__dotfiles_ls_path / "$HOME" 16 2>/dev/null || return 1
	home=$REPLY
	home_identity="${info[device]}:${info[inode]}:${info[uid]}:${info[mode]}"
	# Only the verified HOME prefix may be substituted with its canonical path.
	path=$HOME
	home_lexical=${path:a}
	data=${data:a}
	if [[ $data == "$home_lexical" || $data == "$home_lexical/"* ]]; then
		__dotfiles_ls_path "$home" "${data#"$home_lexical"}" 0 2>/dev/null || return 1
	else
		__dotfiles_ls_path / "$data" 0 2>/dev/null || return 1
	fi
	cache=$REPLY/ls-colors
	if sysopen -r -o nofollow,nonblock,cloexec -u probe_fd -- /dev/null 2>/dev/null; then
		exec {probe_fd}<&-
		open_options=nofollow,nonblock,cloexec
	else
		# A failed probe alone does not establish that only nonblock is unavailable.
		sysopen -r -o "$open_options" -u probe_fd -- /dev/null 2>/dev/null || return 1
		exec {probe_fd}<&-
		# Older Zsh can only check the type before opening and compare afterward.
		zstat -L -H info -- "$cache" 2>/dev/null && __dotfiles_ls_file_identity || return 1
		before_open=$REPLY
	fi
	sysopen -r -o "$open_options" -u fd -- "$cache" 2>/dev/null || return 1
	{
		zstat -H info -f "$fd" && __dotfiles_ls_file_identity || return 1
		identity=$REPLY
		[[ -z $before_open || $before_open == "$identity" ]] || return 1
		sysread -c count -s $(( max_size + 1 )) -i "$fd" payload || return 1
		(( count == info[size] )) || return 1
		zstat -L -H info -- "$cache" 2>/dev/null && __dotfiles_ls_file_identity || return 1
		[[ $identity == "$REPLY" ]] || return 1
		zstat -H info -- "$HOME" 2>/dev/null || return 1
		[[ $home_identity == "${info[device]}:${info[inode]}:${info[uid]}:${info[mode]}" ]] || return 1
		for path in "${(@k)directories}"; do
			zstat -L -H info -- "$path" 2>/dev/null || return 1
			[[ $directories[$path] == "${info[device]}:${info[inode]}:${info[uid]}:${info[mode]}:$info[link]" ]] || return 1
		done
	} always {
		exec {fd}<&-
	}
	lines=("${(@f)payload}")
	(( ${#lines} == 4 )) &&
		[[ $lines[1] == 'dotfiles vivid catppuccin-mocha v1' &&
		   $lines[2] == '24-bit '* && $lines[3] == '8-bit '* && -z $lines[4] ]] || return 1
	rgb=${lines[2]#* } indexed=${lines[3]#* }
	__dotfiles_ls_colors_pattern 24-bit
	[[ $rgb == *';38;2;'* && $rgb =~ $REPLY ]] || return 1
	__dotfiles_ls_colors_pattern 8-bit
	[[ $indexed == *';38;5;'* && $indexed =~ $REPLY ]] || return 1
	if __dotfiles_truecolor; then
		export LS_COLORS=$rgb
	else
		export LS_COLORS=$indexed
	fi
}

function __dotfiles_finalize_ls_colors()
{
	local REPLY data=$HOME/.local/share
	# Match the environment inherited by the refresh process.
	if [[ ${(t)XDG_DATA_HOME} == *-export* && $XDG_DATA_HOME == /* ]]; then
		data=$XDG_DATA_HOME
	fi
	data=${data%/}/dotfiles/themes/vivid/ls-colors
	if [[ ${_dotfiles_ls_colors_preserve-} != 1 &&
	      ${DOTFILES_LS_COLORS_MODE-} != preserve && ${_dotfiles_ls_colors_local-} != 1 &&
	      ${LS_COLORS-x} != '' ]] && (( ${terminfo[colors]:-0} >= 256 )) &&
			[[ -f $data ]] && __dotfiles_theme_tool vivid; then
		__dotfiles_read_ls_colors "$data" || :
	fi
	unset _dotfiles_ls_colors_preserve _dotfiles_ls_colors_local
	# Leave the command-completion workaround and specialized styles in place.
	zstyle ':completion:*' list-colors ${(s.:.)LS_COLORS}
}
