#!/usr/bin/env bash
# Run only in the disposable Ubuntu container, with the checkout mounted read-only.
set -euo pipefail
[[ -f /.dockerenv && -r /src/install-ubuntu-config.sh ]]
useradd -m dotfiles-test
user_home=/home/dotfiles-test
installer=/src/install-ubuntu-config.sh
run_user() { runuser -u dotfiles-test -- /bin/bash "$installer" "$@"; }
run_system() { HOME=/tmp/ignored SUDO_USER=dotfiles-test /bin/bash "$installer" --system "$@"; }

mkdir -p /etc/fonts
printf 'existing system config\n' > /etc/fonts/local.conf
printf 'existing user config\n' > "$user_home/.gitconfig"
chmod 600 "$user_home/.gitconfig"
chown dotfiles-test:dotfiles-test "$user_home/.gitconfig"

if /bin/bash "$installer"; then exit 1; fi
if run_user --system; then exit 1; fi
preview=$(run_system --force --dry-run)
[[ $preview == *'[DRY-RUN] [OVERWRITE]'* && ! -e /var/backups/dotfiles && ! -e /tmp/ignored ]]
[[ $(cat /etc/fonts/local.conf) == 'existing system config' ]]
[[ ! -e $user_home/.inputrc && ! -e /root/.config/pip/pip.conf ]]

# Each invocation owns only its own scope.
user_result=$(run_user --force)
[[ $(grep -c '^==> Installation summary' <<< "$user_result") == 1 ]]
cmp "$user_home/.gitconfig" /src/common/.gitconfig
[[ $(stat -c '%U:%G %a' "$user_home/.gitconfig") == 'dotfiles-test:dotfiles-test 600' ]]
[[ $(cat /etc/fonts/local.conf) == 'existing system config' ]]
[[ ! -e /root/.config/pip/pip.conf ]]
mv "$user_home/.inputrc" "$user_home/inputrc.before"
mkdir "$user_home/.inputrc"

chmod 600 /etc/fonts/local.conf
system_result=$(run_system --force)
[[ $(grep -c '^==> Installation summary' <<< "$system_result") == 1 ]]
cmp /etc/fonts/local.conf /src/ubuntu/local.conf
cmp /etc/apt/apt.conf.d/99retries /src/ubuntu/apt.conf.d/99retries
cmp /root/.config/pip/pip.conf /src/common/.config/pip/pip.conf
cmp /root/.config/fontconfig/fonts.conf /src/ubuntu/fonts.conf
[[ $(stat -c '%u:%g %a' /etc/fonts/local.conf) == '0:0 644' ]]
[[ $(stat -c '%u:%g %a' /var/backups/dotfiles) == '0:0 700' ]]
[[ -d $user_home/.inputrc ]]
user_backup=("$user_home"/.dotfiles-backup/run.*/home/.gitconfig)
system_backup=(/var/backups/dotfiles/run.*/system/etc/fonts/local.conf)
[[ $(cat "${user_backup[0]}") == 'existing user config' ]]
[[ $(cat "${system_backup[0]}") == 'existing system config' ]]
[[ $(stat -c '%a' "${system_backup[0]}") == 600 ]]

printf 'second system config\n' > /etc/fonts/local.conf
chmod 755 /var/backups/dotfiles
if run_system --force; then exit 1; fi
[[ $(cat /etc/fonts/local.conf) == 'second system config' ]]
chmod 700 /var/backups/dotfiles
rm /etc/fonts/local.conf
ln -s /etc/passwd /etc/fonts/local.conf
if run_system --force; then exit 1; fi
[[ $(readlink /etc/fonts/local.conf) == /etc/passwd ]]
