#!/usr/bin/env bash

initial vim/.vimrc.local .vimrc.local
initial vim/coc-settings.json .vim/coc-settings.json
require_source vim/runtime/config/clang-format/legacy.vim
tree vim/runtime .vim/dotvim
file vim/.vimrc .vimrc
