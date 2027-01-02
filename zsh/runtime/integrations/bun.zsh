# Leave native, plugin and user completions alone. A future PATH change
# can make Bun available, so resolve it only on direct demand.
[[ -o interactive ]] && (( $+functions[compdef] && $+_comps &&
	! $+_comps[bun] && ! $+functions[_bun] && ! $+functions[__dotfiles_bun_complete] )) || return 0

function __dotfiles_bun_direct()
{
	local exe REPLY provider version identity script
	local definition='(^|[[:space:]])(function[[:space:]]+_bun([[:space:]]|[(])|_bun[[:space:]]*[(][[:space:]]*[)])'
	[[ ${_comps[bun]-} == __dotfiles_bun_complete ]] || return 1
	local -x SHELL=zsh MISE_AUTO_INSTALL=false MISE_OFFLINE=true
	(( ! $+aliases[bun] && ! $+galiases[bun] && ! $+functions[bun] )) || return 1
	(( $+functions[__dotfiles_auto_tool] )) && __dotfiles_auto_tool bun || return 1
	exe=$REPLY
	if [[ -z ${_dotfiles_bun_id-} ]]; then
		(( ! $+functions[_bun] && ! $+functions[__dotfiles_bun_load] && ! ${+_dotfiles_bun_attempted} )) || return 1
		typeset -g _dotfiles_bun_attempted=1
		if (( ! $+functions[__dotfiles_tool_provider] )); then
			local trust=${functions_source[__dotfiles_bun_direct]:A:h:h}/environment/trust.zsh
			[[ -s $trust ]] && builtin source "$trust" || return 1
		fi
		(( $+functions[__dotfiles_tool_provider] )) && __dotfiles_tool_provider bun "$exe" || return 1
		typeset -g _dotfiles_bun_id=$identity
		script=$(command "$exe" completions zsh </dev/null 2>/dev/null) || return 1
		[[ ${script%%$'\n'*} == '#compdef bun' && $script =~ $definition ]] || return 1
		# Zsh parses function bodies on assignment. Keep compdef changes
		# local to the loader, including a generated registration for bun.
		() {
			setopt localoptions noaliases
			local PATH=${exe:h}:$PATH
			local -A _comps=("${(@kv)_comps}")
			functions[__dotfiles_bun_load]=$script
			(( $+functions[__dotfiles_bun_load] )) || return 1
			{
				__dotfiles_bun_load
			} always {
				unfunction __dotfiles_bun_load
			}
		} 2>/dev/null || return 1
		[[ -n ${functions[_bun]-} ]] || return 1
		if [[ $functions[_bun] == *'__dotfiles_bun_complete'* ||
			  $functions[_bun] =~ '^[[:space:]]*_bun([[:space:]]|$)' ]]; then
			unfunction _bun
			return 1
		fi
		typeset -g _dotfiles_bun_body=$functions[_bun]
	fi
	# The generated code can query Bun again, even for cached completions.
	[[ ${functions[_bun]-} == "${_dotfiles_bun_body-}" && -n ${_dotfiles_bun_body-} &&
	   ${_comps[bun]-} == __dotfiles_bun_complete ]] &&
		(( $+functions[__dotfiles_tool_provider] && $+functions[__dotfiles_mise_identity] )) &&
		__dotfiles_tool_provider bun "$exe" && [[ $identity == "$_dotfiles_bun_id" ]] || return 1
	valid=1
	local FUNCNEST=$(( $#funcstack + 64 ))
	local -A _comps=("${(@kv)_comps}")
	local PATH=${exe:h}:$PATH
	_bun "$@"
}

function __dotfiles_bun_complete()
{
	(( ${comppostfuncs[(I)_zsh_autosuggest_capture_postcompletion]:-0} == 0 &&
	   ! ${_dotfiles_bun_busy:-0} )) || return 1
	local -i _dotfiles_bun_busy=1 valid=0 result=0
	__dotfiles_bun_direct "$@" || result=$?
	(( ! valid )) || return $result
	[[ ${_comps[bun]-} != __dotfiles_bun_complete ]] || unset '_comps[bun]'
	[[ -z ${compstate[context]-} ]] || _default "$@"
}

compdef __dotfiles_bun_complete bun
