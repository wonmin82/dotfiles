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
		output=$(command "$parser" -I -S -B "$runtime/maintenance/metadata.py" "$1" "${2:h:t}" 2>/dev/null < "$2") || return 1
		reply=("${(@f)output}")
		[[ -n $output ]] || reply=()
		return 0
	fi
	case $1 in
		(dependencies) filter='if any(to_entries[]; (.key=="devDependencies" or .key=="optionalDependencies" or
			.key=="peerDependencies") and .value!={}) then error("unsupported") end |
			if has("dependencies") then .dependencies else {} end |
			if type!="object" then error("invalid") end | to_entries[] | (.value | field) as $v |
			(.key|field) + "\t" + (if ($v|startswith("npm:")) then
				(if ($v|test("^npm:[A-Za-z0-9@_./+~^*-]+$")) then $v else "invalid" end)
			elif ($v|endswith(".tgz") or endswith(".tar.gz")) then "archive" else "registry" end)' ;;
		(bin) filter='((if has("name") then .name else "-" end | field) + "\t" +
			(if has("version") then .version else "-" end | field)),
			(.name as $p | if has("bin") then .bin else {} end |
			if type=="string" then {($p|split("/")|last):.} elif type=="object" then . else error("invalid") end |
			to_entries[] | (.key|field) + "\t" + (.value|field))' ;;
		(*) return 1 ;;
	esac
	__dotfiles_package_parser jq || return 1
	# Each scalar or empty container completes its own path. A closing
	# event completes its parent. Check these decoded paths before jq
	# merges duplicate keys, including repeated objects with disjoint keys.
	# Collect inputs explicitly. With --slurp, jq 1.7 can split the last
	# closing event from a document ending in a scalar without a newline.
	output=$(command "$parser" --stream -ner 'def field: if type=="string" and length>0 and
		(gsub(" "; "")|test("[\\p{C}\\p{Z}]")|not) then . else error("invalid") end;
		[inputs] | map(if length==1 then .[0][:-1] else .[0] end) as $paths |
		if ($paths|length)!=($paths|unique|length) then error("duplicate") end |
		[fromstream(.[])] |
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
			__dotfiles_cache_directory "$current" && [[ ! $current -ef $project &&
				-w $current && ! -e $current/.git &&
				$current != */(.venv|shims) ]] || return 1
		fi
		snapshot+=$'\n'"$current $REPLY"
	done
}

# Only compare validated paths. Resolve each missing suffix against its
# nearest existing parent, without creating anything to probe case behavior.
function __dotfiles_package_overlap()
{
	local left=$1 right=$2 a='' b='' ancestor
	while __dotfiles_absent "$left"; do
		a=/${left:t:l}$a
		left=${left:h}
	done
	while __dotfiles_absent "$right"; do
		b=/${right:t:l}$b
		right=${right:h}
	done
	[[ -d $left && -d $right && ! -L $left && ! -L $right ]] || return 0
	if [[ $left -ef $right ]]; then
		# A difference in case alone cannot prove two missing paths disjoint.
		[[ $a/ == "$b/"* || $b/ == "$a/"* ]]
		return
	fi
	# An existing root can also be an alias of an ancestor of its peer.
	if [[ -z $a ]]; then
		ancestor=$right
		while [[ $ancestor != "$HOME" && $ancestor != / ]]; do
			ancestor=${ancestor:h}
			[[ $ancestor -ef $left ]] && return 0
		done
	fi
	if [[ -z $b ]]; then
		ancestor=$left
		while [[ $ancestor != "$HOME" && $ancestor != / ]]; do
			ancestor=${ancestor:h}
			[[ $ancestor -ef $right ]] && return 0
		done
	fi
	return 1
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
				__dotfiles_metadata uv "$config" && (( $#reply == 3 )) || { cache=''; return 1; }
				preference=$reply[3]
				if [[ $reply[1] == temporary ]]; then
					cache=''
					conflict='temporary uv cache cannot be verified'
					[[ ${2-} == status ]] || return 1
				elif [[ $reply[2] != - ]]; then
					cache=$reply[2]
				fi
			fi
		fi
		[[ -z $cache ]] || cache=${UV_CACHE_DIR-$cache}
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
		[[ $item != cache || -n $cache || ${2-} != status ]] || continue
		if [[ $1 == bun && ${(P)item} == '~/'* ]]; then
			printf -v "$item" '%s' "$HOME/${${(P)item}#\~/}"
		fi
		layout+=$'\n'"${(P)item}"
		__dotfiles_package_path "${(P)item}" || return 1
	done
	__dotfiles_package_overlap "$store" "$bin" && return 1
	[[ -n $cache ]] || return 0
	! __dotfiles_package_overlap "$cache" "$store" && ! __dotfiles_package_overlap "$cache" "$bin"
}

function __dotfiles_package_link()
{
	local name=$1 link=$bin/$1 REPLY
	[[ $name == [a-zA-Z0-9_@][a-zA-Z0-9_.+@-]# && -z ${owners[$name]-} ]] || return 1
	if [[ -L $link && ! -e $link ]]; then
		__dotfiles_package_display "$link"
		conflict+="${conflict:+, }dangling=$REPLY, inspect package links"
		return 1
	fi
	return 0
}

function __dotfiles_package_claim()
{
	local owner=$1 name=$2 target=$3 link=$bin/$2 REPLY
	local -A info
	[[ -L $link && -f $target && -x $target && ${link:A} == "${target:A}" &&
	   ${target:A} == "${store:A}"/* ]] || return 1
	builtin zstat -L -H info -- "$link" 2>/dev/null && (( info[uid] == EUID )) &&
		__dotfiles_package_stamp "$link" || return 1
	snapshot+=$'\n'"$owner $name $REPLY $info[link]"
	owners[$name]=$owner
}

function __dotfiles_uv_inventory()
{
	local dir receipt row name destination
	local -i invalid=0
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
		if ! __dotfiles_package_path "$receipt" required || ! __dotfiles_metadata receipt "$receipt" || (( ! $#reply )); then
			[[ $1 == status ]] || return 1
			invalid=1
			continue
		fi
		(( ++count ))
		for row in "${reply[@]}"; do
			name=${row%%$'\t'*} destination=${row#*$'\t'}
			__dotfiles_package_link "$name" || { invalid=1; continue; }
			if [[ $destination != "$bin/$name" ]]; then
				# uv retains this literal sibling path when XDG_DATA_HOME is explicit.
				[[ -n ${XDG_DATA_HOME-} && -z ${UV_TOOL_BIN_DIR+x}${XDG_BIN_HOME+x} &&
				   $destination == "$XDG_DATA_HOME/../bin/$name" && -d $XDG_DATA_HOME &&
				   $XDG_DATA_HOME/../bin -ef $bin && -L $destination && $destination -ef "$bin/$name" ]] ||
					{ invalid=1; continue; }
			fi
			__dotfiles_package_path "$dir/bin/$name" required &&
				__dotfiles_package_claim "${dir:t}" "$name" "$dir/bin/$name" || invalid=1
		done
	done
	return $invalid
}

# Bun names local tarball directories by URL hash. Index only their
# manifests, once per inventory, and require the installed manifest inode.
function __dotfiles_bun_archive_cache()
{
	local entry key REPLY
	local -A stat
	if (( ! indexed )); then
		indexed=1
		for entry in "$cache"/@T@([0-9a-f]##(|@@@1)|sha512-[0-9a-f](#c32)@@@1)(N/); do
			__dotfiles_cache_directory "$entry" &&
				builtin zstat -L -H stat -- "$entry/package.json" 2>/dev/null || continue
			archives[$stat[device]:$stat[inode]]=$entry
		done
	fi
	builtin zstat -L -H stat -- "$directory/package.json" 2>/dev/null || return 1
	key=$stat[device]:$stat[inode]
	cache_root=${archives[$key]-}
	[[ -n $cache_root && $cache_root/package.json -ef $directory/package.json ]]
}

# Only a dependency may share an inode with its exact cache counterpart.
# The global manifest, locks, settings and receipts remain single-link files.
function __dotfiles_bun_file()
{
	local file=$directory/$1 cached REPLY
	local -A info
	[[ $1 != /* && $1 != */ && $1 != *[[:cntrl:]:]* && /$1/ != */(\.\.|\.)/* ]] &&
		__dotfiles_package_path "${file:h}" && [[ -r $file ]] &&
		builtin zstat -L -H info -- "$file" 2>/dev/null || return 1
	if (( info[nlink] == 1 )); then
		__dotfiles_cache_object "$file" file || return 1
	else
		(( info[nlink] == 2 && info[uid] == EUID && !(info[mode] & 8#22) &&
			(info[mode] & 8#170000) == 8#100000 )) || return 1
		[[ $release == [0-9][a-zA-Z0-9.+-]# ]] || return 1
		if [[ -z $cache_root ]]; then
			if [[ $source_kind == archive ]]; then
				__dotfiles_bun_archive_cache || {
					conflict='unsupported or unverifiable Bun archive cache layout'
					return 1
				}
			else
				cache_root=$cache/$package@$release
				[[ -d $cache_root ]] || cache_root+=@@@1
			fi
		fi
		cached=$cache_root/$1
		__dotfiles_package_path "${cached:h}" && [[ ! -L $cached && $file -ef $cached ]] || return 1
		snapshot+=$'\n'"cache $cached $info[device]:$info[inode]"
	fi
	__dotfiles_package_stamp "$file" || return 1
	snapshot+=$'\n'"$file $REPLY"
}

function __dotfiles_bun_dependency()
{
	local directory row name relative package release cache_root='' expected=$owner
	local -i invalid=0
	local -a match
	# Match an explicit npm alias with a package name and optional tag or simple range.
	local alias_pattern='^npm:((@[A-Za-z0-9_-][A-Za-z0-9_.-]*/)?[A-Za-z0-9_-][A-Za-z0-9_.-]*)(@([~^]?[0-9]+([.][0-9]+){0,2}|[A-Za-z][A-Za-z0-9_.-]*|[*]))?$'
	case $source_kind in
		(registry|archive) ;;
		(npm:*) [[ $source_kind =~ $alias_pattern ]] || return 1; expected=$match[1] ;;
		(*) return 1 ;;
	esac
	local -A info
	local -a reply
	directory=$store/node_modules/$owner
	__dotfiles_package_path "$directory" &&
		builtin zstat -L -H info -- "$directory/package.json" 2>/dev/null &&
		(( info[uid] == EUID && !(info[mode] & 8#22) && (info[mode] & 8#170000) == 8#100000 &&
		   info[nlink] <= 2 )) && __dotfiles_metadata bin "$directory/package.json" || return 1
	package=${reply[1]%%$'\t'*} release=${reply[1]#*$'\t'}
	[[ $package == "$expected" && $package != - ]] || {
		conflict+="${conflict:+, }Bun dependency name missing or inconsistent"
		return 1
	}
	shift reply
	__dotfiles_bun_file package.json || return 1
	for row in "${reply[@]}"; do
		name=${row%%$'\t'*} relative=${row#*$'\t'}
		relative=${relative#./}
		__dotfiles_package_link "$name" && __dotfiles_bun_file "$relative" &&
			__dotfiles_package_claim "$owner" "$name" "$directory/$relative" || invalid=1
	done
	return $invalid
}

function __dotfiles_bun_inventory()
{
	local manifest=$store/package.json owner entry dependency source_kind
	local -a reply dependencies
	local -A archives
	local -i indexed=0 invalid=0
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
	for dependency in "${dependencies[@]}"; do
		owner=${dependency%%$'\t'*} source_kind=${dependency#*$'\t'}
		[[ $owner == (@[a-zA-Z0-9_-][a-zA-Z0-9_.-]#/|)[a-zA-Z0-9_-][a-zA-Z0-9_.-]# ]] || return 1
		if ! __dotfiles_bun_dependency; then
			[[ $1 == status ]] || return 1
			invalid=1
		fi
	done
	return $invalid
}

function __dotfiles_package_inventory()
{
	local manager=$1 entry link REPLY
	local -a target
	local -a before after
	count=0 owners=() snapshot='' conflict='' store='' bin='' cache='' config=''
	__dotfiles_package_settings "$manager" "${2-}" || {
		[[ -n $conflict ]] || conflict='unsafe or unknown settings or paths'
		return 1
	}
	before=("$store"/*(ND) "$bin"/*(ND))
	__dotfiles_${manager}_inventory "${2-}" || {
		[[ -n $conflict ]] || conflict='unknown metadata, duplicate claim or invalid link'
		return 1
	}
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
			__dotfiles_package_display "$entry"
			if [[ -z $conflict ]]; then
				conflict="mixed bin, preserve unrelated files and inspect ownership: $REPLY"
			else
				conflict+=", $REPLY"
			fi
		fi
	done
	after=("$store"/*(ND) "$bin"/*(ND))
	[[ "${(pj:\0:)before}" == "${(pj:\0:)after}" ]] || { conflict='inventory changed'; return 1; }
	[[ -z $conflict || ${2-} == status ]]
}
