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

ZSHDATADIR="$HOME/.zsh_data"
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
	# Homebrew may extend only these defaults.
	if [[ -z ${MANPATH-} ]]; then
		export MANPATH="$HOME/.local/share/man:"
		typeset -g _dotfiles_manpath_default=1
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
	if [[ -r $ZDOTDIR/kervlo.zsh ]]; then
		source "$ZDOTDIR/kervlo.zsh"
	fi

	# The user's file runs once per shell, and its paths are final. Compare each
	# value and whether it is set. Any change counts as an explicit override.
	if [[ -f $HOME/.zshenv.path ]]; then
		typeset -g _dotfiles_path_before="${+PATH}:${PATH-}"
		typeset -g _dotfiles_manpath_before="${+MANPATH}:${MANPATH-}"
		typeset -g _dotfiles_infopath_before="${+INFOPATH}:${INFOPATH-}"
		source "$HOME/.zshenv.path"
		[[ ${+PATH}:${PATH-} == "$_dotfiles_path_before" ]] || typeset -g _dotfiles_path_override=1
		[[ ${+MANPATH}:${MANPATH-} == "$_dotfiles_manpath_before" ]] || unset _dotfiles_manpath_default
		[[ ${+INFOPATH}:${INFOPATH-} == "$_dotfiles_infopath_before" ]] || unset _dotfiles_infopath_default
		unset _dotfiles_path_before _dotfiles_manpath_before _dotfiles_infopath_before
	fi

	# macOS login reconciliation and Homebrew initialization read this state
	# later in startup and remove it. None of it is exported.
	if [[ $OSTYPE == darwin* && -o login ]]; then
		typeset -ga _dotfiles_login_path=("${path[@]}")
		(( ! ${+MANPATH} )) || typeset -g _dotfiles_login_manpath=$MANPATH
	fi
	if [[ $OSTYPE != darwin* || ! -o interactive ]]; then
		unset _dotfiles_manpath_default _dotfiles_infopath_default
		[[ $OSTYPE == darwin* && -o login ]] || unset _dotfiles_path_override
	fi
fi
#}}}

#  vim: set ft=zsh ts=4 sts=4 sw=4 tw=0 noet fdm=marker :
