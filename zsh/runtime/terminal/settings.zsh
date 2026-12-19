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

return 0
