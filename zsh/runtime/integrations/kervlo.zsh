# Add the optional Kervlo executable and manual paths through its official CLI.
# .zshenv sources this file once per shell, after the standard user paths and
# Cargo and before ~/.zshenv.local. Run kervlo shellenv zsh yourself to retry.
() {
	emulate -L zsh
	local cli="$HOME/.local/bin/kervlo" bin="$HOME/.local/kervlo/active/bin"
	local man="$HOME/.local/kervlo/active/share/man" code
	local -a original_path

	# Automatic integration supports macOS and Linux. Synology DSM keeps its
	# existing environment. Native package support is Kervlo's own check.
	case $OSTYPE in
		darwin*|linux*) ;;
		*) return 0 ;;
	esac
	[[ ! -e /etc/synoinfo.conf ]] || return 0
	# Inherited exact components need no new validation.
	(( ! ${path[(Ie)$bin]} || ! ${manpath[(Ie)$man]} )) || return 0
	# Use only the official CLI link. A missing or broken link skips integration.
	[[ -f $cli && -x $cli ]] || return 0
	original_path=("${path[@]}")
	if ! code=$("$cli" shellenv zsh </dev/null 2>/dev/null); then
		# Output from a failed generator is never evaluated.
		[[ ! -o interactive ]] ||
			print -ru2 -- 'dotfiles: kervlo shellenv failed; PATH and MANPATH are unchanged. Run kervlo shellenv zsh for details.'
		return 0
	fi
	if ! eval "$code" 2>/dev/null; then
		[[ ! -o interactive ]] ||
			print -ru2 -- 'dotfiles: kervlo shellenv evaluation failed; PATH or MANPATH may be partly updated.'
		return 0
	fi
	# Keep an inherited Kervlo entry in place. Move only an entry added here
	# ahead of the standard user, Cargo, Homebrew and system directories.
	if (( ! ${original_path[(Ie)$bin]} && ${path[(Ie)$bin]} )); then
		path=("${(@)path:#$bin}")
		__dotfiles_path_insert "$bin"
	fi
}
