#*****************************************
#*                                       *
#*                .zshenv                *
#*                                       *
#*            by Wonmin Jung             *
#*          wonmin82@gmail.com           *
#*      https://github.com/wonmin82      *
#*                                       *
#*****************************************

# umask setting for security {{{
umask 022
# }}}

# Variables {{{
ZDOTDIR="$HOME/.zsh"

ZSHDATADIR="${ZSHDATADIR:-$HOME/.zsh_data}"
HISTFILE="$ZSHDATADIR/.zsh_history"

skip_global_compinit=1

# locale setting
export LC_ALL="en_US.UTF-8"
export LANG="en_US.UTF-8"
export LANGUAGE="en_US.UTF-8"

# PAGER, EDITOR setting
(( $+commands[less] )) && export PAGER="less" || export PAGER="more"
export EDITOR="vim"

# gcc color setting
export GCC_COLORS="error=01;31:warning=01;35:note=01;36:caret=01;32:locus=01:quote=01"
#}}}

# Functions for internal use {{{
function __dotfiles_name_available()
{
	(( ! $+functions[$1] && ! $+aliases[$1] && ! $+galiases[$1] &&
	   ! $+builtins[$1] && ! $+commands[$1] ))
}

# Keep ordinary shell lookup intact. Automatic calls may skip a global Bun
# package and use the next provider, including an existing user wrapper.
function __dotfiles_bun_bin()
{
	# BUN_INSTALL can be a shared prefix. Only dedicated global bins
	# establish package origin without a link through node_modules.
	[[ $1 -ef $HOME/.local/share/bun/bin ||
	   ( -n ${BUN_INSTALL_BIN-} && $1 -ef $BUN_INSTALL_BIN ) ||
	   ( $1 -ef $HOME/.bun/bin && $2 != (bun|bunx) ) ]]
}

function __dotfiles_bun_package()
{
	local file=$1 real=${1:A}
	(( $+functions[__dotfiles_bun_bin] )) || return 0
	__dotfiles_bun_bin "${file:h}" "${file:t}" && return 0
	[[ /${file:l} == */node_modules/* || $file != "$real" || -L $file ]] || return 1

	# A linked package can resolve outside node_modules. Inspect each hop
	# before following it, including links in a PATH directory.
	local rest=$file current='' part next
	local -i hops=0
	local -a target
	[[ $rest == /* ]] || rest=${PWD:A}/$rest
	while [[ -n $rest ]]; do
		rest=${rest#/}
		part=${rest%%/*}
		if [[ $rest == */* ]]; then rest=${rest#*/}; else rest=''; fi
		case $part in
			(''|.) continue ;;
			(..) current=${current%/*}; continue ;;
		esac
		next=$current/$part
		if [[ ${part:l} == node_modules && $next -ef $current/node_modules ]]; then
			return 0
		fi
		if [[ -z $rest ]] && __dotfiles_bun_bin "$current" "$part"; then
			return 0
		fi
		if [[ -L $next ]]; then
			(( ++hops <= 40 )) && zmodload -F zsh/stat b:zstat 2>/dev/null &&
				builtin zstat -L -A target +link -- "$next" 2>/dev/null &&
				[[ -n $target[1] && $target[1] != *[[:cntrl:]]* ]] || return 0
			[[ $target[1] != /* ]] || current=''
			rest=$target[1]${rest:+/$rest}
		else
			[[ -e $next && ( -z $rest || ( -d $next && -x $next ) ) ]] || return 0
			current=$next
		fi
	done
	[[ ! $current -ef $file ]]
}

function __dotfiles_auto_tool()
{
	local dir
	(( $+functions[__dotfiles_bun_package] )) || { REPLY=''; return 1; }
	# A cached name can be stale or lack execute permission.
	for dir in "${path[@]}"; do
		[[ -x $dir/$1 && -f $dir/$1 ]] && ! __dotfiles_bun_package "$dir/$1" || continue
		REPLY=$dir/$1
		return 0
	done
	REPLY=''
	return 1
}

# function: __ensure_dir_exists
# $1: directory name to make if doesn't exist
function __ensure_dir_exists()
{
	if [[ ! -d $1 ]]; then
		mkdir -p $1
	fi
}

# function: __dotfiles_path_order
# Set reply to the known standard user, Cargo, Homebrew and system
# directories in their default precedence order.
function __dotfiles_path_order()
{
	reply=(
		"$HOME/.local/bin" "$HOME/.local/go/bin" "$HOME/.cargo/bin"
		/opt/homebrew/bin /opt/homebrew/sbin /usr/local/bin /usr/local/sbin
		/usr/bin /bin /usr/sbin /sbin
	)
}

# function: __dotfiles_path_insert
# $1: directory to add when PATH does not contain it
# $2...: known directories in precedence order (default: __dotfiles_path_order)
# Insert the directory before the first PATH entry that follows it in that
# order, or append it. Other entries keep their order.
function __dotfiles_path_insert()
{
	emulate -L zsh
	local entry=$1
	local -i index
	local -a order reply
	shift
	(( ! ${path[(Ie)$entry]} )) || return 0
	order=("$@")
	if (( ! $#order )); then
		__dotfiles_path_order
		order=("${reply[@]}")
	fi
	order=("${(@)order[${order[(Ie)$entry]}+1,-1]}")
	for (( index = 1; index <= $#path; ++index )); do
		(( ! ${order[(Ie)${path[index]}]} )) || break
	done
	path=("${(@)path[1,index-1]}" "$entry" "${(@)path[index,-1]}")
}
#}}}

# Path configurations {{{
# Set some paths
cdpath=( . )
typeset -U cdpath
export CDPATH

fpath=( "$fpath[@]" )
typeset -U fpath
# Let each new Zsh session select its own completion paths.
typeset +x FPATH

# Initialize the base environment once per shell. Sourcing this file again
# keeps later changes, including entries that the user removed.
if (( ! ${+_dotfiles_base_initialized} )); then
	typeset -g _dotfiles_base_initialized=1

	() {
		emulate -L zsh
		# Drop empty components, which would search the current directory,
		# and later duplicates. Keep relative and missing directories. The
		# unquoted expansion removes empty words, also when PATH is unset.
		path=(${(u)path})
		__dotfiles_path_insert "$HOME/.local/bin"
		__dotfiles_path_insert "$HOME/.local/go/bin"
		if (( $+commands[snap] && ! ${path[(Ie)/snap/bin]} )); then
			path+=(/snap/bin)
		fi
		if [[ -a /etc/synoinfo.conf ]] && (( ! ${path[(Ie)/usr/local/git/bin]} )); then
			path+=(/usr/local/git/bin)
		fi
	}
	export PATH

	# Keep inherited values. A trailing colon keeps the default search path.
	# Homebrew may extend only the INFOPATH default.
	if [[ -z ${MANPATH-} ]]; then
		export MANPATH="$HOME/.local/share/man:"
	fi
	if [[ -z ${INFOPATH-} ]]; then
		export INFOPATH="$HOME/.local/share/info:"
		typeset -g _dotfiles_infopath_default=1
	fi
	if [[ -z ${GOPATH+x} ]]; then
		export GOPATH="$HOME/.local/go:$HOME/work/go"
	fi

	# Import rust environment
	if [[ -f $HOME/.cargo/env ]]; then
		source "$HOME/.cargo/env"
	fi
	# Add the optional Kervlo paths after the user and Cargo paths.
	if [[ -r $ZDOTDIR/runtime/integrations/kervlo.zsh ]]; then
		source "$ZDOTDIR/runtime/integrations/kervlo.zsh"
	fi

	__dotfiles_path_insert "$HOME/.local/share/bun/bin" "$HOME/.local/share/bun/bin"

	# The user's file runs once per shell, and its paths are final. Compare PATH
	# and INFOPATH, including whether each is set, so later stages keep changed
	# values. MANPATH always keeps its final text.
	if [[ -f $HOME/.zshenv.local ]]; then
		typeset -g _dotfiles_path_before="${+PATH}:${PATH-}"
		typeset -g _dotfiles_infopath_before="${+INFOPATH}:${INFOPATH-}"
		[[ ! -o interactive ]] || typeset -g _dotfiles_ls_colors_before="${+LS_COLORS}:${LS_COLORS-}"
		source "$HOME/.zshenv.local"
		[[ ${+PATH}:${PATH-} == "$_dotfiles_path_before" ]] || typeset -g _dotfiles_path_override=1
		[[ ${+INFOPATH}:${INFOPATH-} == "$_dotfiles_infopath_before" ]] || unset _dotfiles_infopath_default
		if [[ -o interactive && ${+LS_COLORS}:${LS_COLORS-} != "$_dotfiles_ls_colors_before" ]]; then
			typeset -g _dotfiles_ls_colors_local=1
		fi
		unset _dotfiles_path_before _dotfiles_infopath_before _dotfiles_ls_colors_before
	fi

	# macOS login reconciliation and Homebrew initialization read this state
	# later in startup and remove it. None of it is exported. The PATH snapshot
	# records whether PATH is set, so an unset PATH stays unset.
	if [[ $OSTYPE == darwin* && -o login ]]; then
		typeset -g _dotfiles_login_path="${+PATH}:${PATH-}"
		(( ! ${+MANPATH} )) || typeset -g _dotfiles_login_manpath=$MANPATH
	fi
	if [[ $OSTYPE != darwin* || ! -o interactive ]]; then
		unset _dotfiles_infopath_default
		[[ $OSTYPE == darwin* && -o login ]] || unset _dotfiles_path_override
	fi
fi
#}}}

#  vim: set ft=zsh ts=4 sts=4 sw=4 tw=0 noet fdm=marker :
