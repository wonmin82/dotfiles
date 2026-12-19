# Antidote declarations, grouped by when Zsh needs the generated code.
function __dotfiles_macos() { [[ $_SYSENV_OS == macos ]]; }
function __dotfiles_ubuntu() { [[ $_SYSENV_DIST == ubuntu ]]; }
function __dotfiles_omz_sudo() { __dotfiles_macos || __dotfiles_ubuntu; }
function __dotfiles_tmux() { (( $+commands[tmux] )); }
function __dotfiles_docker() { (( $+commands[docker] )); }
function __dotfiles_ollama() { (( $+commands[ollama] )); }
function __dotfiles_lscolors() { (( ${terminfo[colors]:-0} >= 256 )); }
function __dotfiles_synology() { [[ $_SYSENV_DIST == synologydsm ]]; }
function __dotfiles_liquidprompt() { ! __dotfiles_synology; }
function __dotfiles_tmux_metrics() { __dotfiles_tmux && ! __dotfiles_macos && ! __dotfiles_synology; }
# homebrew.zsh initialized this installation, and PATH and the Homebrew
# variables still describe it, so the brew plugin finds brew and its prefix.
function __dotfiles_homebrew()
{
	[[ -n ${_dotfiles_homebrew_prefix-} ]] && (( $+functions[__dotfiles_homebrew_matches] )) &&
		__dotfiles_homebrew_matches "$_dotfiles_homebrew_prefix"
}
# The brew plugin can add Homebrew's sbin and completion directories itself.
# Restore PATH and FPATH as homebrew.zsh left them, including whether each is
# set and exported.
function __dotfiles_homebrew_before()
{
	typeset -ga _dotfiles_homebrew_paths=("${path[@]}") _dotfiles_homebrew_fpaths=("${fpath[@]}")
	typeset -ga _dotfiles_homebrew_types=("${(t)PATH-}" "${(t)FPATH-}")
}
function __dotfiles_homebrew_after()
{
	local name type
	path=("${_dotfiles_homebrew_paths[@]}") fpath=("${_dotfiles_homebrew_fpaths[@]}")
	for name type in PATH "${_dotfiles_homebrew_types[1]-}" FPATH "${_dotfiles_homebrew_types[2]-}"; do
		if [[ -z $type ]]; then
			unset "$name"
		elif [[ $type == *-export* ]]; then
			export "$name"
		else
			typeset -g +x "$name"
		fi
	done
	unset _dotfiles_homebrew_paths _dotfiles_homebrew_fpaths _dotfiles_homebrew_types
}

# Use the same paths for the official declarations and for checking missing
# targets, which Antidote can render successfully for an existing checkout.
# The predicate selects the bundles to install. A conditional annotation
# replaces it as the condition for loading.
function __dotfiles_add_bundles()
{
	local repo=$1 predicate=$2 annotations=$3 entry
	shift 3
	if [[ -z $predicate ]] || "$predicate"; then
		[[ " $annotations" == *' conditional:'* || -z $predicate ]] ||
			annotations+="${annotations:+ }conditional:$predicate"
		for entry; do
			bundles+=("$repo path:$entry${annotations:+ $annotations}")
			bundle_repos+=("$repo")
			bundle_paths+=("$entry")
		done
	fi
}

function __dotfiles_bundles()
{
	case $1 in
		completion)
			__dotfiles_add_bundles "$omz" '' 'kind:fpath' lib
			__dotfiles_add_bundles trapd00r/LS_COLORS '' \
				'conditional:__dotfiles_lscolors' lscolors.sh
			# The brew plugin defines aliases and brews and does not need compdef.
			# macOS installs it, but it loads only for the installation that
			# homebrew.zsh verified, so it never runs brew shellenv or brew
			# --prefix itself, and PATH and fpath stay as they were.
			__dotfiles_add_bundles "$omz" __dotfiles_macos \
				'conditional:__dotfiles_homebrew pre:__dotfiles_homebrew_before post:__dotfiles_homebrew_after' \
				plugins/brew/brew.plugin.zsh
			__dotfiles_add_bundles "$omz" __dotfiles_macos 'kind:fpath' plugins/macos
			__dotfiles_add_bundles "$omz" __dotfiles_docker \
				'kind:fpath pre:__dotfiles_docker_completion_cache' plugins/docker/completions
			# The _ollama file registers with compinit. The startup script
			# only adds the path and registers the same completion.
			__dotfiles_add_bundles "$ollama" __dotfiles_ollama 'branch:main kind:fpath' .
			# The upstream script builds and runs sudo. Prepare the source only.
			__dotfiles_add_bundles "$tmux_metrics" __dotfiles_tmux_metrics 'kind:clone' .
			;;
		plugins)
			__dotfiles_add_bundles "$omz" '' '' lib \
				plugins/git/git.plugin.zsh plugins/gitignore/gitignore.plugin.zsh plugins/screen/screen.plugin.zsh
			__dotfiles_add_bundles "$omz" __dotfiles_tmux '' plugins/tmux/tmux.plugin.zsh
			__dotfiles_add_bundles "$omz" __dotfiles_omz_sudo '' plugins/sudo/sudo.plugin.zsh
			__dotfiles_add_bundles "$omz" __dotfiles_ubuntu '' \
				plugins/command-not-found/command-not-found.plugin.zsh plugins/debian/debian.plugin.zsh
			__dotfiles_add_bundles "$omz" __dotfiles_macos '' \
				plugins/macos/macos.plugin.zsh plugins/gnu-utils/gnu-utils.plugin.zsh
			__dotfiles_add_bundles "$omz" __dotfiles_docker '' plugins/docker/docker.plugin.zsh
			__dotfiles_add_bundles akarzim/zsh-docker-aliases __dotfiles_docker '' docker-aliases.plugin.zsh
			__dotfiles_add_bundles "$omz" __dotfiles_synology '' themes/risto.zsh-theme
			__dotfiles_add_bundles liquidprompt/liquidprompt __dotfiles_liquidprompt '' liquidprompt.plugin.zsh
			;;
		editor)
			__dotfiles_add_bundles zsh-users/zsh-autosuggestions '' '' zsh-autosuggestions.zsh
			__dotfiles_add_bundles zsh-users/zsh-syntax-highlighting '' '' zsh-syntax-highlighting.zsh
			;;
	esac
}
