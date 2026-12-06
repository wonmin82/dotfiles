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
	REPLY="# dotfiles loader v2 ${(qqqq)declarations}"
}

function __dotfiles_read_loader()
{
	local config=${ZDOTDIR:-$HOME} loader=$ZSHDATADIR/antidote/loader.zsh
	local declarations REPLY
	local -a loader_lines
	unset _dotfiles_omz_root _dotfiles_bundle_{completion,plugins,editor}
	if [[ -f $loader && ! -L $loader && -r $loader && -r $config/plugin-bundles.zsh ]]; then
		loader_lines=("${(@f)$(<"$loader")}")
		declarations=$(<"$config/plugin-bundles.zsh")
		__dotfiles_plugins_metadata "$declarations"
		if [[ ${loader_lines[1]-} == "$REPLY" ]] &&
				builtin eval "${(F)loader_lines[2,-1]}" &&
				[[ -n ${_dotfiles_omz_root-} && -n ${_dotfiles_bundle_completion-} &&
				   -n ${_dotfiles_bundle_plugins-} && -n ${_dotfiles_bundle_editor-} ]]; then
			return 0
		fi
	fi
	unset _dotfiles_omz_root _dotfiles_bundle_{completion,plugins,editor}
	print -ru2 -- 'dotfiles: plugin loader missing or incompatible. Run install-plugins and start a new Zsh session.'
	return 1
}

# OMZ registers these widgets directly. Preserve a user's existing
# registration, including a function named like the special widget itself.
function __dotfiles_save_omz_widgets()
{
	zmodload zsh/zleparameter || return $?
	local widget saved
	for widget in zle-line-init zle-line-finish self-insert bracketed-paste; do
		[[ -n ${widgets[$widget]-} && $widgets[$widget] != builtin ]] || continue
		saved="_dotfiles_saved_$widget"
		if [[ $widgets[$widget] == "user:$widget" ]]; then
			functions -c "$widget" "$saved" || return 1
			if ! zle -N "$saved"; then
				unfunction "$saved"
				return 1
			fi
		else
			zle -A "$widget" "$saved" || return 1
		fi
	done
}

function __dotfiles_restore_omz_widgets()
{
	local widget saved
	local -i failed=0
	for widget in zle-line-init zle-line-finish self-insert bracketed-paste; do
		saved="_dotfiles_saved_$widget"
		# The dotfiles keypad hook will take over from OMZ's direct widget.
		if [[ $1 == loaded ]]; then
			if [[ ${widgets[$saved]-} == "user:$saved" ]]; then
				if ! { functions -c "$saved" "$widget" && zle -N "$widget"; }; then
					failed=1
					continue
				fi
			elif (( $+widgets[$saved] )); then
				if ! zle -A "$saved" "$widget"; then
					failed=1
					continue
				fi
			elif [[ $widget == zle-line-* ]] && (( ${+terminfo[smkx]} && ${+terminfo[rmkx]} && $+widgets[$widget] )); then
				zle -D "$widget" || failed=1
			fi
		fi
		if (( $+widgets[$saved] )); then
			if [[ $widgets[$saved] == "user:$saved" ]]; then
				unfunction "$saved" || failed=1
			fi
			zle -D "$saved" || failed=1
		fi
	done
	return $failed
}

function __dotfiles_compinit()
{
	local lock=$ZSHDATADIR/antidote/maintenance.lock checksum dump
	local -a fields

	autoload -Uz compinit || return $?
	if [[ -d $ZSHDATADIR && ! -e $lock && ! -L $lock ]] && (( $+commands[cksum] )) &&
			checksum=$(command cksum <<< "${(j: :)${(@qqqq)fpath}}"); then
		fields=(${=checksum})
		if [[ $#fields == 2 && $fields[1] == <-> && $fields[2] == <-> ]]; then
			# Separate equally sized completion sets without modifying Zsh's
			# dump format. Zsh still checks file counts, version, and security.
			dump=$ZSHDATADIR/.zcompdump-dotfiles.$fields[1].$fields[2]
			if [[ ! -L $dump && ( ! -e $dump || ( -f $dump && -O $dump ) ) &&
				  ! -L $dump.zwc && ( ! -e $dump.zwc || ( -f $dump.zwc && -O $dump.zwc ) ) ]]; then
				compinit -i -d "$dump"
				return $?
			fi
		fi
	fi
	compinit -i -D
}

function __dotfiles_plugin_command()
(
	__dotfiles_require_plugin_config || return $?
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

function __dotfiles_make_loader()
{
	local stage body repo entry REPLY
	local omz=ohmyzsh/ohmyzsh ollama=ocodo/ollama_zsh_completion tmux_metrics=thewtex/tmux-mem-cpu-load
	local -a bundles bundle_repos bundle_paths
	local -A checkouts
	local -i i

	__dotfiles_plugins_metadata "$declarations"
	print -r -- "$REPLY" > "$lock/loader.zsh" || return $?
	for stage in completion plugins editor; do
		bundles=() bundle_repos=() bundle_paths=()
		__dotfiles_bundles "$stage"
		antidote bundle >| "$lock/bundle.zsh" <<< "${(F)bundles}" || return $?
		body=$(<"$lock/bundle.zsh")
		if [[ -z $body ]] || ! command zsh -dfn "$lock/bundle.zsh"; then
			__dotfiles_plugin_error "Antidote produced an empty or invalid $stage bundle."
			return 1
		fi
		for (( i=1; i <= $#bundle_repos; ++i )); do
			repo=$bundle_repos[i]
			if [[ -z ${checkouts[$repo]-} ]]; then
				checkouts[$repo]=$(antidote path "$repo") || return $?
			fi
			entry=$checkouts[$repo]/$bundle_paths[i]
			if [[ $entry == (*'.zsh'|*'.zsh-theme'|*'.sh') ]]; then
				[[ -f $entry && -r $entry ]] && continue
			elif [[ -d $entry && -r $entry && -x $entry ]]; then
				continue
			fi
			__dotfiles_plugin_error "Missing plugin target in $stage bundle: $entry"
			return 1
		done
		print -r -- "typeset -g _dotfiles_bundle_$stage=${(qqqq)body}" >> "$lock/loader.zsh" || return $?
	done
	if [[ -n ${checkouts[$ollama]-} ]]; then
		entry=$checkouts[$ollama]/_ollama
		[[ -f $entry && -r $entry ]] || { __dotfiles_plugin_error "Missing Ollama completion: $entry"; return 1; }
	fi
	if [[ -n ${checkouts[$tmux_metrics]-} ]]; then
		entry=$checkouts[$tmux_metrics]
		command git --git-dir="$entry/.git" rev-parse --verify --quiet 'HEAD^{commit}' >/dev/null 2>&1 ||
			{ __dotfiles_plugin_error "Incomplete tmux-mem-cpu-load checkout at $entry. See the Zsh guide for recovery."; return 1; }
	fi
	local -a libraries=("$checkouts[$omz]"/lib/*.zsh(N[1]))
	(( $#libraries )) || { __dotfiles_plugin_error 'Oh My Zsh lib has no library files.'; return 1; }
	print -r -- "typeset -g _dotfiles_omz_root=${(qqqq)checkouts[$omz]}" >> "$lock/loader.zsh" || return $?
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

function __dotfiles_invalidate_completion()
{
	local prefix=$ZSHDATADIR/.zcompdump-dotfiles
	command rm -f -- "$prefix".<->.<->(N) "$prefix".<->.<->.zwc(N)
}

if [[ $operation == update ]] && __dotfiles_manager_missing; then
	__dotfiles_plugin_error 'Antidote is missing. Run install-plugins first.'
	exit 1
fi
[[ -f $config/plugin-bundles.zsh && -r $config/plugin-bundles.zsh ]] &&
	declarations=$(<"$config/plugin-bundles.zsh") && builtin eval "$declarations" &&
	(( $+functions[__dotfiles_bundles] && $+functions[__dotfiles_add_bundles] )) ||
	{ __dotfiles_plugin_error 'Cannot read plugin-bundles.zsh. Restore it with the dotfiles installer.'; exit 1; }

autoload -Uz is-at-least
git_version=$(command git --version) &&
	is-at-least 5.4.2 && is-at-least 2.29 "${${(z)git_version}[3]}" ||
	{ __dotfiles_plugin_error 'Plugin maintenance requires Zsh 5.4.2+ and Git 2.29+ on PATH.'; exit 1; }

umask 077
[[ ! -L $root ]] && command mkdir -p -- "$root" && [[ -O $root ]] ||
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
		__dotfiles_invalidate_completion || exit_status=1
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

# Preserve the caller's Git environment, and keep this Antidote instance
# separate from any other configuration used with the same HOME.
unset -m 'ANTIDOTE_*'
export ANTIDOTE_HOME=$root/repos ANTIDOTE_CONFIG=/dev/null
[[ ! -L $ANTIDOTE_HOME && ( ! -e $ANTIDOTE_HOME || ( -d $ANTIDOTE_HOME && -O $ANTIDOTE_HOME ) ) ]] ||
	{ __dotfiles_plugin_error "Invalid Antidote repository directory: $ANTIDOTE_HOME"; exit 1; }

if [[ $operation == install && ! -e $manager && ! -L $manager ]]; then
	command git clone --depth=1 https://github.com/mattmc3/antidote.git "$lock/manager" || exit $?
	command mv -- "$lock/manager" "$manager" || exit $?
fi
if [[ -L $manager || ! -O $manager || -L $manager/.git || ! -d $manager/.git || ! -r $manager/antidote.zsh ||
	  ! -r $manager/functions/antidote-update ]] ||
		! command git -C "$manager" rev-parse --verify HEAD >/dev/null; then
	__dotfiles_plugin_error "Incomplete Antidote installation at $manager. See the Zsh guide for recovery."
	exit 1
fi

zstyle ':antidote:snapshot:automatic' enabled no
builtin source "$manager/antidote.zsh" && antidote --version >/dev/null ||
	{ __dotfiles_plugin_error "Cannot initialize Antidote at $manager. See the Zsh guide for recovery."; exit 1; }

__dotfiles_invalidate_completion || exit $?
invalidate_dump=1
if [[ $operation == update ]]; then
	antidote update || exit $?
	# Use the updated checkout for bundling, also with versions whose update
	# command does not reload the parent's Antidote functions itself.
	builtin source "$manager/antidote.zsh" || exit $?
fi
__dotfiles_make_loader || exit $?
print -r -- 'Plugin loader is ready. Start a new Zsh session to apply it.'
