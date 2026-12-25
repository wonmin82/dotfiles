if [[ -o LOGIN ]]; then
    # (( $#commands[tmux] )) && tmux list-sessions 2>/dev/null
    (( $#commands[tmux] )) && [[ -z "${TMUX}" ]] && tmux list-sessions 2>/dev/null
fi

return 0
