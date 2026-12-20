#!/usr/bin/env bash

initial vim/.vimrc.local .vimrc.local
initial vim/coc-settings.json .vim/coc-settings.json

runtime_source=vim/runtime
runtime_destination=.vim/dotvim
# Keep the startup modules in sync with vim/.vimrc. Validate the bundled
# formatter, session and completion support that those modules depend on.
for runtime_path in config/{paths,terminal,plugins,options,appearance,filetypes,tags,mappings,project,explorer,git,navigation,search,sessions,editing,languages,coc,formatting}.vim \
    config/clang-format/legacy.vim autoload/dotvim/{format,session}.vim autoload/xolox/session.vim coc.vim; do
    require_source "$runtime_source/$runtime_path" "$runtime_destination/$runtime_path"
done
tree "$runtime_source" "$runtime_destination"
file vim/.vimrc .vimrc
