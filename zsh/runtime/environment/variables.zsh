ZLE_REMOVE_SUFFIX_CHARS=$' \t\n;&'

LOGCHECK=60
WATCHFMT="[%B%t%b] %B%n%b has %a %B%l%b from %B%M%b"

# Use vim to browse man pages. One can use Ctrl-] and Ctrl-t
# to browse and return from referenced man pages. ZZ or q to quit.
# Note initially within vim, one can goto the man page for the
# word under the cursor by using [section_number]K.
function __dotfiles_configure_manpager()
{
	if (( ! ${+MANPAGER} && $+commands[vim] )); then
		export MANPAGER="vim --not-a-term -M +MANPAGER -"
	fi

	return 0
}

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
if (( ! ${+PIP_CONFIG_FILE} )) && [[ ${XDG_CONFIG_HOME:-$HOME/.config} == "$HOME/.config"(|/) &&
		-f $HOME/.config/pip/pip.conf && -r $HOME/.config/pip/pip.conf ]]; then
	export PIP_CONFIG_FILE="$HOME/.config/pip/pip.conf"
fi
export WORKON_HOME="$HOME/.virtualenvs"

# homebrew configurations
if (( $+commands[brew] )); then
	export HOMEBREW_NO_ENV_HINTS=TRUE
	export HOMEBREW_NO_ASK=TRUE
fi

return 0
