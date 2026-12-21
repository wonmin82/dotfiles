import hashlib
import os
import shlex
import sys

from support import IsolatedTest, ROOT, snapshot_tree


class ApplicationConfigs(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.simulate_platform('Linux')
        self.legacy = self.home / '.config/atuin/config.toml'
        self.modern = self.home / '.atuin/config.toml'
        self.version_calls = self.fixtures / 'atuin-version-calls'
        self.addCleanup(lambda: self.assertFalse((self.home / 'ran-an-application').exists()))

    def forbid_app_execution(self):
        for name in ('atuin', 'bat'):
            self.mock_command(name, 'touch "$HOME/ran-an-application"; exit 99')

    def mock_atuin_version(self, version, *, code=0):
        self.forbid_app_execution()
        self.version_calls.unlink(missing_ok=True)
        self.mock_command('atuin', f"""
if [[ $# != 1 || $1 != --version || ! /dev/fd/0 -ef /dev/null ]]; then
    touch "$HOME/ran-an-application"
    exit 99
fi
[[ $MISE_AUTO_INSTALL == false && $MISE_OFFLINE == true ]] || exit 98
printf '%s\\n' "$1" >> {shlex.quote(str(self.version_calls))}
printf '%s\\n' 'mock Atuin stderr' >&2
printf '%b\\n' {shlex.quote(version)}
exit {code}
""")

    def assert_version_calls(self, count):
        calls = self.version_calls.read_text().splitlines() if self.version_calls.exists() else []
        self.assertEqual(calls, ['--version'] * count)

    def assert_atuin_plan(self, result, target):
        if target is None:
            self.assertIn('[WARN] Skipping Atuin because its active path is ambiguous.', result.stderr)
            self.assertNotIn('/atuin/config.toml ->', result.stdout)
        else:
            self.assertNotIn('ambiguous', result.stderr)
            self.assertIn(f'/atuin/config.toml -> {target} (', result.stdout)
        self.assertNotIn('mock Atuin stderr', result.stdout + result.stderr)

    def precede_atuin_tools_with_shims(self):
        mise = self.mock_command('mise', 'touch "$HOME/ran-an-application"; exit 99')
        configured = self.fixtures / 'external mise'
        configured.write_bytes(mise.read_bytes())
        configured.chmod(0o755)
        custom = self.work / 'custom mise executables'
        alias = self.work / 'custom alias'
        standard = self.xdg / 'data/mise/shims'
        symlinks = self.work / 'symlinks'
        hardlinks = self.work / 'hardlinks'
        external_links = self.work / 'external hardlinks'
        for path in (custom, standard, symlinks, hardlinks, external_links):
            path.mkdir(parents=True)
        alias.symlink_to(custom)
        for tool in ('atuin', 'python3'):
            for directory in (custom, standard):
                stub = directory / tool
                stub.write_bytes(mise.read_bytes())
                stub.chmod(0o755)
            (symlinks / tool).symlink_to(mise)
            os.link(mise, hardlinks / tool)
            os.link(configured, external_links / tool)
        self.env.update(MISE_SHIMS_DIR=str(custom), DOTFILES_MISE_BIN=str(configured))
        self.env['PATH'] = ':'.join(map(str, (alias, standard, symlinks, hardlinks,
                                             external_links, self.bin)))

    def test_atuin_path_skips_mise_shims_for_legacy_and_modern(self):
        self.precede_atuin_tools_with_shims()
        for version, target in (('18.23.0', self.legacy), ('18.24.0', self.modern)):
            with self.subTest(version=version):
                (self.home / '.config/atuin/config.toml').unlink(missing_ok=True)
                self.mock_atuin_version(f'atuin {version}')
                before = snapshot_tree(self.home)
                self.assert_atuin_plan(self.run_installer('zsh', '--dry-run', '--verbose'), target)
                self.assertEqual(snapshot_tree(self.home), before)
                self.run_installer('zsh')
                self.assertTrue(target.is_file())
                self.assert_version_calls(2)
        (self.bin / 'atuin').unlink()
        self.modern.unlink()
        self.assert_atuin_plan(self.run_installer('zsh', '--dry-run', '--verbose'), self.legacy)

    def test_missing_programs_choose_fresh_legacy_and_bat_defaults(self):
        self.env['XDG_CONFIG_HOME'] = str(self.xdg / 'config')
        self.run_installer('zsh')
        for source in ('atuin/config.toml', 'bat/config', 'liquidpromptrc'):
            self.assert_file_matches(self.xdg / 'config' / source, f'common/.config/{source}')

    def test_atuin_installation_selects_only_verified_native_asset(self):
        if sys.version_info < (3, 11):
            return
        self.mock_atuin_version('atuin 18.29.0')
        (self.bin / 'python3').symlink_to(sys.executable)
        self.precede_atuin_tools_with_shims()
        name = 'dotfiles-catppuccin-mocha-mauve'
        theme = self.home / f'.atuin/themes/{name}.toml'
        from test_themes import assets

        colors = ''.join(f'{key} = "#123456"\n' for key in sorted(assets.ATUIN_CORE_COLORS))
        value = f'[theme]\nname = "{name}"\n\n[colors]\n{colors}'.encode()
        theme.parent.mkdir(parents=True)
        theme.write_bytes(b'# Dotfiles theme content: ' + hashlib.sha256(value).hexdigest().encode() +
                          b'\n' + value)
        theme.chmod(0o600)
        base = (ROOT / 'common/.config/atuin/config.toml').read_bytes()
        before = snapshot_tree(self.home)
        preview = self.run_installer('zsh', '--dry-run')
        self.assertIn('selects verified managed theme', preview.stdout)
        self.assertEqual(snapshot_tree(self.home), before)
        self.run_installer('zsh')
        self.assertEqual(self.modern.read_bytes(), base + assets.ATUIN_SELECTION)
        before = snapshot_tree(self.home)
        self.run_installer('zsh', '--force')
        self.assertEqual(snapshot_tree(self.home), before)
        theme.unlink()
        self.run_installer('zsh')
        self.assertEqual(self.modern.read_bytes(), base + assets.ATUIN_SELECTION)
        self.run_installer('zsh', '--force')
        self.assertEqual(self.modern.read_bytes(), base)
        backup, = self.backup_runs()
        self.assertEqual((backup / 'home/.atuin/config.toml').read_bytes(), base + assets.ATUIN_SELECTION)
        # A protected theme directory does not make a separate config safe.
        config_dir = self.home / 'shared-atuin'
        config_dir.mkdir(mode=0o777)
        config_dir.chmod(0o777)
        self.env['ATUIN_CONFIG_DIR'] = str(config_dir)
        theme.write_bytes(b'# Dotfiles theme content: ' + hashlib.sha256(value).hexdigest().encode() +
                          b'\n' + value)
        theme.chmod(0o600)
        self.assertNotIn('selects verified managed theme', self.run_installer('zsh', '--dry-run').stdout)
        self.run_installer('zsh')
        self.assertEqual((config_dir / 'config.toml').read_bytes(), base)

    def test_empty_xdg_uses_the_same_defaults_as_unset_xdg(self):
        unset = self.run_installer('zsh', '--force', '--dry-run')
        self.env['XDG_CONFIG_HOME'] = ''
        empty = self.run_installer('zsh', '--force', '--dry-run')
        self.assertEqual(unset.stdout, empty.stdout)
        self.run_installer('zsh', '--force')
        for source in ('atuin/config.toml', 'bat/config', 'liquidpromptrc'):
            self.assert_file_matches(self.home / '.config' / source, f'common/.config/{source}')

    def test_liquidprompt_preserves_and_backs_up_existing_settings(self):
        target = self.home / '.config/liquidpromptrc'
        target.parent.mkdir()
        target.write_text('existing settings\n')
        target.chmod(0o600)
        self.run_installer('zsh')
        self.assertEqual(target.read_text(), 'existing settings\n')
        self.assertEqual(self.backup_runs(), [])
        before = snapshot_tree(self.root)
        preview = self.run_installer('zsh', '--force', '--dry-run')
        self.assertIn('[OVERWRITE] ~/.config/liquidpromptrc', preview.stdout)
        self.assertEqual(before, snapshot_tree(self.root))
        self.run_installer('zsh', '--force')
        self.assert_file_matches(target, 'common/.config/liquidpromptrc', mode=0o600)
        backup, = self.backup_runs()
        saved = backup / 'home/.config/liquidpromptrc'
        self.assertEqual(saved.read_text(), 'existing settings\n')
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        before = snapshot_tree(self.root)
        self.run_installer('zsh', '--force')
        self.assertEqual(before, snapshot_tree(self.root))

    def test_liquidprompt_targets_only_prompt_installations(self):
        for script, kernel, distro, expected in (
            ('mac', 'Darwin', '', True), ('zsh', 'Darwin', '', True),
            ('zsh', 'Linux', 'ubuntu', True), ('zsh', 'Linux', 'linux', True),
            ('zsh', 'Linux', 'synology', False),
            ('ubuntu', 'Linux', 'ubuntu', False), ('vim', 'Linux', 'linux', False),
        ):
            with self.subTest(script=script, kernel=kernel, distro=distro):
                self.simulate_platform(kernel, distro=distro)
                command = self.installer_command(script, '-n', '-v')
                if script == 'zsh' and distro == 'ubuntu':
                    # The catalog needs an Ubuntu root home, including on macOS hosts.
                    command[2] = command[2].replace('main "$@"', '''
root_account_home() { printf '%s\\n' "$HOME/root fixture"; }
main "$@"
''')
                result = self.run_command(command)
                self.assertEqual('liquidpromptrc ->' in result.stdout, expected)

    def test_liquidprompt_rejects_unsafe_xdg_even_with_explicit_app_overrides(self):
        self.env.update(ATUIN_CONFIG_DIR=str(self.home / 'atuin'),
                        BAT_CONFIG_PATH=str(self.home / 'bat'))
        before = snapshot_tree(self.root)
        for xdg in ('relative', f'{self.home}/../outside', f'{self.home}/.dotfiles-backup',
                    str(self.checkout)):
            with self.subTest(xdg=xdg):
                self.env['XDG_CONFIG_HOME'] = xdg
                result = self.run_installer('zsh', '-n', code=1)
                self.assertRegex(result.stderr, 'Unsafe (XDG_CONFIG_HOME|installation target)')
                self.assertEqual(before, snapshot_tree(self.root))

    def test_liquidprompt_uses_app_file_safety(self):
        target = self.home / '.config/liquidpromptrc'
        target.parent.mkdir()
        original = self.work / 'private'
        original.write_text('private settings')
        for setup, error in (
            (lambda: target.symlink_to(original), 'symbolic link'),
            (lambda: os.link(original, target), 'single-link'),
            (lambda: (target.touch(), target.chmod(0o666)), 'Unsafe owner or permissions'),
        ):
            with self.subTest(error=error):
                setup()
                before = snapshot_tree(self.root)
                self.assertIn(error, self.run_installer('zsh', '-f', code=1).stderr)
                self.assertEqual(before, snapshot_tree(self.root))
                target.unlink()
        target.mkdir()
        self.assertIn('unsupported file type', self.run_installer('zsh', '-f', code=1).stderr)
        target.rmdir()
        target.parent.rmdir()
        target.parent.symlink_to(self.work, target_is_directory=True)
        self.assertIn('Unsafe parent directory', self.run_installer('zsh', '-n', code=1).stderr)

    def test_liquidprompt_conflicts_with_atuin_and_bat_targets(self):
        target = self.home / '.config/liquidpromptrc'
        for distro, variable in (
            ('linux', 'ATUIN_CONFIG_DIR'), ('linux', 'BAT_CONFIG_PATH'),
            ('synology', 'BAT_CONFIG_PATH'),
        ):
            with self.subTest(distro=distro, variable=variable):
                self.simulate_platform('Linux', distro=distro)
                self.env[variable] = str(target)
                before = snapshot_tree(self.root)
                result = self.run_installer('zsh', '-f', code=1)
                self.assertIn('overlaps a declared destination', result.stderr)
                self.assertIn(str(target), result.stderr)
                self.assertEqual(before, snapshot_tree(self.root))
                del self.env[variable]

    def test_invalid_selected_overrides_fail_before_any_changes(self):
        self.forbid_app_execution()
        self.mock_command('mkdir', 'touch "$HOME/attempted-directory-creation"; exit 99')
        (self.home / '.vimrc.local').write_text('my configuration')
        overrides = (
            ('ATUIN_CONFIG_DIR', {'ATUIN_HOME': str(self.work / 'atuin')}),
            ('BAT_CONFIG_PATH', {'BAT_CONFIG_DIR': str(self.work / 'bat')}),
            ('BAT_CONFIG_DIR', {}),
            ('ATUIN_HOME', {}),
        )
        modes = ((), ('--force',), ('--dry-run',), ('--force', '--dry-run'))
        for variable, lower in overrides:
            if variable == 'ATUIN_HOME':
                # An absent binary makes this validation independent of its version.
                (self.bin / 'atuin').unlink()
            before = snapshot_tree(self.root)
            values = ('', 'relative')
            if variable == 'ATUIN_CONFIG_DIR':
                values += (f'{self.work}/../unsafe',)
            for value in values:
                self.env.update(lower)
                self.env[variable] = value
                for flags in modes:
                    with self.subTest(variable=variable, value=value, flags=flags):
                        result = self.run_installer('zsh', *flags, code=1)
                        self.assertIn(f'[ERROR] {variable} must be a non-empty absolute', result.stderr)
                        self.assertEqual(before, snapshot_tree(self.root))
                        self.assertFalse(self.lock().exists())
                for name in (*lower, variable):
                    del self.env[name]

    def test_explicit_precedence_and_preview_use_the_same_destinations(self):
        self.forbid_app_execution()
        self.simulate_platform('Linux', distro='synology')
        locations = self.work / '사용자 경로'
        self.env.update(
            ATUIN_CONFIG_DIR=str(locations / 'atuin'),
            ATUIN_HOME='',
            BAT_CONFIG_PATH=str(locations / 'token.db'),
            BAT_CONFIG_DIR='',
            XDG_CONFIG_HOME='ignored-relative-xdg',
        )
        bat = locations / 'token.db'
        bat.parent.mkdir()
        bat.write_text('old explicit file')
        before = snapshot_tree(self.root)
        preview = self.run_installer('zsh', '--force', '--dry-run')
        self.assertEqual(before, snapshot_tree(self.root))
        applied = self.run_installer('zsh', '--force')
        planned = [line.removeprefix('[DRY-RUN] ') for line in preview.stdout.splitlines()
                   if line.startswith(('[DRY-RUN] [NEW]', '[DRY-RUN] [OVERWRITE]'))]
        actual = [line for line in applied.stdout.splitlines()
                  if line.startswith(('[NEW]', '[OVERWRITE]'))]
        self.assertEqual(planned, actual)
        self.assertFalse((self.home / 'ran-an-application').exists())
        self.assert_file_matches(locations / 'atuin/config.toml', 'common/.config/atuin/config.toml')
        self.assert_file_matches(bat, 'common/.config/bat/config')
        saved, = self.backup_runs()[0].glob('external/*/token.db')
        self.assertEqual(saved.read_text(), 'old explicit file')

    def test_ambiguity_is_consistent_for_preview_and_installation(self):
        self.mock_atuin_version('unrecognized version')
        before = snapshot_tree(self.home)
        for force in (True, False):
            flags = ('--force',) if force else ()
            preview = self.run_installer('zsh', *flags, '--dry-run', code=int(force))
            self.assertIn('ATUIN_CONFIG_DIR', preview.stderr)
            self.assertEqual(before, snapshot_tree(self.home))
            applied = self.run_installer('zsh', *flags, code=int(force))
            self.assertEqual(preview.stderr, applied.stderr)
        self.assertTrue((self.home / '.zshenv').exists())
        self.assert_file_matches(self.home / '.config/bat/config', 'common/.config/bat/config')
        self.assertFalse((self.home / 'ran-an-application').exists())
        self.assertFalse((self.home / '.config/atuin/config.toml').exists())
        self.assert_version_calls(4)

    def test_existing_legacy_layout_only_updates_config_files(self):
        self.mock_atuin_version('atuin 18.23.0')
        config = self.home / '.config/atuin/config.toml'
        config.parent.mkdir(parents=True)
        config.write_text('old config')
        data = config.parent / 'history.db'
        data.write_text('my database')
        self.run_installer('zsh')
        self.assertEqual(config.read_text(), 'old config')
        self.run_installer('zsh', '-f')
        self.assert_file_matches(config, 'common/.config/atuin/config.toml')
        self.assertEqual(data.read_text(), 'my database')
        self.assertFalse((self.home / 'ran-an-application').exists())
        self.assertEqual((self.backup_runs()[0] / 'home/.config/atuin/config.toml').read_text(),
                         'old config')
        self.assert_version_calls(2)

    def test_explicit_atuin_home_without_program_and_unconfirmed_support(self):
        self.env.update(ATUIN_HOME=str(self.work / 'atuin'), BAT_CONFIG_DIR=str(self.work / 'bat'))
        self.run_installer('zsh')
        self.assert_file_matches(self.work / 'atuin/config.toml', 'common/.config/atuin/config.toml')
        self.assert_file_matches(self.work / 'bat/config', 'common/.config/bat/config')
        self.mock_atuin_version('atuin 18.25.0', code=3)
        before = snapshot_tree(self.home)
        self.run_installer('zsh', '--force', code=1)
        self.assertEqual(before, snapshot_tree(self.home))
        self.assert_version_calls(1)

    def test_two_existing_layouts_require_confirmation(self):
        for name in ('.config/atuin/config.toml', '.atuin/config.toml'):
            destination = self.home / name
            destination.parent.mkdir(parents=True)
            destination.write_text(name)
        result = self.run_installer('zsh', '--force', '--dry-run', code=1)
        self.assertIn('Set ATUIN_CONFIG_DIR explicitly', result.stderr)
        self.assertFalse((self.home / '.zshenv').exists())

    def test_version_formats_select_release_families(self):
        cases = {
            'legacy': ('17.99.0', '18.23.0', '18.23.1-beta.1', '018.008.009'),
            'modern': (
                '18.24.0-alpha.1', '18.24.0', '18.25.0-beta.1', '18.25.0-rc.1',
                '18.25.0+build.123', '18.25.0-beta.1+build.123', '18.25.0 (a1b2c3d)',
                '18.25.0 (NO_GIT)', '18.25.0-beta.1 (A1B2C3D)',
                '18.25.0-beta.1+build.123 (NO_GIT)',
                '18.25.0 (' + 'abcdef0123456789' * 4 + ')',
                '19.0.0', '20.0.0-alpha.1', '000000018.000000024.000000000',
            ),
            'unknown': (
                '', '18.24', '18.24.x', '18.24.0-rc..1', '18.24.0+build.',
                '18.24.0 extra', '18.24.0 (not-a-sha)', '18.24.0\nother text',
                '18.24.0\natuin 18.24.0', '18.24.0\n ', r'18.\000024.0',
                '18446744073709551616.24.0', '18.18446744073709551616.0',
                '18.24.18446744073709551616',
            ),
        }
        classify = '''
set -euo pipefail
source "$1"
atuin_config_layout "$2"
'''
        before = snapshot_tree(self.home)
        for layout, versions in cases.items():
            for version in versions:
                with self.subTest(version=version):
                    self.mock_atuin_version(f'atuin {version}')
                    result = self.run_command([
                        '/bin/bash', '-c', classify, 'classify-atuin-version',
                        str(self.checkout / 'lib/install-app-config.sh'), str(self.bin / 'atuin'),
                    ])
                    self.assertEqual(result.stdout, f'{layout}\n')
                    self.assertEqual(result.stderr, '')
                    self.assert_version_calls(1)
        self.assertEqual(before, snapshot_tree(self.home))

    def test_release_families_choose_paths_for_existing_layouts(self):
        cases = (
            ('atuin 18.23.0', (self.legacy,) * 4),
            ('atuin 18.24.0', (self.modern, self.legacy, self.modern, self.modern)),
            (None, (self.legacy, self.legacy, self.modern, None)),
            ('atuin 18.24.0 but invalid', (None, self.legacy, None, None)),
        )
        for path in (self.legacy, self.modern):
            path.parent.mkdir(parents=True)
        for version, expected in cases:
            if version is None:
                (self.bin / 'atuin').unlink()
                self.version_calls.unlink()
            else:
                self.mock_atuin_version(version)
            for (has_legacy, has_modern), target in zip(
                    ((False, False), (True, False), (False, True), (True, True)), expected):
                with self.subTest(version=version, legacy=has_legacy, modern=has_modern):
                    for present, path in ((has_legacy, self.legacy), (has_modern, self.modern)):
                        if present:
                            path.write_text('existing configuration')
                        else:
                            path.unlink(missing_ok=True)
                    self.assert_atuin_plan(self.run_installer('zsh', '-n', '-v'), target)
            self.assert_version_calls(0 if version is None else 4)

    def test_modern_uses_current_xdg_when_default_legacy_file_exists(self):
        self.env['XDG_CONFIG_HOME'] = f'{self.xdg}/config/'
        legacy = self.xdg / 'config/atuin/config.toml'
        self.legacy.parent.mkdir(parents=True)
        self.legacy.write_text('previous XDG default')
        for version in ('atuin 18.24.0', 'unrecognized version'):
            with self.subTest(version=version):
                self.mock_atuin_version(version)
                self.assert_atuin_plan(self.run_installer('zsh', '-n', '-v'), legacy)
                self.assert_version_calls(1)
        self.assertFalse(legacy.exists())
        self.assertFalse(self.modern.exists())
        self.legacy.unlink()
        legacy.parent.mkdir(parents=True)
        legacy.write_text('current XDG settings')
        self.mock_atuin_version('atuin 18.24.0')
        self.assert_atuin_plan(self.run_installer('zsh', '-n', '-v'), legacy)
        self.assert_version_calls(1)

    def test_custom_home_precedence_and_legacy_ignores_unused_target_types(self):
        custom = self.work / 'Atuin override/config.toml'
        self.env['ATUIN_HOME'] = f'{custom.parent}/'
        for path in (self.legacy, self.modern):
            path.parent.mkdir(parents=True)
            path.write_text('existing configuration')
        self.mock_atuin_version('atuin 18.24.0')
        self.assert_atuin_plan(self.run_installer('zsh', '-n', '-v'), custom)
        self.assert_version_calls(1)

        custom.parent.mkdir()
        custom.mkdir()
        self.mock_atuin_version('atuin 18.23.0')
        self.assert_atuin_plan(self.run_installer('zsh', '-n', '-v'), self.legacy)
        self.assert_version_calls(1)

        self.env['ATUIN_HOME'] = f'{self.legacy.parent}/'
        self.mock_atuin_version('unrecognized version')
        self.assert_atuin_plan(self.run_installer('zsh', '-n', '-v'), self.legacy)
        self.assert_version_calls(1)

    def test_invalid_custom_home_depends_on_release_family(self):
        before = snapshot_tree(self.home)
        for version, accepts in (('atuin 18.23.0', True), ('atuin 18.24.0', False),
                                 ('unrecognized version', False)):
            self.mock_atuin_version(version)
            for value in ('', 'relative', f'{self.work}/../unsafe'):
                with self.subTest(version=version, value=value):
                    self.env['ATUIN_HOME'] = value
                    result = self.run_installer('zsh', '-n', '-v', code=int(not accepts))
                    if accepts:
                        self.assert_atuin_plan(result, self.legacy)
                    else:
                        self.assertIn('[ERROR] ATUIN_HOME must be a non-empty absolute', result.stderr)
                        self.assertNotIn('ambiguous', result.stderr)
            self.assert_version_calls(3)
        self.assertEqual(before, snapshot_tree(self.home))

    def test_ambiguous_custom_home_must_pass_safety_checks(self):
        self.mock_atuin_version('unrecognized version')
        custom = self.work / 'atuin/config.toml'
        custom.parent.mkdir()
        self.env['ATUIN_HOME'] = str(custom.parent)
        custom.write_text('user settings')
        custom.chmod(0o666)
        before = snapshot_tree(self.work)
        for flags in ((), ('-f', '-n')):
            result = self.run_installer('zsh', *flags, code=1)
            self.assertIn('Unsafe owner or permissions', result.stderr)
            self.assertNotIn('ambiguous', result.stderr)
        self.assert_version_calls(2)
        self.assertEqual(before, snapshot_tree(self.work))
        self.assertFalse((self.home / '.zshenv').exists())
        self.assertFalse((self.home / '.config/bat/config').exists())

    def test_modern_existence_follows_links_but_installation_rejects_them(self):
        self.legacy.parent.mkdir(parents=True)
        self.legacy.write_text('safe legacy configuration')
        self.modern.parent.mkdir()
        target = self.work / 'link target'
        self.modern.symlink_to(target)
        self.mock_atuin_version('atuin 18.24.0')
        self.assert_atuin_plan(self.run_installer('zsh', '-n', '-v'), self.legacy)

        target.write_text('unmanaged')
        before = snapshot_tree(self.home)
        for flags in ((), ('-f', '-n')):
            result = self.run_installer('zsh', *flags, code=1)
            self.assertIn('found a symbolic link', result.stderr)
            self.assertIn(str(self.modern), result.stderr)
            self.assertNotIn('ambiguous', result.stderr)
        self.assertEqual(target.read_text(), 'unmanaged')
        self.assertEqual(before, snapshot_tree(self.home))
        self.assert_version_calls(3)

        target.unlink()
        (self.bin / 'atuin').unlink()
        self.assert_atuin_plan(self.run_installer('zsh', '-n', '-v'), None)

    def test_bat_protects_potential_atuin_paths_before_probing(self):
        self.mock_atuin_version('atuin 18.23.0')
        custom = self.work / 'atuin'
        xdg = self.xdg / 'config'
        self.env.update(ATUIN_HOME=str(custom), XDG_CONFIG_HOME=str(xdg))
        before = snapshot_tree(self.root)
        for path in (self.legacy, self.modern, xdg / 'atuin/config.toml', custom / 'config.toml'):
            with self.subTest(path=path):
                self.env['BAT_CONFIG_PATH'] = str(path)
                result = self.run_installer('zsh', code=1)
                self.assertIn('[ERROR] bat configuration overlaps', result.stderr)
                self.assertNotIn('ambiguous', result.stderr)
                self.assertEqual(before, snapshot_tree(self.root))
        self.env['ATUIN_CONFIG_DIR'] = str(self.home / 'explicit')
        self.assert_atuin_plan(self.run_installer('zsh', '-n', '-v'), self.home / 'explicit/config.toml')
        self.assert_version_calls(0)
        self.assertEqual(before, snapshot_tree(self.root))

    def test_preflight_and_unrelated_installers_do_not_run_atuin(self):
        self.forbid_app_execution()
        for script, kernel, distro in (('vim', 'Linux', 'linux'), ('ubuntu', 'Linux', 'ubuntu'),
                                       ('synology', 'Linux', 'synology')):
            with self.subTest(script=script):
                self.simulate_platform(kernel, distro=distro)
                self.run_installer(script, '-n')
        self.simulate_platform('Linux')
        self.env['XDG_CONFIG_HOME'] = 'relative'
        self.assertIn('Unsafe XDG_CONFIG_HOME', self.run_installer('zsh', code=1).stderr)
        del self.env['XDG_CONFIG_HOME']
        bat = self.home / '.config/bat/config'
        bat.mkdir(parents=True)
        self.assertIn('unsupported file type', self.run_installer('zsh', code=1).stderr)
        bat.rmdir()

        self.copy_checkout()
        for source in ('common/.config/atuin/config.toml', 'zsh/startup/zshenv.zsh'):
            path = self.checkout / source
            content = path.read_bytes()
            path.unlink()
            self.assertIn('Missing or unreadable source', self.run_installer('zsh', code=1).stderr)
            path.write_bytes(content)
        (self.home / '.zshenv').mkdir()
        self.assertIn('unsupported file type', self.run_installer('zsh', code=1).stderr)
        (self.home / '.zshenv').rmdir()
        (self.home / '.zshenv').write_text('existing startup file')
        (self.home / '.dotfiles-backup').symlink_to(self.work)
        before = snapshot_tree(self.root)
        self.assertIn('Backup directory', self.run_installer('zsh', '-f', code=1).stderr)
        self.assertEqual(before, snapshot_tree(self.root))

    def test_probe_uses_path_executable_and_redirects_stdin(self):
        self.mock_atuin_version('atuin 18.24.0')
        fixture = '''
atuin() { touch "$HOME/ran-an-application"; return 99; }
export -f atuin
exec "$@" </dev/zero
'''
        result = self.run_command(['/bin/bash', '-c', fixture, 'fixture',
                                   *self.installer_command('zsh', '-n', '-v')])
        self.assert_atuin_plan(result, self.modern)
        self.assert_version_calls(1)

    def test_modern_plan_runs_once_for_zsh_and_mac_in_each_mode(self):
        self.mock_atuin_version('atuin 18.24.0 (NO_GIT)')
        for path in (self.legacy, self.modern):
            path.parent.mkdir(parents=True)
            path.write_text('original settings')
        before = snapshot_tree(self.home)
        self.assert_atuin_plan(self.run_installer('zsh', '-f', '-n', '-v'), self.modern)
        self.assertEqual(before, snapshot_tree(self.home))
        self.run_installer('zsh')
        self.assertEqual(self.modern.read_text(), 'original settings')
        self.assert_version_calls(2)

        self.simulate_platform('Darwin')
        before = snapshot_tree(self.home)
        self.assert_atuin_plan(self.run_installer('mac', '-f', '-n', '-v'), self.modern)
        self.assertEqual(before, snapshot_tree(self.home))
        self.run_installer('mac', '-f')
        self.assert_file_matches(self.modern, 'common/.config/atuin/config.toml')
        self.assertEqual(self.legacy.read_text(), 'original settings')
        self.assert_version_calls(4)
        before = snapshot_tree(self.home)
        self.run_installer('mac', '-f')
        self.assertEqual(before, snapshot_tree(self.home))
        self.assert_version_calls(5)
        backup, = self.backup_runs()
        self.run_command(['/bin/cp', '-p', str(backup / 'home/.atuin/config.toml'), str(self.modern)])
        self.assertEqual(self.modern.read_text(), 'original settings')

    def test_cross_installer_destinations_are_reserved_even_when_missing(self):
        for script, kernel in (('zsh', 'Linux'), ('mac', 'Darwin')):
            self.simulate_platform(kernel)
            for name in ('.vimrc.local', '.vim/coc-settings.json', '.GITCONFIG', '.bash_aliases',
                         '.vim/dotvim/config/options.vim', '.zshenv', '.zsh/.zprofile',
                         '.zsh/.zkbd/xterm-256color-unknown-linux-gnu',
                         '.dotfiles-backup/run.example/original', '.dotfiles-install-old.lock/file',
                         '.dotvim-backup.old/file', '.dotfiles-stage.old/file'):
                target = self.home / name
                self.env['BAT_CONFIG_PATH'] = str(target)
                for exists in (False, True):
                    with self.subTest(script=script, name=name, exists=exists):
                        if exists:
                            target.parent.mkdir(parents=True, exist_ok=True)
                            target.write_text('user data')
                        before = snapshot_tree(self.home)
                        self.run_installer(script, '--force', '--dry-run', code=1)
                        self.run_installer(script, '--force', code=1)
                        self.assertEqual(before, snapshot_tree(self.home))

    def test_rejects_unsafe_path_types_and_app_overlap(self):
        protected = self.home / '.vimrc.local'
        protected.write_text('private')
        alias = self.work / 'bat config'
        self.env['BAT_CONFIG_PATH'] = str(alias)
        os.link(protected, alias)
        self.assertIn('overlaps a declared destination', self.run_installer('zsh', '-f', code=1).stderr)
        alias.unlink()
        unrelated = self.work / 'other file'
        unrelated.write_text('other data')
        os.link(unrelated, alias)
        self.assertIn('single-link', self.run_installer('zsh', '-f', code=1).stderr)
        alias.unlink()
        alias.symlink_to(self.work / 'missing')
        self.assertIn('symbolic link', self.run_installer('zsh', '-f', code=1).stderr)
        alias.unlink()
        alias.symlink_to(self.home, target_is_directory=True)
        for target in (alias / 'config', 'relative/path', self.checkout / 'README.md'):
            self.env['BAT_CONFIG_PATH'] = str(target)
            self.run_installer('zsh', '-f', code=1)
        self.env['ATUIN_CONFIG_DIR'] = str(self.work / 'atuin')
        self.env['BAT_CONFIG_PATH'] = str(self.work / 'atuin/config.toml/nested')
        self.assertIn('Conflicting installation targets', self.run_installer('zsh', '-n', code=1).stderr)
        self.assertEqual(protected.read_text(), 'private')
