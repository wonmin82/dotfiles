# Package commands source this module only in their private subshell.
function __dotfiles_package_display()
{
	local value=$1
	if [[ $value == *[[:cntrl:]]* || $value == *(@|://|=|\?|\#)* || $value != /* ]]; then
		REPLY=unknown
	elif [[ $value == "$HOME"/* ]]; then
		REPLY="~/${value#"$HOME/"}"
	else
		REPLY=$value
	fi
}

function __dotfiles_package_command_status()
{
	local dir file first='' label REPLY found=0
	if (( $+aliases[$1] || $+galiases[$1] )); then
		extra+=" active=alias"
		first=alias
	elif (( $+functions[$1] || $+builtins[$1] )); then
		extra+=" active=shell"
		first=shell
	fi
	for dir in "${search[@]}"; do
		file=${dir:-.}/$1
		[[ -L $file || ( -f $file && -x $file ) ]] || continue
		__dotfiles_package_display "$file"
		label=$REPLY
		if [[ ! -e $file ]]; then
			extra+=" dangling=$label"
			continue
		fi
		[[ -f $file && -x $file ]] || continue
		if [[ ${dir:-.} -ef $bin && $file -ef "$bin/$1" ]]; then found=1; fi
		if [[ -z $first ]]; then
			first=$file
			extra+=" active=$label"
		elif [[ $first != (alias|shell) && $file -ef $first ]]; then
			extra+=" alias=$label"
		else
			extra+=" shadowed=$label"
		fi
	done
	if (( ! found )); then
		__dotfiles_package_display "$bin/$1"
		extra+=" off-PATH=$REPLY"
	fi
}

function __dotfiles_package_status()
{
	local name dir active provider identity version setting state kind extra first candidate label alternate
	local -a entries
	local -A seen
	local xdg=${XDG_CONFIG_HOME:-$HOME/.config}
	for name in brew mise uv bun npm pip python3 node go rustc; do
		kind=missing first='' extra='' provider=unknown version=unknown active=missing
		for dir in "${search[@]}"; do
			candidate=$dir/$name
			if [[ -L $candidate && ! -e $candidate ]]; then
				extra+=' dangling'
				continue
			fi
			[[ -f $candidate && -x $candidate ]] || continue
			__dotfiles_package_display "$candidate"
			label=$REPLY
			if [[ -z $first ]]; then
				first=$candidate active=$label kind=external
				__dotfiles_tool_provider "$name" "$candidate" status || :
				[[ $provider != unknown || $candidate != (/usr/bin|/bin)/* ]] || provider=system
				[[ $version == [a-zA-Z0-9_.+-]## ]] || version=unknown
			elif [[ $first -ef $candidate ]]; then
				extra+=" alias=$label"
			else
				() {
					local provider version identity
					__dotfiles_tool_provider "$name" "$candidate" status || :
					extra+=" shadowed=$label($provider)"
				}
			fi
		done
		(( ! $+functions[$name] )) || kind=function
		(( ! $+aliases[$name] && ! $+galiases[$name] )) || kind=alias
		if [[ $name == mise && -n ${_dotfiles_mise[good]-} ]]; then
			__dotfiles_mise_signature base
			[[ $_dotfiles_mise[good] == "$REPLY"$'\0'* && $_dotfiles_mise[discovery] == valid ]] || extra+=' stale'
		fi
		setting=''
		case $name in
			(brew)
				setting=$HOME/.Brewfile
				for alternate in "$HOME/.brewfile" "$HOME/.homebrew/Brewfile" "$xdg/homebrew/Brewfile"; do
					[[ ! -f $alternate ]] || setting=$alternate
				done
				setting=${HOMEBREW_BUNDLE_FILE_GLOBAL:-${HOMEBREW_BUNDLE_FILE:-$setting}}
				;;
			(mise) setting=${MISE_GLOBAL_CONFIG_FILE:-${MISE_CONFIG_DIR:-$xdg/mise}/config.toml} ;;
			(pip) setting=${PIP_CONFIG_FILE-$xdg/pip/pip.conf} ;;
			(npm)
				# Environment enumeration order is not portable across npm launchers.
				if [[ -n ${npm_config_userconfig+x} && -n ${NPM_CONFIG_USERCONFIG+x} &&
					  $npm_config_userconfig != "$NPM_CONFIG_USERCONFIG" ]]; then
					setting=unknown
				else
					setting=${npm_config_userconfig-${NPM_CONFIG_USERCONFIG-$HOME/.npmrc}}
					[[ -n $setting ]] || setting=unknown
				fi
				dir=${npm_config_prefix:-${NPM_CONFIG_PREFIX:-${first:h:h}}}
				[[ -n $dir ]] && dir+=/lib/node_modules
				if [[ $dir == /* && -d $dir && -r $dir ]]; then
					entries=("$dir"/[^@]*/package.json(N.) "$dir"/@*/*/package.json(N.))
					extra+=" global-packages=$#entries"
					for candidate in "${entries[@]}"; do
						label=${candidate#"$dir/"}
						label=${label%/package.json}
						[[ $label == (@[a-zA-Z0-9_.-]##/|)[a-zA-Z0-9_.-]## ]] && extra+=" $label"
					done
				else
					extra+=' global-packages=unknown'
				fi
				;;
			(uv|bun)
				if __dotfiles_package_inventory "$name" status; then
					state=installed
					(( count )) || state=empty
					[[ -d $store ]] || state=missing
					extra+=" inventory=$state packages=$count commands=${#owners}"
					[[ -z $conflict ]] || extra+=" ($conflict)"
				else
					extra+=" inventory=unknown ($conflict)"
					(( count == 0 )) || extra+=" known-packages=$count known-commands=${#owners}"
				fi
				setting=$config
				[[ $name != uv ]] || extra+=" python-preference=$preference"
				for candidate in "${(@ok)owners}"; do
					extra+=" $owners[$candidate]/$candidate"
					[[ -z ${seen[$candidate]-} ]] || extra+=" conflict=$candidate"
					seen[$candidate]=$name
					__dotfiles_package_command_status "$candidate"
				done
				__dotfiles_package_display "$bin"
				extra+=" bin=$REPLY"
				__dotfiles_package_display "$store"
				extra+=" store=$REPLY"
				__dotfiles_package_display "$cache"
				extra+=" cache=$REPLY"
				;;
		esac
		if [[ -n $setting ]]; then
			state=missing
			[[ $setting == /* ]] || state=unknown
			if [[ $setting == /* ]]; then
				if [[ -f $setting && -r $setting ]]; then
					state=present
				elif ! __dotfiles_absent "$setting"; then
					state=unknown
				fi
			fi
			__dotfiles_package_display "$setting"
			extra+=" settings=$REPLY ($state)"
		fi
		print -r -- "$name resolution=$kind path=$active provider=$provider version=$version$extra" || return 1
	done
}

# Never substitute another provider for a broken or unverifiable selection.
function __dotfiles_package_select()
{
	local name=$1 directory candidate
	selected=''
	(( ! $+aliases[$name] && ! $+galiases[$name] && ! $+functions[$name] )) || return 1
	for directory in "${search[@]}"; do
		candidate=${directory:-.}/$name
		__dotfiles_absent "$candidate" && continue
		[[ $candidate == /* && -f $candidate && -x $candidate ]] || return 1
		if [[ $candidate != "$HOME/.local/bin/uv" && $candidate != "$HOME/.bun/bin/bun" ]] &&
				__dotfiles_bun_package "$candidate"; then
			continue
		fi
		selected=$candidate
		return 0
	done
	return 0
}

function __dotfiles_package_lock_valid()
{
	local REPLY
	local -a entries
	__dotfiles_cache_directory "$HOME" && __dotfiles_cache_directory "$HOME/.local" &&
		__dotfiles_owns_lock || return 1
	entries=("$lock"/*(ND))
	(( ! $#entries ))
}

function __dotfiles_package_lock()
{
	local dir REPLY PATH=/bin
	for dir in "$HOME/.local" "$ZSHDATADIR"; do
		if __dotfiles_absent "$dir"; then
			command mkdir -- "$dir" || return 1
		fi
		__dotfiles_cache_directory "$dir" || return 1
	done
	__dotfiles_absent "$lock" && __dotfiles_acquire_lock || return 1
	# Hold a reference so removing and recreating the directory cannot
	# recycle the inode while a manager is running.
	sysopen -r -o cloexec -u lock_fd "$lock" && __dotfiles_package_lock_valid
}

function __dotfiles_separate_managers()
{
	local other=uv key item dest
	[[ $1 != uv ]] || other=bun
	[[ -n ${destinations[$other/store]-} ]] || return 0
	for key in store bin cache; do
		dest=$destinations[$other/$key]
		for item in store bin cache; do
			__dotfiles_package_overlap "${(P)item}" "$dest" || continue
			if [[ $item == bin && $key == bin && $results[uv] == EMPTY && $results[bun] == EMPTY &&
				  ( $bin == "$dest" || $bin -ef $dest ) ]]; then
				local -a contents=("$bin"/*(ND))
				(( $#contents )) || continue
			fi
			return 1
		done
	done
	return 0
}

function __dotfiles_package_preflight()
{
	local name key provider version identity selected
	local -i failed=0
	for name in "${scope[@]}"; do
		[[ $results[$name] != SKIP ]] || continue
		conflict='unverified executable'
		if __dotfiles_package_select "$name" && [[ $selected == "${executables[$name]-}" ]] &&
			__dotfiles_tool_provider "$name" "$selected" && __dotfiles_package_inventory "$name"; then
			ids[$name]=$identity records[$name]=$snapshot
			layouts[$name]=$layout
			(( count )) || results[$name]=EMPTY
			for key in "${(@k)owners}"; do
				claims[$name/$key]=$owners[$key]
			done
			for key in store bin cache; do
				destinations[$name/$key]=${(P)key}
			done
			__dotfiles_separate_managers "$name" || conflict='overlapping manager destinations'
			[[ -n $conflict ]] || continue
		fi
		results[$name]=FAIL failed=1
		print -ru2 -- "update-tools: $name: $conflict. Check settings, receipts and links."
	done
	return $failed
}

function __dotfiles_package_run()
{
	local name key provider version identity selected
	local -i rc
	local -a args
	local -A destinations
	__dotfiles_package_preflight || return 1
	for name in "${scope[@]}"; do
		[[ $results[$name] == 'NOT RUN' ]] || continue
		if ! __dotfiles_package_select "$name" || [[ $selected != "$executables[$name]" ]] ||
			! __dotfiles_tool_provider "$name" "$selected" || [[ $identity != "$ids[$name]" ]] ||
			! __dotfiles_package_inventory "$name" || ! __dotfiles_separate_managers "$name" ||
			[[ $snapshot != "$records[$name]" ]]; then
			results[$name]=FAIL
			print -ru2 -- "update-tools: $name changed after preflight. Inspect its installation."
			return 1
		fi
		__dotfiles_package_lock_valid || return 1
		(( ! pending_signal )) || return $pending_signal
		if [[ $name == uv ]]; then
			args=(tool upgrade --all --no-python-downloads)
		else
			args=(update --global --no-env-file)
		fi
		# Keep the supervisor alive. Zsh defers traps while it waits for
		# this synchronous child, including when the child is interrupted.
		rc=0
		(
			builtin cd -q / || exit 1
			PATH=/usr/bin:/bin MISE_AUTO_INSTALL=false exec "$selected" "${args[@]}"
		) || rc=$?
		if ! __dotfiles_package_inventory "$name" || ! __dotfiles_separate_managers "$name" ||
				(( ! count )) || [[ $layout != "$layouts[$name]" ]]; then
			(( rc )) || rc=1
		else
			for key in "${(@k)owners}"; do
				[[ -z ${claims[$name/$key]-} || $claims[$name/$key] == "$owners[$key]" ]] || {
					(( rc )) || rc=1
				}
			done
		fi
		if (( rc || pending_signal )); then
			results[$name]=FAIL
			print -ru2 -- "update-tools: $name may have partially changed. Inspect packages and repair affected links before retrying."
			return $(( pending_signal ? pending_signal : rc ))
		fi
		results[$name]=OK
		__dotfiles_package_lock_valid || return 1
	done
	return 0
}

function __dotfiles_update_tools()
{
	local name selected account_home lock_fd lock_id='' old_mask
	local ZSHDATADIR=$HOME/.local/state root=$HOME/.local/state/dotfiles
	local lock=$root/update-tools.lock
	local -i pending_signal=0 needed=0 rc=0
	local -A ids records claims executables layouts
	for name in "${scope[@]}"; do
		results[$name]='NOT RUN'
		if __dotfiles_package_select "$name" && [[ -z $selected ]]; then
			results[$name]=SKIP
			continue
		fi
		executables[$name]=$selected needed=1
	done
	if (( ! needed )); then
		(( $#scope == 2 )) && return 0
		results[$name]=FAIL
		print -ru2 -- "update-tools: $name is not installed on PATH."
		return 1
	fi
	[[ -s $runtime/maintenance/lock.zsh ]] && builtin source "$runtime/maintenance/lock.zsh" &&
		zmodload -F zsh/system b:sysopen || return 1
	if ! __dotfiles_mise_account || ! __dotfiles_cache_directory "$HOME" ||
		! __dotfiles_mise_trusted "$HOME" directory ||
		! __dotfiles_mise_trusted /bin/mkdir || ! __dotfiles_mise_trusted /bin/rmdir; then
		print -ru2 -- 'update-tools: cannot verify the account home or lock helpers.'
		return 1
	fi
	# All path checks use the original project, even after the private cd.
	unset UV_PYTHON UV_PROJECT UV_WORKING_DIR UV_PROJECT_ENVIRONMENT \
		VIRTUAL_ENV CONDA_PREFIX PYTHONHOME PYTHONPATH NODE_PATH NODE_OPTIONS BUN_ENV BUN_OPTIONS \
		CDPATH BASH_ENV ENV GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE TMPDIR TMP TEMP || return 1
	export HOME
	trap 'pending_signal=129' HUP
	trap 'pending_signal=130' INT
	trap 'pending_signal=143' TERM
	old_mask=$(umask)
	{
		umask 077
		__dotfiles_package_lock || rc=$?
		umask "$old_mask"
		if (( rc || pending_signal )); then
			print -ru2 -- 'update-tools: could not acquire the private update lock.'
		else
			__dotfiles_package_run || rc=$?
		fi
	} always {
		umask "$old_mask"
		if [[ -n $lock_id ]]; then
			local PATH=/bin
			if ! __dotfiles_package_lock_valid || ! __dotfiles_release_lock; then
				print -ru2 -- 'update-tools: lock lost or not empty. Inspect ~/.local/state/dotfiles/update-tools.lock.'
				(( rc )) || rc=1
			fi
		fi
		[[ -z $lock_fd ]] || exec {lock_fd}<&-
	}
	return $(( pending_signal ? pending_signal : rc ))
}

function __dotfiles_packages()
{
	local runtime=$package_runtime layout project=${PWD:A} module name REPLY snapshot conflict config store bin cache preference
	local -a search=("${path[@]}") scope=(uv bun)
	local -A results owners
	local -i count rc=0
	for module in environment/trust completion/cache maintenance/inventory; do
		if [[ ! -s $runtime/$module.zsh ]] || ! builtin source "$runtime/$module.zsh"; then
			print -ru2 -- 'Restore the package modules with the installer and start a new shell.'
			return 1
		fi
	done
	(( $+functions[__dotfiles_bun_package] && $+functions[__dotfiles_tool_provider] &&
	   $+functions[__dotfiles_mise_parser_file] && $+functions[__dotfiles_cache_metadata] )) &&
		__dotfiles_cache_metadata || return 1
	if [[ $1 == status ]]; then
		__dotfiles_package_status
		return
	fi
	(( $# == 1 )) || scope=("$2")
	__dotfiles_update_tools || rc=$?
	for name in "${scope[@]}"; do
		print -r -- "$name: $results[$name]"
	done
	return $rc
}
