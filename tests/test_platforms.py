import os
from pathlib import Path
import platform
import subprocess
import unittest

from support import IsolatedTest, ROOT, snapshot_tree


INSTALLS = {
    'mac': ('Darwin', '.gitconfig', 'common/.gitconfig'),
    'ubuntu': ('Linux', '.bash_aliases', 'ubuntu/.bash_aliases'),
    'cygwin': ('CYGWIN_NT-10.0', '.minttyrc', 'cygwin/.minttyrc'),
    'synology': ('Linux', '.tmux.conf', 'synology/.tmux.conf'),
    'vim': ('Linux', '.vimrc', 'vim/.vimrc'),
    'zsh': ('Linux', '.zshenv', 'zsh/.zshenv'),
}


class PlatformEntryPoints(IsolatedTest):
    def test_platform_file_sets(self):
        cases = (
            ('cygwin', ('bash_profile', 'bashrc', 'inputrc', 'startxwinrc', 'minttyrc', 'gitconfig', 'tmux.conf')),
            ('synology', ('gitconfig', 'curlrc', 'wgetrc', 'tmux.conf')),
        )
        for name, files in cases:
            with self.subTest(name=name):
                kernel, _, _ = INSTALLS[name]
                self.simulate_platform(kernel, distro=name)
                preview = self.run_installer(name, '--dry-run').stdout
                self.assertEqual(preview.count('[DRY-RUN] [NEW]'), len(files))
                for filename in files:
                    self.assertIn(f'~/.{filename}', preview)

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
                                          ('CYGWIN_NT-10.0', '', 'cygwin'), ('FreeBSD', '', 'other')):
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
        self.run_installer('cygwin', code=1)
        self.assertEqual(before, snapshot_tree(self.home))
        self.simulate_platform('Linux', distro='synology')
        self.run_installer('synology', '--dry-run')
        self.run_installer('zsh')
        self.assert_file_matches(self.home / '.profile', 'zsh/.profile.synology')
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
                self.assert_file_matches(self.home / '.zsh/.zshrc', 'zsh/.zshrc')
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
        profile = (ROOT / 'zsh/.profile.synology').read_text()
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
        self.assert_file_matches(self.home / '.zsh/.zprofile', 'zsh/.zprofile.macos')
        self.assert_file_matches(self.home / '.vimrc', 'vim/.vimrc')
        self.assert_file_matches(self.home / '.tmux.conf', 'common/.tmux.conf')
        self.assert_file_matches(self.home / '.zsh/iterm2.zsh', 'zsh/iterm2.zsh')

    def test_ubuntu_user(self):
        release = Path('/etc/os-release')
        if (platform.system() != 'Linux' or not release.is_file()
                or 'ID=ubuntu' not in release.read_text() or os.geteuid() == 0):
            self.skipTest('native Ubuntu regular-user test')
        self.run_installer('ubuntu', '-f')
        self.assert_file_matches(self.home / '.config/fontconfig/fonts.conf', 'ubuntu/fonts.conf')
        self.assert_file_matches(self.home / '.config/python_keyring/keyringrc.cfg', 'ubuntu/keyringrc.cfg')

    def test_cygwin_permissions_and_links(self):
        if not platform.system().startswith('CYGWIN'):
            self.skipTest('native Cygwin test')
        self.run_installer('cygwin', '--force')
        self.assert_file_matches(self.home / '.minttyrc', 'cygwin/.minttyrc')
        self.run_installer('zsh', '--force')
        self.assertTrue((self.home / '.zsh/.zkbd/xterm-256color-unknown-linux-gnu').is_symlink())

    def test_synology_tools(self):
        if not Path('/etc/synoinfo.conf').is_file():
            self.skipTest('native Synology DSM test')
        self.run_installer('synology', '--force')
        self.assert_file_matches(self.home / '.tmux.conf', 'synology/.tmux.conf')

    def test_ubuntu_system_in_disposable_container(self):
        docker = [self.require_command('docker'), '--config', str(self.fixtures),
                  '--host', 'unix:///var/run/docker.sock']
        try:
            image = subprocess.run(docker + ['image', 'inspect', 'ubuntu:24.04'], cwd=self.work,
                                   capture_output=True, timeout=10)
        except subprocess.TimeoutExpired:
            self.skipTest('Docker daemon did not respond')
        if image.returncode:
            self.skipTest('Docker daemon or preloaded ubuntu:24.04 image unavailable')
        # Native container only. Host files are mounted read-only and networking is disabled.
        run = subprocess.run(
            docker + ['run', '--rm', '--pull=never', '--network=none', '-v', f'{ROOT}:/src:ro',
                      'ubuntu:24.04', '/bin/bash', '/src/tests/ubuntu-system.sh'],
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
