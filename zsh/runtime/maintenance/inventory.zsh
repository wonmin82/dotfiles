# Called in the package command's subshell. All observations, including
# identities and link owners, last only for this invocation.
function __dotfiles_package_parser()
{
	local directory REPLY HOMEBREW_PREFIX=
	for directory in "${search[@]}"; do
		[[ $directory == /* ]] || continue
		[[ $_SYSENV_OS != macos || $directory/$1 != /usr/bin/python3 ]] || continue
		if __dotfiles_mise_parser_file "$directory/$1" &&
				[[ $REPLY != */(shims|node_modules)/* && $REPLY != */uv/tools/* &&
				   ${REPLY:t} == "$1"* && ( $project == / || $project == "$HOME" || $REPLY != "$project"/* ) ]]; then
			parser=$directory/$1
			return 0
		fi
	done
	return 1
}

function __dotfiles_metadata()
{
	local REPLY stamp
	__dotfiles_package_stamp "$2" || return 1
	stamp=$REPLY
	__dotfiles_read_metadata "$@" && __dotfiles_package_stamp "$2" && [[ $REPLY == "$stamp" ]]
}

function __dotfiles_read_metadata()
{
	local parser filter output
	local -x MISE_AUTO_INSTALL=false MISE_OFFLINE=true
	if __dotfiles_package_parser python3 && [[ -f $runtime/maintenance/metadata.py ]]; then
		output=$(command "$parser" -I -S -B "$runtime/maintenance/metadata.py" "$1" 2>/dev/null < "$2") || return 1
		reply=("${(@f)output}")
		[[ -n $output ]] || reply=()
		return 0
	fi
	case $1 in
		(dependencies) filter='if (.devDependencies or .optionalDependencies or .peerDependencies) then error("unsupported") end |
			if has("dependencies") then .dependencies else {} end |
			if type!="object" then error("invalid") end | to_entries[] | (.value | field) as $v | .key | field' ;;
		(bin) filter='.name as $p | if has("bin") then .bin else {} end |
			if type=="string" then {($p|split("/")|last):.} elif type=="object" then . else error("invalid") end |
			to_entries[] | (.key|field) + "\t" + (.value|field)' ;;
		(*) return 1 ;;
	esac
	__dotfiles_package_parser jq || return 1
	output=$(command "$parser" -ser 'def field: if type=="string" and length>0 and
		(explode|all(.[]; .>=32 and .!=127)) then . else error("invalid") end;
		if length==1 and (.[0]|type)=="object" then .[0] else error("invalid") end |
		['"$filter"'] | ["ok"] + . | .[]' 2>/dev/null < "$2") || return 1
	reply=("${(@f)output}")
	[[ $reply[1] == ok ]] || return 1
	shift reply
}

function __dotfiles_package_stamp()
{
	local -A info
	builtin zstat -L -H info -- "$1" 2>/dev/null || return 1
	REPLY=$info[device]:$info[inode]:$info[mtime]:$info[ctime]:$info[size]
}

# Walk each directory without following redirects. Verify missing objects
# by errno. Missing stores and caches must stay missing during inspection.
function __dotfiles_package_path()
{
	local dest=$1 kind=${2:-directory} part current=$HOME REPLY
	local -a components
	[[ $dest == "$HOME"/* && $dest != *[:[:cntrl:]]* && $dest != */ &&
	   $dest != *//* && /$dest/ != */(\.\.|\.)/* ]] || return 1
	if [[ $project != / && $project != "$HOME" && $dest == "$project"(|/*) ]]; then return 1; fi
	components=("${(@s:/:)${dest#"$HOME/"}}")
	for part in "${components[@]}"; do
		current+=/$part
		if __dotfiles_absent "$current"; then
			[[ $kind != required ]] || return 1
			snapshot+=$'\n'"missing $current"
			return 0
		fi
		if [[ $current == "$dest" && $kind != directory ]]; then
			__dotfiles_cache_object "$current" file && __dotfiles_package_stamp "$current" || return 1
		else
			__dotfiles_cache_directory "$current" && [[ -w $current && ! -e $current/.git &&
				$current != */(.venv|shims) ]] || return 1
		fi
		snapshot+=$'\n'"$current $REPLY"
	done
}

function __dotfiles_package_settings()
{
	local xdg=${XDG_CONFIG_HOME:-$HOME/.config} data=${XDG_DATA_HOME:-$HOME/.local/share}
	local base=${BUN_INSTALL:-$HOME/.bun} item
	local -a reply keys=(XDG_CONFIG_HOME)
	preference=unknown
	if [[ $1 == uv ]]; then
		keys+=(UV_CONFIG_FILE UV_TOOL_DIR UV_TOOL_BIN_DIR UV_CACHE_DIR XDG_BIN_HOME XDG_DATA_HOME XDG_CACHE_HOME)
		[[ -z ${UV_PYTHON_INSTALL_DIR+x}${UV_PYTHON_BIN_DIR+x}${UV_NO_CACHE+x} ]] || return 1
	else
		keys+=(BUN_INSTALL BUN_INSTALL_GLOBAL_DIR BUN_INSTALL_BIN BUN_INSTALL_CACHE_DIR)
	fi
	for item in "${keys[@]}"; do
		(( ${+parameters[$item]} )) || continue
		[[ ${(Pt)item} == *export* && ${(P)item} == /* && ${(P)item} != *[[:cntrl:]]* &&
		   /${(P)item}/ != */(\.\.|\.)/* ]] || return 1
	done
	if [[ $1 == uv ]]; then
		config=${UV_CONFIG_FILE-$xdg/uv/uv.toml}
		store=${UV_TOOL_DIR-$data/uv/tools}
		bin=${UV_TOOL_BIN_DIR-${XDG_BIN_HOME-${data:h}/bin}}
		cache=${XDG_CACHE_HOME:-$HOME/.cache}/uv
		[[ -z ${UV_CONFIG_FILE+x} || -f $config ]] || return 1
		[[ -z ${UV_NO_CONFIG+x} && ! -e /etc/uv/uv.toml && ! -e /uv.toml ]] || return 1
		[[ $data == /* && $data != */ && $data != */../* ]] || return 1
		if [[ -z ${UV_TOOL_BIN_DIR+x}${XDG_BIN_HOME+x} ]]; then
			__dotfiles_package_path "$data" || return 1
		fi
		__dotfiles_package_path "$config" optional || return 1
		if [[ -f $config ]]; then
			if [[ $(<"$config") == $'# Prefer Python installations provided by mise or the system.\npython-preference = "system"' ]]; then
				preference=system
			else
				__dotfiles_metadata uv "$config" && (( $#reply == 2 )) || return 1
				[[ $reply[1] == - ]] || cache=$reply[1]
				preference=$reply[2]
			fi
		fi
		cache=${UV_CACHE_DIR-$cache}
		preference=${UV_PYTHON_PREFERENCE-$preference}
		[[ $preference == (system|only-system|managed|only-managed|default) ]] || preference=unknown
	else
		config=${XDG_CONFIG_HOME:-$HOME}/.bunfig.toml
		store=$base/install/global bin=$base/bin cache=$base/install/cache
		[[ $base == /* && ! -e /bunfig.toml && ! -e /.npmrc ]] || return 1
		__dotfiles_package_path "$config" optional || return 1
		if [[ -f $config ]]; then
			if [[ $(<"$config") == $'[install]\nglobalDir = "~/.local/share/bun/install/global"\nglobalBinDir = "~/.local/share/bun/bin"\n\n[install.cache]\ndir = "~/.cache/bun"' ]]; then
				store=$HOME/.local/share/bun/install/global bin=$HOME/.local/share/bun/bin cache=$HOME/.cache/bun
			else
				__dotfiles_metadata bun "$config" && (( $#reply == 3 )) || return 1
				[[ $reply[1] == - ]] || store=$reply[1]
				[[ $reply[2] == - ]] || bin=$reply[2]
				[[ $reply[3] == - ]] || cache=$reply[3]
			fi
		fi
		store=${BUN_INSTALL_GLOBAL_DIR-$store}
		bin=${BUN_INSTALL_BIN-$bin}
		cache=${BUN_INSTALL_CACHE_DIR-$cache}
	fi
	layout=$snapshot
	for item in store bin cache; do
		if [[ ${(P)item} == '~/'* ]]; then
			printf -v "$item" '%s' "$HOME/${${(P)item}#\~/}"
		fi
		layout+=$'\n'"${(P)item}"
		__dotfiles_package_path "${(P)item}" || return 1
	done
	[[ $store/ != "$bin/"* && $bin/ != "$store/"* && $cache/ != "$store/"* && $cache/ != "$bin/"* &&
	   $store/ != "$cache/"* && $bin/ != "$cache/"* ]]
}

function __dotfiles_package_claim()
{
	local owner=$1 name=$2 target=$3 link=$bin/$2 REPLY
	local -A info
	[[ $name == [a-zA-Z0-9_@][a-zA-Z0-9_.+@-]# && -z ${owners[$name]-} &&
	   -L $link && -f $target && -x $target && ${link:A} == "${target:A}" &&
	   ${target:A} == "${store:A}"/* ]] || return 1
	builtin zstat -L -H info -- "$link" 2>/dev/null && (( info[uid] == EUID )) &&
		__dotfiles_package_stamp "$link" || return 1
	snapshot+=$'\n'"$owner $name $REPLY $info[link]"
	owners[$name]=$owner
}

function __dotfiles_uv_inventory()
{
	local dir receipt row name destination
	local -a reply
	for dir in "$store"/*(ND); do
		case ${dir:t} in
			(.lock)
				# uv creates an empty advisory lock with mode 0666. Its
				# contents are never input. The parent was checked above.
				local -A info
				builtin zstat -L -H info -- "$dir" 2>/dev/null &&
					(( info[uid] == EUID && info[nlink] == 1 && info[size] == 0 &&
					   (info[mode] & 8#170000) == 8#100000 && !(info[mode] & 8#7111) )) && [[ -r $dir && -w $dir ]] &&
					__dotfiles_package_stamp "$dir" || return 1
				snapshot+=$'\n'"$dir $REPLY"
				continue ;;
			(.gitignore|CACHEDIR.TAG) __dotfiles_package_path "$dir" required || return 1; continue ;;
		esac
		[[ ${dir:t} == [a-zA-Z0-9][a-zA-Z0-9._-]# ]] || return 1
		receipt=$dir/uv-receipt.toml
		__dotfiles_package_path "$receipt" required || return 1
		(( ++count ))
		__dotfiles_metadata receipt "$receipt" && (( $#reply )) || return 1
		for row in "${reply[@]}"; do
			name=${row%%$'\t'*} destination=${row#*$'\t'}
			[[ $destination == "$bin/$name" ]] &&
				__dotfiles_package_path "$dir/bin/$name" required &&
				__dotfiles_package_claim "${dir:t}" "$name" "$dir/bin/$name" || return 1
		done
	done
}

function __dotfiles_bun_inventory()
{
	local manifest=$store/package.json owner directory row name relative entry
	local -a reply dependencies
	for entry in "$store"/(bun.lock|bun.lockb|package-lock.json|bunfig.toml|.npmrc)(ND); do
		__dotfiles_package_path "$entry" required || return 1
	done
	if __dotfiles_absent "$manifest"; then
		local -a contents=("$store"/*(ND))
		(( ! $#contents ))
		return
	fi
	__dotfiles_package_path "$manifest" required && __dotfiles_metadata dependencies "$manifest" || return 1
	dependencies=("${reply[@]}") count=$#dependencies
	__dotfiles_package_path "$store/node_modules/.bin" || return 1
	if (( ! count )); then
		local -a installed=("$store"/node_modules/*(N))
		(( ! $#installed )) || return 1
	fi
	for owner in "${dependencies[@]}"; do
		[[ $owner == (@[a-zA-Z0-9_-][a-zA-Z0-9_.-]#/|)[a-zA-Z0-9_-][a-zA-Z0-9_.-]# ]] || return 1
		directory=$store/node_modules/$owner
		__dotfiles_package_path "$directory/package.json" required &&
			__dotfiles_metadata bin "$directory/package.json" || return 1
		for row in "${reply[@]}"; do
			name=${row%%$'\t'*} relative=${row#*$'\t'}
			relative=${relative#./}
			__dotfiles_package_path "$directory/$relative" required &&
				__dotfiles_package_claim "$owner" "$name" "$directory/$relative" || return 1
		done
	done
}

function __dotfiles_package_inventory()
{
	local manager=$1 entry link REPLY
	local -a target
	local -a before after
	count=0 owners=() snapshot='' conflict='' store='' bin='' cache='' config=''
	__dotfiles_package_settings "$manager" || { conflict='unsafe or unknown settings or paths'; return 1; }
	before=("$store"/*(ND) "$bin"/*(ND))
	__dotfiles_${manager}_inventory || { conflict='unknown metadata, duplicate claim or invalid link'; return 1; }
	for entry in "$bin"/*(ND); do
		[[ -z ${owners[${entry:t}]-} ]] || continue
		if [[ -L $entry ]]; then
			builtin zstat -L -A target +link -- "$entry" 2>/dev/null || return 1
			link=$target[1]
			[[ $link == /* ]] || link=$bin/$link
			if [[ ${entry:A} == "${store:A}"/* || ${link:a} == "$store"/* ||
				  ( $manager == bun && $link == */install/global/node_modules/* ) ||
				  ( $manager == uv && $link == */uv/tools/* ) ]]; then
				conflict='orphaned package link'
				return 1
			fi
		fi
		if (( count )); then
			conflict='mixed bin, preserve unrelated files and inspect ownership'
			[[ ${2-} == status ]] || return 1
		fi
	done
	after=("$store"/*(ND) "$bin"/*(ND))
	[[ "${(pj:\0:)before}" == "${(pj:\0:)after}" ]] || { conflict='inventory changed'; return 1; }
	return 0
}
