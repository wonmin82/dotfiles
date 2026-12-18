#*****************************************
#*                                       *
#*                .zshrc                 *
#*                                       *
#*            by Wonmin Jung             *
#*          wonmin82@gmail.com           *
#*      https://github.com/wonmin82      *
#*                                       *
#*****************************************

[[ -o interactive ]] || return 0
(( ! ${+_dotfiles_zsh_status} )) || return "$_dotfiles_zsh_status"
# A second source must not rerun an interrupted startup.
typeset -gi _dotfiles_zsh_status=1
typeset -i _dotfiles_startup_error=0

# Functions for internal use {{{
# function: __determine_sysenv
function __determine_sysenv()
{
	_SYSENV_OS=${$(uname):l}
	_SYSENV_KERNEL=$(uname -r)
	_SYSENV_MACH=$(uname -m)

	if [[ "${_SYSENV_OS}" == "windowsnt" ]]; then
		_SYSENV_OS=windows
	elif [[ "${_SYSENV_OS}" == "darwin" ]]; then
		_SYSENV_OS=macos
	else
		_SYSENV_OS=$(uname)
		if [[ "${_SYSENV_OS}" == "SunOS" ]]; then
			_SYSENV_OS=Solaris
			_SYSENV_ARCH=$(uname -p)
			_SYSENV_OSSTR="${_SYSENV_OS} ${_SYSENV_REV}(${_SYSENV_ARCH} $(uname -v))"
		elif [[ "${_SYSENV_OS}" == "AIX" ]]; then
			_SYSENV_OSSTR="${_SYSENV_OS} $(oslevel) ($(oslevel -r))"
		elif [[ "${_SYSENV_OS}" == "Linux" ]]; then
			if [[ -f /etc/redhat-release ]]; then
				_SYSENV_DISTROBASEDON='RedHat'
				_SYSENV_DIST=$(cat /etc/redhat-release | sed s/\ release.*//)
				_SYSENV_PSEUDONAME=$(cat /etc/redhat-release | sed s/.*\(// | sed s/\)//)
				_SYSENV_REV=$(cat /etc/redhat-release | sed s/.*release\ // | sed s/\ .*//)
			elif [[ -f /etc/SuSE-release ]]; then
				_SYSENV_DISTROBASEDON='SuSe'
				_SYSENV_PSEUDONAME=$(cat /etc/SuSE-release | tr "\n" ' '| sed s/VERSION.*//)
				_SYSENV_REV=$(cat /etc/SuSE-release | tr "\n" ' ' | sed s/.*=\ //)
			elif [[ -f /etc/mandrake-release ]]; then
				_SYSENV_DISTROBASEDON='Mandrake'
				_SYSENV_PSEUDONAME=$(cat /etc/mandrake-release | sed s/.*\(// | sed s/\)//)
				_SYSENV_REV=$(cat /etc/mandrake-release | sed s/.*release\ // | sed s/\ .*//)
			elif [[ -f /etc/debian_version ]]; then
				_SYSENV_DISTROBASEDON='Debian'
				if [[ -f /etc/lsb-release ]]; then
					_SYSENV_DIST=$(cat /etc/lsb-release | grep '^DISTRIB_ID' | awk -F= '{ print $2 }')
					_SYSENV_PSEUDONAME=$(cat /etc/lsb-release | grep '^DISTRIB_CODENAME' | awk -F= '{ print $2 }')
					_SYSENV_REV=$(cat /etc/lsb-release | grep '^DISTRIB_RELEASE' | awk -F= '{ print $2 }')
				fi
				if [[ -f /etc/rpi-issue ]]; then
					_SYSENV_DIST="Raspbian"
				fi
			elif [[ -f /etc/synoinfo.conf ]]; then
				_SYSENV_DIST="SynologyDSM"
			fi
			if [[ -f /etc/UnitedLinux-release ]]; then
				_SYSENV_DIST="${_SYSENV_DIST}[$(cat /etc/UnitedLinux-release | tr "\n" ' ' | sed s/VERSION.*//)]"
			fi
			_SYSENV_OS=${_SYSENV_OS:l}
			_SYSENV_DIST=${_SYSENV_DIST:l}
			_SYSENV_DISTROBASEDON=${_SYSENV_DISTROBASEDON:l}
		fi
	fi
}
#}}}

# Determine system environment {{{
# call __determine_sysenv function if _SYSENV_OS is not read-only.
(unset _SYSENV_OS 2> /dev/null) && __determine_sysenv
readonly _SYSENV_OS _SYSENV_OSSTR _SYSENV_DIST _SYSENV_DISTROBASEDON \
	SYSENV_PSEUDONAME _SYSENV_REV _SYSENV_KERNEL _SYSENV_MACH
#}}}

# Non-login interactive shells also need the macOS Homebrew environment.
if [[ ${_SYSENV_OS} == macos && -r "${ZDOTDIR-$HOME}/homebrew.zsh" ]]; then
	source "${ZDOTDIR-$HOME}/homebrew.zsh"
fi

# TERM variable {{{
# force TERM environment to xterm-256color when we are in gnome-terminal
if [[ ${_SYSENV_DIST} == "ubuntu" && -z $TMUX ]]; then
	if [[ $(ps -p $PPID o comm | grep gnome-terminal | wc -l) == 1 ]]; then
		# we are in gnome-terminal.
		# gnome-terminal does not set TERM to xterm-256color
		export TERM=xterm-256color
	else
		# we are not in gnome-terminal.
		:
	fi
fi

# if you want to force TERM to xterm-256color
#export TERM=xterm-256color
#}}}

# Variables for tmux bundle {{{
ZSH_TMUX_AUTOSTART=false
ZSH_TMUX_AUTOSTART_ONCE=false
ZSH_TMUX_AUTOCONNECT=false
ZSH_TMUX_AUTOQUIT=false
# Keep the plugin's fallback for missing or custom configs. Its wrapper
# sources ZSH_TMUX_CONFIG after setting its own default-terminal.
ZSH_TMUX_FIXTERM=true

export ZSH_TMUX_CONFIG="$HOME/.tmux.conf"
#}}}

# Plugin configuration and completion search paths {{{
typeset -g _dotfiles_failed_plugin_config=''

function __dotfiles_require_plugin_config()
{
	if [[ -n $_dotfiles_failed_plugin_config ]]; then
		print -ru2 -- "dotfiles: could not load $_dotfiles_failed_plugin_config. Restore it with the dotfiles installer and start a new Zsh session."
		return 1
	fi
	local config=${ZDOTDIR:-$HOME}
	if [[ -f $config/plugins.zsh && -r $config/plugins.zsh &&
		  -f $config/plugin-bundles.zsh && -r $config/plugin-bundles.zsh ]] &&
			(( $+functions[install-plugins] && $+functions[update-plugins] &&
			   $+functions[__dotfiles_manager_missing] && $+functions[__dotfiles_plugin_command] &&
			   $+functions[__dotfiles_bundles] && $+functions[__dotfiles_add_bundles] &&
			   $+functions[__dotfiles_read_loader] )); then
		return 0
	fi
	print -ru2 -- 'dotfiles: plugin management configuration is missing or incomplete. Restore it with the dotfiles installer and start a new Zsh session.'
	return 1
}

for _dotfiles_config_file in plugins.zsh plugin-bundles.zsh; do
	_dotfiles_config_file="${ZDOTDIR:-$HOME}/$_dotfiles_config_file"
	if [[ -f $_dotfiles_config_file && -r $_dotfiles_config_file ]] &&
			! builtin source "$_dotfiles_config_file"; then
		_dotfiles_failed_plugin_config=$_dotfiles_config_file
	fi
done
unset _dotfiles_config_file
if ! __dotfiles_require_plugin_config; then
	_dotfiles_startup_error=1
else
	__dotfiles_read_loader || :
fi
if ! __ensure_dir_exists "$ZSHDATADIR"; then
	print -ru2 -- "dotfiles: could not prepare $ZSHDATADIR. Check the Zsh data directory and start a new Zsh session."
	_dotfiles_startup_error=1
fi

ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE="fg=8"
ZSH_AUTOSUGGEST_STRATEGY=(history completion)
ZSH_AUTOSUGGEST_BUFFER_MAX_SIZE=80
if [[ -n ${HOMEBREW_PREFIX-} && -d $HOMEBREW_PREFIX/share/zsh/site-functions ]]; then
	fpath+=("$HOMEBREW_PREFIX/share/zsh/site-functions")
fi
zmodload zsh/terminfo 2>/dev/null || :
if [[ -n ${_dotfiles_bundle_completion-} ]]; then
	ZSH=$_dotfiles_omz_root
	: ${ZSH_CACHE_DIR:=$ZSHDATADIR/antidote/omz-cache}
	: ${ZSH_CUSTOM:=$ZSH/custom}
	# Bundles can end on an upstream command or an inactive condition.
	builtin eval "$_dotfiles_bundle_completion" || :
fi
unset _dotfiles_bundle_completion
#}}}

# mise.zsh loads below when mise is active, configured or on PATH.
typeset -gi _dotfiles_mise_wanted=0
if (( $+commands[mise] || $+functions[_mise_hook] )) || [[ -n ${DOTFILES_MISE_BIN-} ]]; then
	_dotfiles_mise_wanted=1
fi

# Distinguish compinit's default Ctrl-X d from a key that was already in use.
# With mise, fzf may appear only after compinit, with the initial tools.
if [[ -o interactive ]] && (( $+commands[fzf] || _dotfiles_mise_wanted )); then
	typeset -gA _dotfiles_fzf_previous_chords=()
	() {
		local keymap
		for keymap in emacs viins vicmd; do
			_dotfiles_fzf_previous_chords[$keymap]=$(bindkey -L -M "$keymap" '^Xd' 2>/dev/null)
		done
	}
fi

zmodload -i zsh/complist 2>/dev/null || :
if ! {
	if (( $+functions[__dotfiles_compinit] )); then
		__dotfiles_compinit
	else
		autoload -Uz compinit
		compinit -i -D
	fi
} || (( ! $+functions[compdef] )); then
	print -ru2 -- 'dotfiles: completion initialization failed. Check the startup errors and start a new Zsh session.'
	_dotfiles_startup_error=1
	unset _dotfiles_bundle_plugins
fi

if [[ ${_SYSENV_DIST} == "ubuntu" ]]; then
	# Workaround for issue described in following link.
	# https://bugs.launchpad.net/ubuntu/+source/command-not-found/+bug/1766068
	# TODO: Should be removed when the issue is resolved. {{{
	if [[ $ZSH_VERSION == 5.<3->* || $ZSH_VERSION == <6->* ]]; then
		if [[ -s /etc/zsh_command_not_found ]]; then
			function command_not_found_handler {
				[[ -x /usr/lib/command-not-found ]] || return 1
				/usr/lib/command-not-found -- ${1+"$1"} && :
			}
		fi
	fi
	#}}}
fi

if (( $+functions[compdef] )) && [[ -n ${_dotfiles_bundle_plugins-} ]]; then
	# Antidote's directory bundle adds lib to fpath while sourcing it.
	# Load it only if compinit accepted that directory in the first place.
	if [[ -d $ZSH/lib ]] && (( ${fpath[(Ie)$ZSH/lib]} )); then
		if [[ ! -d $ZSH_CACHE_DIR ]] && ! command mkdir -p -- "$ZSH_CACHE_DIR"; then
			print -ru2 -- "dotfiles: could not prepare Oh My Zsh cache at $ZSH_CACHE_DIR. Check the path and start a new Zsh session."
			_dotfiles_startup_error=1
		fi
		if __dotfiles_save_omz_widgets; then
			builtin eval "$_dotfiles_bundle_plugins" || :
			if ! __dotfiles_restore_omz_widgets loaded; then
				print -ru2 -- 'dotfiles: could not restore user ZLE widgets after loading Oh My Zsh. Check the startup errors and start a new Zsh session.'
				_dotfiles_startup_error=1
			fi
		else
			__dotfiles_restore_omz_widgets skipped
			print -ru2 -- 'dotfiles: could not preserve user ZLE widgets before loading Oh My Zsh. Check the startup errors and start a new Zsh session.'
			_dotfiles_startup_error=1
		fi
	else
		print -ru2 -- 'dotfiles: Oh My Zsh lib is missing or was excluded by completion security checks. Check the checkout and start a new Zsh session.'
		_dotfiles_startup_error=1
	fi
fi
unset _dotfiles_omz_root _dotfiles_bundle_plugins

# Apply our title formats after Oh My Zsh sets its defaults.
ZSH_THEME_TERM_TITLE_IDLE="%n@%m: %~"
ZSH_THEME_TERM_TAB_TITLE_IDLE="%2~"

if [[ ${_SYSENV_DIST} == "synologydsm" ]]; then
	# Original Refined+ Lite for Risto.
	setopt PROMPT_SUBST
	ZSH_THEME_GIT_PROMPT_PREFIX=''
	ZSH_THEME_GIT_PROMPT_CLEAN=''
	# Oh My Zsh doubles percent signs in branch names, so only its dirty suffix ends in *%f.
	ZSH_THEME_GIT_PROMPT_DIRTY='*%f'
	ZSH_THEME_GIT_PROMPT_SUFFIX=''

	PROMPT='%b%f[%(!.%F{yellow}%B%n%b%f.%n)@'
	if [[ -n "${SSH_CONNECTION-}${SSH_CLIENT-}${SSH2_CLIENT-}${SSH_TTY-}" ]]; then
		PROMPT+='%F{blue}%m%f'
	else
		PROMPT+='%m'
	fi
	PROMPT+=':%32<…<%~%<<] %(1j.%F{yellow}%BJ:%j%b%f .)'

	# Keep the literal Git substitution for Oh My Zsh's async prompt detection.
	PROMPT+='$(git_info=${functions[git_prompt_info]:+$(git_prompt_info)} || :
		prompt_mark=❯
		if [[ -n $git_info ]]; then
			prompt_mark=±
			if [[ $git_info == *"$ZSH_THEME_GIT_PROMPT_DIRTY" ]]; then
				print -rn -- "%F{yellow}$git_info "
			else
				print -rn -- "%F{green}$git_info%f "
			fi
		fi
		print -rn -- "%(?..%F{red}%B%?%b%f )%B%(!.%F{red}#%f.$prompt_mark)%b "
	)'
	RPROMPT=''
else
	# Work around a path splitting issue observed in Liquidprompt 2.3.0-rc.1.
	# Reevaluate this workaround when upgrading Liquidprompt.
	# Remove it once the upstream fix is confirmed.
	if [[ ${(t)_LP_VERSION-} == array* && ${#_LP_VERSION[@]} == 4 &&
		"${(j: :)_LP_VERSION[@]}" == '2 3 0 rc.1' ]] &&
		(( $+functions[_lp_path_format] && ! $+functions[_dotfiles_lp_path_format_original] )) &&
		functions -c _lp_path_format _dotfiles_lp_path_format_original; then
		_lp_path_format() {
			setopt local_options sh_word_split
			_dotfiles_lp_path_format_original "$@"
		}
	fi
fi
#}}}

# Autocompletion configuration {{{
# borrowed from https://github.com/Valodim/zshrc
setopt no_menu_complete
setopt auto_menu complete_in_word always_to_end

# completion stuff
zstyle ':completion::complete:*' use-cache on
zstyle ':completion::complete:*' cache-path "$ZSHDATADIR"

zstyle ':completion:*' list-prompt '%SAt %p: Hit TAB for more, or the character to insert%s'
zstyle ':completion:*' menu select=1 _complete _ignored _approximate
zstyle ':completion:*' select-prompt '%SScrolling active: current selection at %p%s'

# Completion Styles

# list of completers to use
zstyle ':completion:*::::' completer _expand _complete _ignored _approximate

# allow one error for every three characters typed in approximate completer
zstyle ':completion:*:approximate:*' max-errors 3

# insert all expansions for expand completer
zstyle ':completion:*:expand:*' tag-order all-expansions

# formatting and messages
zstyle ':completion:*' verbose yes
zstyle ':completion:*:matches' group yes
zstyle ':completion:*:options' description yes
zstyle ':completion:*:descriptions' format $'\e[01;33m -- %d --\e[0m'
zstyle ':completion:*:messages' format $'\e[01;35m -- %d --\e[0m'
zstyle ':completion:*:warnings' format $'\e[01;31m -- No Matches Found --\e[0m'
zstyle ':completion:*:corrections' format '%B%d (errors: %e)%b'
zstyle ':completion:*' group-name ''
zstyle ':completion:*:options' auto-description '%d'

# match uppercase from lowercase, and left-side substrings
#zstyle ':completion:*' matcher-list 'm:{a-z}={A-Z}' '+l:|=*'

#case-insensitive -> partial-word (cs) -> substring completion:
#zstyle ':completion:*' matcher-list 'r:|[._-]=* r:|=*' 'l:|=* r:|=*'

# matcher-list
zstyle ':completion:*' matcher-list     \
	'm:{A-Zöäüa-zÖÄÜ}={a-zÖÄÜA-Zöäü}'   \
	'r:|[._-]=* r:|=*' 'l:|=* r:|=*'

 # command completion: highlight matching part of command, and
zstyle -e ':completion:*:-command-:*:commands' list-colors 'reply=( '\''=(#b)('\''$words[CURRENT]'\''|)*-- #(*)=0=38;5;45=38;5;136'\'' '\''=(#b)('\''$words[CURRENT]'\''|)*=0=38;5;45'\'' )'

# This is needed to workaround a bug in _setup:12, causing almost 2 seconds delay for bigger LS_COLORS
# UPDATE: not sure if this is required anymore, with the -command- style above.. keeping it here just to be sure
zstyle ':completion:*:*:-command-:*' list-colors ''

# use LS_COLORS for file coloring
zstyle ':completion:*' list-colors ${(s.:.)LS_COLORS}

# generic, highlight matched part
# WACKY behavior with zstyle precedence, not using this for now!
# zstyle -e ':completion:*' list-colors '[[ -z $words[CURRENT] ]] && return 1; reply=( '\''=(#b)('\''$words[CURRENT]'\'')*=0=38;5;45'\'' )'

# offer indexes before parameters in subscripts
zstyle ':completion:*:*:-subscript-:*' tag-order indexes parameters

# show command short descriptions, too
zstyle ':completion:*' extra-verbose yes

# make them a little less short, after all (mostly adds -l option to the whatis calll)
zstyle ':completion:*:command-descriptions' command '_call_whatis -l -s 1 -r .\*; _call_whatis -l -s 6 -r .\* 2>/dev/null'

# x11 colors
zstyle ":completion:*:colors" path '/etc/X11/rgb.txt'

# for sudo kill, show all processes except childs of kthreadd (ie, kernel
# threads), which is assumed to be PID 2. otherwise, show user processes only.
zstyle -e ':completion:*:*:kill:*:processes' command '[[ $BUFFER == sudo* ]] && reply=( "ps --forest -p 2 --ppid 2 --deselect -o pid,user,cmd" ) || reply=( ps x --forest -o pid,cmd )'
zstyle ':completion:*:processes-names' command 'ps axho command'

## add colors to processes for kill completion
zstyle ':completion:*:*:kill:*:processes' list-colors '=(#b) #([0-9]#)*=0=01;31'

# ignore completion functions (until the _ignored completer)
zstyle ':completion:*:functions' ignored-patterns '_*'
zstyle ':completion:*:*:*:users' ignored-patterns \
	adm apache bin daemon games gdm halt ident junkbust lp mail mailnull \
	named news nfsnobody nobody nscd ntp operator pcap postgres radvd \
	rpc rpcuser rpm shutdown squid sshd sync uucp vcsa xfs avahi-autoipd\
	avahi backup messagebus beagleindex debian-tor dhcp dnsmasq fetchmail\
	firebird gnats haldaemon hplip irc klog list man cupsys postfix\
	proxy syslog www-data mldonkey sys snort

zstyle ':completion:*:*:cs:*' file-patterns \
	'*(-/):directories'

zstyle ':completion:*:*:evince(syn|):*' file-patterns \
	'*.(pdf|PDF):pdf\ files *(-/):directories'

zstyle ':completion:*:*:vi(m|):*:*files' ignored-patterns \
	'*?.(aux|dvi|ps|pdf|bbl|toc|lot|lof|o|cm|class?)'

if ! zle -C complete-history complete-word _generic; then
	print -ru2 -- 'dotfiles: could not register the history completion widget. Check the startup errors and start a new Zsh session.'
	_dotfiles_startup_error=1
fi
zstyle ':completion:complete-history:*' completer _history

# not really a good idea after all :|
# zstyle ':complete-recent-args' use-histbang yes

() {
	local -a coreutils
	coreutils=(
		# /bin
		cat chgrp chmod chown cp date dd df dir ln ls mkdir mknod mv readlink
		rm rmdir vdir sleep stty sync touch uname mktemp
		# /usr/bin
		install hostid nice who users pinky stdbuf base64 basename chcon cksum
		comm csplit cut dircolors dirname du env expand factor fmt fold groups
		head id join link logname md5sum mkfifo nl nproc nohup od paste pathchk
		pr printenv ptx runcon seq sha1sum sha224sum sha256sum sha384sum
		sha512sum shred shuf sort split stat sum tac tail tee timeout tr
		truncate tsort tty unexpand uniq unlink wc whoami yes arch touch
	)
	for i in $coreutils; do
		# all which don't already have one
		# at time of this writing, those are:
		# /bin
		# chgrp chmod chown cp date dd df ln ls mkdir rm rmdir stty sync
		# touch uname
		# /usr/bin
		# nice comm cut du env groups id join logname md5sum nohup printenv
		# sort stat unexpand uniq whoami
		(( ! $+functions[compdef] || $+_comps[$i] )) || compdef _gnu_generic "$i"
	done
}
#}}}

# Load iTerm2 profile management after completion initialization.
if [[ -o interactive && ${_SYSENV_OS} == macos &&
		-r "${ZDOTDIR-$HOME}/iterm2.zsh" ]]; then
	source "${ZDOTDIR-$HOME}/iterm2.zsh"
fi

# Highlight style {{{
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
#}}}

# Keyboard configurations {{{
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
#}}}

# Options {{{
setopt auto_cd
setopt auto_pushd pushd_ignore_dups
setopt pushd_to_home pushd_minus pushd_silent

setopt auto_list
setopt list_packed
setopt list_types

setopt rc_quotes
setopt interactive_comments
setopt no_clobber
setopt rm_star_silent

setopt extended_glob
setopt numeric_glob_sort
setopt magic_equal_subst

setopt auto_continue
setopt auto_resume
setopt bg_nice
setopt long_list_jobs
setopt notify
setopt check_jobs
setopt hup

setopt no_auto_param_slash
setopt no_beep
setopt no_hist_beep
setopt no_list_beep
#}}}

# History options {{{
# HISTFILE is set here again because some distros set this to other value.
HISTFILE="$ZSHDATADIR/.zsh_history"
HISTSIZE=10000
SAVEHIST=10000

HISTCONTROL=erasedups

setopt hist_ignore_all_dups
setopt hist_save_no_dups
setopt no_hist_ignore_space

setopt append_history
setopt inc_append_history

setopt hist_reduce_blanks
setopt hist_verify
setopt share_history
setopt bang_hist
setopt extended_history
#}}}

# hstr configuration {{{
if (( $+commands[hstr] )); then
	alias hh=hstr                    # hh to be alias for hstr
	setopt histignorespace           # skip cmds w/ leading space from history
	export HSTR_CONFIG=hicolor,raw-history-view
	# Keep fzf's history binding when this file is sourced again.
	if (( ! $+commands[fzf] || ${_dotfiles_fzf_failed:-0} )) || ! zle -l fzf-history-widget >/dev/null 2>&1; then
		bindkey -s "\C-r" "\C-a hstr -- \C-j"     # bind hstr to Ctrl-r (for Vi mode check doc)
	fi

	export HISTFILE
fi
#}}}

# Variables {{{
ZLE_REMOVE_SUFFIX_CHARS=$' \t\n;&'

LOGCHECK=60
WATCHFMT="[%B%t%b] %B%n%b has %a %B%l%b from %B%M%b"

# grep color setting
export GREP_COLOR='1;31'

# Use vim to browse man pages. One can use Ctrl-] and Ctrl-t
# to browse and return from referenced man pages. ZZ or q to quit.
# Note initially within vim, one can goto the man page for the
# word under the cursor by using [section_number]K.
# Note we use bash explicitly here to support process substitution
# which in turn suppresses the "Vim: Reading from stdin..." warning.
#export MANPAGER='/bin/bash -c "vim -MRn -c \"set ft=man\" </dev/tty <(col -b)"'

# MANPAGER configuration for newer version of vim.
export MANPAGER="vim --not-a-term -M +MANPAGER -"
# If your vim doesn't support --not-a-term option.
#export MANPAGER="vim -M +MANPAGER -"

# less configuration
export LESS="-FRXK"

# coloring in less, for manpages
export LESS_TERMCAP_mb=$'\E[01;31m'
export LESS_TERMCAP_md=$'\E[01;31m'
export LESS_TERMCAP_me=$'\E[0m'
export LESS_TERMCAP_se=$'\E[0m'
export LESS_TERMCAP_so=$'\E[01;44;33m'
export LESS_TERMCAP_ue=$'\E[0m'
export LESS_TERMCAP_us=$'\E[01;32m'

# python configurations
# The interpreter and virtualenvwrapper are initialized after mise below.
export PIP_CONFIG_FILE="$HOME/.config/pip/pip.conf"
export WORKON_HOME="$HOME/.virtualenvs"

# homebrew configurations
if (( $+commands[brew] )); then
	export HOMEBREW_NO_ENV_HINTS=TRUE
	export HOMEBREW_NO_ASK=TRUE
fi

# mise activation and the manual, Info and completion directories of its
# active tools. mise.zsh sets _dotfiles_mise_initial_env when activation has
# already selected the initial tools.
if (( _dotfiles_mise_wanted )); then
	if [[ -f "${ZDOTDIR-$HOME}/mise.zsh" && -r "${ZDOTDIR-$HOME}/mise.zsh" ]]; then
		builtin source "${ZDOTDIR-$HOME}/mise.zsh" || :
	else
		print -ru2 -- "dotfiles: ${ZDOTDIR-$HOME}/mise.zsh is missing, so mise is not activated. Restore it with the dotfiles installer and start a new Zsh session."
		_dotfiles_startup_error=1
	fi
fi
unset _dotfiles_mise_wanted
#}}}

# uv and uvx completion {{{
if [[ -o interactive ]]; then
	function __dotfiles_uv_completions()
	{
		add-zsh-hook -d precmd __dotfiles_uv_completions
		unfunction __dotfiles_uv_completions
		(( $+functions[compdef] && $+_comps )) || return 0

		local completion
		# Keep completion generation offline and prevent installs through mise shims.
		local -x MISE_AUTO_INSTALL=false MISE_OFFLINE=true
		if (( $+commands[uv] && ! $+_comps[uv] )) &&
				completion=$(command uv generate-shell-completion zsh 2>/dev/null); then
			eval "$completion" 2>/dev/null || :
		fi
		if (( $+commands[uvx] && ! $+_comps[uvx] )) &&
				completion=$(command uvx --generate-shell-completion zsh 2>/dev/null); then
			eval "$completion" 2>/dev/null || :
		fi
	}

	autoload -Uz add-zsh-hook
	if (( $+functions[_mise_hook] && ! ${_dotfiles_mise_initial_env:-0} )); then
		# mise can add tool directories in its first precmd hook.
		add-zsh-hook precmd __dotfiles_uv_completions
	else
		__dotfiles_uv_completions
	fi
fi
#}}}

# Python interpreter and virtualenvwrapper {{{
function __dotfiles_python_environment()
{
	add-zsh-hook -d precmd __dotfiles_python_environment
	unfunction __dotfiles_python_environment

	# Set only unset interpreters, and look up python3 once for them. Values
	# that are set, including empty ones, stay unchanged.
	local python
	if (( ! ${+VIRTUALENV_PYTHON} || ! ${+VIRTUALENVWRAPPER_PYTHON} )); then
		python=${commands[python3]-}
		if [[ -n $python ]]; then
			(( ${+VIRTUALENV_PYTHON} )) || export VIRTUALENV_PYTHON=$python
			(( ${+VIRTUALENVWRAPPER_PYTHON} )) || export VIRTUALENVWRAPPER_PYTHON=$python
		fi
	fi
	if [[ -s $HOME/.local/bin/virtualenvwrapper.sh ]]; then
		source "$HOME/.local/bin/virtualenvwrapper.sh"
	elif [[ -s /usr/share/virtualenvwrapper/virtualenvwrapper.sh ]]; then
		source /usr/share/virtualenvwrapper/virtualenvwrapper.sh
	fi
}

if (( $+functions[_mise_hook] && ! ${_dotfiles_mise_initial_env:-0} &&
		( ! ${+VIRTUALENV_PYTHON} || ! ${+VIRTUALENVWRAPPER_PYTHON} ) )); then
	# Select python3 once, after mise selects the initial tools in its first precmd hook.
	add-zsh-hook precmd __dotfiles_python_environment
else
	__dotfiles_python_environment
fi
#}}}

# Functions {{{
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
if [[ ${_SYSENV_DIST} == ubuntu || ${_SYSENV_DIST} == raspbian ]]; then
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
		if [[ ${_SYSENV_DIST} == ubuntu ]] && (( $+commands[snap] )); then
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

if [[ $_SYSENV_OS == macos || $_SYSENV_DIST == (ubuntu|raspbian) ]]; then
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

function update-user()
{
	if (( $# )); then
		print -ru2 -- 'Usage: update-user'
		return 2
	fi
	__dotfiles_require_plugin_config || return $?
	if __dotfiles_manager_missing; then
		print -ru2 -- 'update-user: Skipping plugins. Run install-plugins to set up Antidote.'
	else
		update-plugins || return $?
	fi
	if [[ -d $HOME/.vim_data/bundle ]] && (( $+commands[vim] )); then
		command vim "+try | call DeinUpdate() | catch | echomsg v:exception | cquit | endtry" "+qall" || return $?
	fi
	if (( $+functions[clean-system] )); then
		clean-system || return $?
	fi
}

if [[ $_SYSENV_OS == macos || $_SYSENV_DIST == (ubuntu|raspbian|synologydsm) ]]; then
	function update-system()
	{
		if (( $+functions[update-packages] )); then
			__dotfiles_package_arguments "$@" || return $?
		elif (( $# )); then
			print -ru2 -- 'Usage: update-system (no arguments). --greedy is macOS-only.'
			return 2
		fi
		__dotfiles_require_plugin_config || return $?
		if (( $+functions[update-packages] )); then
			update-packages "$@" || return $?
		fi
		update-user
	}
fi

if (( $+commands[docker] )); then
	docker-clean-unused()
	{
		print "Starting procedure for cleaning all unused docker environment,"
		local answer=""
		vared -p "Are you sure[y/N]? " answer
		if [[ ${answer} != "y" && ${answer} != "Y" ]]; then
			return 0
		fi

		docker system prune --force --all --volumes
	}

	docker-clean-all()
	{
		print "Starting procedure for removing all docker environment,"
		local answer=""
		vared -p "Are you sure[y/N]? " answer
		if [[ ${answer} != "y" && ${answer} != "Y" ]]; then
			return 0
		fi

		local list_container=$(docker container ls -a -q)
		if [[ ! -z "${list_container[@]}" ]]; then
			docker stop $(local IFS=" "; echo "${list_container[@]}")
		fi

		docker system prune --force --all --volumes
	}
fi

if (( $+commands[btrfs] )); then
	btrfs-optimize()
	{
		print "Starting btrfs defragmentation..."
		sudo btrfs filesystem defragment -r -f / 2> /dev/null
		print "Starting btrfs rebalancing..."
		sudo btrfs balance start --full-balance /
		print "Done."
	}
fi

if [[ -f /usr/bin/vmware-config-tools.pl ]]; then
	function vmware-tools-reconfigure()
	{
		sudo vmware-config-tools.pl --clobber-kernel-modules=vmblock,vmhgfs,vmmemctl,vmxnet,vmci,vsock,vmsync,pvscsi,vmxnet3,vmwsvga --default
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
#}}}

# Aliases {{{
# Some example alias instructions
# If these are enabled they will be used instead of any instructions
# they may mask. For example, alias rm='rm -i' will mask the rm
# application. To override the alias instruction use a \ before, ie
# \rm will call the real rm not the alias.
# Interactive operation...
alias rm='rm -i'
alias cp='cp -i'
alias mv='mv -i'

# These aliases already exists in ubuntu, but they are useful
# in other distributes.
alias l='ls -lah'
alias la='ls -lAh'
alias ll='ls -lh'
alias ls='ls -hF --color=auto'
alias lsa='ls -lah'

# Default to human readable figures
alias df='df -h'
alias du='du -h'
if [[ ${_SYSENV_OS} == "linux" ]]; then
	alias ls='ls -hF --color=auto'
elif [[ ${_SYSENV_OS} == "macos" ]]; then
	if (( $+commands[gls] )); then
		alias ls='gls -hF --color=auto'
	else
		alias ls='ls -hF -G'
	fi
fi

# glances options
alias glances='glances --process-short-name --disable-plugins gpu 2> /dev/null'

# use vim instead of vi
alias vi='vim'

# astyle options
alias astyle='astyle --style=break --indent=force-tab=4 --unpad-paren --pad-header --pad-oper --unpad-paren --align-pointer=name --align-reference=name'

# wget options
alias wget='wget --retry-connrefused'

# minicom options
alias minicom='minicom --wrap --color=on'

# mc options
# Define mc only when an external mc exists and the name is free. Each call
# resolves the executable again and uses only the wrapper installed with it,
# so mc can change this shell's directory.
if (( $+commands[mc] && ! $+aliases[mc] && ! $+functions[mc] )); then
	function mc()
	{
		local executable target wrapper candidate prefix
		local kervlo_bin="$HOME/.local/kervlo/active/bin"
		executable=$(whence -p mc) || {
			print -ru2 -- 'mc: command not found'
			return 127
		}
		[[ $executable == /* ]] || executable=${executable:a}
		# A wrapper that calls mc by name runs the executable directly.
		if (( ${+_dotfiles_mc_running} )); then
			"$executable" "$@"
			return
		fi
		local _dotfiles_mc_running=1

		if [[ $executable -ef $kervlo_bin/mc ]]; then
			# Ask the active Kervlo profile for its wrapper. If the profile's mc
			# changes meanwhile, run the executable directly.
			target=${executable:A}
			if [[ -f $kervlo_bin/kervlo-mc-wrapper-path && -x $kervlo_bin/kervlo-mc-wrapper-path ]] &&
					candidate=$("$kervlo_bin/kervlo-mc-wrapper-path") &&
					[[ $candidate == /* && $candidate != *$'\n'* && -f $candidate && -r $candidate &&
					   $target -ef $kervlo_bin/mc ]]; then
				wrapper=$candidate
			fi
		else
			# Homebrew installs the wrapper in the same formula prefix as mc.
			for prefix in ${HOMEBREW_PREFIX:+"$HOMEBREW_PREFIX"} /opt/homebrew /usr/local; do
				candidate=$prefix/opt/midnight-commander
				if [[ $prefix == /* && $executable -ef $candidate/bin/mc ]]; then
					candidate=$candidate/libexec/mc/mc-wrapper.sh
					[[ -f $candidate && -r $candidate ]] && wrapper=$candidate
					break
				fi
			done
			# The Ubuntu and Raspbian packages install the wrapper for /usr/bin/mc.
			if [[ -z $wrapper && ${_SYSENV_DIST} == (ubuntu|raspbian) && $executable -ef /usr/bin/mc ]]; then
				for candidate in /usr/lib/mc/mc-wrapper.sh /usr/share/mc/bin/mc-wrapper.sh; do
					if [[ -f $candidate && -r $candidate ]]; then
						wrapper=$candidate
						break
					fi
				done
			fi
		fi

		if [[ -z $wrapper ]]; then
			"$executable" "$@"
			return
		fi
		# Source the wrapper in this shell and return its status. mc is not
		# started again if the wrapper fails.
		if [[ $TERM == screen-256color ]]; then
			TERM=screen . "$wrapper" -a -x "$@"
		else
			. "$wrapper" -a "$@"
		fi
	}
fi
#}}}

# Show tmux sessions when login {{{
if [[ -o LOGIN ]]; then
    # (( $#commands[tmux] )) && tmux list-sessions 2>/dev/null
    (( $#commands[tmux] )) && [[ -z "${TMUX}" ]] && tmux list-sessions 2>/dev/null
fi
#}}}

# etc. {{{
# The file that I don't want to see.
if [[ ${_SYSENV_DIST} == "ubuntu" && -f ~/.xsession-errors.old ]]; then
	rm -f ~/.xsession-errors.old
fi
#}}}

# Load optional CLI integrations after the plugins, shell keys and mise.
if [[ -o interactive && -r "${ZDOTDIR-$HOME}/cli-tools.zsh" ]]; then
	source "${ZDOTDIR-$HOME}/cli-tools.zsh"
fi
# Autosuggestions and highlighting see the final widgets and bindings.
if [[ -n ${_dotfiles_bundle_editor-} ]]; then
	builtin eval "$_dotfiles_bundle_editor" || :
fi
unset _dotfiles_bundle_editor
_dotfiles_zsh_status=$_dotfiles_startup_error
unset _dotfiles_startup_error
return "$_dotfiles_zsh_status"
#  vim: set ft=zsh ts=4 sts=4 sw=4 tw=0 noet fdm=marker :
