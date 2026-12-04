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
            XDG_CONFIG_HOME=str(locations / 'ignore-xdg'),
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
        self.assertIn('Atuin config is ambiguous', result.stderr)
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

    def test_modern_uses_legacy_home_config_when_xdg_override_has_no_config(self):
        self.atuin_version('18.26.0')
        old_home_config = self.home / '.config/atuin/config.toml'
        old_home_config.parent.mkdir(parents=True)
        old_home_config.write_text('legacy settings')
        self.env['XDG_CONFIG_HOME'] = str(self.xdg / 'config')
        self.run_installer('zsh', '-f')
        self.assert_file_matches(old_home_config, 'common/.config/atuin/config.toml')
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
        self.assertIn('Cannot verify the Atuin version', run.stderr)
        self.assertEqual(list(self.home.iterdir()), [])
