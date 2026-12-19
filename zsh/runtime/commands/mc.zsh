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
			# The Ubuntu package installs the wrapper for /usr/bin/mc.
			if [[ -z $wrapper && ${_SYSENV_DIST} == ubuntu && $executable -ef /usr/bin/mc ]]; then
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

return 0
