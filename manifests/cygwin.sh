#!/usr/bin/env bash

for config in .bash_profile .bashrc .inputrc .startxwinrc .minttyrc .gitconfig .tmux.conf; do
    file "cygwin/$config" "$config"
done
