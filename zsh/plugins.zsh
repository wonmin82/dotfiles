# Antidote is used only in the clean Zsh process that runs maintenance.
function __dotfiles_docker_completion_cache()
{
	if [[ -n ${ZSH_CACHE_DIR-} && -d "$ZSH_CACHE_DIR/completions" ]]; then
		fpath=("$ZSH_CACHE_DIR/completions" "${fpath[@]}")
	fi
}

function __dotfiles_plugins_metadata()
{
	local declarations=$1
	REPLY="# dotfiles loader v1 ${(qqqq)declarations}"
}

function __dotfiles_read_loader()
{
	local config=${ZDOTDIR:-$HOME} loader=$ZSHDATADIR/antidote/loader.zsh
	local content declarations REPLY
	unset _dotfiles_bundle_{completion,plugins,autosuggestions,highlighting}
	if [[ -f $loader && -r $loader && -r $config/plugin-bundles.zsh ]]; then
		content=$(<"$loader")
		declarations=$(<"$config/plugin-bundles.zsh")
		__dotfiles_plugins_metadata "$declarations"
		if [[ ${content%%$'\n'*} == "$REPLY" ]] &&
				builtin eval "$declarations" &&
				builtin eval "${content#*$'\n'}" &&
				[[ -n $_dotfiles_bundle_completion && -n $_dotfiles_bundle_plugins &&
				   -n $_dotfiles_bundle_autosuggestions && -n $_dotfiles_bundle_highlighting ]]; then
			return 0
		fi
	fi
	unset _dotfiles_bundle_{completion,plugins,autosuggestions,highlighting}
	print -ru2 -- 'dotfiles: plugin loader missing or incompatible. Run install-plugins and start a new Zsh session.'
	return 1
}

function __dotfiles_compinit()
{
	local dump=$ZSHDATADIR/.zcompdump-dotfiles
	local lock=$ZSHDATADIR/antidote/maintenance.lock
	local signature="# dotfiles fpath ${(qqqq)FPATH}" contents staging

	autoload -Uz compinit
	if [[ -e $lock || -L $lock ]]; then
		compinit -i -D
		return $?
	fi
	if [[ -f $dump && -r $dump && ! -e $dump.zwc ]]; then
		contents=$(<"$dump")
		if [[ ${contents##*$'\n'} == "$signature" ]]; then
			compinit -i -d "$dump"
			return $?
		fi
	fi

	# Let Zsh build the dump. Attach the exact search path before publishing it
	# so equally sized sets of different completions do not share a dump.
	if ! staging=$(command mktemp -d "$ZSHDATADIR/.compinit.XXXXXXXX"); then
		compinit -i -D
		return $?
	fi
	{
		compinit -i -d "$staging/dump" || return $?
		if [[ -f $staging/dump && ! -e $lock && ! -L $lock ]]; then
			print -r -- "$signature" >> "$staging/dump" &&
				command mv -f -- "$staging/dump" "$dump"
		fi
		_comp_dumpfile=$dump
	} always {
		command rm -f -- "$staging/dump"
		command rmdir -- "$staging"
	}
}

function __dotfiles_plugin_command()
(
	# Do not propagate interactive autoload paths, aliases, functions or options.
	builtin typeset +x FPATH
	\command \zsh -df "${ZDOTDIR:-$HOME}/plugins.zsh" "$1" "$ZSHDATADIR" "$_SYSENV_OS" "$_SYSENV_DIST"
)

function install-plugins()
{
	if (( $# )); then
		print -ru2 -- 'Usage: install-plugins'
		return 2
	fi
	__dotfiles_plugin_command install
}

function update-plugins()
{
	if (( $# )); then
		print -ru2 -- 'Usage: update-plugins'
		return 2
	fi
	__dotfiles_plugin_command update
}

function __dotfiles_manager_missing()
{
	[[ ! -e $ZSHDATADIR/antidote/manager && ! -L $ZSHDATADIR/antidote/manager &&
	   ! -e $ZSHDATADIR/antidote/maintenance.lock && ! -L $ZSHDATADIR/antidote/maintenance.lock ]]
}

# The remainder runs only in the maintenance process.
[[ $ZSH_EVAL_CONTEXT == toplevel ]] || return 0

function __dotfiles_plugin_error()
{
	print -ru2 -- "dotfiles: $*"
	return 1
}

function __dotfiles_validate_bundle()
(
	# Replay generated path setup with a non-executing source command. Each
	# explicit file or fpath declaration must produce one readable entry.
	local -a fpath=()
	local -i sourced=0 invalid=0
	local entry ZSH_CACHE_DIR=
	function source()
	{
		(( ++sourced ))
		[[ -f $1 && -r $1 ]] || invalid=1
	}
	builtin eval "$1" || return 1
	for entry in "${fpath[@]}"; do
		[[ -d $entry && -r $entry && -x $entry ]] || invalid=1
	done
	if [[ $2 == completion ]]; then
		(( ! invalid && sourced == 0 && $#fpath == $3 ))
	else
		(( ! invalid && sourced == $3 && $#fpath == 0 ))
	fi
)

function __dotfiles_make_loader()
{
	local stage body REPLY
	local -a bundles
	__dotfiles_plugins_metadata "$declarations"
	print -r -- "$REPLY" > "$lock/loader.zsh" || return $?
	for stage in completion plugins autosuggestions highlighting; do
		__dotfiles_bundles "$stage"
		print -rl -- "${bundles[@]}" >| "$lock/bundles.txt" || return $?
		antidote bundle < "$lock/bundles.txt" >| "$lock/bundle.zsh" || return $?
		body=$(<"$lock/bundle.zsh")
		if [[ -z $body ]] || ! command zsh -dfn "$lock/bundle.zsh" ||
				! __dotfiles_validate_bundle "$body" "$stage" "$#bundles"; then
			__dotfiles_plugin_error "Antidote produced an incomplete or invalid $stage bundle."
			return 1
		fi
		print -r -- "typeset -g _dotfiles_bundle_$stage=${(qqqq)body}" >> "$lock/loader.zsh" || return $?
	done
	command zsh -dfn "$lock/loader.zsh" || return $?
	command mv -f -- "$lock/loader.zsh" "$root/loader.zsh"
}

if (( $# != 4 )) || [[ $1 != (install|update) || $2 != /* || $2 == / ]]; then
	__dotfiles_plugin_error 'Run install-plugins or update-plugins from an interactive Zsh session with an absolute Zsh data directory.'
	exit 2
fi
operation=$1
ZSHDATADIR=$2
_SYSENV_OS=$3
_SYSENV_DIST=$4
config=${0:A:h}
root=$ZSHDATADIR/antidote
manager=$root/manager
lock=$root/maintenance.lock
dump=$ZSHDATADIR/.zcompdump-dotfiles
if [[ $operation == update ]] && __dotfiles_manager_missing; then
	__dotfiles_plugin_error 'Antidote is missing. Run install-plugins first.'
	exit 1
fi
[[ -r $config/plugin-bundles.zsh ]] && declarations=$(<"$config/plugin-bundles.zsh") &&
	builtin eval "$declarations" ||
	{ __dotfiles_plugin_error 'Cannot read plugin-bundles.zsh. Restore it with the dotfiles installer.'; exit 1; }

autoload -Uz is-at-least
git_version=$(command git --version) &&
	is-at-least 5.4.2 && is-at-least 2.29 "${${(z)git_version}[3]}" ||
	{ __dotfiles_plugin_error 'Plugin maintenance requires Zsh 5.4.2+ and Git 2.29+ on PATH.'; exit 1; }

umask 077
[[ ! -L $root ]] && command mkdir -p -- "$root" ||
	{ __dotfiles_plugin_error "Cannot create plugin data directory: $root"; exit 1; }
if ! command mkdir -- "$lock"; then
	__dotfiles_plugin_error "Cannot acquire $lock. Check for an active plugin maintenance operation."
	exit 1
fi

# Use the lock directory for staging so the final rename stays on one filesystem.
invalidate_dump=0
trap '
	exit_status=$?
	if (( invalidate_dump )); then
		command rm -f -- "$dump" "$dump.zwc" || exit_status=1
	fi
	command rm -rf -- "$lock" || exit_status=1
	exit "$exit_status"
' EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
if [[ -e $root/loader.zsh || -L $root/loader.zsh ]]; then
	[[ -f $root/loader.zsh && ! -L $root/loader.zsh ]] ||
		{ __dotfiles_plugin_error "Invalid loader destination: $root/loader.zsh"; exit 1; }
fi

if [[ $operation == install && ! -e $manager && ! -L $manager ]]; then
	command git clone --depth=1 https://github.com/mattmc3/antidote.git "$lock/manager" || exit $?
	command mv -- "$lock/manager" "$manager" || exit $?
fi
if [[ -L $manager || ! -d $manager/.git || ! -r $manager/antidote.zsh ||
	  ! -r $manager/functions/antidote-update ]] ||
		! command git -C "$manager" rev-parse --verify HEAD >/dev/null; then
	__dotfiles_plugin_error "Incomplete Antidote installation at $manager. See the Zsh guide for recovery."
	exit 1
fi

# Preserve the caller's Git environment, and keep this Antidote instance
# separate from any other configuration used with the same HOME.
unset -m 'ANTIDOTE_*'
export ANTIDOTE_HOME=$root/repos ANTIDOTE_CONFIG=/dev/null
[[ ! -L $ANTIDOTE_HOME ]] ||
	{ __dotfiles_plugin_error "Invalid Antidote repository directory: $ANTIDOTE_HOME"; exit 1; }
zstyle ':antidote:snapshot:automatic' enabled no
builtin source "$manager/antidote.zsh" && antidote --version >/dev/null ||
	{ __dotfiles_plugin_error "Cannot initialize Antidote at $manager. See the Zsh guide for recovery."; exit 1; }

command rm -f -- "$dump" "$dump.zwc" || exit $?
invalidate_dump=1
if [[ $operation == update ]]; then
	antidote update || exit $?
	# Use the updated checkout for bundling, also with versions whose update
	# command does not reload the parent's Antidote functions itself.
	builtin source "$manager/antidote.zsh" || exit $?
fi
__dotfiles_bundles metrics
if (( $#bundles )); then
	antidote bundle "$bundles[1] kind:clone" >/dev/null || exit $?
	metrics_dir=$(antidote path "$bundles[1]") &&
		[[ -d $metrics_dir/.git ]] && command git -C "$metrics_dir" rev-parse --verify HEAD >/dev/null ||
		{ __dotfiles_plugin_error 'Antidote did not prepare tmux-mem-cpu-load.'; exit 1; }
fi
__dotfiles_make_loader || exit $?
print -r -- 'Plugin loader is ready. Start a new Zsh session to apply it.'
