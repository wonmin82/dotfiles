#!/usr/bin/env bash
# shellcheck disable=SC2154 # Platform is set by collect_targets.

file zsh/runtime/environment/platform.zsh .zsh/runtime/environment/platform.zsh
file zsh/runtime/environment/variables.zsh .zsh/runtime/environment/variables.zsh
file zsh/runtime/plugins/bundles.zsh .zsh/runtime/plugins/bundles.zsh
file zsh/runtime/plugins/commands.zsh .zsh/runtime/plugins/commands.zsh
file zsh/runtime/plugins/editor.zsh .zsh/runtime/plugins/editor.zsh
file zsh/runtime/plugins/load.zsh .zsh/runtime/plugins/load.zsh
file zsh/runtime/plugins/maintenance.zsh .zsh/runtime/plugins/maintenance.zsh
file zsh/runtime/plugins/prepare.zsh .zsh/runtime/plugins/prepare.zsh
file zsh/runtime/plugins/state.zsh .zsh/runtime/plugins/state.zsh
file zsh/runtime/completion/cache.zsh .zsh/runtime/completion/cache.zsh
file zsh/runtime/maintenance/lock.zsh .zsh/runtime/maintenance/lock.zsh
file zsh/runtime/completion/init.zsh .zsh/runtime/completion/init.zsh
file zsh/runtime/completion/commands.zsh .zsh/runtime/completion/commands.zsh
file zsh/runtime/completion/maintenance.zsh .zsh/runtime/completion/maintenance.zsh
file zsh/runtime/completion/styles.zsh .zsh/runtime/completion/styles.zsh
file zsh/runtime/terminal/prompt.zsh .zsh/runtime/terminal/prompt.zsh
file zsh/runtime/terminal/settings.zsh .zsh/runtime/terminal/settings.zsh
file zsh/runtime/terminal/colors.zsh .zsh/runtime/terminal/colors.zsh
file zsh/runtime/terminal/zle.zsh .zsh/runtime/terminal/zle.zsh
file zsh/runtime/shell/history.zsh .zsh/runtime/shell/history.zsh
file zsh/runtime/shell/options.zsh .zsh/runtime/shell/options.zsh
file zsh/runtime/shell/session.zsh .zsh/runtime/shell/session.zsh
file zsh/runtime/integrations/cli.zsh .zsh/runtime/integrations/cli.zsh
file zsh/runtime/integrations/kervlo.zsh .zsh/runtime/integrations/kervlo.zsh
file zsh/runtime/integrations/mise.zsh .zsh/runtime/integrations/mise.zsh
file zsh/runtime/integrations/python.zsh .zsh/runtime/integrations/python.zsh
file zsh/runtime/environment/trust.zsh .zsh/runtime/environment/trust.zsh
file zsh/runtime/integrations/bun.zsh .zsh/runtime/integrations/bun.zsh
file zsh/runtime/maintenance/packages.zsh .zsh/runtime/maintenance/packages.zsh
file zsh/runtime/maintenance/inventory.zsh .zsh/runtime/maintenance/inventory.zsh
file zsh/runtime/maintenance/metadata.py .zsh/runtime/maintenance/metadata.py
file zsh/runtime/integrations/uv.zsh .zsh/runtime/integrations/uv.zsh
file zsh/runtime/commands/aliases.zsh .zsh/runtime/commands/aliases.zsh
file zsh/runtime/commands/maintenance.zsh .zsh/runtime/commands/maintenance.zsh
file zsh/runtime/commands/mc.zsh .zsh/runtime/commands/mc.zsh
file zsh/runtime/commands/tools.zsh .zsh/runtime/commands/tools.zsh

if [[ $manifest_platform == macos ]]; then
    file zsh/runtime/integrations/homebrew.zsh .zsh/runtime/integrations/homebrew.zsh
    file zsh/runtime/integrations/iterm2.zsh .zsh/runtime/integrations/iterm2.zsh
    file zsh/runtime/commands/iterm2_apply_colors.py .local/libexec/dotfiles/iterm2_apply_colors.py
else
    for terminal in xterm-256color screen-256color tmux-256color; do
        for mapping in ubuntu-linux-gnu pc-linux-gnu apple-darwin26.0; do
            file "zsh/keymaps/$terminal-$mapping" ".zsh/.zkbd/$terminal-$mapping"
        done
        link ".zsh/.zkbd/$terminal-ubuntu-linux-gnu" ".zsh/.zkbd/$terminal-unknown-linux-gnu"
    done
fi

if [[ $manifest_platform == macos ]]; then
    file zsh/startup/zprofile.macos.zsh .zsh/.zprofile
fi
file zsh/startup/zshrc.zsh .zsh/.zshrc
app_files common/.config/atuin/config.toml common/.config/bat/config
if [[ $manifest_platform != synology ]]; then
    xdg_file common/.config/liquidpromptrc liquidpromptrc
fi
file zsh/startup/profile.synology.sh .profile synology-login
file zsh/startup/zshenv.zsh .zshenv macos-loader
