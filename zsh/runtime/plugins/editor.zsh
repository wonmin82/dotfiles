# Autosuggestions and highlighting see the final widgets and bindings.
if [[ -n ${_dotfiles_bundle_editor-} ]]; then
	builtin eval "$_dotfiles_bundle_editor" || :
fi
unset _dotfiles_bundle_editor

return 0
