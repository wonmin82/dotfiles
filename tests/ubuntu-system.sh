#!/usr/bin/env bash
# Fixture for a disposable Ubuntu container with the checkout mounted at /src.
set -euo pipefail
[[ -f /.dockerenv && -r /src/install-ubuntu-config.sh && -z ${SUDO_UID-} ]]
useradd -m dotfiles-test
test_uid=$(id -u dotfiles-test)
test_gid=$(id -g dotfiles-test)
install_as_root() {
    SUDO_USER=dotfiles-test SUDO_UID=$test_uid SUDO_GID=$test_gid HOME=/tmp/ignored \
        /bin/bash /src/install-ubuntu-config.sh "$@"
}
mkdir -p /etc/fonts
printf 'existing system font config\n' > /etc/fonts/local.conf
printf 'existing user config\n' > /home/dotfiles-test/.gitconfig
chown "$test_uid:$test_gid" /home/dotfiles-test/.gitconfig

preview=$(install_as_root --system --force --dry-run)
[[ $preview == *'[DRY-RUN] [OVERWRITE]'* && ! -e /var/backups/dotfiles && ! -e /tmp/ignored ]]
[[ $(cat /etc/fonts/local.conf) == 'existing system font config' ]]
install_as_root
[[ $(cat /etc/fonts/local.conf) == 'existing system font config' ]]
[[ $(cat /home/dotfiles-test/.gitconfig) == 'existing user config' ]]
[[ ! -e /root/.config/pip/pip.conf ]]

result=$(install_as_root --system --force)
[[ $(grep -c '^==> Installation summary' <<< "$result") == 1 ]]
cmp /etc/fonts/local.conf /src/ubuntu/local.conf
cmp /etc/apt/apt.conf.d/99retries /src/ubuntu/apt.conf.d/99retries
cmp /root/.config/pip/pip.conf /src/common/.config/pip/pip.conf
cmp /home/dotfiles-test/.gitconfig /src/common/.gitconfig
[[ $(stat -c '%u:%g %a' /home/dotfiles-test/.gitconfig) == "$test_uid:$test_gid 644" ]]
[[ $(stat -c '%u:%g %a' /etc/fonts/local.conf) == "0:0 644" ]]
[[ $(stat -c '%u:%g %a' /var/backups/dotfiles) == "0:0 700" ]]
user_backup=(/home/dotfiles-test/.dotfiles-backup/run.*/home/.gitconfig)
system_backup=(/var/backups/dotfiles/run.*/system/etc/fonts/local.conf)
[[ $(cat "${user_backup[0]}") == 'existing user config' ]]
[[ $(cat "${system_backup[0]}") == 'existing system font config' ]]

rm /etc/fonts/local.conf
ln -s /etc/passwd /etc/fonts/local.conf
if install_as_root --system --force; then exit 1; fi
[[ $(readlink /etc/fonts/local.conf) == /etc/passwd ]]
rm /etc/fonts/local.conf
mkdir /etc/fonts/local.conf
if install_as_root --system; then exit 1; fi
[[ -d /etc/fonts/local.conf ]]
