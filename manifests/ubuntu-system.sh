#!/usr/bin/env bash

system_file ubuntu/local.conf /etc/fonts/local.conf
for config in preferences.d/{ppa,runit,docker,llvm} apt.conf.d/{99dpkg-options,99retries}; do
    system_file "ubuntu/$config" "/etc/apt/$config"
done
