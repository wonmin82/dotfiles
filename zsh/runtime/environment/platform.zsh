# Set _SYSENV_OS from Zsh's OSTYPE: macos, linux, or the lowercase name of
# another system without its version. On Linux, set _SYSENV_DIST to
# synologydsm when the DSM marker exists, or else to the ID in
# /etc/os-release, which is read but never run. A missing, unreadable or
# invalid ID leaves it empty, and only an exact ubuntu enables the Ubuntu
# features. Other distributions use the generic Linux behavior.
function __determine_sysenv()
{
	emulate -L zsh
	setopt extended_glob
	local system=${OSTYPE:-$(uname -s 2>/dev/null)} line id=''
	typeset -g _SYSENV_DIST=''
	case $system in
		(darwin*) typeset -g _SYSENV_OS=macos ;;
		(linux*)
			typeset -g _SYSENV_OS=linux
			if [[ -f /etc/synoinfo.conf ]]; then
				_SYSENV_DIST=synologydsm
			elif [[ -f /etc/os-release && -r /etc/os-release ]]; then
				while IFS= read -r line || [[ -n $line ]]; do
					[[ $line == ID=* ]] || continue
					id=${line#ID=}
					# Accept one pair of matching quotes around the identifier.
					[[ $id != (\"*\"|\'*\') ]] || id=${id[2,-2]}
					[[ $id == [a-z0-9._-]## ]] || id=''
				done < /etc/os-release
				_SYSENV_DIST=$id
			fi
			;;
		(*) typeset -g _SYSENV_OS=${${(L)system}%%[0-9.]##} ;;
	esac
}

# A read-only _SYSENV_OS, set before this file, skips the detection.
[[ ${(t)_SYSENV_OS-} == *readonly* ]] || __determine_sysenv
readonly _SYSENV_OS _SYSENV_DIST

return 0
