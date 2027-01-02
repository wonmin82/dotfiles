import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import unittest
import uuid

from support import IsolatedTest, ROOT, check_cancel, snapshot_tree


INSTALLS = {
    'mac': ('Darwin', '.gitconfig', 'common/.gitconfig'),
    'ubuntu': ('Linux', '.bash_aliases', 'ubuntu/.bash_aliases'),
    'synology': ('Linux', '.tmux.conf', 'common/.tmux.conf'),
    'vim': ('Linux', '.vimrc', 'vim/.vimrc'),
    'zsh': ('Linux', '.zshenv', 'zsh/startup/zshenv.zsh'),
}


class PlatformEntryPoints(IsolatedTest):
    def test_tmux_scope_and_replacement(self):
        for name, (kernel, _, _) in INSTALLS.items():
            with self.subTest(name=name):
                self.home = self.root / f'profile {name}'
                self.home.mkdir()
                self.env['HOME'] = str(self.home)
                self.simulate_platform(kernel, distro=name)
                scope = 'macos' if name == 'mac' else name
                target = self.home / '.tmux.conf'
                included = scope in ('macos', 'ubuntu', 'synology')
                catalog = self.run_command(['/bin/bash', '-c', """
source "$1"
installer_init "$2" 'Scope fixture'
installer_setup
collect_targets catalog "$2" "$2"
printf '%s\\n' "${declared_targets[@]}"
""", 'catalog', str(ROOT / f'install-{name}-config.sh'), scope])
                self.assertEqual(catalog.stdout.splitlines().count(str(target)), int(included))
                preview = self.run_installer(name, '--dry-run').stdout
                self.assertEqual(preview.count('~/.tmux.conf'), int(included))
                if included:
                    first, second = ('wget', 'curl') if name == 'synology' else ('curl', 'wget')
                    self.assertLess(preview.index(f'~/.{first}rc'), preview.index(f'~/.{second}rc'))
                    if name == 'synology':
                        self.assertLess(preview.index('~/.curlrc'), preview.index('~/.tmux.conf'))
                    self.run_installer(name)
                    self.assert_file_matches(target, 'common/.tmux.conf')
                target.write_bytes(b'local settings')
                self.run_installer(name)
                self.assertEqual(target.read_bytes(), b'local settings')
                self.run_installer(name, '--force')
                if included:
                    self.assert_file_matches(target, 'common/.tmux.conf')
                    backup, = self.backup_runs()
                    self.assertEqual((backup / 'home/.tmux.conf').read_bytes(), b'local settings')
                else:
                    self.assertEqual(target.read_bytes(), b'local settings')
                before = snapshot_tree(self.home)
                self.run_installer(name)
                self.assertEqual(snapshot_tree(self.home), before)

    def test_synology_file_set(self):
        files = {
            '.local/libexec/dotfiles/theme_assets.py',
            '.local/libexec/dotfiles/pager_colors.py',
            '.local/libexec/dotfiles/pager-colors.sh',
            '.gitconfig.local',
            '.gitconfig',
            '.curlrc',
            '.wgetrc',
            '.tmux.conf',
        }
        self.simulate_platform('Linux', distro='synology')
        preview = self.run_installer('synology', '--dry-run').stdout
        planned = [
            line.removeprefix('[DRY-RUN] [NEW] ~/').split(' (', 1)[0]
            for line in preview.splitlines() if line.startswith('[DRY-RUN] [NEW] ~/')
        ]
        self.assertCountEqual(planned, files)

    def test_all_entry_points_apply_same_contract(self):
        if os.geteuid() == 0:
            self.skipTest('macOS and unprivileged Ubuntu entry points require a regular user')
        self.copy_checkout()
        for name, (kernel, relative, source) in INSTALLS.items():
            with self.subTest(name=name):
                self.home = self.root / f'profile {name}'
                self.home.mkdir()
                self.env['HOME'] = str(self.home)
                self.simulate_platform(kernel, distro=name)
                unmanaged = self.home / 'my unrelated file'
                unmanaged.write_text('me')
                target = self.home / relative
                before = snapshot_tree(self.home)
                self.run_installer(name, '-n')
                self.run_installer(name, '--unsupported', code=2)
                self.assertEqual(before, snapshot_tree(self.home))
                self.run_installer(name)
                self.assert_file_matches(target, source)
                for package in ('.config/uv/uv.toml', '.bunfig.toml', '.config/mise/config.toml'):
                    self.assertEqual((self.home / package).is_file(), name in ('mac', 'ubuntu', 'zsh'))
                self.assertEqual((self.home / '.Brewfile').is_file(), name == 'mac')
                self.assertEqual((self.home / '.config/pip/pip.conf').is_file(), name in ('mac', 'ubuntu'))
                libexec = self.home / '.local/libexec/dotfiles'
                expected = set() if name == 'vim' else {
                    'theme_assets.py', 'pager_colors.py', 'pager-colors.sh',
                }
                if name == 'mac':
                    expected.add('iterm2_apply_colors.py')
                actual = {path.name for path in libexec.iterdir()} if libexec.exists() else set()
                self.assertEqual(actual, expected)
                self.assertFalse((self.home / '.dotfiles').exists())
                self.assertFalse((self.home / '.cache/dotfiles').exists())
                self.assertFalse((self.xdg / 'cache/dotfiles').exists())
                before = snapshot_tree(self.home)
                self.run_installer(name)
                self.assertEqual(before, snapshot_tree(self.home))
                target.write_text('existing configuration')
                self.run_installer(name)
                self.assertEqual(target.read_text(), 'existing configuration')
                self.run_installer(name, '-f')
                self.assert_file_matches(target, source)
                self.assertEqual((self.backup_runs()[0] / 'home' / relative).read_text(), 'existing configuration')
                target.unlink()
                target.mkdir()
                self.run_installer(name, '-f', code=1)
                self.assertEqual(unmanaged.read_text(), 'me')

    @unittest.skipIf(os.geteuid() == 0, 'this check needs an unprivileged account')
    def test_ubuntu_system_permissions_are_checked_before_writes(self):
        self.simulate_platform('Linux', distro='ubuntu')
        before = snapshot_tree(self.home)
        for args in ((), ('-n',)):
            run = self.run_installer('ubuntu', '--system', *args, code=1)
            self.assertIn('requires root', self.run_installer('ubuntu', '-h').stdout)
            self.assertIn('with sudo for system', run.stderr)
        self.assertEqual(before, snapshot_tree(self.home))

    def test_zsh_does_not_change_shell_implicitly_or_during_preview(self):
        self.simulate_platform('Linux')
        self.mock_command('getent', 'printf "%s\\n" "account:x:123:123::/home/account:/bin/sh"')
        self.mock_command('chsh', "printf 'invoked\\n'; exit 19")
        self.run_installer('zsh')
        # If the host has no Zsh login shell, an explicit request must fail safely.
        candidates = [Path(line) for line in Path('/etc/shells').read_text().splitlines()
                      if line.startswith('/') and line.endswith('/zsh')]
        if not any(path.is_file() and os.access(path, os.X_OK) for path in candidates):
            self.assertIn('No executable Zsh', self.run_installer('zsh', '--change-shell', code=1).stderr)
            return
        preview = self.run_installer('zsh', '--change-shell', '--dry-run')
        self.assertIn('Change the login shell', preview.stdout)
        self.assertNotIn('invoked', preview.stdout)
        result = self.run_installer('zsh', '--change-shell', code=1)
        self.assertIn('invoked', result.stdout)
        self.assertIn('Could not change the login shell', result.stderr)

    def test_classifier_uses_supplied_facts(self):
        for kernel, variant, expected in (('Darwin', 'ubuntu', 'macos'), ('Linux', 'ubuntu', 'ubuntu'),
                                          ('Linux', 'synology', 'synology'), ('Linux', '', 'linux'),
                                          ('FreeBSD', '', 'other')):
            with self.subTest(kernel=kernel, variant=variant):
                result = self.run_command(['/bin/bash', '-c', 'source "$1"; classify_platform "$2" "$3"',
                                           'classifier', str(ROOT / 'lib/install-platform.sh'), kernel, variant])
                self.assertEqual(result.stdout.strip(), expected)

    def test_distribution_checks_do_not_use_host_markers(self):
        self.simulate_platform('Linux', distro='ubuntu')
        before = snapshot_tree(self.home)
        self.run_installer('synology', code=1)
        self.run_installer('ubuntu', '--dry-run')
        self.simulate_platform('Linux', distro='debian')
        self.run_installer('ubuntu', code=1)
        self.run_installer('synology', code=1)
        self.run_installer('mac', code=1)
        self.assertEqual(before, snapshot_tree(self.home))
        self.simulate_platform('Linux', distro='synology')
        self.run_installer('synology', '--dry-run')
        self.run_installer('zsh')
        self.assert_file_matches(self.home / '.profile', 'zsh/startup/profile.synology.sh')
        self.run_installer('ubuntu', code=1)

    def test_macos_keymaps_and_startup_link_policy_matches_all_entry_points(self):
        self.simulate_platform('Darwin')
        for name in ('mac', 'zsh'):
            with self.subTest(name=name):
                self.home = self.root / (name + ' isolated')
                self.home.mkdir()
                self.env['HOME'] = str(self.home)
                before = snapshot_tree(self.home)
                preview = self.run_installer(name, '--force', '--dry-run')
                self.assertNotIn('.zkbd', preview.stdout)
                self.assertEqual(before, snapshot_tree(self.home))

                startup = self.home / '.zshenv'
                actual = self.work / 'user startup'
                actual.write_text('export LOCAL_SHELL=1\n')
                startup.symlink_to(actual)
                preview = self.run_installer(name, '--dry-run')
                self.assertIn('existing startup symlink preserved', preview.stdout)
                self.run_installer(name)
                self.assertEqual(startup.readlink(), actual)
                self.assert_file_matches(self.home / '.zsh/.zshrc', 'zsh/startup/zshrc.zsh')
                self.assertFalse((self.home / '.zsh/.zkbd').exists())
                self.run_installer(name)
                before = snapshot_tree(self.home)
                self.run_installer(name, '--force', code=1)
                self.assertEqual(before, snapshot_tree(self.home))
                self.assertEqual(actual.read_text(), 'export LOCAL_SHELL=1\n')
                actual.unlink()
                self.run_installer(name)
                self.assertTrue(startup.is_symlink())
                startup.unlink()

                maps = self.home / '.zsh/.zkbd'
                maps.mkdir()
                user_map = maps / 'tmux-256color-apple-darwin26.0'
                user_map.write_text('my mapping')
                (maps / 'xterm-256color-unknown-linux-gnu').symlink_to(user_map)
                before = snapshot_tree(maps)
                self.run_installer(name, '--force')
                self.assertEqual(before, snapshot_tree(maps))
                zshrc = self.home / '.zsh/.zshrc'
                zshrc.unlink()
                zshrc.symlink_to(user_map)
                self.run_installer(name, code=1)

    def test_synology_login_profile_executes_only_available_zsh(self):
        profile = (ROOT / 'zsh/startup/profile.synology.sh').read_text()
        # The fixture changes the system interpreter path to a controlled sentinel.
        destination = self.mock_command('synology-zsh', 'printf "%s\\n" "$SHELL"')
        fixture = self.fixtures / 'profile'
        fixture.write_text(profile.replace('/usr/local/bin/zsh', str(destination)))
        run = self.run_command(['/bin/sh', str(fixture)])
        self.assertEqual(run.stdout.strip(), str(destination))
        destination.unlink()
        self.assertEqual(self.run_command(['/bin/sh', str(fixture)]).stdout, '')


class NativeInstallers(IsolatedTest):
    def test_macos_system_bash(self):
        if platform.system() != 'Darwin' or os.geteuid() == 0:
            self.skipTest('native macOS regular-user test')
        bash = self.run_command(['/bin/bash', '--version'])
        self.assertIn('version 3.2.', bash.stdout)
        self.run_installer('mac', '-f')
        self.assert_file_matches(self.home / '.zsh/.zprofile', 'zsh/startup/zprofile.macos.zsh')
        self.assert_file_matches(self.home / '.vimrc', 'vim/.vimrc')
        self.assert_file_matches(self.home / '.tmux.conf', 'common/.tmux.conf')
        self.assert_file_matches(self.home / '.zsh/runtime/integrations/iterm2.zsh', 'zsh/runtime/integrations/iterm2.zsh')

    def test_ubuntu_user(self):
        release = Path('/etc/os-release')
        if (platform.system() != 'Linux' or not release.is_file()
                or 'ID=ubuntu' not in release.read_text() or os.geteuid() == 0):
            self.skipTest('native Ubuntu regular-user test')
        self.run_installer('ubuntu', '-f')
        self.assert_file_matches(self.home / '.tmux.conf', 'common/.tmux.conf')
        self.assert_file_matches(self.home / '.config/fontconfig/fonts.conf', 'ubuntu/fonts.conf')
        self.assert_file_matches(self.home / '.config/python_keyring/keyringrc.cfg', 'ubuntu/keyringrc.cfg')

    def test_synology_tools(self):
        if not Path('/etc/synoinfo.conf').is_file():
            self.skipTest('native Synology DSM test')
        self.run_installer('synology', '--force')
        self.assert_file_matches(self.home / '.tmux.conf', 'common/.tmux.conf')

    def test_ubuntu_system_in_disposable_container(self):
        image_tag = 'ubuntu:26.04'
        docker = [self.require_command('docker'), '--config', str(self.fixtures),
                  '--host', 'unix:///var/run/docker.sock']

        def command(*args, timeout=10, cleanup=False):
            return self.run_command(docker + list(args), code=None,
                                    timeout=min(timeout, 4) if cleanup else timeout, cleanup=cleanup)

        def daemon(*, cleanup=False):
            info = command('info', '--format', '{{.ID}}', cleanup=cleanup)
            self.assertEqual(info.returncode, 0, info.stderr)
            identity = info.stdout.strip()
            self.assertTrue(identity, 'Docker daemon ID is missing')
            return identity

        try:
            image = command('image', 'inspect', image_tag)
        except subprocess.TimeoutExpired:
            self.skipTest('Docker daemon did not respond')
        if image.returncode:
            self.skipTest(f'Docker daemon or preloaded {image_tag} image unavailable')
        daemon_id = daemon()
        token = uuid.uuid4().hex
        name = f'dotfiles-test-{token}'
        label = 'org.dotfiles.test-owner'
        recovery = self.root / 'docker-container'
        recovery.write_text(f'daemon={daemon_id}\ncommand={docker!r}\nname={name}\n{label}={token}\n')
        container = None
        creating = False

        def remove_container():
            if not creating:
                return
            try:
                self.assertIsNotNone(container, 'Docker create outcome is uncertain')
                self.assertEqual(daemon(cleanup=True), daemon_id, 'Docker daemon changed')
                owned = command('inspect', '--type=container', '--format',
                                '{{.Id}} {{index .Config.Labels "' + label + '"}}', container,
                                cleanup=True)
                self.assertEqual(owned.returncode, 0, owned.stderr)
                self.assertEqual(owned.stdout.strip(), f'{container} {token}')
                removed = command('rm', '-f', container, cleanup=True)
                self.assertEqual(removed.returncode, 0, removed.stderr)
                remaining = command('ps', '-aq', '--no-trunc', '--filter', f'id={container}', cleanup=True)
                self.assertEqual(remaining.returncode, 0, remaining.stderr)
                self.assertFalse(remaining.stdout.strip(), remaining.stdout)
                self.assertEqual(daemon(cleanup=True), daemon_id, 'Docker daemon changed')
            except Exception as error:
                self.cleanup_error(f'Docker cleanup unconfirmed for {name}: {error}')

        self.addCleanup(remove_container)
        cache = self.fixtures / 'completion-cache'
        cache.mkdir()
        check_cancel()
        creating = True
        created = command('create', '--name', name, '--label', f'{label}={token}', '--pull=never',
                          '--network=none', '-v', f'{ROOT}:/src:ro',
                          '--mount', f'type=bind,source={cache},target=/completion-cache', image_tag,
                          '/bin/bash', '-ec', r'''
umask 022
printf '%s\n' 'foreign completion dump' > /completion-cache/foreign-dump
printf '%s\n' 'foreign compiled dump' > /completion-cache/foreign-compiled
exec /bin/bash /src/tests/ubuntu-system.sh
''')
        self.assertEqual(created.returncode, 0, created.stdout + created.stderr)
        identity = created.stdout.strip()
        self.assertRegex(identity, r'^[0-9a-f]{64}$')
        container = identity
        with recovery.open('a') as record:
            record.write(f'id={container}\n')
        self.assertEqual(daemon(), daemon_id, 'Docker daemon changed before start')
        run = command('start', '-a', container, timeout=120)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        container_info = run.stdout.partition('\n')[0]
        if os.environ.get('RUNNER_ARCH') == 'X64':
            self.assertRegex(container_info, r'^Ubuntu integration container: .+ \(amd64\)$')
        print(container_info, flush=True)
        self.verify_completion_cache_ownership(cache)

    def verify_completion_cache_ownership(self, cache):
        # Docker creates only new files in the disposable mount. The host Zsh
        # exercises its real ownership test as the regular runner user.
        foreign = (cache / 'foreign-dump', cache / 'foreign-compiled')
        if any(path.stat().st_uid == os.geteuid() for path in foreign):
            print('Foreign completion cache checks unavailable: container files map to the runner UID.',
                  flush=True)
            return
        zsh = shutil.which('zsh')
        if zsh is None:
            print('Foreign completion cache checks unavailable: Zsh is missing.', flush=True)
            return
        dump = cache / '.zcompdump-dotfiles.123.456'
        compiled = cache / (dump.name + '.zwc')
        for path in (dump, compiled):
            path.write_text('user-owned cache fixture\n')
        self.mock_command('cksum', "printf '%s\\n' '123 456'")
        script = '''
ZSHDATADIR=$1
builtin source "${2:h}/cache.zsh" && _dotfiles_cache_ready=1
compinit() { print -r -- "$@"; compdef() { :; }; }
builtin source "$2"
'''
        argv = [zsh, '-dfic', script, 'completion-cache', str(cache),
                str(ROOT / 'zsh/runtime/completion/init.zsh')]
        self.assertEqual(self.run_command(argv).stdout.splitlines(), [f'-i -d {dump}'])
        for target, fixture in zip((dump, compiled), foreign):
            with self.subTest(cache=target.name):
                own = target.with_suffix(target.suffix + '.own')
                target.rename(own)
                fixture.rename(target)
                try:
                    self.assertTrue(target.is_file())
                    self.assertFalse(target.is_symlink())
                    self.assertNotEqual(target.stat().st_uid, os.geteuid())
                    before = snapshot_tree(cache)
                    self.assertEqual(self.run_command(argv).stdout.splitlines(), ['-i -D'])
                    self.assertEqual(snapshot_tree(cache), before)
                finally:
                    target.rename(fixture)
                    own.rename(target)
        self.assertEqual(self.run_command(argv).stdout.splitlines(), [f'-i -d {dump}'])
        print('Foreign completion dump and compiled dump each selected compinit -i -D.', flush=True)


class HostedMacOSLock(IsolatedTest):
    def verify_production_lock(self):
        self.assertEqual(platform.system(), 'Darwin')
        self.assertEqual(os.environ.get('GITHUB_ACTIONS'), 'true')
        self.assertEqual(os.environ.get('RUNNER_ENVIRONMENT'), 'github-hosted')
        expected = Path(f'/tmp/.dotfiles-install-{os.geteuid()}.lock')
        trace = self.fixtures / 'lock-path'
        self.assertFalse(expected.exists() or expected.is_symlink())
        self.mock_command('mkdir', f"""
if [[ $1 == -- && $2 == /tmp/.dotfiles-install-* ]]; then
    printf '%s\\n' "$2" >> {shlex.quote(str(trace))}
fi
exec /bin/mkdir "$@"
""")
        self.run_command(['/bin/bash', str(ROOT / 'install-mac-config.sh'), '--force'])
        self.assertEqual(trace.read_text().splitlines(), [str(expected)])
        self.assertFalse(expected.exists() or expected.is_symlink())


if __name__ == '__main__':
    unittest.main(defaultTest='HostedMacOSLock.verify_production_lock')
