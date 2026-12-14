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

# function: __dotfiles_path_insert
# $1: directory to add when PATH does not contain it
# $2...: known directories in precedence order. The default lists the
#        standard user, Cargo, Homebrew and system directories.
# Insert the directory before the first PATH entry that follows it in that
# order, or append it. Other entries keep their order.
function __dotfiles_path_insert()
{
	emulate -L zsh
	local entry=$1
	local -i index
	local -a order
	shift
	(( ! ${path[(Ie)$entry]} )) || return 0
	order=("$@")
	if (( ! $#order )); then
		order=(
			"$HOME/.local/bin" "$HOME/.local/go/bin" "$HOME/.cargo/bin"
			/opt/homebrew/bin /opt/homebrew/sbin /usr/local/bin /usr/local/sbin
			/usr/bin /bin /usr/sbin /sbin
		)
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
		# and later duplicates. Keep relative and missing directories.
		path=("${(@u)${(@)path:#}}")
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
	if [[ -z ${MANPATH-} ]]; then
		export MANPATH="$HOME/.local/share/man:"
	fi
	if [[ -z ${INFOPATH-} ]]; then
		export INFOPATH="$HOME/.local/share/info:"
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

	# The user's file runs once per shell, and its paths are final.
	if [[ -f $HOME/.zshenv.path ]]; then
		source "$HOME/.zshenv.path"
	fi
fi
#}}}

#  vim: set ft=zsh ts=4 sts=4 sw=4 tw=0 noet fdm=marker :
