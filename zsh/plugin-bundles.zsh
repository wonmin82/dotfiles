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

# Use the same paths for the official declarations and for checking missing
# targets, which Antidote can render successfully for an existing checkout.
function __dotfiles_add_bundles()
{
	local repo=$1 predicate=$2 annotations=$3 entry
	shift 3
	if [[ -z $predicate ]] || "$predicate"; then
		for entry; do
			bundles+=("$repo path:$entry${annotations:+ $annotations}${predicate:+ conditional:$predicate}")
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
			# The brew plugin adds its completion directory and defines aliases.
			# It does not need compdef, so include its paths in the audit.
			__dotfiles_add_bundles "$omz" __dotfiles_macos '' plugins/brew/brew.plugin.zsh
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
