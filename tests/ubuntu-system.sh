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

# An invalid user plan must fail before the first privileged backup.
mkdir /home/dotfiles-test/.bash_aliases
if install_as_root --system --force; then exit 1; fi
[[ ! -e /var/backups/dotfiles && ! -e /home/dotfiles-test/.inputrc ]]
[[ $(cat /etc/fonts/local.conf) == 'existing system font config' ]]
rmdir /home/dotfiles-test/.bash_aliases

# System preflight also runs before any user publication.
mv /etc/fonts/local.conf /etc/fonts/local.original
ln -s /etc/passwd /etc/fonts/local.conf
if install_as_root --system --force; then exit 1; fi
[[ ! -e /home/dotfiles-test/.inputrc && ! -e /home/dotfiles-test/.dotfiles-backup ]]
rm /etc/fonts/local.conf
mv /etc/fonts/local.original /etc/fonts/local.conf

# A root-only directory in the user scope must be rejected by the user probe.
mkdir -m 0700 /home/dotfiles-test/.config
if install_as_root --system --force; then exit 1; fi
[[ ! -e /var/backups/dotfiles && ! -e /home/dotfiles-test/.inputrc ]]
rmdir /home/dotfiles-test/.config

# A backup-root safety failure on either side must precede publication.
mkdir -m 0755 /home/dotfiles-test/.dotfiles-backup
chown "$test_uid:$test_gid" /home/dotfiles-test/.dotfiles-backup
if install_as_root --system --force; then exit 1; fi
[[ ! -e /var/backups/dotfiles && ! -e /home/dotfiles-test/.inputrc ]]
[[ $(cat /home/dotfiles-test/.gitconfig) == 'existing user config' ]]
rmdir /home/dotfiles-test/.dotfiles-backup
mkdir -m 0755 /var/backups/dotfiles
if install_as_root --system --force; then exit 1; fi
[[ ! -e /home/dotfiles-test/.inputrc ]]
[[ $(cat /etc/fonts/local.conf) == 'existing system font config' ]]
rmdir /var/backups/dotfiles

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


# This root-only test environment can inject a failure from a canonical system
# command after the user phase, without adding an installer test interface.
rmdir /etc/fonts/local.conf
printf 'second system version\n' > /etc/fonts/local.conf
printf 'second user version\n' > /home/dotfiles-test/.gitconfig
mv /usr/bin/mv /usr/bin/mv.dotfiles-test
cat > /usr/bin/mv <<'SH'
#!/bin/sh
for argument do
    [ "$argument" != /etc/fonts/local.conf ] || exit 65
done
exec /usr/bin/mv.dotfiles-test "$@"
SH
chmod +x /usr/bin/mv
if result=$(install_as_root --system --force 2>&1); then exit 1; fi
[[ $result == *'Cannot replace /etc/fonts/local.conf'* && $result != *'[OK]'* ]]
[[ $(grep -c '^==> Installation summary' <<< "$result") == 1 ]]
[[ $(cat /etc/fonts/local.conf) == 'second system version' ]]
cmp /home/dotfiles-test/.gitconfig /src/common/.gitconfig
