function __dotfiles_package_command()
(
	emulate -L zsh
	setopt extendedglob noaliases
	local package_runtime=${functions_source[__dotfiles_package_command]:A:h:h}
	local module=$package_runtime/maintenance/packages.zsh
	if [[ ! -s $module ]] || ! builtin source "$module"; then
		print -ru2 -- 'Restore the package modules with the installer and start a new shell.'
		return 1
	fi
	__dotfiles_packages "$@"
)

if __dotfiles_name_available 'show-package-status'; then
	function 'show-package-status'()
	{
		case $#:${1-} in
			(0:) __dotfiles_package_command status ;;
			(1:--help) print -r -- 'Usage: show-package-status [--help]' 'Inspect local settings and commands without running managers.' ;;
			(*) print -ru2 -- 'Usage: show-package-status [--help]'; return 2 ;;
		esac
	}
fi

if __dotfiles_name_available 'update-tools'; then
	function 'update-tools'()
	{
		case $#:${1-} in
			(0:|1:uv|1:bun) __dotfiles_package_command update "$@" ;;
			(1:--help)
				print -r -- 'Usage: update-tools [uv|bun|--help]'
				print -r -- 'Upgrade personal uv tools and Bun globals. May use the network, build packages, run allowed scripts and update the global Bun lockfile.'
				;;
			(*) print -ru2 -- 'Usage: update-tools [uv|bun|--help]'; return 2 ;;
		esac
	}
fi

function __dotfiles_package_arguments()
{
	if (( ! $# )); then
		return 0
	fi
	if [[ $_SYSENV_OS == macos ]]; then
		[[ $# == 1 && $1 == --greedy ]] && return 0
		print -ru2 -- 'Usage: update-packages [--greedy] or update-system [--greedy]'
	else
		print -ru2 -- 'Usage: update-packages or update-system (no arguments). --greedy is macOS-only.'
	fi
	return 2
}
if [[ ${_SYSENV_DIST} == ubuntu ]]; then
	function clean-packages()
	{
		if (( $# )); then
			print -ru2 -- 'Usage: clean-packages'
			return 2
		fi
		local selections package selection
		local -a packages=()
		selections=$(dpkg --get-selections) || return $?
		while IFS=$' \t' read -r package selection; do
			if [[ $selection == deinstall ]]; then
				packages+=("$package")
			fi
		done <<< "$selections"
		if (( $#packages )); then
			sudo aptitude -y purge "${packages[@]}" || return $?
		fi
		sudo aptitude -y autoclean
	}

	function update-packages()
	{
		__dotfiles_package_arguments "$@" || return $?
		retry sudo aptitude update || return $?
		retry sudo aptitude -d -y upgrade || return $?
		sudo DEBIAN_FRONTEND="noninteractive" aptitude -y upgrade || return $?
		clean-packages || return $?
		if (( $+commands[snap] )); then
			sudo snap refresh
		fi
	}
fi

if [[ ${_SYSENV_DIST} == "ubuntu" ]]; then
	function clean-kernels()
	{
		if (( $# )); then
			print -ru2 -- 'Usage: clean-kernels'
			return 2
		fi
		local cur_kernel=$(uname -r|sed 's/-*[a-z]//g'|sed 's/-386//g')
		local kernel_pkg="linux-(image-unsigned|signed-image|image|image-extra|headers|ubuntu-modules|restricted-modules|modules)"
		local meta_pkg="${kernel_pkg}-(generic|lowlatency|i386|virtual|server|common|rt|xen|ec2|amd64)"
		local latest_kernel=$(dpkg -l linux-image-\* | \
			grep -E "linux-image-unsigned-[0-9]|linux-signed-image-[0-9]|linux-image-[0-9]" | \
			awk '/^ii/{ print $2}' | \
			sed -e "s/^\(linux-image-unsigned-\|linux-signed-image-\|linux-image-\)//" | \
			grep -E \[0-9\] | sort -V | tail -1 | cut -f1,2 -d"-")
		local kernel_pkg_remove=$(dpkg -l | grep -E $kernel_pkg | grep -v -E "${cur_kernel}|${meta_pkg}|${latest_kernel}" | awk '{print $2}')
		if [[ ! -z ${kernel_pkg_remove} ]]; then
			sudo aptitude purge -y $(local IFS=" "; echo "${kernel_pkg_remove[@]}")
			sudo rm -r -f -v $(find /lib/modules/* -maxdepth 0 | grep -v -E "${cur_kernel}|${latest_kernel}" | awk '{print $1}')
			sudo update-grub2
		fi
	}
fi

if [[ ${_SYSENV_OS} == "macos" ]]; then
	function clean-packages()
	{
		if (( $# )); then
			print -ru2 -- 'Usage: clean-packages'
			return 2
		fi
		local REPLY
		if ! __dotfiles_auto_tool brew; then
			print -ru2 -- 'clean-packages: Homebrew is unavailable. Skipping Homebrew cleanup.'
			return 0
		fi
		command "$REPLY" cleanup
	}

	function update-packages()
	{
		__dotfiles_package_arguments "$@" || return $?
		local REPLY
		if ! __dotfiles_auto_tool brew; then
			print -ru2 -- 'update-packages: Homebrew is unavailable. Skipping Homebrew update.'
			return 0
		fi
		command "$REPLY" update || return $?
		# A successful listing without named packages returns zero even when updates exist.
		command "$REPLY" outdated "$@" || return $?
		command "$REPLY" upgrade "$@" || return $?
		clean-packages
	}
fi

function __dotfiles_refresh_theme()
{
	local -x MISE_AUTO_INSTALL=false MISE_OFFLINE=true
	local REPLY python curl='' git='' tool='' rgb indexed
	local -a options
	[[ ${2-} == batch ]] || local theme_outcome
	theme_outcome=skipped
	case $1 in
		(lscolors)
			if ! __dotfiles_theme_tool vivid; then
				print -r -- 'lscolors: skipped: vivid executable unavailable'
				return 0
			fi
			tool=$REPLY
			__dotfiles_ls_colors_pattern 24-bit; rgb=$REPLY
			__dotfiles_ls_colors_pattern 8-bit; indexed=$REPLY
			options=(--rgb "$rgb" --indexed "$indexed")
			;;
		(iterm2)
			if [[ $_SYSENV_OS != macos ]]; then
				print -r -- 'iterm2: skipped: iTerm2 is available on macOS only'
				return 0
			fi
			__dotfiles_theme_tool curl && curl=$REPLY || :
			;;
		(atuin|delta|mc)
			if ! __dotfiles_theme_tool "$1"; then
				print -r -- "$1: skipped: installed executable unavailable"
				return 0
			fi
			tool=$REPLY
			__dotfiles_theme_tool curl && curl=$REPLY || :
			if [[ $1 == delta ]]; then
				__dotfiles_theme_tool git && git=$REPLY || :
			fi
			;;
	esac
	local minimum=9
	[[ $1 != atuin ]] || minimum=11
	__dotfiles_theme_tool python3 '' "$minimum" || return $?
	if [[ -z $REPLY ]]; then
		print -r -- "$1: skipped: installed Python 3.$minimum+ unavailable"
		return 0
	fi
	python=$REPLY
	[[ -r $HOME/.local/libexec/dotfiles/theme_assets.py ]] || {
		print -ru2 -- "$1: restore theme_assets.py with the Dotfiles installer."
		return 1
	}
	local -a helper=("$python" -IB "$HOME/.local/libexec/dotfiles/theme_assets.py" "$1"
		--tool "$tool" --curl "$curl" --git "$git" "${options[@]}")
	if [[ ${2-} != batch ]]; then
		command "${helper[@]}"
		return $?
	fi
	# Preserve ordinary stdout on 4 while capturing only the helper's
	# private token on 3. Limit both redirects to this invocation.
	setopt localoptions nomultios
	{
		theme_outcome=$(exec "${helper[@]}" --batch 3>&1 >&4 4>&-) || return $?
	} 4>&1
	if [[ $theme_outcome != (updated|unchanged|skipped) ]]; then
		print -ru2 -- "$1: invalid theme refresh result."
		return 1
	fi
}

function refresh-ls-colors()
{
	if (( $# )); then
		print -ru2 -- 'Usage: refresh-ls-colors'
		return 2
	fi
	__dotfiles_refresh_theme lscolors
}

function update-themes()
{
	if (( $# > 1 )) || { (( $# == 1 )) && [[ $1 != (iterm2|atuin|delta|mc) ]]; }; then
		print -ru2 -- 'Usage: update-themes [iterm2|atuin|delta|mc]'
		return 2
	fi
	if (( $# )); then
		__dotfiles_refresh_theme "$1"
		return $?
	fi

	local target theme_outcome
	local -i refresh_status updated=0 unchanged=0 skipped=0 failed=0
	for target in iterm2 atuin delta mc lscolors; do
		theme_outcome=''
		if __dotfiles_refresh_theme "$target" batch; then
			case $theme_outcome in
				(updated) (( ++updated )) ;;
				(unchanged) (( ++unchanged )) ;;
				(skipped) (( ++skipped )) ;;
				(*) (( ++failed )) ;;
			esac
		else
			refresh_status=$?
			(( refresh_status < 128 )) || return "$refresh_status"
			(( ++failed ))
		fi
	done
	print -r -- "update-themes: $updated updated, $unchanged unchanged, $skipped skipped, $failed failed."
	(( failed == 0 ))
}

if __dotfiles_name_available 'clean-mise'; then
	function 'clean-mise'()
	{
		local usage=$'Usage: clean-mise [--dry-run]\n       clean-mise --help'
		case $#:${1-} in
			(1:--help)
				print -r -- "$usage"
				print -r -- 'Preview or prune unused user-installed tools here with mise 2026.12.14 or later.'
				print -r -- 'Dry-run removes nothing and previews explicit prune candidates. A real run can'
				print -r -- 'process other scheduled removals, including writable system installations, before'
				print -r -- 'confirmation. Cancellation leaves those completed removals in place.'
				;;
			(0:|1:--dry-run)
				if (( $+functions[__dotfiles_mise_prune] )); then
					__dotfiles_mise_prune "$@"
				elif [[ -n ${DOTFILES_MISE_BIN-} ]] ||
						(( $+commands[mise] || $+functions[mise] || $+aliases[mise] || $+galiases[mise] )) ||
						builtin whence -p mise >/dev/null; then
					print -ru2 -- 'clean-mise: start a new Zsh session to load mise verification.'
					return 1
				else
					print -ru2 -- 'clean-mise: mise is unavailable.'
					return 1
				fi
				;;
			(*)
				print -ru2 -- "$usage"
				return 2
				;;
		esac
	}
fi

# Keep the public command optional, even when the integration was not loaded.
function __dotfiles_update_mise()
{
	emulate -L zsh
	local mode=$1 REPLY
	shift
	if [[ -z ${DOTFILES_MISE_BIN-} ]] &&
			(( ! $+functions[mise] && ! $+functions[_mise_hook] &&
			   ! $+aliases[mise] && ! $+galiases[mise] )) && ! __dotfiles_auto_tool mise; then
		if [[ $mode == aggregate ]]; then
			print -ru2 -- 'update-user: mise is unavailable. Skipping global tool updates.'
			return 0
		fi
		print -ru2 -- 'update-mise: mise is unavailable.'
		return 1
	fi
	if (( ! $+functions[__dotfiles_mise_upgrade] )); then
		print -ru2 -- 'update-mise: start a new Zsh session to load mise verification.'
		return 1
	fi
	__dotfiles_mise_upgrade "$@"
}

if __dotfiles_name_available 'update-mise'; then
	function 'update-mise'()
	{
		emulate -L zsh
		local usage=$'Usage: update-mise [--dry-run] [TOOL ...]\n       update-mise --help'
		if [[ $# == 1 && $1 == --help ]]; then
			print -r -- "$usage"
			print -r -- 'Update standard global requests with mise 2026.12.14 or later. Use simple tool names.'
			print -r -- 'Dry-run installs, replaces and removes nothing. It may omit scheduled removals'
			print -r -- 'that can precede a real upgrade. Use mise directly for custom environments.'
			return 0
		fi
		local LC_ALL=C tool MATCH MBEGIN MEND
		local -A mise_brew=()
		local -a options=()
		if [[ ${1-} == --dry-run ]]; then
			options=(--dry-run)
			shift
		fi
		for tool in "$@"; do
			if [[ ! $tool =~ '^[A-Za-z0-9][A-Za-z0-9._+-]*$' ]]; then
				print -ru2 -- "$usage"
				print -ru2 -- 'Use mise directly for version requests and backend selection.'
				return 2
			fi
		done
		__dotfiles_update_mise direct "${options[@]}" "$@"
	}
fi

# Keep interactive autoload paths out of both syntax checks and execution.
function __dotfiles_check_maintenance()
(
	local runtime=${ZDOTDIR:-$HOME}/runtime script
	local -a scripts=("$runtime/completion/maintenance.zsh" "$runtime/completion/cache.zsh"
		"$runtime/maintenance/lock.zsh")
	[[ $1 != plugins ]] || scripts=("$runtime/plugins/maintenance.zsh" "${scripts[@]}")
	builtin typeset +x FPATH
	for script in "${scripts[@]}"; do
		if [[ ! -f $script || ! -r $script || ! -s $script ]]; then
			print -ru2 -- "dotfiles: ${(q-)script} is missing, unreadable or empty. Restore it with the dotfiles installer."
			return 1
		fi
		if ! \command \zsh -dfn "$script"; then
			print -ru2 -- "dotfiles: could not validate syntax of ${(q-)script}. Restore it with the dotfiles installer."
			return 1
		fi
	done
)

function __dotfiles_run_maintenance()
(
	local script=${ZDOTDIR:-$HOME}/runtime/$1/maintenance.zsh
	shift
	builtin typeset +x FPATH
	\command \zsh -df "$script" "$@"
)

function __dotfiles_same_data()
{
	[[ -n ${_dotfiles_completion_data-} && $_dotfiles_completion_data == "${ZSHDATADIR-}" ]] && return 0
	print -ru2 -- 'ZSHDATADIR changed or startup path unknown. Start a new Zsh session.'
	return 1
}

function __dotfiles_plugin_preflight()
{
	__dotfiles_require_plugin_config && __dotfiles_same_data && __dotfiles_check_maintenance plugins
}

function update-user()
{
	if (( $# )); then
		print -ru2 -- 'Usage: update-user'
		return 2
	fi
	__dotfiles_plugin_preflight || return $?
	if __dotfiles_manager_missing; then
		print -ru2 -- 'update-user: Skipping plugins. Run install-plugins to set up Antidote.'
	else
		__dotfiles_plugin_command update || return $?
	fi
	if [[ -d $HOME/.vim_data/bundle ]] && (( $+commands[vim] )); then
		command vim "+try | call DeinUpdate() | catch | echomsg v:exception | cquit | endtry" "+qall" || return $?
	fi
	if [[ ${funcstack[2]-} != update-system ]]; then
		local -A mise_brew=()
	fi
	__dotfiles_update_mise aggregate || return $?
	local -i theme_status=0
	update-themes >&2 || theme_status=$?
	(( theme_status < 128 )) || return "$theme_status"
	if (( theme_status )); then
		print -ru2 -- 'update-user: optional theme refresh failed.'
	fi
	return 0
}

if [[ $_SYSENV_OS == macos || $_SYSENV_DIST == (ubuntu|synologydsm) ]]; then
	function update-system()
	{
		if (( $+functions[update-packages] )); then
			__dotfiles_package_arguments "$@" || return $?
		elif (( $# )); then
			print -ru2 -- 'Usage: update-system (no arguments). --greedy is macOS-only.'
			return 2
		fi
		__dotfiles_plugin_preflight || return $?
		# Only this invocation can establish continuity across a brew upgrade.
		local -A mise_brew=()
		if [[ $_SYSENV_OS == macos ]] && (( $+functions[__dotfiles_mise_before_brew] )); then
			__dotfiles_mise_before_brew
		fi
		{
			if (( $+functions[update-packages] )); then
				update-packages "$@" || return $?
			fi
			update-user
		} always {
			if [[ -n ${mise_brew[old]-} ]]; then
				__dotfiles_mise_brew_notice
			fi
		}
	}
fi

function retry()
{
	if (( $# == 0 )); then
		print -ru2 -- 'Usage: retry command [arguments...]'
		return 2
	fi

	local -i attempt max_attempts=20 retry_status
	for (( attempt = 1; attempt <= max_attempts; ++attempt )); do
		if "$@"; then
			return 0
		else
			retry_status=$?
		fi
		if (( attempt == max_attempts || retry_status == 130 || retry_status == 143 )); then
			break
		fi
		print -ru2 -- "retry: attempt $attempt/$max_attempts failed (exit $retry_status). Retrying in 3 seconds."
		sleep 3 || {
			retry_status=$?
			print -ru2 -- "retry: sleep failed (exit $retry_status)"
			return $retry_status
		}
	done
	print -ru2 -- "retry: stopped after $attempt/$max_attempts attempts (exit $retry_status)"
	return $retry_status
}

return 0
