# Optional mise integration for interactive Zsh.
#
# .zshrc loads this file when mise is already active, DOTFILES_MISE_BIN is
# set, or mise is on PATH. It activates mise as before and adds the manual,
# Info and Zsh completion directories of the active, installed tools. mise
# keeps tool installation, version selection, PATH, trust and project
# environments. The Zsh guide describes the behavior and its limits.
[[ -o interactive ]] || return 0
# Sourcing the file again keeps the hooks, state and commands of the first run.
(( ! ${+_dotfiles_mise} )) || return 0

# Facts of this shell. Only the path ownership records are exported.
#   exe, source, note: the mise executable that dotfiles runs, where it came
#     from (activation, DOTFILES_MISE_BIN or PATH), and why there is none.
#   activation: none, dotfiles, existing, failed or inactive.
#   wrapper: the activation's mise function when the executable was selected.
#   native_baseline: the mise environment record at the last observation
#     boundary for a pending incomplete activation. An ordered observer needs
#     evidence of a subsequent native update before adding package completions.
#   good: the base signature of the last successful discovery and the identity
#     of the executable file that it ran, which a failed discovery must match
#     to keep the installations that it verified.
#   self, self_id: the text of the _mise function that this shell owns, and
#     the identity of the executable file that its registration, generation
#     or failed generation belongs to.
#   self_map: 1 while the mise mapping to _mise is the one that this shell
#     registered, independently of who owns the _mise function.
#   self_failed: 1 after mise completion zsh failed, until refresh-mise --force
#     or another or a changed executable file.
#   limits: the requested completions that the last refresh could not add,
#     which _dotfiles_mise_notes describes.
#   discovery: not run, pending until the first prompt, valid, empty, partial,
#     failed, unavailable or disabled.
typeset -gA _dotfiles_mise=(
	exe '' source none note '' activation none initial unknown natives pending
	wrapper '' parser unknown discovery 'not run' signature '' good ''
	result 'not run' self '' self_id '' self_map 0 self_failed 0 limits 0
)
# Per-event assessment and the native position/name used to check it cheaply.
# An unusable nonempty event keeps a snapshot until it is repaired.
typeset -gA _dotfiles_mise_layout=()
# Active installations in PATH precedence:
# "rank<TAB>tool<TAB>version<TAB>path<TAB>real path<TAB>how". how is PATH for an
# installation with an entry on PATH, shim for one whose commands run through
# mise shims, ranked by the shim directory, and none, with rank 999999, for
# one that the shell does not run.
typeset -ga _dotfiles_mise_installs=()
# Standard resource directories found in them. A completion directory record
# is "directory<TAB>real installation path".
typeset -ga _dotfiles_mise_man=() _dotfiles_mise_info=() _dotfiles_mise_sites=()
# Package completion registrations made here: command -> "function<TAB>file".
typeset -gA _dotfiles_mise_comps=()
# Files skipped by the last refresh, ownership events and printed warnings.
typeset -ga _dotfiles_mise_notes=() _dotfiles_mise_events=() _dotfiles_mise_warned=()
typeset -gi _dotfiles_mise_busy=0 _dotfiles_mise_initial_env=0

# Programs for the trusted JSON parser, with one contract: for each active,
# installed entry, print "tool<TAB>version<TAB>install path", or ! when a
# value is missing, empty or has control characters. Other shapes fail.
typeset -g _dotfiles_mise_jq='def ok: type == "string" and length > 0 and (explode | all(.[]; . >= 32 and . != 127));
if type != "object" then error("unexpected output") else to_entries[] end
| .key as $tool
| if (.value | type) != "array" then error("unexpected output") else .value[] end
| if type != "object" then error("unexpected output")
  elif .installed != true or .active != true then empty
  elif ($tool | ok) and (.version | ok) and (.install_path | ok) then "\($tool)\t\(.version)\t\(.install_path)"
  else "!" end'
typeset -g _dotfiles_mise_python='import json, sys
def ok(value):
    return isinstance(value, str) and value != "" and all(31 < ord(c) != 127 for c in value)
try:
    data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
except ValueError:
    sys.exit(2)
if not isinstance(data, dict):
    sys.exit(2)
lines = []
for tool, entries in data.items():
    if not isinstance(entries, list):
        sys.exit(2)
    for entry in entries:
        if not isinstance(entry, dict):
            sys.exit(2)
        if entry.get("installed") is not True or entry.get("active") is not True:
            continue
        values = (tool, entry.get("version"), entry.get("install_path"))
        lines.append("\t".join(values) if all(ok(v) for v in values) else "!")
sys.stdout.buffer.write("".join(line + "\n" for line in lines).encode("utf-8"))'

# function: __dotfiles_mise_off
# $1: setting name
# Succeed when the setting turns its feature off: false, 0, no or off.
function __dotfiles_mise_off()
{
	[[ ${(L)${(P)1}} == (false|0|no|off) ]]
}

# function: __dotfiles_mise_all_off
# Succeed when all three features are turned off.
function __dotfiles_mise_all_off()
{
	__dotfiles_mise_off DOTFILES_MISE_MANPATH && __dotfiles_mise_off DOTFILES_MISE_INFOPATH &&
		__dotfiles_mise_off DOTFILES_MISE_COMPLETIONS
}

# function: __dotfiles_mise_limit
# $1: what was skipped
# Record a requested completion that could not be added. show-mise-status lists it,
# and the state is degraded until a refresh no longer finds it.
function __dotfiles_mise_limit()
{
	_dotfiles_mise_notes+=("$1")
	_dotfiles_mise[limits]=$(( _dotfiles_mise[limits] + 1 ))
}

# function: __dotfiles_mise_warn
# $1: key, $2: message
# Print a diagnostic once per shell. show-mise-status keeps the details.
function __dotfiles_mise_warn()
{
	(( ${_dotfiles_mise_warned[(Ie)$1]} )) && return 0
	_dotfiles_mise_warned+=("$1")
	print -ru2 -- "dotfiles: $2"
}

# function: __dotfiles_mise_trusted
# $1: path
# $2: directory for a searchable PATH entry, otherwise an executable file
# Succeed when $1 is an absolute path to the requested object that only
# trusted users can change or redirect, and set REPLY to the file with links
# resolved. The system must resolve $1 to that file, so a file used as a
# directory, as in FILE/ or FILE/../NAME, fails. The path is then followed one
# name at a time, as the system follows it. Every directory on the way and the
# file need a trusted owner, no group write by another group and no write by
# others, except a root-owned sticky directory such as /tmp, and every link
# needs a trusted owner. Trusted are root and the current user, and for group
# write also the root group and the groups of the current user, as in a
# Homebrew prefix. A broken link or more than 40 links fail. This checks one
# moment and cannot rule out later changes.
function __dotfiles_mise_trusted()
{
	emulate -L zsh
	setopt extended_glob
	local rest=$1 entry=/ name gid
	local -i links=0
	local -a match target
	REPLY=''
	[[ $rest == /* ]] || return 1
	if [[ ${2-} == directory ]]; then
		[[ -d $rest && -x $rest ]] || return 1
	else
		[[ -f $rest && -x $rest ]] || return 1
	fi
	while :; do
		# entry exists and is no link.
		match=($entry(N^u0U))
		(( ! $#match )) || return 1
		match=($entry(Nf:o+w:))
		if (( $#match )); then
			match=($entry(N/u0t))
			(( $#match )) || return 1
		fi
		match=($entry(Nf:g+w:))
		if (( $#match )); then
			for gid in 0 $GID ${(v)usergroups}; do
				match=($entry(Ng$gid))
				(( ! $#match )) || break
			done
			(( $#match )) || return 1
		fi
		# Go on to the next name that is no link. Directories above entry
		# and / are checked already.
		# Some systems accept FILE/../NAME in the initial file test.
		[[ -z $rest || -d $entry ]] || return 1
		while :; do
			rest=${rest##/#}
			[[ -n $rest ]] || break 2
			name=${rest%%/*} rest=${rest:$#name}
			if [[ $name == . ]]; then
				continue
			elif [[ $name == .. ]]; then
				entry=${entry:h}
			elif [[ -L ${entry%/}/$name ]]; then
				(( ++links <= 40 )) || return 1
				match=(${entry%/}/$name(N^u0U))
				(( ! $#match )) || return 1
				zmodload -F zsh/stat b:zstat 2>/dev/null &&
					zstat -L -A target +link -- "${entry%/}/$name" 2>/dev/null || return 1
				[[ $target[1] != /* ]] || entry=/
				rest=$target[1]$rest
			else
				entry=${entry%/}/$name
				[[ -e $entry ]] || return 1
				break
			fi
		done
	done
	if [[ ${2-} == directory ]]; then
		[[ -d $entry && -x $entry ]] || return 1
	else
		[[ -f $entry && -x $entry ]] || return 1
	fi
	REPLY=$entry
}

# function: __dotfiles_mise_identity
# $1: path
# With a second argument, also set the caller's local mise_file to the
# trusted, resolved path.
# Succeed when __dotfiles_mise_trusted accepts the path, and set REPLY to the
# identity of the file with links resolved: device, inode, size, modification
# and change time. Another link to the same unchanged file has the same
# identity. A replaced file or one whose metadata changed has another, but a
# change within the same second that keeps the size can go unnoticed. Like
# the trust check, it describes one moment.
function __dotfiles_mise_identity()
{
	emulate -L zsh
	local -A stat
	__dotfiles_mise_trusted "$1" && zmodload -F zsh/stat b:zstat 2>/dev/null &&
		zstat -H stat -- "$REPLY" 2>/dev/null || { REPLY=''; return 1; }
	(( $# < 2 )) || mise_file=$REPLY
	REPLY=$stat[device]:$stat[inode]:$stat[size]:$stat[mtime]:$stat[ctime]
}

# function: __dotfiles_mise_resolve
# $1: activation, once mise is active
# Calculate the executable, source and diagnostics in caller-local variables.
# An invalid or different explicit setting is an error, and no other
# executable is used. Mise names the active executable in the shell function
# it generated, whose command words Zsh parses here without executing them.
function __dotfiles_mise_resolve()
{
	emulate -L zsh
	local REPLY exe source=PATH
	local -i index
	local -a words found
	mise_exe='' mise_source=none mise_note='' mise_warning=''
	if [[ ${1-} == activation ]]; then
		words=(${(z)functions[mise]-})
		for (( index = 1; index < $#words; ++index )); do
			[[ $words[index] == command && ${(Q)words[index+1]} == /* ]] && found+=("${(Q)words[index+1]}")
		done
		found=("${(@u)found}")
		if (( $#found != 1 )); then
			mise_note='the mise function of the activation names no single executable'
			mise_warning="$mise_note, so dotfiles adds no mise resources. Run refresh-mise after activating mise with mise activate zsh."
			return 1
		fi
		exe=$found[1] source=activation
	elif [[ ${1-} == replacement ]]; then
		exe=$2 source=activation
	fi
	if [[ -n ${DOTFILES_MISE_BIN-} ]]; then
		if ! __dotfiles_mise_trusted "$DOTFILES_MISE_BIN"; then
			mise_note="DOTFILES_MISE_BIN=$DOTFILES_MISE_BIN is not a trusted absolute executable"
			mise_warning="DOTFILES_MISE_BIN=$DOTFILES_MISE_BIN is not an absolute path to an executable that only trusted users can change, so dotfiles does not use it. Fix or unset it, then run refresh-mise where mise is active or start a new Zsh session."
			return 1
		elif [[ -z $exe ]]; then
			mise_exe=$DOTFILES_MISE_BIN mise_source=DOTFILES_MISE_BIN
			return 0
		elif [[ ! $exe -ef $DOTFILES_MISE_BIN ]]; then
			mise_note="mise was activated with $exe, which is not the file in DOTFILES_MISE_BIN=$DOTFILES_MISE_BIN"
			mise_warning="$mise_note, so dotfiles adds no mise resources. Make them the same executable and run refresh-mise."
			return 1
		fi
	elif [[ -z $exe ]]; then
		exe=${commands[mise]-}
	fi
	if __dotfiles_mise_trusted "$exe"; then
		mise_exe=$exe mise_source=$source
		return 0
	fi
	if [[ $source == activation ]]; then
		mise_note="mise was activated with $exe, which is not a trusted absolute executable"
		mise_warning="$mise_note, so dotfiles adds no mise resources."
	elif [[ -n $exe ]]; then
		mise_note="the mise on PATH is not a trusted absolute executable: $exe"
		mise_warning="$exe is not an absolute path to an executable that only trusted users can change, so mise is not used. Set DOTFILES_MISE_BIN or fix PATH."
	else
		mise_note='no trusted mise executable was found'
	fi
	return 1
}

# Publish the selection only for shell integration callers.
function __dotfiles_mise_select()
{
	local mise_exe mise_source mise_note mise_warning status_code=0
	__dotfiles_mise_resolve "$@" || status_code=$?
	_dotfiles_mise[exe]=$mise_exe _dotfiles_mise[source]=$mise_source _dotfiles_mise[note]=$mise_note
	[[ -z $mise_warning ]] || __dotfiles_mise_warn executable "$mise_warning"
	return "$status_code"
}

# function: __dotfiles_mise_run
# $@: mise executable and arguments
# Run a supplemental mise command offline, without automatic installation and
# with confirmations off. stdin is not a terminal and stdout is captured, so
# mise neither prompts nor trusts a project. The checked file runs under the
# selected name, because mise acts as a shim under a name other than mise or
# mise-*. Set REPLY to the output and return the command's status. If the
# executable fails the trust check, set the caller's unverified reason and
# return without running it. No process exit status sets that reason.
function __dotfiles_mise_run()
{
	local -x MISE_AUTO_INSTALL=false MISE_OFFLINE=true MISE_YES=false
	local exe=$1
	shift
	if ! __dotfiles_mise_trusted "$exe"; then
		unverified="the mise executable $exe can no longer be verified as a trusted file before running mise $*"
		return 1
	fi
	# Only listing and completion generation use this helper. Offline
	# mode alone still permits mise to process scheduled removals.
	REPLY=$(ARGV0=$exe command "$REPLY" --dry-run "$@" </dev/null 2>/dev/null)
}

# Inspect generated command words without evaluating the hook's substitution.
function __dotfiles_mise_hook_path()
{
	local body=${functions[_mise_hook]-}
	local -a words
	body=${body#*\$\(}
	words=(${(z)${body%%\)*}})
	[[ $words[1] != command ]] || shift words
	[[ $words[2] == hook-env && ${(Q)words[1]} == /* ]] || return 1
	REPLY=${(Q)words[1]}
}

function __dotfiles_mise_brew_link()
{
	setopt localoptions extendedglob
	local prefix=${1:h:h} repository cellar
	[[ -L $1 ]] && __dotfiles_mise_trusted "$prefix/bin/brew" || return 1
	repository=${REPLY:h:h}
	[[ $repository == "$prefix"(|/Homebrew) ]] || return 1
	cellar=$prefix/Cellar
	[[ ! -d $repository/Cellar ]] || cellar=$repository/Cellar
	[[ -z ${mise_brew[cellar]-} || $cellar == "$mise_brew[cellar]" ]] &&
		__dotfiles_mise_trusted "$1" && [[ $REPLY == "$cellar"/mise/[^/]##/bin/mise ]]
}

# Evidence lives only in update-system. No account, config or process work
# before brew. A failed check must not become a PATH fallback after brew.
function __dotfiles_mise_before_brew()
{
	emulate -L zsh
	local REPLY mise_exe mise_source mise_note mise_warning old link hook
	[[ ${functions[mise]-}${functions[_mise_hook]-} == */Cellar/mise/* ]] || return 0
	mise_brew[invalid]=1
	__dotfiles_mise_resolve activation || return 0
	__dotfiles_mise_hook_path || return 0
	hook=$REPLY
	old=$mise_exe
	[[ $hook != */Cellar/mise/* ]] || old=$hook
	case $old in
		(/opt/homebrew/*) link=/opt/homebrew/bin/mise ;;
		(/usr/local/*) link=/usr/local/bin/mise ;;
		(*) return 0 ;;
	esac
	__dotfiles_mise_brew_link "$link" && [[ $old == "$REPLY" &&
		$hook == ("$old"|"$link") && $mise_exe == ("$old"|"$link") ]] || return 0
	mise_brew=(old "$old" link "$link" cellar "${old%%/mise/*}" wrapper "$functions[mise]" hook "$functions[_mise_hook]")
}

function __dotfiles_mise_brew_notice()
{
	emulate -L zsh
	local REPLY old=$mise_brew[old]
	if __dotfiles_mise_brew_link "$mise_brew[link]" && [[ $REPLY != "$old" &&
			( ${functions[mise]-} == *"$old"* || ${functions[_mise_hook]-} == *"$old"* ) ]]; then
		print -ru2 -- 'update-system: Homebrew replaced mise. Start a new Zsh session to activate the updated executable.'
	fi
}

function __dotfiles_mise_update_selection()
{
	(( ! $+aliases[mise] && ! $+galiases[mise] )) || return 1
	if [[ -n ${mise_brew[invalid]-} ]]; then
		return 1
	elif [[ -n ${mise_brew[old]-} ]]; then
		[[ ${functions[mise]-} == "$mise_brew[wrapper]" &&
		   ${functions[_mise_hook]-} == "$mise_brew[hook]" ]] || return 1
		__dotfiles_mise_brew_link "$mise_brew[link]" || return 1
		__dotfiles_mise_resolve replacement "$mise_brew[link]"
	elif (( $+functions[_mise_hook] )); then
		__dotfiles_mise_resolve activation
	else
		(( ! $+functions[mise] )) && __dotfiles_mise_resolve
	fi
}

# Ask the platform account database by effective UID. Neither USER nor a
# named directory (which the shell can redefine) establishes that binding.
function __dotfiles_mise_account()
{
	local REPLY record
	local -a fields homes ids
	if [[ $_SYSENV_OS == macos ]]; then
		__dotfiles_mise_trusted /usr/bin/dscacheutil || return 1
		record=$(exec -c /usr/bin/dscacheutil -q user -a uid "$EUID") || return $?
		fields=("${(@f)record}")
		homes=("${(@M)fields:#dir: *}")
		ids=("${(@M)fields:#uid: *}")
		[[ $#homes == 1 && $#ids == 1 && $ids[1] == "uid: $EUID" ]] || return 1
		account_home=${homes[1]#dir: }
	else
		__dotfiles_mise_trusted /usr/bin/getent || return 1
		record=$(exec -c /usr/bin/getent passwd "$EUID") || return $?
		[[ $record != *$'\n'* ]] || return 1
		fields=("${(@s.:.)record}")
		[[ $#fields == 7 && $fields[3] == "$EUID" ]] || return 1
		account_home=$fields[6]
	fi
	[[ $account_home == /* && $account_home != *[:[:cntrl:]]* &&
	   $account_home == "$HOME" && -d $account_home && -x $account_home ]]
}

# Inspect only these exports, before adding any probe settings. Never
# forward even an accepted value. Mise derives defaults from account_home.
function __dotfiles_mise_admit()
{
	local key value cache=$account_home/.cache data=$account_home/.local/share/mise
	[[ $_SYSENV_OS != macos ]] || cache=$account_home/Library/Caches
	local -A standard=(
		XDG_CONFIG_HOME "$account_home/.config" XDG_DATA_HOME "$account_home/.local/share"
		XDG_STATE_HOME "$account_home/.local/state" XDG_CACHE_HOME "$cache"
		MISE_CONFIG_DIR "$account_home/.config/mise" MISE_DATA_DIR "$data"
		MISE_STATE_DIR "$account_home/.local/state/mise" MISE_CACHE_DIR "$cache/mise"
		MISE_INSTALLS_DIR "$data/installs" MISE_INSTALL_STORE_DIR "$data/installs"
		MISE_DOWNLOADS_DIR "$data/downloads" MISE_PLUGINS_DIR "$data/plugins"
		MISE_GLOBAL_CONFIG_ROOT "$account_home" MISE_TILDE_HOME "$account_home"
		MISE_SYSTEM_CONFIG_DIR /etc/mise MISE_SYSTEM_DIR /etc/mise
		MISE_SYSTEM_DATA_DIR /usr/local/share/mise
		CARGO_HOME "$account_home/.cargo" RUSTUP_HOME "$account_home/.rustup"
	)
	for key in ${(k)standard} \
			MISE_GLOBAL_CONFIG_FILE MISE_CONFIG_FILE MISE_SYSTEM_CONFIG_FILE \
			MISE_ENV MISE_PROFILE MISE_ENVIRONMENT MISE_AUTO_ENV MISE_ENV_CONF_D \
			MISE_IGNORED_CONFIG_PATHS MISE_USE_TOML MISE_NO_CONFIG MISE_OFFLINE MISE_NO_HOOKS \
			MISE_ENABLE_TOOLS MISE_DISABLE_TOOLS MISE_ENABLE_BACKENDS MISE_DISABLE_BACKENDS \
			MISE_SAFE MISE_NO_ENV MISE_PARANOID \
			MISE_SHIMS_DIR MISE_SYSTEM_SHIMS_DIR MISE_SYSTEM_INSTALLS_DIR MISE_SHARED_INSTALL_DIRS \
			MISE_SYSTEM_PLUGINS_DIRS MISE_INSTALL_LAYOUT MISE_TMP_DIR MISE_UPGRADE_AUTO_PRUNE \
			MISE_UPGRADE_PRUNE_AFTER MISE_PRUNE_EXCLUDE MISE_PRUNE_FORGET_UNUSED_AFTER \
			MISE_CARGO_HOME MISE_RUSTUP_HOME MISE_MINIMUM_RELEASE_AGE MISE_MINIMUM_RELEASE_AGE_EXCLUDES \
			MISE_INSTALL_BEFORE; do
		[[ ${(tP)key} == *-export* ]] || continue
		value=${(P)key}
		if (( ${+standard[$key]} )); then
			[[ -z $value || $value == "$standard[$key]"(|/) ]] && continue
		else
			case $key in
				(MISE_GLOBAL_CONFIG_FILE|MISE_CONFIG_FILE|MISE_SYSTEM_CONFIG_FILE|MISE_TMP_DIR)
					[[ -z $value ]] && continue ;;
				(MISE_AUTO_ENV|MISE_ENV_CONF_D)
					[[ ${(L)value} != (1|true|yes|y|on|0|false|no|n|off) ]] && continue ;;
				(MISE_USE_TOML)
					[[ ${(L)value} != (0|false|no|n|off) ]] && continue ;;
				(MISE_NO_CONFIG|MISE_OFFLINE|MISE_NO_HOOKS|MISE_SAFE|MISE_NO_ENV)
					[[ ${(L)value} != (1|true|yes|y|on) ]] && continue ;;
				(MISE_PARANOID)
					[[ ${(L)value} == (0|false|no|n|off) ]] && continue ;;
			esac
		fi
		print -ru2 -- "update-mise: $key conflicts with the standard global environment."
		print -ru2 -- 'Retry in a standard session or manage the custom environment directly with mise.'
		return 1
	done
}

function __dotfiles_mise_root()
{
	local file
	local -i ERRNO
	zmodload zsh/system || return 1
	for file in /.miserc.toml /.miserc.local.toml; do
		# -L uses lstat, including for dangling links. Require ENOENT.
		ERRNO=0
		if [[ -L $file ]] || [[ $errnos[$ERRNO] != ENOENT ]]; then
			print -ru2 -- "update-mise: cannot confirm absence of $file. Check the root profile or use mise directly."
			return 1
		fi
	done
}

# Build the standard PATH in the existing order. Do not let a colon in
# a pathname introduce another entry or include a linked shim directory.
function __dotfiles_mise_update_path()
{
	local directory REPLY
	local -a reply
	__dotfiles_path_order || return 1
	for directory in "${reply[@]}"; do
		[[ $directory == /* && $directory != *:* ]] || continue
		__dotfiles_mise_trusted "$directory" directory || continue
		[[ $REPLY != */shims && ! $REPLY -ef $account_home/.local/share/mise/shims &&
		   ! $REPLY -ef /usr/local/share/mise/shims ]] || continue
		standard_path+=("$directory")
	done
	(( $#standard_path ))
}

# Recheck the launch name and Linux current_exe(), and the first mise
# that would be used for shims. With no hit mise uses its own executable.
function __dotfiles_mise_target()
{
	local directory candidate mise_file
	[[ ${mise_exe:t} == mise(|-*|.*) ]] || return 1
	if [[ -n ${DOTFILES_MISE_BIN-} ]]; then
		__dotfiles_mise_trusted "$DOTFILES_MISE_BIN" && [[ $REPLY -ef $mise_exe ]] || return 1
	fi
	if [[ $_SYSENV_OS == macos && $mise_exe == (/opt/homebrew|/usr/local)/bin/mise ]]; then
		__dotfiles_mise_brew_link "$mise_exe" || return 1
	fi
	for directory in "${standard_path[@]}"; do
		__dotfiles_mise_trusted "$directory" directory || return 1
		candidate=$directory/mise
		[[ -f $candidate && -x $candidate ]] || continue
		__dotfiles_mise_trusted "$candidate" && [[ $candidate -ef $mise_exe ]] || return 1
		break
	done
	__dotfiles_mise_trusted /usr/bin/env && __dotfiles_mise_identity "$mise_exe" resolve &&
		[[ ${mise_file:t} == mise(|-*|.*) ]]
}

function __dotfiles_mise_upgrade()
(
	emulate -L zsh
	local REPLY mise_exe mise_source mise_note mise_warning account_home identity version
	local -a base
	local -aU standard_path=()
	local -i rc=0
	if (( ${+__MISE_TOOL_UPDATE} )); then
		print -ru2 -- 'update-mise: nested update refused. Retry outside the running mise update.'
		return 1
	fi
	if ! __dotfiles_mise_update_selection; then
		print -ru2 -- 'update-mise: cannot verify the launcher. Check activation, Homebrew links, DOTFILES_MISE_BIN and PATH.'
		return 1
	fi
	__dotfiles_mise_account || rc=$?
	(( rc < 128 )) || return "$rc"
	if (( rc )); then
		print -ru2 -- 'update-mise: cannot verify HOME for the effective account. Check the account database and start a standard session.'
		return 1
	fi
	__dotfiles_mise_admit || return 1
	builtin cd -q / || return 1
	__dotfiles_mise_root || return 1
	if ! __dotfiles_mise_update_path ||
			[[ $mise_source == PATH && ${standard_path[(Ie)${mise_exe:h}]} == 0 ]] ||
			! __dotfiles_mise_target; then
		print -ru2 -- 'update-mise: cannot verify env, mise or the shim target. Check executable names, permissions and standard PATH order.'
		return 1
	fi
	identity=$REPLY
	base=("HOME=$account_home" "PATH=${(j.:.)standard_path}"
		MISE_SELF_UPDATE_AUTO=false MISE_SYSTEM_DEPS=warn MISE_SYSTEM_PACKAGES_SUDO=false)
	version=$(exec -c /usr/bin/env "${base[@]}" MISE_OFFLINE=true MISE_AUTO_INSTALL=false MISE_YES=false \
		"$mise_exe" --version </dev/null) || rc=$?
	(( rc < 128 )) || return "$rc"
	version=${version%%[[:space:]]*}
	autoload -Uz is-at-least
	if (( rc )) || [[ $version != <->.<->.<-> ]] || ! is-at-least 2026.12.14 "$version"; then
		print -ru2 -- 'update-mise: global upgrade requires mise 2026.12.14 or later. Update it with its original installation method.'
		return 1
	fi
	if ! __dotfiles_mise_root || ! __dotfiles_mise_target || [[ $REPLY != "$identity" ]]; then
		print -ru2 -- 'update-mise: the global target changed during verification. Check the installation and retry.'
		return 1
	fi
	exec -c /usr/bin/env "${base[@]}" "$mise_exe" upgrade --global "$@"
)

# The subshell keeps MISE_CD and the safeguards local without changing CWD,
# chpwd hooks or the state published by __dotfiles_mise_select.
function __dotfiles_mise_prune()
(
	emulate -L zsh
	local REPLY mise_exe mise_source mise_note mise_warning mise_file identity version
	local -i probe_status=0
	local -a activation=()
	if (( $+functions[_mise_hook] )); then
		activation=(activation)
	elif (( $+functions[mise] )) && [[ -z ${DOTFILES_MISE_BIN-} ]]; then
		print -ru2 -- 'clean-mise: cannot identify the mise function. Set DOTFILES_MISE_BIN or activate mise in a new Zsh session.'
		return 1
	fi
	if ! __dotfiles_mise_resolve "${activation[@]}"; then
		print -ru2 -- "clean-mise: $mise_note. Check the mise activation, DOTFILES_MISE_BIN and PATH."
		return 1
	fi
	if [[ -n ${__MISE_BIN-} ]] &&
			{ ! __dotfiles_mise_trusted "$__MISE_BIN" || [[ ! $REPLY -ef $mise_exe ]]; }; then
		print -ru2 -- 'clean-mise: the inherited mise executable differs from the verified selection. Start a new Zsh session.'
		return 1
	fi
	if ! unset MISE_CD; then
		print -ru2 -- 'clean-mise: unable to clear MISE_CD. Unset it in a new Zsh session and retry.'
		return 1
	fi
	local -x MISE_SELF_UPDATE_AUTO=false MISE_SYSTEM_DEPS=warn MISE_SYSTEM_PACKAGES_SUDO=false || return 1
	if ! __dotfiles_mise_identity "$mise_exe" resolve; then
		print -ru2 -- 'clean-mise: could not verify the mise executable. Check its path and try again.'
		return 1
	fi
	identity=$REPLY
	version=$(MISE_OFFLINE=true MISE_AUTO_INSTALL=false MISE_YES=false ARGV0=$mise_exe \
		command "$mise_file" --version </dev/null) || probe_status=$?
	(( probe_status < 128 )) || return "$probe_status"
	version=${version%%[[:space:]]*}
	autoload -Uz is-at-least
	if (( probe_status )) || [[ $version != <->.<->.<-> ]] || ! is-at-least 2026.12.14 "$version"; then
		print -ru2 -- 'clean-mise: requires mise 2026.12.14 or later. Update it using its original installation method and start a new Zsh session.'
		return 1
	fi
	if ! __dotfiles_mise_identity "$mise_exe" resolve || [[ $REPLY != "$identity" ]]; then
		print -ru2 -- 'clean-mise: the mise executable changed during verification. Retry with the current executable.'
		return 1
	fi
	if (( ! $# )); then
		print -ru2 -- 'clean-mise: mise may process scheduled removals, including writable system installations, before confirming the user-tool prune. Dry-run does not preview them all. Cancelling prune leaves earlier removals in place.'
	fi
	ARGV0=$mise_exe command "$mise_file" prune --tools "$@"
)

# function: __dotfiles_mise_parser_file
# $1: parser path
# Succeed when $1 is a JSON parser that dotfiles may run, and set REPLY to the
# file to run. It must be a trusted executable in a standard user, Homebrew or
# system directory, and not mise, as a mise shim is. A file that is not owned
# by root must lie in the prefix of that directory, such as Homebrew's Cellar
# or ~/.local/share, never in a project or another tree.
function __dotfiles_mise_parser_file()
{
	emulate -L zsh
	local -a reply standard match
	# .zshenv provides the standard directories.
	(( $+functions[__dotfiles_path_order] )) || return 1
	__dotfiles_path_order
	standard=("${reply[@]}")
	[[ ${HOMEBREW_PREFIX-} != /* ]] || standard+=("$HOMEBREW_PREFIX/bin")
	(( ${standard[(Ie)${1:h}]} )) && __dotfiles_mise_trusted "$1" || return 1
	# mise runs as itself under these names.
	[[ ${REPLY:t} != mise(|-*) && ! $REPLY -ef $_dotfiles_mise[exe] ]] || return 1
	match=($REPLY(Nu0))
	(( $#match )) || [[ $REPLY == ${${1:h:h:A}%/}/* ]]
}

# function: __dotfiles_mise_parser
# Select a JSON parser once: the first jq, then the first python3, on PATH
# that __dotfiles_mise_parser_file accepts.
function __dotfiles_mise_parser()
{
	[[ $_dotfiles_mise[parser] == unknown ]] || return 0
	local REPLY name directory
	_dotfiles_mise[parser]=unavailable
	for name in jq python3; do
		for directory in "${path[@]}"; do
			if __dotfiles_mise_parser_file "$directory/$name"; then
				_dotfiles_mise[parser]=$directory/$name
				return 0
			fi
		done
	done
}

# function: __dotfiles_mise_inside
# $1: path, $2: real installation path
# Succeed when the path, with links resolved, stays inside the installation.
function __dotfiles_mise_inside()
{
	local real=${1:A}
	[[ $real == "$2" || $real == "$2"/* ]]
}

# function: __dotfiles_mise_shimmed
# $1: installation path
# Succeed when the commands of the installation's bin directory run through
# mise shims, which are links to mise that run the active version: at least
# one of them is found on PATH, and each one found is the selected mise. Set
# REPLY to the PATH rank of the first shim.
function __dotfiles_mise_shimmed()
{
	local file command
	local -i rank=0 index
	for file in "$1"/bin/*(N-*); do
		command=${commands[${file:t}]-}
		[[ -n $command ]] || continue
		[[ $command -ef $_dotfiles_mise[exe] ]] || return 1
		index=${path[(ie)${command:h}]}
		(( rank && rank <= index )) || rank=index
	done
	(( rank )) && REPLY=$rank
}

# function: __dotfiles_mise_discover
# Set _dotfiles_mise_installs from mise ls --current --installed --json, and
# the discovery state to valid, empty, partial, failed or unavailable. The
# JSON order is not the PATH order, so each installation is ranked by the
# first PATH entry inside it, which also covers nested bin directories, or
# else by the mise shims that run its commands. If the executable fails its
# trust check, pass the unverified reason through to refresh without setting
# a discovery result.
function __dotfiles_mise_discover()
{
	local REPLY json output record entry root real how
	local -i index rank invalid=0
	local -a fields resolved ranked
	_dotfiles_mise_installs=()
	[[ -z $_dotfiles_mise[exe] ]] || __dotfiles_mise_parser
	if [[ -z $_dotfiles_mise[exe] || $_dotfiles_mise[parser] != /* ]]; then
		_dotfiles_mise[discovery]=unavailable
		return 1
	fi
	if ! __dotfiles_mise_run "$_dotfiles_mise[exe]" ls --current --installed --json; then
		[[ -n $unverified ]] || _dotfiles_mise[discovery]=failed
		return 1
	fi
	json=$REPLY
	if ! __dotfiles_mise_parser_file "$_dotfiles_mise[parser]"; then
		_dotfiles_mise[discovery]=failed
		return 1
	fi
	if [[ ${_dotfiles_mise[parser]:t} == jq ]]; then
		output=$(command "$REPLY" -r "$_dotfiles_mise_jq" <<< "$json" 2>/dev/null)
	else
		output=$(command "$REPLY" -I -S -c "$_dotfiles_mise_python" <<< "$json" 2>/dev/null)
	fi || {
		_dotfiles_mise[discovery]=failed
		return 1
	}
	for entry in "${path[@]}"; do
		if [[ $entry == /* ]]; then resolved+=("${entry:A}"); else resolved+=(''); fi
	done
	for record in ${(f)output}; do
		fields=("${(@ps:\t:)record}")
		if (( $#fields != 3 )); then
			invalid=1
			continue
		fi
		# A system version is no installation. A missing, relative or
		# repeated path cannot identify one.
		[[ $fields[2] != system ]] || continue
		root=$fields[3]
		if [[ $root != /* || $root == *[:$'\n']* || ! -d $root ]]; then
			invalid=1
			continue
		fi
		(( ! ${ranked[(I)*$'\t'${(b)root}$'\t'*]} )) || continue
		real=${root:A} rank=999999 how=none
		for (( index = 1; index <= $#resolved; ++index )); do
			if [[ -n $resolved[index] && ( $resolved[index] == "$real" || $resolved[index] == "$real"/* ) ]]; then
				rank=index how=PATH
				break
			fi
		done
		if [[ $how == none ]] && __dotfiles_mise_shimmed "$root"; then
			rank=$REPLY how=shim
		fi
		ranked+=("${(l:6::0:)rank}"$'\t'"$fields[1]"$'\t'"$fields[2]"$'\t'"$root"$'\t'"$real"$'\t'"$how")
	done
	_dotfiles_mise_installs=("${(@o)ranked}")
	if (( invalid )); then
		_dotfiles_mise[discovery]=partial
	elif (( $#_dotfiles_mise_installs )); then
		_dotfiles_mise[discovery]=valid
	else
		_dotfiles_mise[discovery]=empty
	fi
}

# function: __dotfiles_mise_scan
# Collect the existing standard resource directories once for all features,
# from the installations that the shell runs, on PATH or through mise shims:
# each installation path, its usr prefix, and the parent of each active bin
# directory on PATH inside it. Nothing is searched recursively.
function __dotfiles_mise_scan()
{
	local record prefix directory kind entry
	local -a fields prefixes
	local -A seen
	_dotfiles_mise_man=() _dotfiles_mise_info=() _dotfiles_mise_sites=()
	for record in "${_dotfiles_mise_installs[@]}"; do
		fields=("${(@ps:\t:)record}")
		[[ $fields[6] != none ]] || continue
		prefixes=("$fields[4]" "$fields[4]/usr")
		for entry in "${path[@]}"; do
			[[ $entry == /*/bin && ${entry:A} != "$fields[5]" ]] &&
				__dotfiles_mise_inside "$entry" "$fields[5]" && prefixes+=("${entry:h}")
		done
		for prefix in "${prefixes[@]}"; do
			for kind directory in man share/man man man info share/info info info \
					site share/zsh/site-functions site share/zsh/vendor-completions site completions; do
				directory=$prefix/$directory
				[[ -d $directory && $directory != *[:$'\n']* && -z ${seen[${directory:A}]-} ]] &&
					__dotfiles_mise_inside "$directory" "$fields[5]" || continue
				seen[${directory:A}]=1
				case $kind in
					(man) _dotfiles_mise_man+=("$directory") ;;
					(info) _dotfiles_mise_info+=("$directory") ;;
					# Commands that run through shims get no package completion.
					(site) [[ $fields[6] != PATH ]] || _dotfiles_mise_sites+=("$directory"$'\t'"$fields[5]") ;;
				esac
			done
		done
	done
}

# function: __dotfiles_mise_event
# $1: message
# Record an ownership event once for show-mise-status.
function __dotfiles_mise_event()
{
	(( ${_dotfiles_mise_events[(Ie)$1]} )) || _dotfiles_mise_events+=("$1")
}

# function: __dotfiles_mise_path_restore
# $1: MANPATH or INFOPATH
# Remove the entries that dotfiles added. The exported __DOTFILES_MISE_<NAME>
# records whether the variable was set before, its exact value afterwards,
# and the added entries, one per line, so a child shell inherits it. The
# entries are removed only while the variable still has that exact value.
# Otherwise the variable stays unchanged and dotfiles gives up ownership.
function __dotfiles_mise_path_restore()
{
	emulate -L zsh
	setopt extended_glob
	local name=$1 owner=__DOTFILES_MISE_$1 suffix='(share/man|man)' entry
	local -i index
	local -a record parts added
	(( ${+parameters[$owner]} )) || return 0
	record=("${(@f)${(P)owner}}")
	unset "$owner"
	[[ $name == MANPATH ]] || suffix='(share/info|info)'
	added=("${(@)record[3,-1]}")
	if [[ ${record[1]-} != [01] ]] || (( ! $#added || ${#${(@)added:#/*/${~suffix}}} )) ||
			[[ -n ${(M)added:#*:*} ]]; then
		__dotfiles_mise_event "ignored an invalid $owner record"
		return 0
	fi
	if (( ! ${+parameters[$name]} )) || [[ ${(P)name} != "$record[2]" ]]; then
		__dotfiles_mise_event "$name changed after dotfiles added entries, so they were kept"
		return 0
	fi
	parts=("${(@s.:.)${(P)name}}")
	for entry in "${added[@]}"; do
		index=${parts[(ie)$entry]}
		(( index > $#parts )) || parts[index]=()
	done
	if [[ $record[1] == 0 ]] && (( $#parts == 1 )) && [[ -z $parts[1] ]]; then
		unset "$name"
	else
		export "$name=${(j.:.)parts}"
	fi
}

# function: __dotfiles_mise_path_add
# $1: MANPATH or INFOPATH, $2...: directories in precedence order
# Add the directories that are not present yet, after all explicit entries
# and before a trailing empty element, which stands for the default search.
# Other empty elements, the order of existing entries and the absence of a
# default search stay as they are. An unset variable becomes the directories
# followed by an empty element, which keeps the default search.
function __dotfiles_mise_path_add()
{
	emulate -L zsh
	local name=$1 value entry
	local -i set=${+parameters[$1]}
	local -a parts added
	shift
	value=${(P)name}
	[[ $value != *$'\n'* ]] || return 0
	if (( set )); then parts=("${(@s.:.)value}"); else parts=(''); fi
	for entry; do
		(( ${parts[(Ie)$entry]} || ${added[(Ie)$entry]} )) || added+=("$entry")
	done
	(( $#added )) || return 0
	if [[ -z $parts[-1] ]]; then
		parts[-1,-2]=("${added[@]}")
	else
		parts+=("${added[@]}")
	fi
	value=${(j.:.)parts}
	export "$name=$value"
	export "__DOTFILES_MISE_$name=$set"$'\n'"$value"$'\n'"${(pj:\n:)added}"
}

# function: __dotfiles_mise_owned_paths
# $1: MANPATH or INFOPATH
# Set reply to the entries that dotfiles currently owns.
function __dotfiles_mise_owned_paths()
{
	local owner=__DOTFILES_MISE_$1
	reply=()
	(( ! ${+parameters[$owner]} )) || reply=("${(@)${(@f)${(P)owner}}[3,-1]}")
}

# function: __dotfiles_mise_apply_paths
# Add the manual and Info directories of the last refresh, unless turned off.
function __dotfiles_mise_apply_paths()
{
	(( ! $#_dotfiles_mise_man )) || __dotfiles_mise_off DOTFILES_MISE_MANPATH ||
		__dotfiles_mise_path_add MANPATH "${_dotfiles_mise_man[@]}"
	(( ! $#_dotfiles_mise_info )) || __dotfiles_mise_off DOTFILES_MISE_INFOPATH ||
		__dotfiles_mise_path_add INFOPATH "${_dotfiles_mise_info[@]}"
}

# function: __dotfiles_mise_audit
# $1: real directory
# Apply the compaudit checks of compinit to the directory, its parent and its
# files. The subshell keeps compaudit's helper definitions out of this shell.
function __dotfiles_mise_audit()
{
	( autoload -Uz compaudit && compaudit "$1" ) >/dev/null 2>&1
}

# function: __dotfiles_mise_release
# $1: command, $2: completion function, $3: 1 while this shell owns the
# function, $4: 1 while it owns the command's mapping
# Function and mapping ownership are checked independently. Remove the owned
# mapping while it still uses the function and the function is the owned one
# or gone, so a mapping to a function that someone else defined stays. Unload
# the owned function unless another mapping uses it. This also works without
# compdef: compdef -d for a command only unsets its _comps entry. Without
# _comps nothing can be checked, so nothing is unloaded.
function __dotfiles_mise_release()
{
	if (( $4 )) && [[ ${_comps[$1]-} == "$2" ]] && (( $3 || ! $+functions[$2] )); then
		if (( $+functions[compdef] )); then compdef -d "$1"; else unset "_comps[$1]"; fi
	fi
	(( ! $3 || ! $+_comps || ${#${(k)_comps[(R)${(b)2}]}} )) || unfunction "$2" 2>/dev/null
}

# function: __dotfiles_mise_missing_completion
# $1: mapped function, if any
# Succeed for a mapping whose function is neither defined nor autoloaded.
function __dotfiles_mise_missing_completion()
{
	[[ -n $1 ]] && (( ! $+functions[$1] ))
}

# function: __dotfiles_mise_owned
# $1: command
# Succeed while a package completion's mapping and function are still the
# ones made here.
function __dotfiles_mise_owned()
{
	local -a fields=("${(@ps:\t:)_dotfiles_mise_comps[$1]}")
	[[ ${_comps[$1]-} == "$fields[1]" && ${functions_source[$fields[1]]-} == "$fields[2]" ]]
}

# function: __dotfiles_mise_unregister
# $1: command
# Release what this shell still owns of a package completion: the function
# while it still comes from the recorded file, and the mapping that it made.
# Then forget it.
function __dotfiles_mise_unregister()
{
	local -a fields=("${(@ps:\t:)_dotfiles_mise_comps[$1]}")
	local -i owned=0
	[[ ${functions_source[$fields[1]]-} != "$fields[2]" ]] || owned=1
	__dotfiles_mise_release "$1" "$fields[1]" $owned 1
	unset "_dotfiles_mise_comps[$1]"
}

# function: __dotfiles_mise_static
# Add the ordinary standalone completion files of the active installations to
# the caller's want array, first installation first. A file must be a readable
# regular file in an audited directory, inside its installation and not
# writable by everyone, whose first line is #compdef with plain command names.
# Each command must run an executable of the same installation. Existing
# mappings are handled after stale owned completions have been released. A
# directory with #autoload helpers is skipped. Skipped directories and files
# with a completion name are limitations; other names, empty files and
# commands that run elsewhere are not.
# A directory that lists no file with a completion name offers nothing, so it
# is neither audited nor a limitation, but one that cannot be listed is.
function __dotfiles_mise_static()
{
	local record directory real file line command
	local -i helpers valid
	local -a fields names files match candidates
	for record in "${_dotfiles_mise_sites[@]}"; do
		fields=("${(@ps:\t:)record}")
		directory=$fields[1] real=$fields[2]
		if [[ ! -r $directory || ! -x $directory ]]; then
			__dotfiles_mise_limit "unreadable completion directory $directory"
			continue
		fi
		# Only the names are read before the audit.
		candidates=("$directory"/_*(N-.))
		candidates=("${(@M)candidates:#*/_[A-Za-z0-9_][A-Za-z0-9_.+-]#}")
		(( $#candidates )) || continue
		if ! __dotfiles_mise_audit "${directory:A}"; then
			__dotfiles_mise_limit "insecure completion directory $directory"
			continue
		fi
		helpers=0 files=()
		for file in "${candidates[@]}"; do
			match=($file(N-.f:o+w:))
			if (( $#match )) || [[ ! -r $file ]] || ! __dotfiles_mise_inside "$file" "$real"; then
				__dotfiles_mise_limit "insecure, unreadable or outside completion file $file"
				continue
			fi
			line=''
			IFS= read -r line < "$file" || [[ -n $line ]] || continue
			if [[ $line == '#autoload'(|[[:space:]]*) ]]; then
				helpers=1
			elif [[ $line == '#compdef'[[:space:]]* ]]; then
				names=(${=line#\#compdef})
				valid=$(( $#names > 0 ))
				# Options declare patterns, key bindings or services.
				for command in "${names[@]}"; do
					[[ $command == [A-Za-z0-9_][A-Za-z0-9_.+-]# ]] || valid=0
				done
				if (( valid )); then
					files+=("$file")
				else
					__dotfiles_mise_limit "unsupported completion declaration in $file"
				fi
			fi
		done
		if (( helpers && $#files )); then
			__dotfiles_mise_limit "$directory, which needs completion helpers"
			continue
		fi
		for file in "${files[@]}"; do
			IFS= read -r line < "$file"
			for command in ${=line#\#compdef}; do
				# Keep the first applicable candidate for each command.
				(( ! ${+want[$command]} )) || continue
				[[ -n ${commands[$command]-} ]] && __dotfiles_mise_inside "$commands[$command]" "$real" || continue
				want[$command]=${file:t}$'\t'$file
			done
		done
	done
}

# function: __dotfiles_mise_self
# $1: on, off, or force to register again
# Complete mise unless another completion or _mise function exists. The _mise
# function generates the completion on first use. This shell owns _mise while
# it still has the recorded text, and the mise mapping while self_map says it
# registered it. The completion and a failed generation belong to the
# identity of the executable file, which the caller's identity holds: after
# the selection changed to another file, or the file changed, on registers
# _mise again like force, while another link to the same unchanged file
# changes nothing. Otherwise a failed generation is not retried until force,
# and an owned _mise that lost its mapping, as after you removed a mapping of
# yours, is mapped again without generating anything.
function __dotfiles_mise_self()
{
	local mode=$1
	local -i owned=0
	[[ -n $_dotfiles_mise[self] && ${functions[_mise]-} == "$_dotfiles_mise[self]" ]] && owned=1
	# A mise mapping that someone else changed is theirs.
	[[ ${_comps[mise]-} == _mise ]] || _dotfiles_mise[self_map]=0
	[[ $mode != on || $identity == "$_dotfiles_mise[self_id]" ]] || mode=force
	if [[ $mode == on ]]; then
		if (( owned && ! _dotfiles_mise[self_failed] && $+functions[compdef] && $+_comps )) &&
				[[ -z ${_comps[mise]-} ]]; then
			if compdef _mise mise && [[ ${_comps[mise]-} == _mise ]]; then
				_dotfiles_mise[self_map]=1
			else
				__dotfiles_mise_limit 'the completion for mise, because compdef failed'
			fi
		fi
		(( ! owned && ! _dotfiles_mise[self_failed] )) || return 0
	else
		__dotfiles_mise_release mise _mise $owned $_dotfiles_mise[self_map]
		_dotfiles_mise[self_map]=0 _dotfiles_mise[self_failed]=0
	fi
	_dotfiles_mise[self]='' _dotfiles_mise[self_id]=''
	[[ $mode == off ]] || _dotfiles_mise[self_id]=$identity
	[[ $mode != off && -z ${_comps[mise]-} ]] || return 0
	# Without compdef nothing new is registered; the caller reports it. An
	# owned _mise that another mapping still uses stays this shell's, with no
	# file identity, so that a reconciliation with compdef replaces it.
	if (( ! ( $+functions[compdef] && $+_comps ) )); then
		(( ! owned || ! $+functions[_mise] )) || _dotfiles_mise[self]=$functions[_mise] _dotfiles_mise[self_id]=''
		return 0
	fi
	# Another _mise stays; an owned one that another mapping uses is replaced.
	(( ! $+functions[_mise] || owned )) || return 0
	functions[_mise]='__dotfiles_mise_complete "$@"'
	if compdef _mise mise && [[ ${_comps[mise]-} == _mise ]]; then
		_dotfiles_mise[self]=$functions[_mise] _dotfiles_mise[self_map]=1
	else
		# The registration failed: keep no bootstrap that nothing uses.
		(( ${#${(k)_comps[(R)_mise]}} )) || unfunction _mise
		__dotfiles_mise_limit 'the completion for mise, because compdef failed'
	fi
}

# function: __dotfiles_mise_complete
# The first run of _mise. Run mise completion zsh, and only after it succeeds
# with a #compdef mise script that parses, replace _mise with the script and
# run it, as Zsh runs an autoloaded file. Aliases are off while the script is
# parsed, for the check and for the real definition alike, and the caller's
# aliases and options stay. The script must replace _mise with the real
# completion function; a script that leaves the loaded text, the bootstrap or
# no _mise behind failed, whatever it returned, while a completion that finds
# no candidates or returns nonzero did not. The result belongs to the
# identity of the trusted file that runs now, which can differ from the one at
# registration, and nothing runs while completions are off or no executable is
# verified. A failed executable check restricts the shell immediately. A
# failed generation releases the mapping that this shell made,
# keeps a _mise that another mapping uses, and stops further attempts until
# refresh-mise --force or another or a changed executable file.
function __dotfiles_mise_complete()
{
	local script identity='' bootstrap=${functions[_mise]-} loaded unverified=''
	local -i ret=0 owned=0
	# Nothing is generated while the feature is off or no executable is
	# verified, also for another command that still uses this function.
	! __dotfiles_mise_off DOTFILES_MISE_COMPLETIONS && [[ -n $_dotfiles_mise[exe] ]] || return 1
	(( ! _dotfiles_mise[self_failed] )) || return 1
	# The script runs later in the caller's scope, without this REPLY.
	if ! () { local REPLY; __dotfiles_mise_identity "$_dotfiles_mise[exe]" && identity=$REPLY; }; then
		__dotfiles_mise_unverified completion
		return 1
	fi
	# Until the script succeeds, count it as failed, so that a script that
	# runs the bootstrap again does not generate again.
	_dotfiles_mise[self_failed]=1
	() {
		local REPLY
		__dotfiles_mise_run "$_dotfiles_mise[exe]" completion zsh || return 1
		script=$REPLY
	} || ret=1
	if [[ -n $unverified ]]; then
		__dotfiles_mise_unverified completion "$unverified"
		return 1
	fi
	if (( ! ret )) && [[ ${script%%$'\n'*} == '#compdef mise' ]] && () {
			# Check that the script parses without running it, then define _mise
			# from it under the same options. A failed parse defines nothing.
			setopt local_options no_aliases
			unfunction __dotfiles_mise_parsed 2>/dev/null
			functions[__dotfiles_mise_parsed]=$script
			(( $+functions[__dotfiles_mise_parsed] )) || return 1
			unfunction __dotfiles_mise_parsed
			functions[_mise]=$script
		} 2>/dev/null; then
		loaded=${functions[_mise]-}
		_dotfiles_mise[self]=$loaded _dotfiles_mise[self_id]=$identity
		_mise "$@"
		ret=$?
		# The script defined the real _mise, which this shell now owns.
		if [[ -n ${functions[_mise]-} && $functions[_mise] != "$loaded" && $functions[_mise] != "$bootstrap" ]]; then
			_dotfiles_mise[self]=$functions[_mise] _dotfiles_mise[self_failed]=0
			return ret
		fi
	fi
	_dotfiles_mise[self_failed]=1 _dotfiles_mise[self_id]=$identity
	# A remaining bootstrap or loaded script is still this shell's.
	if [[ -n ${functions[_mise]-} &&
			( $functions[_mise] == "$_dotfiles_mise[self]" || $functions[_mise] == "$bootstrap" ) ]]; then
		owned=1 _dotfiles_mise[self]=$functions[_mise]
	fi
	[[ ${_comps[mise]-} == _mise ]] || _dotfiles_mise[self_map]=0
	__dotfiles_mise_release mise _mise $owned $_dotfiles_mise[self_map]
	_dotfiles_mise[self_map]=0
	return 1
}

# function: __dotfiles_mise_self_state
# Set REPLY to the completion for mise that applies now. The current mapping
# comes first: invalid (FUNCTION) when mise uses a function that this shell
# neither defines nor autoloads, existing (FUNCTION) when it uses another
# function or a _mise that this shell does not own, failed after a failed
# generation, dotfiles for
# the owned _mise, and none otherwise. While completions are wanted and
# nothing maps mise, it is unmapped for an owned _mise that lost its mapping,
# which the next reconciliation maps again, and blocked when a _mise that this
# shell does not own exists. A recorded failure therefore limits nothing while
# another completion serves mise, and it stays recorded.
function __dotfiles_mise_self_state()
{
	local mapped=${_comps[mise]-}
	local -i owned=0
	[[ -n $_dotfiles_mise[self] && ${functions[_mise]-} == "$_dotfiles_mise[self]" ]] && owned=1
	if __dotfiles_mise_missing_completion "$mapped"; then
		REPLY="invalid ($mapped)"
	elif [[ -n $mapped ]] && { [[ $mapped != _mise ]] || (( ! owned )); }; then
		REPLY="existing ($mapped)"
	elif (( _dotfiles_mise[self_failed] )); then
		REPLY=failed
	elif [[ -n $mapped ]]; then
		REPLY=dotfiles
	elif [[ -z $_dotfiles_mise[exe] ]] || __dotfiles_mise_off DOTFILES_MISE_COMPLETIONS; then
		REPLY=none
	elif (( owned )); then
		REPLY=unmapped
	elif (( $+functions[_mise] )); then
		REPLY=blocked
	else
		REPLY=none
	fi
}

# function: __dotfiles_mise_natives_known
# A usable boundary makes an update possible. Native application evidence
# also matters before we register ahead of potential native completions.
function __dotfiles_mise_natives_known()
{
	[[ $_dotfiles_mise[natives] == ready ]]
}

# function: __dotfiles_mise_completions
# $1: 1 to register owned completions again
# Reconcile the completion for mise, which needs no discovery, and the package
# completions of the last verified discovery. Registering needs compdef, but
# what this shell owns and no longer wants is released also without it.
# Without compdef, force is a normal reconciliation: what can be registered
# again is not released first, while stale completions still go.
function __dotfiles_mise_completions()
{
	local command mapped
	local -a fields
	local -A want
	local -i requested=0 registrable=$(( $+functions[compdef] && $+_comps ))
	local -i force=$(( $1 && registrable ))
	# __dotfiles_mise_reasons reports a missing compdef while completions are on.
	__dotfiles_mise_off DOTFILES_MISE_COMPLETIONS || [[ -z $_dotfiles_mise[exe] ]] || requested=1
	if (( ! requested )); then
		__dotfiles_mise_self off
	elif (( force )); then
		__dotfiles_mise_self force
	else
		__dotfiles_mise_self on
	fi
	# Ownership checks need functions_source, which Zsh 5.4 introduced.
	if (( requested && $+_comps )) && __dotfiles_mise_natives_known &&
			zmodload zsh/parameter 2>/dev/null && (( ${+functions_source} )); then
		__dotfiles_mise_static
	fi
	for command in ${(k)_dotfiles_mise_comps}; do
		if (( ! force )) && [[ ${want[$command]-} == "$_dotfiles_mise_comps[$command]" ]] &&
				__dotfiles_mise_owned "$command"; then
			unset "want[$command]"
		else
			__dotfiles_mise_unregister "$command"
		fi
	done
	for command in ${(ok)want}; do
		mapped=${_comps[$command]-}
		if [[ -n $mapped ]]; then
			if __dotfiles_mise_missing_completion "$mapped"; then
				__dotfiles_mise_limit "$command is mapped to $mapped, which is not defined, so its package completion was skipped"
			fi
			continue
		fi
		(( registrable )) || continue
		fields=("${(@ps:\t:)want[$command]}")
		# Leave a function of the same name from elsewhere alone.
		if (( $+functions[$fields[1]] )) && [[ ${functions_source[$fields[1]]-} != "$fields[2]" ]]; then
			__dotfiles_mise_limit "the $command completion, because $fields[1] already exists"
			continue
		fi
		if (( ! $+functions[$fields[1]] )) && ! autoload -Uz -- "$fields[2]"; then
			__dotfiles_mise_limit "the $command completion, because $fields[2] could not be autoloaded"
			continue
		fi
		if compdef "$fields[1]" "$command" && [[ ${_comps[$command]-} == "$fields[1]" ]]; then
			_dotfiles_mise_comps[$command]=$want[$command]
		else
			__dotfiles_mise_limit "the $command completion, because compdef failed"
			# Unload the function loaded here unless a mapping uses it.
			(( ${#${(k)_comps[(R)${(b)fields[1]}]}} )) ||
				[[ ${functions_source[$fields[1]]-} != "$fields[2]" ]] || unfunction "$fields[1]"
		fi
	done
}

# function: __dotfiles_mise_signature
# $1: base to leave out the directory of a failed discovery
# Set REPLY to the state that selects the resources: PATH, MISE_ENV and the
# settings. Shims select versions by directory, so the directory counts too
# while an installation runs through mise shims, and while mise's own or
# system shims directory, as mise derives them, is on PATH, also next to
# installations that run from PATH, since a shim can start a tool in any
# directory. It counts after a failed discovery as well, so that the next
# directory change tries again. Comparing it starts no process.
function __dotfiles_mise_signature()
{
	local -a shims=(
		"${MISE_SHIMS_DIR:-${MISE_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mise}/shims}"
		"${MISE_SYSTEM_DATA_DIR:-/usr/local/share/mise}/shims"
	)
	REPLY=$PATH$'\0'${+MISE_ENV}:${MISE_ENV-}
	REPLY+=$'\0'${+DOTFILES_MISE_MANPATH}:${DOTFILES_MISE_MANPATH-}
	REPLY+=$'\0'${+DOTFILES_MISE_INFOPATH}:${DOTFILES_MISE_INFOPATH-}
	REPLY+=$'\0'${+DOTFILES_MISE_COMPLETIONS}:${DOTFILES_MISE_COMPLETIONS-}
	if (( ${#${(@M)_dotfiles_mise_installs:#*$'\t'shim}} || ${#${(@)path:*shims}} )) ||
			[[ ${1-} != base && $_dotfiles_mise[discovery] == failed ]]; then
		REPLY+=$'\0'$PWD
	fi
}

# function: __dotfiles_mise_reasons
# Set reply to the limitations in this shell. Settings turned off, tools
# without resources, the precedence of existing completions and commands that
# run through shims are no limitation. An unverified executable always is.
# The hook boundary and the parser matter only while a feature is on, and
# completion limits only while completions are on.
function __dotfiles_mise_reasons()
{
	local REPLY record event callback
	local -a fields undefined
	reply=()
	[[ -n $_dotfiles_mise[exe] ]] || reply+=("$_dotfiles_mise[note]")
	if ! __dotfiles_mise_all_off; then
		case $boundary in
			(partial) reply+=('only one mise event can reliably update the resources') ;;
			(unavailable) reply+=('no verified mise hook was found, so only startup and refresh-mise update the resources') ;;
		esac
		if [[ $boundary == (partial|unavailable) ]]; then
			for event in precmd chpwd; do
				[[ -z ${_dotfiles_mise_layout[${event}_detail]} ]] ||
					reply+=("$event: ${_dotfiles_mise_layout[${event}_detail]}")
			done
			for callback in __dotfiles_mise_before __dotfiles_mise_after; do
				(( ${+functions[$callback]} )) || undefined+=("$callback")
			done
			(( ! $#undefined )) ||
				reply+=("undefined dotfiles hook functions: ${(j: :)undefined}. Start a new Zsh session to restore them")
		fi
		[[ $_dotfiles_mise[parser] != unavailable ]] ||
			reply+=('no trusted jq or python3 was found, so active tools are not discovered')
	fi
	case $_dotfiles_mise[discovery] in
		(partial) reply+=('some active installations could not be verified and were skipped') ;;
		(failed) reply+=('mise --dry-run ls --current --installed --json failed. Manual pages, Info files and completions may be missing. Check mise support and retry in a new shell.') ;;
	esac
	for record in "${_dotfiles_mise_installs[@]}"; do
		fields=("${(@ps:\t:)record}")
		[[ $fields[6] != none ]] ||
			reply+=("mise lists $fields[2] $fields[3] as active, but the shell does not run it from PATH or through mise shims, so its resources are not used")
	done
	if ! __dotfiles_mise_off DOTFILES_MISE_COMPLETIONS; then
		# These hold also while the initial discovery is pending.
		if [[ -n $_dotfiles_mise[exe] ]]; then
			(( $+functions[compdef] && $+_comps )) ||
				reply+=('compinit did not define compdef, so dotfiles cannot add completions')
			__dotfiles_mise_self_state
			case $REPLY in
				(invalid*) reply+=("mise is mapped to ${${REPLY#invalid \(}%\)}, which is not defined, so mise has no completion") ;;
				(failed) reply+=('mise --dry-run completion zsh failed or printed unusable output, so mise has no completion. Check mise support and retry with refresh-mise --force.') ;;
				(blocked) reply+=('another _mise function exists, but nothing completes mise with it, so mise has no completion') ;;
				(unmapped) reply+=('the _mise of dotfiles is not mapped to mise; the next reconciliation or refresh-mise maps it again') ;;
			esac
		fi
		[[ $_dotfiles_mise[discovery] == pending && $_dotfiles_mise_layout[precmd] == verified ]] ||
			__dotfiles_mise_natives_known ||
			reply+=('native mise completions cannot be confirmed first, so package completions are off')
		(( ${+functions_source} )) ||
			reply+=('this Zsh has no functions_source (before Zsh 5.4), so package completions are off')
		(( ! _dotfiles_mise[limits] )) ||
			reply+=("$_dotfiles_mise[limits] requested completions could not be added; see skipped")
	fi
}

# function: __dotfiles_mise_state
# Set REPLY to active, degraded, failed or inactive, and derive the caller's
# boundary from the assessment of each event:
# inactive after deactivation, failed when activation failed, no executable
# was found for a new activation or the last query failed, even with kept
# resources, degraded with any other limitation, and otherwise active. A
# pending initial discovery overrides none of them.
function __dotfiles_mise_state()
{
	emulate -L zsh
	local -a reply
	boundary=unknown
	case $_dotfiles_mise[activation] in
		(inactive) REPLY=inactive ;;
		(failed|none) REPLY=failed ;;
		(*)
			if [[ $_dotfiles_mise_layout[precmd] == verified && $_dotfiles_mise_layout[chpwd] == verified ]]; then
				boundary=verified
			elif [[ $_dotfiles_mise_layout[precmd] == verified || $_dotfiles_mise_layout[chpwd] == verified ]]; then
				boundary=partial
			else
				boundary=unavailable
			fi
			__dotfiles_mise_reasons
			if [[ $_dotfiles_mise[discovery] == failed ]]; then
				REPLY=failed
			elif (( $#reply )); then
				REPLY=degraded
			else
				REPLY=active
			fi
			;;
	esac
}

# function: __dotfiles_mise_unverified
# $1: trigger shown by show-mise-status, $2: optional reason for a failed check of
# a selected executable. Drop the selection and discovery evidence, and
# release the resources through the usual ownership checks. Keep observing
# the activation. Only explicit refresh or a new activation can select a file.
function __dotfiles_mise_unverified()
{
	emulate -L zsh
	local -i _dotfiles_mise_busy=1
	local REPLY
	if [[ -n $_dotfiles_mise[exe] ]]; then
		_dotfiles_mise[note]=${2:-"the mise executable $_dotfiles_mise[exe] can no longer be verified as a trusted file"}
		__dotfiles_mise_warn executable "$_dotfiles_mise[note], so dotfiles removes its mise resources and runs no supplemental commands. Fix it and run refresh-mise."
	fi
	_dotfiles_mise[exe]='' _dotfiles_mise[source]=none _dotfiles_mise[good]=''
	_dotfiles_mise[discovery]=unavailable _dotfiles_mise_installs=()
	__dotfiles_mise_all_off && _dotfiles_mise[discovery]=disabled
	_dotfiles_mise_notes=() _dotfiles_mise[limits]=0
	__dotfiles_mise_path_restore MANPATH
	__dotfiles_mise_path_restore INFOPATH
	__dotfiles_mise_scan
	__dotfiles_mise_completions 0
	__dotfiles_mise_signature
	_dotfiles_mise[signature]=$REPLY _dotfiles_mise[result]="$1: $_dotfiles_mise[discovery]"
}

# function: __dotfiles_mise_refresh
# $1: 1 to register owned completions again, $2: trigger shown by show-mise-status
# Discover the active installations and reconcile the resources. The caller
# has already removed the path entries that dotfiles owns.
function __dotfiles_mise_refresh()
{
	local REPLY signature identity kept='' record unverified=''
	local -a installs=("${_dotfiles_mise_installs[@]}")
	_dotfiles_mise_notes=() _dotfiles_mise[limits]=0
	# The environment that the previous installations depend on, and the
	# executable file that this refresh runs.
	__dotfiles_mise_signature base
	signature=$REPLY
	if [[ -z $_dotfiles_mise[exe] ]] || ! __dotfiles_mise_identity "$_dotfiles_mise[exe]"; then
		__dotfiles_mise_unverified "$2"
		return
	fi
	identity=$REPLY
	if __dotfiles_mise_all_off; then
		_dotfiles_mise[discovery]=disabled _dotfiles_mise_installs=() _dotfiles_mise[good]=''
	elif __dotfiles_mise_discover; then
		__dotfiles_mise_signature base
		_dotfiles_mise[good]=$REPLY$'\0'$identity
	elif [[ -n $unverified ]]; then
		__dotfiles_mise_unverified "$2" "$unverified"
		return
	elif [[ $_dotfiles_mise[discovery] == failed && -n $identity &&
			$signature$'\0'$identity == "$_dotfiles_mise[good]" ]]; then
		# The environment and the executable file are those of the last
		# successful discovery, so the installations that it verified and that
		# still exist apply. After a change, or with an executable that cannot
		# be verified, the earlier ones may be stale. The evidence stays that
		# of the successful discovery.
		for record in "${installs[@]}"; do
			[[ ! -d ${${(@ps:\t:)record}[4]} ]] || _dotfiles_mise_installs+=("$record")
		done
		kept=", kept $#_dotfiles_mise_installs of $#installs verified installations"
	fi
	__dotfiles_mise_scan
	[[ $_dotfiles_mise[discovery] != failed ]] ||
		__dotfiles_mise_warn discovery 'mise could not list the active tools, so their manual pages, Info files and completions may be missing. Run show-mise-status for details.'
	__dotfiles_mise_completions "$1"
	__dotfiles_mise_apply_paths
	__dotfiles_mise_signature
	_dotfiles_mise[signature]=$REPLY
	_dotfiles_mise[result]="$2: $_dotfiles_mise[discovery]$kept"
}

# function: __dotfiles_mise_hooks
# $1: install, check (repair a changed layout), inspect (local report), or remove
# Keep native and third-party callbacks in their original order. Only a
# unique, defined native callback can anchor our before and after entries.
# REPLY is 1 if an array was edited, since an in-flight dispatch has its own copy.
function __dotfiles_mise_hooks()
{
	emulate -L zsh
	local event array modern hook native state detail snapshot
	local -i index at before after count observation_blocked=0
	local -i before_defined=${+functions[__dotfiles_mise_before]} after_defined=${+functions[__dotfiles_mise_after]}
	local -a entries
	if (( ${+_dotfiles_mise[native_baseline]} )) &&
			[[ $1 == (install|check) && $_dotfiles_mise[natives] == pending ]]; then
		observation_blocked=$(( ${_dotfiles_mise_layout[precmd_unverified_after]:-0} ||
			${_dotfiles_mise_layout[chpwd_unverified_after]:-0} ||
			( ! ${_dotfiles_mise_layout[precmd_at]:-0} && ! ${_dotfiles_mise_layout[chpwd_at]:-0} ) ))
	fi
	REPLY=0
	for event in precmd chpwd; do
		array=${event}_functions modern=_mise_hook_$event
		if [[ $1 == check ]]; then
			at=${_dotfiles_mise_layout[${event}_at]:-0}
			native=${_dotfiles_mise_layout[${event}_native]}
			if (( at )); then
				# Match the indexed checks in after. Counts and owned
				# function definitions also matter on inspection.
				if [[ ${${(P)array}[at-1]} == __dotfiles_mise_before &&
						${${(P)array}[at]} == "$native" &&
						${${(P)array}[at+1]} == __dotfiles_mise_after ]] &&
						(( ${+functions[$native]} && before_defined && after_defined )); then
					continue
				fi
			elif [[ -z ${_dotfiles_mise_layout[${event}_snapshot]} ]] && (( ! ${#${(P)array}} )); then
				# An empty array stays missing regardless of definitions.
				continue
			else
				snapshot="$before_defined$after_defined${+functions[$modern]}${+functions[_mise_hook]}:${(pj:\0:)${(P)array}}"
				[[ $snapshot != "${_dotfiles_mise_layout[${event}_snapshot]}" ]] || continue
			fi
		fi
		entries=("${(@P)array}")
		if [[ $1 == remove ]]; then
			entries=("${(@)entries:#__dotfiles_mise_(before|after)}")
			(( $#entries == ${#${(P)array}} )) || set -A "$array" "${entries[@]}"
			continue
		fi
		index=0 at=0 count=0 before=0 after=0 native='' detail=''
		for hook in "${entries[@]}"; do
			(( ++index ))
			case $hook in
				($modern|_mise_hook) (( ++count )); at=$index native=$hook ;;
				(__dotfiles_mise_before) (( ++before )) ;;
				(__dotfiles_mise_after) (( ++after )) ;;
			esac
		done
		if (( count > 1 )); then
			state=duplicate
		elif (( ! count )); then
			state=missing detail='native callback is not registered'
		elif (( ! ${+functions[$native]} )); then
			state=missing detail="native callback $native is undefined"
		elif (( ! before_defined || ! after_defined )); then
			state=missing
		elif (( before == 1 && after == 1 )) &&
				[[ $entries[at-1] == __dotfiles_mise_before && $entries[at+1] == __dotfiles_mise_after ]]; then
			state=verified
		else
			state=misplaced
			(( before )) || detail='dotfiles before callback is not registered'
			(( after )) || detail="${detail:+$detail, }dotfiles after callback is not registered"
		fi
		if [[ $1 != inspect ]] && (( before_defined && after_defined )); then
			if [[ $state == misplaced ]]; then
				entries=("${(@)entries:#__dotfiles_mise_(before|after)}")
				at=${entries[(ie)$native]}
				entries[at]=(__dotfiles_mise_before "$native" __dotfiles_mise_after)
				(( ++at ))
				set -A "$array" "${entries[@]}"
				state=verified REPLY=1
			elif [[ $state != verified ]] && (( before > 1 || after > 1 )); then
				# Without a unique anchor, retain only the first of each of our
				# entries at its existing position.
				entries=()
				before=0 after=0
				for hook in "${(@P)array}"; do
					case $hook in
						(__dotfiles_mise_before) (( ++before == 1 )) || continue ;;
						(__dotfiles_mise_after) (( ++after == 1 )) || continue ;;
					esac
					entries+=("$hook")
				done
				set -A "$array" "${entries[@]}"
				REPLY=1
			fi
		fi
		_dotfiles_mise_layout[$event]=$state
		if [[ $state == verified ]]; then
			_dotfiles_mise_layout[${event}_at]=$at _dotfiles_mise_layout[${event}_native]=$native
			unset "_dotfiles_mise_layout[${event}_snapshot]" "_dotfiles_mise_layout[${event}_unverified_after]" \
				"_dotfiles_mise_layout[${event}_detail]"
		else
			_dotfiles_mise_layout[${event}_detail]=$detail
			if [[ $1 != inspect ]]; then
				_dotfiles_mise_layout[${event}_at]=0
				unset "_dotfiles_mise_layout[${event}_native]"
				if (( $#entries )); then
					_dotfiles_mise_layout[${event}_snapshot]="$before_defined$after_defined${+functions[$modern]}${+functions[_mise_hook]}:${(pj:\0:)entries}"
				else
					unset "_dotfiles_mise_layout[${event}_snapshot]"
				fi
				_dotfiles_mise_layout[${event}_unverified_after]=$after
				if [[ $_dotfiles_mise[natives] == pending ]] && (( ! ${+_dotfiles_mise[native_baseline]} )); then
					_dotfiles_mise[native_baseline]=${__MISE_DIFF-}
				fi
			fi
		fi
	done
	# Only discard evidence from a period without an unambiguous observer.
	# Assess both events first, since either can still block observation.
	if (( observation_blocked )) &&
			(( ! ${_dotfiles_mise_layout[precmd_unverified_after]:-0} &&
			   ! ${_dotfiles_mise_layout[chpwd_unverified_after]:-0} &&
			   ( ${_dotfiles_mise_layout[precmd_at]:-0} || ${_dotfiles_mise_layout[chpwd_at]:-0} ) )) &&
			[[ $_dotfiles_mise[native_baseline] != "${__MISE_DIFF-}" ]]; then
		_dotfiles_mise[native_baseline]=${__MISE_DIFF-}
	fi
	[[ $1 != remove ]] || _dotfiles_mise_layout=()
}

# function: __dotfiles_mise_before
# Runs immediately before each mise hook. Remove the entries that dotfiles
# added, so mise restores and composes MANPATH and INFOPATH from its own values.
function __dotfiles_mise_before()
{
	(( ! _dotfiles_mise_busy )) || return 0
	__dotfiles_mise_path_restore MANPATH
	__dotfiles_mise_path_restore INFOPATH
}

# function: __dotfiles_mise_after
# Runs immediately after each mise hook. Select and check the executable again
# after mise was activated anew, and discover again only when PATH, MISE_ENV,
# a setting or the relevant directory changed, or when an installation, a
# resource directory or a completion file in use disappeared. A refresh
# records what still exists, so the same failure is not queried again at the
# next prompt. While no executable is verified, only a new activation counts,
# and nothing runs. An unchanged prompt starts no process.
function __dotfiles_mise_after()
{
	emulate -L zsh
	setopt extended_glob
	(( ! _dotfiles_mise_busy )) || return 0
	local -i _dotfiles_mise_busy=1 observed=0
	local -i precmd_at=${_dotfiles_mise_layout[precmd_at]:-0} chpwd_at=${_dotfiles_mise_layout[chpwd_at]:-0}
	local REPLY record entry
	if (( ! $+functions[_mise_hook] )); then
		__dotfiles_mise_deactivated
		return 0
	fi
	# Keep the anchors in sync with hooks check. Counts, including distant
	# duplicates, and owned-definition checks belong to full inspection.
	if [[ ${functions[mise]-} != "$_dotfiles_mise[wrapper]" ||
			$precmd_functions[precmd_at] != "$_dotfiles_mise_layout[precmd_native]" ||
			$precmd_functions[precmd_at-1] != __dotfiles_mise_before ||
			$precmd_functions[precmd_at+1] != __dotfiles_mise_after ||
			$chpwd_functions[chpwd_at] != "$_dotfiles_mise_layout[chpwd_native]" ||
			$chpwd_functions[chpwd_at-1] != __dotfiles_mise_before ||
			$chpwd_functions[chpwd_at+1] != __dotfiles_mise_after ]] ||
			(( ! ${+functions[$_dotfiles_mise_layout[precmd_native]]} ||
			   ! ${+functions[$_dotfiles_mise_layout[chpwd_native]]} )); then
		if [[ ${functions[mise]-} != "$_dotfiles_mise[wrapper]" ]]; then
			__dotfiles_mise_reactivated
			__dotfiles_mise_hooks install
			if [[ -z $_dotfiles_mise[exe] ]]; then
				__dotfiles_mise_unverified prompt
				return 0
			fi
			_dotfiles_mise[signature]=''
		else
			__dotfiles_mise_hooks check
		fi
		# Both events call this function without an event identifier. A hook
		# absent from the live array may still run from the dispatcher's copy.
		# Defer for either repair and keep the last discovery signature.
		if (( REPLY )) || [[ $_dotfiles_mise_layout[precmd_at] == 0 && $_dotfiles_mise_layout[chpwd_at] == 0 ]]; then
			__dotfiles_mise_apply_paths
			return 0
		fi
	fi
	[[ -n $_dotfiles_mise[exe] ]] || return 0
	# A callback position alone, or status zero from an empty eval, does not
	# show that mise applied an environment. Wait for its environment record
	# and an after callback that can only follow a unique native callback.
	if [[ $_dotfiles_mise[natives] == pending && -n ${__MISE_DIFF-} &&
			$__MISE_DIFF != "${_dotfiles_mise[native_baseline]-}" ]] &&
			(( ! ${_dotfiles_mise_layout[precmd_unverified_after]:-0} &&
			   ! ${_dotfiles_mise_layout[chpwd_unverified_after]:-0} )); then
		_dotfiles_mise[natives]=ready
		unset '_dotfiles_mise[native_baseline]'
		observed=1
	fi
	__dotfiles_mise_signature
	if [[ $REPLY != "$_dotfiles_mise[signature]" ]]; then
		__dotfiles_mise_refresh 0 prompt
		return 0
	fi
	(( ! observed )) || __dotfiles_mise_completions 0
	for entry in "${_dotfiles_mise_man[@]}" "${_dotfiles_mise_info[@]}" "${(@)_dotfiles_mise_sites%%$'\t'*}" \
			"${(@v)_dotfiles_mise_comps##*$'\t'}"; do
		if [[ ! -e $entry ]]; then
			__dotfiles_mise_refresh 0 prompt
			return 0
		fi
	done
	for record in "${_dotfiles_mise_installs[@]}"; do
		if [[ ! -e ${${(@ps:\t:)record}[4]} ]]; then
			__dotfiles_mise_refresh 0 prompt
			return 0
		fi
	done
	__dotfiles_mise_apply_paths
}

# function: __dotfiles_mise_reactivated
# Treat a changed or new activation as one made elsewhere and select its
# executable again. Hook placement is checked separately.
function __dotfiles_mise_reactivated()
{
	_dotfiles_mise[activation]=existing _dotfiles_mise[initial]=unknown _dotfiles_mise[wrapper]=${functions[mise]-}
	_dotfiles_mise[natives]=pending
	(( ! ${+_dotfiles_mise[native_baseline]} )) || _dotfiles_mise[native_baseline]=${__MISE_DIFF-}
	__dotfiles_mise_select activation
}

# function: __dotfiles_mise_deactivated
# Remove the package resources after mise deactivate. The completion for mise
# itself stays, because mise remains installed.
function __dotfiles_mise_deactivated()
{
	local REPLY command
	__dotfiles_mise_path_restore MANPATH
	__dotfiles_mise_path_restore INFOPATH
	_dotfiles_mise_installs=() _dotfiles_mise_man=() _dotfiles_mise_info=() _dotfiles_mise_sites=()
	_dotfiles_mise_notes=() _dotfiles_mise[limits]=0
	for command in ${(k)_dotfiles_mise_comps}; do
		__dotfiles_mise_unregister "$command"
	done
	__dotfiles_mise_hooks remove
	_dotfiles_mise[activation]=inactive _dotfiles_mise[discovery]='not run' _dotfiles_mise[natives]=pending
	unset '_dotfiles_mise[native_baseline]'
	_dotfiles_mise[signature]='' _dotfiles_mise[good]=''
	_dotfiles_mise[result]='mise was deactivated, so the package resources were removed'
}

# function: __dotfiles_mise_initial
# $1: activation script
# Check whether activation attempts an initial update, as mise 2025.3 and
# later do. The resulting environment record is checked separately.
function __dotfiles_mise_initial()
{
	emulate -L zsh
	[[ $'\n'$1$'\n' == *$'\n'_mise_hook(|' '*)$'\n'* ]]
}

# function: __dotfiles_mise_activate
# Activate mise as before, unless it is already active. The activation script
# runs with the shell's own options, as before.
function __dotfiles_mise_activate()
{
	local REPLY code shims=${MISE_ACTIVATE_SHIMS-false}
	if (( $+functions[_mise_hook] )); then
		_dotfiles_mise[activation]=existing _dotfiles_mise[wrapper]=${functions[mise]-}
		__dotfiles_mise_select activation
		return 0
	fi
	if ! __dotfiles_mise_select; then
		__dotfiles_mise_unverified startup
		return 1
	fi
	# mise adds the active tool directories directly unless
	# MISE_ACTIVATE_SHIMS is set, which keeps the existing PATH order. The
	# checked file runs under the selected name, which mise writes into the
	# activation, so the activation follows a link that a package manager
	# moves to a new version.
	if ! __dotfiles_mise_trusted "$_dotfiles_mise[exe]"; then
		_dotfiles_mise[activation]=failed
		__dotfiles_mise_unverified startup \
			"the mise executable $_dotfiles_mise[exe] can no longer be verified as a trusted file before running mise activate zsh"
		return 1
	fi
	# macOS mise uses current_exe(), not argv[0], to generate both
	# functions. Launch through the stable link just verified above.
	if [[ $_SYSENV_OS == macos && $_dotfiles_mise[exe] == (/opt/homebrew|/usr/local)/bin/mise ]]; then
		REPLY=$_dotfiles_mise[exe]
	fi
	if ! code=$(MISE_ACTIVATE_SHIMS=$shims ARGV0=$_dotfiles_mise[exe] command "$REPLY" activate zsh 2>/dev/null); then
		_dotfiles_mise[activation]=failed _dotfiles_mise[result]='mise activate zsh failed'
		__dotfiles_mise_warn activation 'mise activate zsh failed, so mise is not active in this shell. Run mise activate zsh for details.'
		return 1
	fi
	typeset -gx MISE_ACTIVATE_SHIMS=$shims
	if __dotfiles_mise_initial "$code"; then
		_dotfiles_mise[initial]=unconfirmed
	else
		_dotfiles_mise[initial]=deferred
	fi
	if ! builtin eval "$code" || (( ! $+functions[_mise_hook] )); then
		_dotfiles_mise[activation]=failed _dotfiles_mise[result]='evaluating mise activate zsh failed'
		__dotfiles_mise_warn activation 'evaluating mise activate zsh failed, so mise may be only partly active and dotfiles adds no resources. Run show-mise-status for details.'
		return 1
	fi
	if [[ $_dotfiles_mise[initial] == unconfirmed && -n ${__MISE_DIFF-} ]]; then
		_dotfiles_mise[initial]=verified _dotfiles_mise[natives]=ready
	fi
	_dotfiles_mise[activation]=dotfiles _dotfiles_mise[wrapper]=${functions[mise]-}
}

# function: __dotfiles_mise_start
# Place the update hooks and reconcile the resources after activation. When
# mise has not updated this shell itself yet, the first prompt does it. When
# the executable of an earlier activation cannot be verified, the hooks still
# observe a new activation, but nothing runs until one is verified.
function __dotfiles_mise_start()
{
	emulate -L zsh
	setopt extended_glob
	local -i _dotfiles_mise_busy=1
	local REPLY
	__dotfiles_mise_hooks install
	[[ $_dotfiles_mise[initial] != verified ]] || _dotfiles_mise_initial_env=1
	if [[ -n $_dotfiles_mise[exe] && $_dotfiles_mise_layout[precmd] == verified &&
			$_dotfiles_mise[initial] != verified ]]; then
		_dotfiles_mise[discovery]=pending _dotfiles_mise[result]='startup: waiting for the first prompt'
	else
		__dotfiles_mise_refresh 0 startup
	fi
}

# Define the two public commands only where the names are free.
if (( ! $+functions[refresh-mise] && ! $+aliases[refresh-mise] &&
		! $+builtins[refresh-mise] && ! $+commands[refresh-mise] )); then
	# function: refresh-mise
	# Usage: refresh-mise [--force]
	# Discover the active tools again and reconcile the resources. --force also
	# registers the owned completions again. Nothing is installed or updated,
	# and mise settings, caches, trust and project hooks stay unchanged.
	function refresh-mise()
	{
		emulate -L zsh
		setopt extended_glob
		local -i force=0 _dotfiles_mise_busy=1
		local REPLY boundary
		local -a reply man info
		case $#:${1-} in
			(0:) ;;
			(1:--force) force=1 ;;
			(*)
				print -ru2 -- 'Usage: refresh-mise [--force]'
				return 2
				;;
		esac
		if (( ! $+functions[_mise_hook] )); then
			[[ $_dotfiles_mise[activation] != (dotfiles|existing) ]] || __dotfiles_mise_deactivated
			print -ru2 -- 'refresh-mise: mise is not active in this shell, so nothing was refreshed. Activate mise or start a new Zsh session.'
			return 1
		fi
		if [[ $_dotfiles_mise[activation] != (dotfiles|existing) || ${functions[mise]-} != "$_dotfiles_mise[wrapper]" ]]; then
			# mise was activated again.
			__dotfiles_mise_reactivated
		else
			# Check DOTFILES_MISE_BIN and the trust of the executable again.
			__dotfiles_mise_select activation
		fi
		__dotfiles_mise_hooks install
		# A pending incomplete activation still needs an ordered observer
		# to confirm a native update, even if this refresh repairs its layout.
		if (( ! ${+_dotfiles_mise[native_baseline]} )) &&
				[[ -n ${__MISE_DIFF-} && $_dotfiles_mise_layout[precmd] == verified &&
				   $_dotfiles_mise_layout[chpwd] == verified ]]; then
			_dotfiles_mise[natives]=ready
		fi
		_dotfiles_mise[parser]=unknown
		__dotfiles_mise_path_restore MANPATH
		__dotfiles_mise_path_restore INFOPATH
		local label="refresh-mise${${force:#0}:+ --force}"
		# Without compdef, --force registers nothing again, which the result says.
		(( ! force || ( $+functions[compdef] && $+_comps ) )) ||
			label+=' without compdef, so nothing was registered again'
		__dotfiles_mise_refresh "$force" "$label"
		__dotfiles_mise_owned_paths MANPATH
		man=("${reply[@]}")
		__dotfiles_mise_owned_paths INFOPATH
		info=("${reply[@]}")
		__dotfiles_mise_state
		print -r -- "refresh-mise: $REPLY (active installations: $#_dotfiles_mise_installs, manual directories added: $#man, Info directories added: $#info, package completions added: $#_dotfiles_mise_comps)"
		[[ $REPLY == active ]] && return 0
		__dotfiles_mise_reasons
		(( ! $#reply )) || print -rlu2 -- "refresh-mise: "${^reply}
		return 1
	}
else
	__dotfiles_mise_event 'refresh-mise already exists and was left unchanged'
fi

if (( ! $+functions[show-mise-status] && ! $+aliases[show-mise-status] &&
		! $+builtins[show-mise-status] && ! $+commands[show-mise-status] )); then
	# function: show-mise-status
	# Report the current hook layout and last reconciliation without running
	# external commands or changing the integration.
	function show-mise-status()
	{
		emulate -L zsh
		local REPLY boundary record name value
		local -a reply fields
		local -A _dotfiles_mise_layout
		if (( $# )); then
			print -ru2 -- 'Usage: show-mise-status'
			return 2
		fi
		if [[ $_dotfiles_mise[activation] == (dotfiles|existing) ]]; then
			__dotfiles_mise_hooks inspect
		fi
		__dotfiles_mise_state
		# A healthy integration says that its initial discovery is still pending.
		[[ $REPLY != active || $_dotfiles_mise[discovery] != pending ]] || REPLY+=' (initial discovery pending)'
		print -r -- "mise integration: $REPLY"
		print -r -- "executable: ${_dotfiles_mise[exe]:-unknown} (from $_dotfiles_mise[source])"
		print -r -- "activation: $_dotfiles_mise[activation], initial environment: $_dotfiles_mise[initial], MISE_ACTIVATE_SHIMS=${MISE_ACTIVATE_SHIMS-unset}"
		print -r -- "update boundary: $boundary"
		if [[ $boundary == (partial|unavailable) ]]; then
			for name in precmd chpwd; do
				print -r -- "  $name: $_dotfiles_mise_layout[$name]"
			done
		fi
		print -r -- "JSON parser: $_dotfiles_mise[parser]"
		print -r -- "last discovery: $_dotfiles_mise[discovery]"
		print -r -- "active installations: $#_dotfiles_mise_installs"
		for record in "${_dotfiles_mise_installs[@]}"; do
			fields=("${(@ps:\t:)record}")
			case $fields[6] in
				(PATH) value="PATH rank $(( 10#$fields[1] ))" ;;
				(shim) value="mise shims, PATH rank $(( 10#$fields[1] ))" ;;
				(*) value='not run by the shell' ;;
			esac
			print -r -- "  $fields[2] $fields[3]: $fields[4] ($value)"
		done
		for name in MANPATH INFOPATH; do
			__dotfiles_mise_owned_paths "$name"
			print -r -- "$name entries added: $#reply"
			(( ! $#reply )) || print -rl -- "  "${^reply}
		done
		__dotfiles_mise_self_state
		print -r -- "mise completion: $REPLY"
		print -r -- "package completions added: $#_dotfiles_mise_comps"
		for name in ${(ok)_dotfiles_mise_comps}; do
			print -r -- "  $name: ${_dotfiles_mise_comps[$name]/$'\t'/ from }"
		done
		print -r -- 'settings:'
		for name in DOTFILES_MISE_BIN DOTFILES_MISE_MANPATH DOTFILES_MISE_INFOPATH DOTFILES_MISE_COMPLETIONS; do
			if (( ${+parameters[$name]} )); then value="=${(P)name}"; else value=' unset'; fi
			if [[ $name != DOTFILES_MISE_BIN ]]; then
				if __dotfiles_mise_off "$name"; then value+=' (off)'; else value+=' (on)'; fi
			fi
			print -r -- "  $name$value"
		done
		print -r -- "last refresh: $_dotfiles_mise[result]"
		__dotfiles_mise_reasons
		reply+=("${_dotfiles_mise_events[@]}")
		if (( $#reply )); then
			print -r -- 'limitations and events:'
			print -rl -- "  "${^reply}
		else
			print -r -- 'limitations and events: none'
		fi
		if (( $#_dotfiles_mise_notes )); then
			print -r -- 'skipped:'
			print -rl -- "  "${^_dotfiles_mise_notes}
		fi
	}
else
	__dotfiles_mise_event 'show-mise-status already exists and was left unchanged'
fi

# Entries from a parent shell go first, before mise restores the parent's
# environment during activation.
__dotfiles_mise_path_restore MANPATH
__dotfiles_mise_path_restore INFOPATH
if __dotfiles_mise_activate; then
	__dotfiles_mise_start
fi
