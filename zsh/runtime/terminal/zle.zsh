# variables for zsh-syntax-highlighting
ZSH_HIGHLIGHT_HIGHLIGHTERS=(main brackets)
ZSH_HIGHLIGHT_MAXLENGTH=300

if (( $+terminfo[colors] )) && (( $terminfo[colors] == 256 )); then
	typeset -A ZSH_HIGHLIGHT_STYLES
	: ${ZSH_HIGHLIGHT_STYLES[default]:=none}
	: ${ZSH_HIGHLIGHT_STYLES[unknown-token]:=fg=red,bold}
	: ${ZSH_HIGHLIGHT_STYLES[reserved-word]:=fg=yellow}
	: ${ZSH_HIGHLIGHT_STYLES[alias]:=fg=226}
	: ${ZSH_HIGHLIGHT_STYLES[builtin]:=fg=141}
	: ${ZSH_HIGHLIGHT_STYLES[function]:=fg=214}
	: ${ZSH_HIGHLIGHT_STYLES[command]:=fg=118}
	: ${ZSH_HIGHLIGHT_STYLES[hashed-command]:=fg=119}
	: ${ZSH_HIGHLIGHT_STYLES[path]:=underline}
	: ${ZSH_HIGHLIGHT_STYLES[globbing]:=fg=105}
	: ${ZSH_HIGHLIGHT_STYLES[history-expansion]:=fg=63}
	: ${ZSH_HIGHLIGHT_STYLES[single-hyphen-option]:=239}
	: ${ZSH_HIGHLIGHT_STYLES[double-hyphen-option]:=241}
	: ${ZSH_HIGHLIGHT_STYLES[back-quoted-argument]:=none}
	: ${ZSH_HIGHLIGHT_STYLES[single-quoted-argument]:=fg=yellow}
	: ${ZSH_HIGHLIGHT_STYLES[double-quoted-argument]:=fg=yellow}
	: ${ZSH_HIGHLIGHT_STYLES[dollar-double-quoted-argument]:=fg=cyan}
	: ${ZSH_HIGHLIGHT_STYLES[back-double-quoted-argument]:=fg=cyan}
	: ${ZSH_HIGHLIGHT_STYLES[assign]:=none}

	: ${ZSH_HIGHLIGHT_STYLES[precommand]:=fg=227}
	: ${ZSH_HIGHLIGHT_STYLES[commandseparator]:=none}

	# and zle's very own zle_highlight
	zle_highlight=(
		region:underline
		isearch:underline
		special:bold
		suffix:fg=76
	)
fi

# to use Ctrl-s
setopt noflowcontrol
[[ ! -t 0 ]] || stty -ixon

autoload zkbd

# Prefer the user's zkbd map. Use the current TERM on macOS when there is no map.
if [[ -f $ZDOTDIR/.zkbd/$TERM-${${DISPLAY:t}:-$VENDOR-$OSTYPE} ]]; then
	source $ZDOTDIR/.zkbd/$TERM-${${DISPLAY:t}:-$VENDOR-$OSTYPE}
elif [[ ${_SYSENV_OS} == macos ]]; then
	typeset -g -A key
	key+=(
		Home "${terminfo[khome]}" End "${terminfo[kend]}"
		Insert "${terminfo[kich1]}" Delete "${terminfo[kdch1]}"
		Up "${terminfo[kcuu1]}" Down "${terminfo[kcud1]}"
		Left "${terminfo[kcub1]}" Right "${terminfo[kcuf1]}"
		PageUp "${terminfo[kpp]}" PageDown "${terminfo[knp]}"
	)
fi

# setup key accordingly
[[ -n "${key[Home]}"     ]]  && bindkey  "${key[Home]}"     beginning-of-line
[[ -n "${key[End]}"      ]]  && bindkey  "${key[End]}"      end-of-line
[[ -n "${key[Insert]}"   ]]  && bindkey  "${key[Insert]}"   overwrite-mode
[[ -n "${key[Delete]}"   ]]  && bindkey  "${key[Delete]}"   delete-char
[[ -n "${key[Up]}"       ]]  && bindkey  "${key[Up]}"       up-line-or-history
[[ -n "${key[Down]}"     ]]  && bindkey  "${key[Down]}"     down-line-or-history
[[ -n "${key[Left]}"     ]]  && bindkey  "${key[Left]}"     backward-char
[[ -n "${key[Right]}"    ]]  && bindkey  "${key[Right]}"    forward-char
[[ -n "${key[PageUp]}"   ]]  && bindkey  "${key[PageUp]}"   beginning-of-buffer-or-history
[[ -n "${key[PageDown]}" ]]  && bindkey  "${key[PageDown]}" end-of-buffer-or-history

# Finally, make sure the terminal is in application mode, when zle is
# active. Only then are the values from $terminfo valid.
if (( ${+terminfo[smkx]} )) && (( ${+terminfo[rmkx]} )); then
	autoload -Uz add-zle-hook-widget
	function __dotfiles_keypad_start()
	{
		printf '%s' "${terminfo[smkx]}"
	}
	function __dotfiles_keypad_finish()
	{
		printf '%s' "${terminfo[rmkx]}"
	}
	if ! add-zle-hook-widget line-finish __dotfiles_keypad_finish ||
			! add-zle-hook-widget line-init __dotfiles_keypad_start; then
		print -ru2 -- 'dotfiles: could not register the terminal keypad hooks. Check the startup errors and start a new Zsh session.'
		_dotfiles_startup_error=1
	fi
fi

# fancy-ctrl-z: from http://superuser.com/a/161922/35223
fancy-ctrl-z () {
	if [[ $#BUFFER -eq 0 ]]; then
		bg
		zle redisplay
	else
		zle push-input
	fi
}
if ! { zle -N fancy-ctrl-z && bindkey '^Z' fancy-ctrl-z; }; then
	print -ru2 -- 'dotfiles: could not register the Ctrl-Z widget and binding. Check the startup errors and start a new Zsh session.'
	_dotfiles_startup_error=1
fi

return 0
