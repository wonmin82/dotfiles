# Antidote declarations, grouped by when Zsh needs the generated code.
# Shared predicates filter preparation and appear in the static loader.
function __dotfiles_macos() { [[ $_SYSENV_OS == macos ]]; }
function __dotfiles_ubuntu() { [[ $_SYSENV_DIST == ubuntu ]]; }
function __dotfiles_omz_sudo() { __dotfiles_macos || __dotfiles_ubuntu; }
function __dotfiles_tmux() { (( $+commands[tmux] )); }
function __dotfiles_docker() { (( $+commands[docker] )); }
function __dotfiles_ollama() { (( $+commands[ollama] )); }
function __dotfiles_synology() { [[ $_SYSENV_DIST == synologydsm ]]; }
function __dotfiles_liquidprompt() { ! __dotfiles_synology; }

function __dotfiles_bundle_if()
{
	local predicate=$1 bundle
	shift
	if "$predicate"; then
		for bundle; do
			bundles+=("$bundle conditional:$predicate")
		done
	fi
}

function __dotfiles_bundles()
{
	local omz=ohmyzsh/ohmyzsh ollama='ocodo/ollama_zsh_completion branch:main'
	case $1 in
		completion)
			bundles=("$omz path:lib kind:fpath")
			__dotfiles_bundle_if __dotfiles_macos "$omz path:plugins/macos kind:fpath"
			__dotfiles_bundle_if __dotfiles_docker \
				"$omz path:plugins/docker/completions kind:fpath pre:__dotfiles_docker_completion_cache"
			__dotfiles_bundle_if __dotfiles_ollama "$ollama kind:fpath"
			;;
		plugins)
			bundles=(
				"$omz path:lib/functions.zsh"
				"$omz path:lib/clipboard.zsh"
				"$omz path:lib/async_prompt.zsh"
				"$omz path:lib/git.zsh"
				"$omz path:lib/termsupport.zsh"
				"$omz path:plugins/git/git.plugin.zsh"
				"$omz path:plugins/gitignore/gitignore.plugin.zsh"
				"$omz path:plugins/screen/screen.plugin.zsh"
			)
			__dotfiles_bundle_if __dotfiles_tmux "$omz path:plugins/tmux/tmux.plugin.zsh"
			__dotfiles_bundle_if __dotfiles_omz_sudo "$omz path:plugins/sudo/sudo.plugin.zsh"
			__dotfiles_bundle_if __dotfiles_ubuntu \
				"$omz path:plugins/command-not-found/command-not-found.plugin.zsh" \
				"$omz path:plugins/debian/debian.plugin.zsh"
			__dotfiles_bundle_if __dotfiles_macos \
				"$omz path:plugins/macos/macos.plugin.zsh" \
				"$omz path:plugins/brew/brew.plugin.zsh" \
				"$omz path:plugins/gnu-utils/gnu-utils.plugin.zsh"
			__dotfiles_bundle_if __dotfiles_docker \
				"$omz path:plugins/docker/docker.plugin.zsh" \
				'akarzim/zsh-docker-aliases path:docker-aliases.plugin.zsh'
			__dotfiles_bundle_if __dotfiles_ollama \
				"$ollama path:ollama_zsh_completion.plugin.zsh"
			__dotfiles_bundle_if __dotfiles_synology "$omz path:themes/risto.zsh-theme"
			__dotfiles_bundle_if __dotfiles_liquidprompt 'liquidprompt/liquidprompt path:liquidprompt.plugin.zsh'
			;;
		autosuggestions) bundles=('zsh-users/zsh-autosuggestions path:zsh-autosuggestions.zsh') ;;
		highlighting) bundles=('zsh-users/zsh-syntax-highlighting path:zsh-syntax-highlighting.zsh') ;;
		metrics)
			# The upstream Zsh script builds and runs sudo. Retain the source
			# checkout and leave binary installation to the user.
			bundles=()
			if __dotfiles_tmux && ! __dotfiles_macos && ! __dotfiles_synology; then
				bundles=(thewtex/tmux-mem-cpu-load)
			fi
			;;
	esac
}
