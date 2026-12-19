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

return 0
