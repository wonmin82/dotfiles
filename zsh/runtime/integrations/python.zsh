function __dotfiles_python_environment()
{
	add-zsh-hook -d precmd __dotfiles_python_environment
	unfunction __dotfiles_python_environment

	# Set only unset interpreters, and look up python3 once for them. Values
	# that are set, including empty ones, stay unchanged.
	local python REPLY
	if (( ! ${+VIRTUALENV_PYTHON} || ! ${+VIRTUALENVWRAPPER_PYTHON} )); then
		(( $+functions[__dotfiles_auto_tool] )) && __dotfiles_auto_tool python3 && python=$REPLY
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

return 0
