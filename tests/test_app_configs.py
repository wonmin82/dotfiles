import os
import time

from support import IsolatedTest, snapshot_tree


class ApplicationConfigs(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.simulate_platform('Linux')

    def atuin_version(self, version):
        self.mock_command('atuin', f"""
[[ "$*" == --version && $MISE_OFFLINE == true && $MISE_AUTO_INSTALL == false ]]
printf 'atuin %s\\n' '{version}'
""")

    def test_defaults_work_without_binaries_and_respect_xdg(self):
        config = self.xdg / 'config'
        self.env['XDG_CONFIG_HOME'] = str(config)
        self.run_installer('zsh')
        self.assert_file_matches(config / 'atuin/config.toml', 'common/.config/atuin/config.toml')
        self.assert_file_matches(config / 'bat/config', 'common/.config/bat/config')
        self.assertFalse((self.home / '.config').exists())

    def test_precedence_for_explicit_paths_without_launching_apps(self):
        self.mock_command('atuin', 'exit 97')
        self.mock_command('bat', 'exit 97')
        locations = self.work / '사용자 경로'
        self.env.update(
            ATUIN_CONFIG_DIR=str(locations / 'atuin'),
            ATUIN_HOME=str(locations / 'ignore-atuin'),
            BAT_CONFIG_PATH=str(locations / 'bat settings'),
            BAT_CONFIG_DIR=str(locations / 'ignore-bat'),
            XDG_CONFIG_HOME='ignore-relative-xdg',
        )
        before = snapshot_tree(self.root)
        self.run_installer('zsh', '--force', '--dry-run')
        self.assertEqual(before, snapshot_tree(self.root))
        self.run_installer('zsh')
        self.assert_file_matches(locations / 'atuin/config.toml', 'common/.config/atuin/config.toml')
        self.assert_file_matches(locations / 'bat settings', 'common/.config/bat/config')
        for unused in ('ignore-atuin', 'ignore-bat', 'ignore-xdg'):
            self.assertFalse((locations / unused).exists())

    def test_atuin_existing_layout_and_version_precedence(self):
        modern = self.home / '.atuin/config.toml'
        legacy = self.xdg / 'config/atuin/config.toml'
        self.env['XDG_CONFIG_HOME'] = str(legacy.parent.parent)
        for path in (modern, legacy):
            path.parent.mkdir(parents=True)
            path.write_text('old ' + path.parent.name)

        before = snapshot_tree(self.root)
        result = self.run_installer('zsh', '-f', code=1)
        self.assertIn('conflicting legacy and current files', result.stderr)
        self.assertEqual(before, snapshot_tree(self.root))
        self.atuin_version('18.23.0')
        self.run_installer('zsh', '-f')
        self.assert_file_matches(legacy, 'common/.config/atuin/config.toml')
        self.assertEqual(modern.read_text(), 'old .atuin')
        legacy.write_text('leave the legacy config')
        self.atuin_version('18.24.0')
        self.run_installer('zsh', '-f')
        self.assert_file_matches(modern, 'common/.config/atuin/config.toml')
        self.assertEqual(legacy.read_text(), 'leave the legacy config')

    def test_fresh_modern_and_explicit_atuin_home_and_bat_dir(self):
        self.atuin_version('18.24.0')
        self.run_installer('zsh')
        self.assert_file_matches(self.home / '.atuin/config.toml', 'common/.config/atuin/config.toml')
        relocated = self.work / 'app configs'
        self.env.update(ATUIN_HOME=str(relocated / 'atuin'), BAT_CONFIG_DIR=str(relocated / 'bat'))
        self.run_installer('zsh', '-f')
        self.assert_file_matches(relocated / 'atuin/config.toml', 'common/.config/atuin/config.toml')
        self.assert_file_matches(relocated / 'bat/config', 'common/.config/bat/config')
        self.atuin_version('18.23.0')
        self.assertIn('does not support ATUIN_HOME', self.run_installer('zsh', '-f', code=1).stderr)

    def test_legacy_home_config_keeps_xdg_layout_without_a_version_probe(self):
        self.mock_command('atuin', 'exit 99')
        old_home_config = self.home / '.config/atuin/config.toml'
        old_home_config.parent.mkdir(parents=True)
        old_home_config.write_text('legacy settings')
        self.env['XDG_CONFIG_HOME'] = str(self.xdg / 'config')
        self.run_installer('zsh', '-f')
        self.assertEqual(old_home_config.read_text(), 'legacy settings')
        self.assert_file_matches(self.xdg / 'config/atuin/config.toml', 'common/.config/atuin/config.toml')
        self.assertFalse((self.home / '.atuin/config.toml').exists())

    def test_force_preserves_at_time_backup_and_leaves_data_alone(self):
        self.run_installer('zsh')
        configs = ('.config/atuin/config.toml', '.config/bat/config')
        for name in configs:
            (self.home / name).write_text(f'retain {name}')
        data = ('.zsh_data/.zsh_history', '.atuin/history.db', '.atuin/key',
                '.atuin/session', '.config/bat/syntaxes/note')
        for name in data:
            path = self.home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name)
        before = snapshot_tree(self.home)
        self.run_installer('zsh')
        self.assertEqual(before, snapshot_tree(self.home))
        self.run_installer('zsh', '-f')
        for name in data:
            self.assertEqual((self.home / name).read_text(), name)
        run, = self.backup_runs()
        for name in configs:
            self.assertEqual((run / 'home' / name).read_text(), f'retain {name}')
        before = snapshot_tree(self.home)
        self.run_installer('zsh', '-f')
        self.assertEqual(before, snapshot_tree(self.home))

    def test_rejects_relative_or_overlapping_paths(self):
        for key, value in (
            ('ATUIN_CONFIG_DIR', 'relative'),
            ('ATUIN_HOME', 'relative'),
            ('XDG_CONFIG_HOME', 'relative'),
            ('BAT_CONFIG_DIR', 'relative'),
            ('BAT_CONFIG_PATH', 'relative'),
            ('BAT_CONFIG_PATH', ''),
            ('BAT_CONFIG_PATH', str(self.home / '.zshenv')),
            ('BAT_CONFIG_PATH', str(self.home / '.atuin/history.db')),
            ('BAT_CONFIG_PATH', str(self.home / '.config/book/../file')),
        ):
            with self.subTest(key=key, value=value):
                self.env[key] = value
                before = snapshot_tree(self.root)
                self.run_installer('zsh', '--force', '--dry-run', code=1)
                self.assertEqual(before, snapshot_tree(self.root))
                del self.env[key]

    def test_symlink_and_unknown_atuin_version_fail_before_writes(self):
        target = self.work / 'regular file'
        target.write_text('other data')
        link = self.work / 'linked file'
        link.symlink_to(target)
        self.env['BAT_CONFIG_PATH'] = str(link)
        self.assertIn('symbolic link', self.run_installer('zsh', '-f', code=1).stderr)
        self.assertEqual(target.read_text(), 'other data')
        del self.env['BAT_CONFIG_PATH']
        self.atuin_version('unrecognized')
        run = self.run_installer('zsh', '-f', code=1)
        self.assertIn('the version probe failed', run.stderr)
        self.assertEqual(list(self.home.iterdir()), [])


    def test_cross_installer_destinations_are_reserved_even_when_missing(self):
        for script, kernel in (('zsh', 'Linux'), ('mac', 'Darwin')):
            self.simulate_platform(kernel)
            for name in ('.vimrc.local', '.vim/coc-settings.json', '.GITCONFIG', '.tmux.conf',
                         '.vimrc', '.vim/dotvim/config/options.vim', '.zshenv', '.bash_aliases',
                         '.config/fontconfig/fonts.conf', '.ssh/id_ed25519', '.cache/bat/blob',
                         '.dotfiles-backup/run.example/original', '.dotvim-backup.old/file',
                         '.zsh/.zkbd/custom-map', '.dotfiles-stage.old/file'):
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

    def test_rejects_path_aliases_and_app_overlap(self):
        protected = self.home / '.vimrc.local'
        protected.write_text('private')
        alias = self.work / 'bat config'
        os.link(protected, alias)
        self.env['BAT_CONFIG_PATH'] = str(alias)
        self.assertIn('overlaps a protected path', self.run_installer('zsh', '-f', code=1).stderr)
        alias.unlink()
        unrelated = self.work / 'other file'
        unrelated.write_text('unrelated data')
        os.link(unrelated, alias)
        self.assertIn('single-link', self.run_installer('zsh', '-f', code=1).stderr)
        alias.unlink()
        alias.symlink_to(self.work / 'missing')
        self.assertIn('symbolic link', self.run_installer('zsh', '-f', code=1).stderr)
        alias.unlink()
        alias.symlink_to(self.home, target_is_directory=True)
        self.env['BAT_CONFIG_PATH'] = str(alias / 'config')
        self.assertIn('Unsafe parent', self.run_installer('zsh', '-f', code=1).stderr)
        self.env['ATUIN_CONFIG_DIR'] = str(self.work / 'atuin')
        self.env['BAT_CONFIG_PATH'] = str(self.work / 'atuin/config.toml/nested')
        self.assertIn('overlaps an Atuin', self.run_installer('zsh', '-n', code=1).stderr)
        self.assertEqual(protected.read_text(), 'private')

    def test_unknown_or_missing_shim_is_optional_only_for_default(self):
        self.mock_command('atuin', '[[ $MISE_OFFLINE == true && $MISE_AUTO_INSTALL == false ]]; exit 127')
        result = self.run_installer('zsh')
        self.assertIn('Skipping Atuin configuration', result.stderr)
        self.assertIn('Skipped: 1', result.stdout)
        self.assertTrue((self.home / '.zshenv').is_file())
        self.assertFalse((self.home / '.atuin').exists() or (self.home / '.config/atuin').exists())
        before = snapshot_tree(self.home)
        self.run_installer('zsh', '-f', code=1)
        self.assertEqual(before, snapshot_tree(self.home))

    def test_version_timeout_terminates_probe_group(self):
        self.mock_command('atuin', """
sleep 60 &
printf '%s\n' "$!" > "$HOME/probe-child"
wait
""")
        started = time.monotonic()
        result = self.run_installer('zsh', '--force', code=1)
        self.assertIn('timed out', result.stderr)
        self.assertLess(time.monotonic() - started, 10)
        pid = int((self.home / 'probe-child').read_text())
        ps = self.run_command(['/bin/sh', '-c', 'ps -o stat= -p "$1" || :', 'probe', str(pid)])
        self.assertRegex(ps.stdout.strip(), r'^$|^Z')
        self.assertFalse((self.home / '.zshenv').exists())

    def test_dry_run_does_not_start_an_unconfined_version_wrapper(self):
        self.mock_command('atuin', 'touch "$HOME/ran-atuin"; printf "atuin 18.24.0\n"')
        before = snapshot_tree(self.root)
        result = self.run_installer('zsh', '--dry-run')
        self.assertIn('Skipping Atuin configuration', result.stderr)
        self.assertEqual(before, snapshot_tree(self.root))
