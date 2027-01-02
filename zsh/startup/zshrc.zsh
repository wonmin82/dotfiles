#*****************************************
#*                                       *
#*                .zshrc                 *
#*                                       *
#*            by Wonmin Jung             *
#*          wonmin82@gmail.com           *
#*      https://github.com/wonmin82      *
#*                                       *
#*****************************************

[[ -o interactive ]] || return 0
(( ! ${+_dotfiles_zsh_status} )) || return "$_dotfiles_zsh_status"
# A second source must not rerun an interrupted startup.
typeset -gi _dotfiles_zsh_status=1
typeset -i _dotfiles_startup_error=0

_dotfiles_runtime="${ZDOTDIR-$HOME}/runtime"

# Check only the required stages before any interactive initialization.
for _dotfiles_stage in \
	environment/platform.zsh terminal/settings.zsh terminal/colors.zsh plugins/prepare.zsh \
	completion/init.zsh plugins/load.zsh terminal/prompt.zsh completion/styles.zsh \
	terminal/zle.zsh shell/options.zsh shell/history.zsh environment/variables.zsh \
	integrations/uv.zsh integrations/python.zsh commands/maintenance.zsh commands/tools.zsh \
	commands/aliases.zsh commands/mc.zsh shell/session.zsh plugins/editor.zsh; do
	if [[ ! -f $_dotfiles_runtime/$_dotfiles_stage || ! -r $_dotfiles_runtime/$_dotfiles_stage ||
		  ! -s $_dotfiles_runtime/$_dotfiles_stage ]]; then
		print -ru2 -- "dotfiles: required Zsh module $_dotfiles_runtime/$_dotfiles_stage is missing, unreadable or empty. Restore it with the dotfiles installer and start a new Zsh session."
		unset _dotfiles_runtime _dotfiles_stage _dotfiles_startup_error
		return "$_dotfiles_zsh_status"
	fi
done

function __dotfiles_finalize_startup()
{
	if [[ -n ${_dotfiles_stage-} ]]; then
		print -ru2 -- "dotfiles: could not load required Zsh module $_dotfiles_runtime/$_dotfiles_stage. Restore it with the dotfiles installer and start a new Zsh session."
	else
		_dotfiles_zsh_status=$_dotfiles_startup_error
	fi
	unset _dotfiles_runtime _dotfiles_stage _dotfiles_startup_error _dotfiles_mise_wanted \
		_dotfiles_fzf_previous_chords _dotfiles_omz_root _dotfiles_bundle_{completion,plugins,editor}
	unfunction __dotfiles_finalize_startup
}

# Keep each required source at the top level. A conditional list can suppress
# ZERR, ERR_RETURN and ERR_EXIT, and a surrounding loop can consume ERR_RETURN.
_dotfiles_stage=environment/platform.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }

# Non-login interactive shells also need the macOS Homebrew environment.
if [[ $_SYSENV_OS == macos && -r $_dotfiles_runtime/integrations/homebrew.zsh ]]; then
	builtin source "$_dotfiles_runtime/integrations/homebrew.zsh"
fi

_dotfiles_stage=terminal/settings.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }
_dotfiles_stage=terminal/colors.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }
_dotfiles_stage=plugins/prepare.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }
typeset -i _dotfiles_cache_ready=0
if [[ -s $_dotfiles_runtime/completion/cache.zsh ]] &&
		builtin source "$_dotfiles_runtime/completion/cache.zsh"; then
	_dotfiles_cache_ready=1
else
	print -ru2 -- 'dotfiles: restore completion/cache.zsh with the dotfiles installer. Using uncached completion.'
fi
_dotfiles_stage=completion/init.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }
unset _dotfiles_cache_ready
if [[ ! -s $_dotfiles_runtime/completion/commands.zsh ]] ||
		! builtin source "$_dotfiles_runtime/completion/commands.zsh"; then
	print -ru2 -- 'dotfiles: restore completion/commands.zsh with the dotfiles installer and start a new Zsh session.'
fi
_dotfiles_stage=plugins/load.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }
_dotfiles_stage=terminal/prompt.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }
_dotfiles_stage=completion/styles.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }

if [[ $_SYSENV_OS == macos && -r $_dotfiles_runtime/integrations/iterm2.zsh ]]; then
	builtin source "$_dotfiles_runtime/integrations/iterm2.zsh"
fi

_dotfiles_stage=terminal/zle.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }
_dotfiles_stage=shell/options.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }
_dotfiles_stage=shell/history.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }
_dotfiles_stage=environment/variables.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }

if (( _dotfiles_mise_wanted )); then
	if [[ -f $_dotfiles_runtime/integrations/mise.zsh && -r $_dotfiles_runtime/integrations/mise.zsh ]]; then
		builtin source "$_dotfiles_runtime/integrations/mise.zsh" || :
	else
		print -ru2 -- "dotfiles: $_dotfiles_runtime/integrations/mise.zsh is missing, so mise is not activated. Restore it with the dotfiles installer and start a new Zsh session."
		_dotfiles_startup_error=1
	fi
fi
unset _dotfiles_mise_wanted
__dotfiles_configure_manpager

_dotfiles_stage=integrations/uv.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }
if [[ -s $_dotfiles_runtime/integrations/bun.zsh ]]; then
	builtin source "$_dotfiles_runtime/integrations/bun.zsh" || :
fi
_dotfiles_stage=integrations/python.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }
_dotfiles_stage=commands/maintenance.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }
_dotfiles_stage=commands/tools.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }
_dotfiles_stage=commands/aliases.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }
_dotfiles_stage=commands/mc.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }
_dotfiles_stage=shell/session.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }

if [[ -r $_dotfiles_runtime/integrations/cli.zsh ]]; then
	builtin source "$_dotfiles_runtime/integrations/cli.zsh"
fi
__dotfiles_finalize_ls_colors

_dotfiles_stage=plugins/editor.zsh
builtin source "$_dotfiles_runtime/$_dotfiles_stage"
(( $? == 0 )) || { __dotfiles_finalize_startup; return "$_dotfiles_zsh_status"; }

unset _dotfiles_stage
__dotfiles_finalize_startup
return "$_dotfiles_zsh_status"
