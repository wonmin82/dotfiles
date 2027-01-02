function __itp_jq()
{
	local REPLY
	__dotfiles_auto_tool jq && command "$REPLY" "$@"
}

# iTerm2 profile management for interactive macOS shells.

function __itp_error()
{
	printf 'itp: %s\n' "$1" >&2
	return 1
}

function __itp_usage()
{
	print -r -- 'Usage: itp [next|prev|PROFILE] [--no-resize]
       itp current|list|resize
       itp --help

Switch profiles in iTerm2 list order, or apply a profile by exact name.
The default command is next. Switching also requests the profile grid size.
Use --no-resize to switch the profile only, or resize to resize only.'
}

function __itp_tmux_tty()
{
	local socket="$1" pane="$2"
	local pane_info window_id clients client client_tty control_mode
	local client_window zoomed active_pane target_tty
	local matches=0

	pane_info=$(command tmux -S "$socket" display-message -p -t "$pane" \
		'#{pane_tty}:#{window_id}' 2>/dev/null) ||
		{ __itp_error 'Cannot determine the current tmux pane.'; return 1; }
	window_id=${pane_info##*:}
	if [[ ${pane_info%:*} != "$TTY" || $window_id != @<-> ]]; then
		__itp_error 'The shell TTY does not match the current tmux pane.'
		return 1
	fi

	# A linked window can be visible in more than one tmux session.
	clients=$(command tmux -S "$socket" list-clients -F \
		'#{client_tty}:#{client_control_mode}:#{window_id}:#{window_zoomed_flag}:#{pane_id}' \
		2>/dev/null) ||
		{ __itp_error 'Cannot list tmux clients.'; return 1; }
	for client in "${(@f)clients}"; do
		IFS=: read -r client_tty control_mode client_window zoomed active_pane <<< "$client"
		[[ $client_window == "$window_id" ]] || continue
		(( ++matches ))
		if [[ $control_mode != 0 ]]; then
			__itp_error 'tmux control mode is unsupported.'
			return 1
		fi
		if [[ $zoomed == 0 || ( $zoomed == 1 && $active_pane == "$pane" ) ]]; then
			target_tty=$client_tty
		fi
	done
	if (( matches > 1 )); then
		__itp_error 'Multiple tmux clients display this window.'
		return 1
	fi
	if [[ -z $target_tty || ! -c $target_tty || $target_tty == "$TTY" ]]; then
		__itp_error 'Cannot find a terminal client displaying this tmux pane.'
		return 1
	fi
	print -r -- "$target_tty"
}

function __itp_session_id()
{
	local sessions
	sessions=$(command it2 session list --json 2>/dev/null) || return 1
	__itp_jq -er --arg tty "$1" '
		map(select(.tty == $tty))
		| select(length == 1)
		| .[0] | select(.is_tmux == false)
		| .id | select(type == "string")
		| select(test("^[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}$"))
	' <<< "$sessions" 2>/dev/null
}

function __itp_current_profile()
{
	local value
	value=$(command it2 session get-var session.profileName --session "$1" 2>/dev/null) ||
		return 1
	# Keep a terminator so command substitution preserves trailing newlines in names.
	__itp_jq -je 'select(type == "string" and index("\u0000") == null) | ., "\u0000"' \
		<<< "$value" 2>/dev/null
}

function __itp_load_profiles()
{
	local profiles records
	local -a fields
	local i

	profiles=$(command it2 profile list --json 2>/dev/null) || return 1
	records=$(__itp_jq -j '
		def text_field: type == "string" and index("\u0000") == null;
		if type == "array" and all(.[]; (.name | text_field) and
				(.guid | text_field and length > 0)) then
			.[] | .name, "\u0000", .guid, "\u0000"
		else error("Invalid profile list") end
	' <<< "$profiles" 2>/dev/null) || return 1
	[[ -n $records ]] || return 0

	# Fill the caller's arrays in the order returned by it2.
	records=${records%$'\0'}
	fields=( "${(@0)records}" )
	for (( i = 1; i <= $#fields; i += 2 )); do
		profile_names+=( "${fields[i]}" )
		profile_guids+=( "${fields[i+1]}" )
	done
}

function __itp_find_profile()
{
	local i
	profile_index=0
	for (( i = 1; i <= $#profile_names; ++i )); do
		[[ ${profile_names[i]} == "$1" ]] || continue
		if (( profile_index )); then
			__itp_error "Ambiguous profile name: $1"
			return 1
		fi
		profile_index=$i
	done
	return 0
}

function __itp_grid()
{
	local prefs count guid i match=-1
	local rows columns

	prefs=$(/usr/bin/defaults export com.googlecode.iterm2 - 2>/dev/null) || return 1
	count=$(/usr/bin/plutil -extract 'New Bookmarks' raw -expect array -- - \
		<<< "$prefs" 2>/dev/null) || return 1
	for (( i = 0; i < count; ++i )); do
		guid=$(/usr/bin/plutil -extract "New Bookmarks.$i.Guid" raw -expect string -- - \
			<<< "$prefs" 2>/dev/null) || continue
		[[ $guid == "$1" ]] || continue
		(( match == -1 )) || return 1
		match=$i
	done
	(( match >= 0 )) || return 1

	rows=$(/usr/bin/plutil -extract "New Bookmarks.$match.Rows" raw -expect integer -- - \
		<<< "$prefs" 2>/dev/null) || return 1
	columns=$(/usr/bin/plutil -extract "New Bookmarks.$match.Columns" raw -expect integer -- - \
		<<< "$prefs" 2>/dev/null) || return 1
	[[ $rows == [1-9][0-9]# && $columns == [1-9][0-9]# ]] || return 1
	printf '%s %s\n' "$rows" "$columns"
}

function __itp_resize()
{
	if [[ -n ${TMUX-} ]]; then
		# Forward the CSI sequence through the tmux pane.
		printf '\033Ptmux;\033\033[8;%s;%st\033\\' "$1" "$2" 2>/dev/null > /dev/tty
	else
		printf '\033[8;%s;%st' "$1" "$2" 2>/dev/null > /dev/tty
	fi
}

function itp()
{
	emulate -L zsh
	setopt extended_glob

	local action=${1-next} resize=1
	if (( $# == 2 )) && [[ $2 == --no-resize ]]; then
		resize=0
	elif (( $# > 1 )); then
		__itp_usage >&2
		return 2
	fi
	case $action in
		--help|--no-resize|current|list|resize)
			if (( ! resize )); then
				__itp_usage >&2
				return 2
			fi
			case $action in
				--help) __itp_usage; return 0 ;;
				--no-resize) action=next; resize=0 ;;
			esac
			;;
	esac

	if [[ $OSTYPE != darwin* || ! -o interactive || -n ${SSH_CONNECTION-} ||
			-n ${SSH_CLIENT-} || -n ${SSH_TTY-} ]]; then
		__itp_error 'A local interactive macOS iTerm2 session is required.'
		return 1
	fi
	(( $+commands[it2] )) ||
		{ __itp_error 'The official iTerm2 CLI (it2) is not available.'; return 1; }
	(( $+commands[jq] )) ||
		{ __itp_error 'jq is not available.'; return 1; }
	if ! [[ -c $TTY && -t 0 ]] 2>/dev/null </dev/tty; then
		__itp_error 'Cannot open the controlling terminal.'
		return 1
	fi

	local terminal_tty=$TTY tmux_socket session_id current profile grid rows columns
	if [[ -n ${TMUX-} ]]; then
		(( $+commands[tmux] )) ||
			{ __itp_error 'tmux is not available.'; return 1; }
		tmux_socket=${TMUX%,*,*}
		if [[ ! -S $tmux_socket || ${TMUX_PANE-} != %<-> ]]; then
			__itp_error 'Cannot determine the tmux server or pane.'
			return 1
		fi
		terminal_tty=$(__itp_tmux_tty "$tmux_socket" "$TMUX_PANE") || return 1
	fi
	session_id=$(__itp_session_id "$terminal_tty") ||
		{ __itp_error 'Cannot match the terminal TTY to a unique local iTerm2 session.'; return 1; }

	case $action in
		current|next|prev|resize)
			current=$(__itp_current_profile "$session_id") ||
				{ __itp_error 'Cannot read the current profile name.'; return 1; }
			current=${current%$'\0'}
			if [[ $action == current ]]; then
				print -r -- "$current"
				return
			fi
			;;
	esac

	local -a profile_names profile_guids
	local profile_index
	__itp_load_profiles ||
		{ __itp_error 'Cannot list iTerm2 profiles.'; return 1; }
	(( $#profile_names )) ||
		{ __itp_error 'No iTerm2 profiles are available.'; return 1; }
	if [[ $action == list ]]; then
		printf '%s\n' "${profile_names[@]}"
		return
	fi

	case $action in
		next|prev|resize) profile=$current ;;
		*) profile=$action ;;
	esac
	__itp_find_profile "$profile" || return 1
	case $action in
		next)
			profile=${profile_names[profile_index % $#profile_names + 1]}
			__itp_find_profile "$profile" || return 1
			;;
		prev)
			if (( profile_index <= 1 )); then
				profile=${profile_names[-1]}
			else
				profile=${profile_names[profile_index - 1]}
			fi
			__itp_find_profile "$profile" || return 1
			;;
	esac
	(( profile_index )) ||
		{ __itp_error "Profile not found: $profile"; return 1; }

	if (( resize )); then
		[[ -x /usr/bin/defaults && -x /usr/bin/plutil ]] ||
			{ __itp_error 'macOS defaults and plutil are required for resizing.'; return 1; }
		grid=$(__itp_grid "${profile_guids[profile_index]}") ||
			{ __itp_error "Cannot read the configured grid size for profile: $profile"; return 1; }
		IFS=' ' read -r rows columns <<< "$grid"
		if ! [[ -t 1 ]] 2>/dev/null > /dev/tty; then
			__itp_error 'Cannot open the controlling terminal for resizing.'
			return 1
		fi
	fi

	if [[ -n $tmux_socket ]]; then
		local attached_tty passthrough
		# Check the output route again before changing the profile or writing to the pane.
		attached_tty=$(__itp_tmux_tty "$tmux_socket" "$TMUX_PANE") || return 1
		[[ $attached_tty == "$terminal_tty" ]] ||
			{ __itp_error 'The attached tmux terminal changed.'; return 1; }
		if (( resize )); then
			passthrough=$(command tmux -S "$tmux_socket" show-options -Apqv -t "$TMUX_PANE" \
				allow-passthrough 2>/dev/null) ||
				{ __itp_error 'Cannot read tmux passthrough for this pane.'; return 1; }
			[[ $passthrough == (on|all) ]] ||
				{ __itp_error 'tmux passthrough is disabled or unavailable.'; return 1; }
		fi
	fi

	if [[ $action != resize ]]; then
		command it2 profile apply --session "$session_id" -- "$profile" 2>/dev/null ||
			{ __itp_error "Failed to apply profile: $profile"; return 1; }
	fi
	if (( resize )) && ! __itp_resize "$rows" "$columns"; then
		if [[ $action == resize ]]; then
			__itp_error 'Failed to send the terminal resize sequence.'
		else
			__itp_error 'Profile applied, but the terminal resize sequence could not be sent.'
		fi
		return 1
	fi
	return 0
}

function __itp_completion()
{
	emulate -L zsh

	if (( CURRENT == 2 )); then
		local -a candidates=(next prev current list resize --no-resize --help)
		local -a profile_names profile_guids
		# Autosuggestions also invoke completion while the user types.
		if (( ${comppostfuncs[(I)_zsh_autosuggest_capture_postcompletion]:-0} == 0 )) &&
				[[ -z ${SSH_CONNECTION-} && -z ${SSH_CLIENT-} && -z ${SSH_TTY-} &&
				( -n ${TMUX-} || ${TERM_PROGRAM-} == iTerm.app ) ]] &&
				(( $+commands[it2] && $+commands[jq] )) &&
				__itp_load_profiles 2>/dev/null; then
			candidates+=( "${profile_names[@]}" )
		fi
		compadd -- "${candidates[@]}"
	elif (( CURRENT == 3 )) && [[ ${words[2]} != (current|list|resize|--help|--no-resize) ]]; then
		compadd -- --no-resize
	else
		return 1
	fi
}

if (( $+functions[compdef] )); then
	compdef __itp_completion itp
fi

function apply-iterm2-colors()
{
	emulate -L zsh
	if (( $# == 0 )) || [[ $# == 1 && $1 == (-h|--help) ]]; then
		print -r -- 'Usage: apply-iterm2-colors --setup'
		print -r -- '       apply-iterm2-colors [--list | (--profile NAME | --guid GUID)... | --all] [--dry-run]'
		print -r -- 'Run --setup with uv 0.14+ and an installed Python 3.9+ to prepare the iTerm2 SDK.'
		print -r -- 'Manual preset import: https://github.com/catppuccin/iterm'
		return 0
	fi
	local -x MISE_AUTO_INSTALL=false MISE_OFFLINE=true
	local -x DOTFILES_ITERM_CURL='' DOTFILES_ITERM_UV=''
	local REPLY python compatibility python_error=''
	local -i probe_status
	if __dotfiles_theme_tool python3 /usr/bin/python3; then
		python=$REPLY
		if compatibility=$(command "$python" -EBS -c \
			'import sys; print("compatible" if sys.version_info >= (3, 9) else "unsupported")' \
			</dev/null 2>/dev/null); then
			case $compatibility in
				(compatible) ;;
				(unsupported) python_error="Python at $python is older than Python 3.9." ;;
				(*) python_error="Python at $python returned an unexpected version check result." ;;
			esac
		else
			probe_status=$?
			case $probe_status in
				(129|130|143) return "$probe_status" ;;
			esac
			python_error="Could not check Python at $python (exit $probe_status)."
		fi
	else
		python_error='No installed direct Python interpreter was found.'
	fi
	if [[ -n $python_error ]]; then
		print -ru2 -- "apply-iterm2-colors: $python_error"
		print -ru2 -- 'apply-iterm2-colors: Select an installed direct Python 3.9+ on PATH, then run apply-iterm2-colors --setup.'
		print -ru2 -- 'Manual preset import: https://github.com/catppuccin/iterm'
		return 1
	fi
	__dotfiles_theme_tool uv && DOTFILES_ITERM_UV=$REPLY || :
	__dotfiles_theme_tool curl && DOTFILES_ITERM_CURL=$REPLY || :
	local script="$HOME/.local/libexec/dotfiles/iterm2_apply_colors.py"
	[[ -r $script ]] || {
		print -ru2 -- 'apply-iterm2-colors: Restore the helper with the Dotfiles installer.'
		return 1
	}
	command "$python" -EBs "$script" "$@"
}
