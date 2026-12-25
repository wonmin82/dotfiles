# Antidote is used only in the clean Zsh process that runs maintenance.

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
	__dotfiles_owns_lock && __dotfiles_cache_object "$lock/loader.zsh" file || return 1
	phase='loader rename'
	local staged_id=$REPLY
	local -i defer_signal=1 move_status=0
	# A failed or interrupted mv can still have completed the rename.
	command mv -f -- "$lock/loader.zsh" "$root/loader.zsh" || move_status=$?
	if __dotfiles_cache_object "$root/loader.zsh" file && [[ $REPLY == "$staged_id" ]]; then
		publication=published
	elif ! __dotfiles_owns_lock || ! __dotfiles_cache_object "$lock/loader.zsh" file ||
			[[ $REPLY != "$staged_id" ]]; then
		publication=unknown
	fi
	defer_signal=0
	[[ -z $pending_signal ]] || return "$pending_signal"
	(( ! move_status )) || return "$move_status"
	[[ $publication == published ]]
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

builtin source "$config/../completion/cache.zsh" &&
	builtin source "$config/../maintenance/lock.zsh" &&
	builtin source "$config/../completion/maintenance.zsh" ||
	{ __dotfiles_plugin_error 'Restore maintenance modules with the dotfiles installer.'; exit 1; }
__dotfiles_cache_metadata && __dotfiles_cache_directory "$ZSHDATADIR" ||
	{ __dotfiles_plugin_error "Unsafe data directory: ${(q)ZSHDATADIR}"; exit 1; }

[[ -f $config/state.zsh && -r $config/state.zsh && -s $config/state.zsh ]] &&
	builtin source "$config/state.zsh" &&
	(( $+functions[__dotfiles_plugins_metadata] && $+functions[__dotfiles_manager_missing] )) ||
	{ __dotfiles_plugin_error "Cannot load $config/state.zsh. Restore it with the dotfiles installer."; exit 1; }

[[ -f $config/bundles.zsh && -r $config/bundles.zsh && -s $config/bundles.zsh ]] &&
	declarations=$(<"$config/bundles.zsh") && builtin eval "$declarations" &&
	(( $+functions[__dotfiles_bundles] && $+functions[__dotfiles_add_bundles] )) ||
	{ __dotfiles_plugin_error "Cannot load $config/bundles.zsh. Restore it with the dotfiles installer."; exit 1; }

if [[ $operation == update ]] && __dotfiles_manager_missing; then
	__dotfiles_plugin_error 'Antidote is missing. Run install-plugins first.'
	exit 1
fi

autoload -Uz is-at-least
git_version=$(command git --version) &&
	is-at-least 5.4.2 && is-at-least 2.29 "${${(z)git_version}[3]}" ||
	{ __dotfiles_plugin_error 'Plugin maintenance requires Zsh 5.4.2+ and Git 2.29+ on PATH.'; exit 1; }

function __dotfiles_finish_plugins()
{
	local -i primary=$1 cleanup=0 staging_error=0
	trap '' HUP INT TERM
	trap - EXIT
	[[ -n $lock_id ]] || exit "$primary"
	if (( invalidate_dump )) && ! __dotfiles_invalidate_completion; then
		print -ru2 -- 'Final completion cache invalidation failed.'
		cleanup=1
	fi
	if (( staging || cloning )) && __dotfiles_owns_lock; then
		if (( cloning )); then
			command rm -rf -- "$lock/manager" || staging_error=1
		else
			local -a files=("$lock/bundle.zsh")
			[[ $publication != before ]] || files+=("$lock/loader.zsh")
			command rm -f -- "${files[@]}" || staging_error=1
		fi
		if (( staging_error )); then
			print -ru2 -- "Cannot clean plugin staging in ${(q)lock}."
			cleanup=1
		fi
	fi
	__dotfiles_release_lock || cleanup=1
	if (( primary || cleanup )); then
		if [[ $publication == published ]]; then
			print -ru2 -- 'The new plugin loader is already published.'
		elif [[ $publication == unknown ]]; then
			print -ru2 -- "Cannot confirm loader publication. Inspect ${(q)root}/loader.zsh before retrying."
		else
			print -ru2 -- "Plugin maintenance failed before loader publication ($phase). Manager setup or plugin changes may remain."
		fi
		print -ru2 -- 'After resolving any lock conflict, run refresh-completions if needed.'
		(( primary )) && exit "$primary"
		exit 1
	fi
	print -r -- 'Plugin loader is ready. Start a new Zsh session to apply it.'
	exit 0
}

typeset -a candidates
lock_id=''
invalidate_dump=0 publication=before cloning=0 staging=0
phase='cache preflight'
__dotfiles_maintenance_traps
trap '__dotfiles_finish_plugins "${pending_signal:-$?}"' EXIT
__dotfiles_acquire_lock || exit 1
__dotfiles_check_caches || exit 1
phase='Antidote preparation'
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
	cloning=1
	command git clone --depth=1 https://github.com/mattmc3/antidote.git "$lock/manager" || exit $?
	__dotfiles_owns_lock && command mv -- "$lock/manager" "$manager" || exit $?
	cloning=0
fi
if [[ -L $manager || ! -O $manager || -L $manager/.git || ! -d $manager/.git || ! -r $manager/antidote.zsh ||
	  ! -r $manager/functions/antidote-update ]] ||
		! command git -C "$manager" rev-parse --verify HEAD >/dev/null; then
	__dotfiles_plugin_error "Incomplete Antidote installation at $manager. See the Zsh guide for recovery."
	exit 1
fi

zstyle ':antidote:snapshot:automatic' enabled no
builtin source "$manager/antidote.zsh" && antidote --version >/dev/null || {
	manager_status=$?
	__dotfiles_plugin_error "Cannot initialize Antidote at ${(q)manager}. See the Zsh guide for recovery."
	exit "$manager_status"
}

phase='initial cache invalidation'
__dotfiles_invalidate_completion || exit 1
phase='plugin update'
invalidate_dump=1
if [[ $operation == update ]]; then
	antidote update || exit $?
	# Use the updated checkout for bundling, also with versions whose update
	# command does not reload the parent's Antidote functions itself.
	builtin source "$manager/antidote.zsh" || exit $?
fi
phase='bundle generation'
__dotfiles_owns_lock || exit 1
staging=1
__dotfiles_make_loader || exit $?
