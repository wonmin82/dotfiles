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

return 0
