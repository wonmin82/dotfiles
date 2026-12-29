#!/usr/bin/env bash
# Run only in the disposable Ubuntu container, with the checkout mounted read-only.
set -euo pipefail
[[ -f /.dockerenv && -r /src/install-ubuntu-config.sh ]]

# shellcheck source=/dev/null
source /etc/os-release
if [[ $ID != ubuntu || $VERSION_ID != 26.04 ]]; then
    printf 'Expected Ubuntu 26.04 inside the integration container, got %s\n' "$PRETTY_NAME" >&2
    exit 1
fi
architecture=$(dpkg --print-architecture)
printf 'Ubuntu integration container: %s (%s)\n' "$PRETTY_NAME" "$architecture"

useradd -m dotfiles-test
user_home=/home/dotfiles-test
installer=/src/install-ubuntu-config.sh
# A private checkout may be inaccessible to the container's regular user.
# Stage the user installer inside the container without changing the mount.
user_src=$(mktemp -d)
cp -R "$installer" /src/{lib,manifests,common,ubuntu,zsh} "$user_src/"
chmod -R a+rX "$user_src"
run_user() { runuser -u dotfiles-test -- /bin/bash "$user_src/install-ubuntu-config.sh" "$@"; }
run_system() { HOME=/tmp/ignored SUDO_USER=dotfiles-test /bin/bash "$installer" --system "$@"; }

mkdir -p /etc/fonts
printf 'existing system config\n' > /etc/fonts/local.conf
printf 'existing user config\n' > "$user_home/.gitconfig"
chmod 600 "$user_home/.gitconfig"
chown dotfiles-test:dotfiles-test "$user_home/.gitconfig"

if /bin/bash "$installer"; then exit 1; fi
if run_user --system; then exit 1; fi
[[ ! -e /root/.tmux.conf && ! -L /root/.tmux.conf ]]
preview=$(run_system --dry-run --verbose)
[[ $preview != *'.tmux.conf'* ]]
preview=$(run_system --force --dry-run --verbose)
[[ $preview != *'.tmux.conf'* ]]
[[ $preview == *'[DRY-RUN] [OVERWRITE]'* && ! -e /var/backups/dotfiles && ! -e /tmp/ignored ]]
[[ $(cat /etc/fonts/local.conf) == 'existing system config' ]]
[[ ! -e $user_home/.inputrc && ! -e /root/.config/pip/pip.conf ]]

# Each invocation owns only its own scope.
# A preexisting production lock blocks a real entry point inside this container.
production_lock="/tmp/.dotfiles-install-$EUID.lock"
mkdir "$production_lock"
if run_system --force > /tmp/locked-stdout 2> /tmp/locked-stderr; then exit 1; fi
grep -Fq "Cannot acquire installation lock: $production_lock" /tmp/locked-stderr
rmdir "$production_lock"
user_result=$(run_user --force)
[[ $(grep -c '^==> Installation summary' <<< "$user_result") == 1 ]]
cmp "$user_home/.tmux.conf" /src/common/.tmux.conf
printf 'private user settings\n' > "$user_home/.tmux.conf"
user_stat=$(stat -c '%u:%g %a %i' "$user_home/.tmux.conf")
cmp "$user_home/.gitconfig" /src/common/.gitconfig
[[ $(stat -c '%U:%G %a' "$user_home/.gitconfig") == 'dotfiles-test:dotfiles-test 600' ]]
[[ $(cat /etc/fonts/local.conf) == 'existing system config' ]]
[[ ! -e /root/.config/pip/pip.conf ]]
mv "$user_home/.inputrc" "$user_home/inputrc.before"
mkdir "$user_home/.inputrc"

chmod 600 /etc/fonts/local.conf
system_result=$(run_system --force)
[[ ! -e $production_lock && ! -L $production_lock ]]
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

[[ ! -e /root/.tmux.conf && ! -L /root/.tmux.conf ]]
[[ $(cat "$user_home/.tmux.conf") == 'private user settings' ]]
printf 'private root settings\n' > /root/.tmux.conf
chmod 600 /root/.tmux.conf
root_stat=$(stat -c '%u:%g %a %i' /root/.tmux.conf)
run_system --force
[[ $(cat /root/.tmux.conf) == 'private root settings' ]]
[[ $(stat -c '%u:%g %a %i' /root/.tmux.conf) == "$root_stat" ]]
[[ $(cat "$user_home/.tmux.conf") == 'private user settings' ]]
[[ $(stat -c '%u:%g %a %i' "$user_home/.tmux.conf") == "$user_stat" ]]

printf 'second system config\n' > /etc/fonts/local.conf
chmod 755 /var/backups/dotfiles
if run_system --force; then exit 1; fi
[[ $(cat /etc/fonts/local.conf) == 'second system config' ]]
chmod 700 /var/backups/dotfiles
rm /etc/fonts/local.conf
ln -s /etc/passwd /etc/fonts/local.conf
if run_system --force; then exit 1; fi
[[ $(readlink /etc/fonts/local.conf) == /etc/passwd ]]

# Root must apply the Unknown Atuin policy without running either application.
app_test=$(mktemp -d)
mkdir "$app_test/bin" "$app_test/home"
export APP_TEST_TRACE="$app_test/application-ran"
cat > "$app_test/bin/atuin" <<'APP'
#!/bin/bash
touch "$APP_TEST_TRACE"
printf '%s\n' 'atuin 18.24.0'
APP
cp "$app_test/bin/atuin" "$app_test/bin/bat"
chmod +x "$app_test/bin/atuin" "$app_test/bin/bat"
run_root_zsh() {
    HOME="$app_test/home" PATH="$app_test/bin:/usr/bin:/bin" /bin/bash /src/install-zsh-config.sh "$@"
}
if run_root_zsh --force --dry-run > "$app_test/out" 2> "$app_test/err"; then exit 1; fi
grep -Fq 'Set ATUIN_CONFIG_DIR explicitly' "$app_test/err"
legacy="$app_test/home/.config/atuin/config.toml"
mkdir -p "${legacy%/*}"
printf '%s\n' 'existing Atuin settings' > "$legacy"
preview=$(run_root_zsh --dry-run --verbose)
grep -Fq -- "-> $legacy (" <<< "$preview"
preview=$(ATUIN_CONFIG_DIR="$app_test/home/explicit" ATUIN_HOME=relative run_root_zsh --dry-run --verbose)
grep -Fq -- "-> $app_test/home/explicit/config.toml (" <<< "$preview"
if ATUIN_CONFIG_DIR="$app_test/outside" run_root_zsh --dry-run 2> "$app_test/err"; then exit 1; fi
grep -Fq 'Application paths outside HOME require a regular user' "$app_test/err"
if XDG_CONFIG_HOME="$app_test/outside" ATUIN_CONFIG_DIR="$app_test/home/explicit" \
    BAT_CONFIG_PATH="$app_test/home/bat" run_root_zsh --dry-run 2> "$app_test/err"; then exit 1; fi
grep -Fq "Application paths outside HOME require a regular user: $app_test/outside/liquidpromptrc" "$app_test/err"
[[ ! -e $APP_TEST_TRACE && ! -e $app_test/home/.zshenv && ! -e $app_test/home/.config/bat/config ]]
