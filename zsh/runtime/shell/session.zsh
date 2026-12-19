if [[ -o LOGIN ]]; then
    # (( $#commands[tmux] )) && tmux list-sessions 2>/dev/null
    (( $#commands[tmux] )) && [[ -z "${TMUX}" ]] && tmux list-sessions 2>/dev/null
fi

# The file that I don't want to see.
if [[ ${_SYSENV_DIST} == "ubuntu" && -f ~/.xsession-errors.old ]]; then
	rm -f ~/.xsession-errors.old
fi

return 0
