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
	function kernel-cleanup()
	{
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
		if ! whence -p brew >/dev/null; then
			print -ru2 -- 'clean-packages: Homebrew is unavailable. Skipping Homebrew cleanup.'
			return 0
		fi
		command brew cleanup
	}

	function update-packages()
	{
		__dotfiles_package_arguments "$@" || return $?
		if ! whence -p brew >/dev/null; then
			print -ru2 -- 'update-packages: Homebrew is unavailable. Skipping Homebrew update.'
			return 0
		fi
		command brew update || return $?
		# A successful listing without named packages returns zero even when updates exist.
		command brew outdated "$@" || return $?
		command brew upgrade "$@" || return $?
		clean-packages
	}
fi

if [[ $_SYSENV_OS == macos || $_SYSENV_DIST == ubuntu ]]; then
	function clean-system()
	{
		if (( $# )); then
			print -ru2 -- 'Usage: clean-system'
			return 2
		fi
		local -a files=("$HOME/.wget-hsts")
		[[ $_SYSENV_OS == macos ]] || files+=("$HOME/.xsession-errors.old")
		command rm -f -- "${files[@]}"
	}
fi

function __dotfiles_refresh_theme()
{
	local -x MISE_AUTO_INSTALL=false MISE_OFFLINE=true
	local REPLY python curl='' git='' tool='' rgb indexed
	local -a options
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
	if ! __dotfiles_theme_tool python3; then
		print -r -- "$1: skipped: installed Python 3.9+ unavailable"
		return 0
	fi
	python=$REPLY
	local -i version_status=0
	command "$python" -IB -c 'import sys; sys.exit(11 if sys.version_info < (3, 9) else 0)' || version_status=$?
	if (( version_status == 11 )); then
		print -r -- "$1: skipped: Python 3.9+ is required"
		return 0
	fi
	(( ! version_status )) || return "$version_status"
	[[ -r $HOME/.local/libexec/dotfiles/theme_assets.py ]] || {
		print -ru2 -- "$1: restore theme_assets.py with the Dotfiles installer."
		return 1
	}
	command "$python" -IB "$HOME/.local/libexec/dotfiles/theme_assets.py" "$1" \
		--tool "$tool" --curl "$curl" --git "$git" "${options[@]}"
}

function update-lscolors()
{
	if (( $# )); then
		print -ru2 -- 'Usage: update-lscolors'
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

	local target
	local -i refresh_status failed=0
	for target in iterm2 atuin delta mc lscolors; do
		if [[ $target == lscolors ]]; then
			update-lscolors && continue
		else
			__dotfiles_refresh_theme "$target" && continue
		fi
		refresh_status=$?
		(( refresh_status < 128 )) || return "$refresh_status"
		(( ++failed ))
	done
	print -r -- "update-themes: $failed of 5 targets failed."
	(( failed == 0 ))
}

if (( ! $+functions[clean-mise] && ! $+aliases[clean-mise] && ! $+galiases[clean-mise] &&
		! $+builtins[clean-mise] && ! $+commands[clean-mise] )); then
	function clean-mise()
	{
		local usage=$'Usage: clean-mise [--dry-run]\n       clean-mise --help'
		case $#:${1-} in
			(1:--help)
				print -r -- "$usage"
				print -r -- 'Preview or prune unused user-installed mise tool versions from the current directory.'
				print -r -- 'Dry-run removes nothing and previews explicit prune candidates. A real run can'
				print -r -- 'process other scheduled removals, including writable system installations, before'
				print -r -- 'confirmation. Cancellation leaves those completed removals in place.'
				;;
			(0:|1:--dry-run)
				if (( $+functions[__dotfiles_mise_prune] )); then
					__dotfiles_mise_prune "$@"
				elif [[ -n ${DOTFILES_MISE_BIN-} ]] ||
						(( $+commands[mise] || $+functions[mise] || $+aliases[mise] )); then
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

function update-user()
{
	if (( $# )); then
		print -ru2 -- 'Usage: update-user'
		return 2
	fi
	__dotfiles_require_plugin_config &&
		__dotfiles_check_plugin_maintenance "${ZDOTDIR:-$HOME}/runtime/plugins/maintenance.zsh" || return $?
	if __dotfiles_manager_missing; then
		print -ru2 -- 'update-user: Skipping plugins. Run install-plugins to set up Antidote.'
	else
		update-plugins || return $?
	fi
	if [[ -d $HOME/.vim_data/bundle ]] && (( $+commands[vim] )); then
		command vim "+try | call DeinUpdate() | catch | echomsg v:exception | cquit | endtry" "+qall" || return $?
	fi
	local -i theme_status=0
	update-themes >&2 || theme_status=$?
	(( theme_status < 128 )) || return "$theme_status"
	if (( theme_status )); then
		print -ru2 -- 'update-user: optional theme refresh failed. Continuing with cleanup.'
	fi
	if (( $+functions[clean-system] )); then
		clean-system || return $?
	fi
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
		__dotfiles_require_plugin_config &&
			__dotfiles_check_plugin_maintenance "${ZDOTDIR:-$HOME}/runtime/plugins/maintenance.zsh" || return $?
		if (( $+functions[update-packages] )); then
			update-packages "$@" || return $?
		fi
		update-user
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
