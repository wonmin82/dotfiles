import os

from support import IsolatedTest, snapshot_tree


class ApplicationConfigs(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.simulate_platform('Linux')

    def forbid_app_execution(self):
        for name in ('atuin', 'bat'):
            self.mock_command(name, 'touch "$HOME/ran-an-application"; exit 99')

    def test_missing_programs_choose_fresh_legacy_and_bat_defaults(self):
        self.env['XDG_CONFIG_HOME'] = str(self.xdg / 'config')
        self.run_installer('zsh')
        for source in ('atuin/config.toml', 'bat/config'):
            self.assert_file_matches(self.xdg / 'config' / source, f'common/.config/{source}')

    def test_empty_xdg_uses_the_same_defaults_as_unset_xdg(self):
        unset = self.run_installer('zsh', '--force', '--dry-run')
        self.env['XDG_CONFIG_HOME'] = ''
        empty = self.run_installer('zsh', '--force', '--dry-run')
        self.assertEqual(unset.stdout, empty.stdout)
        self.run_installer('zsh', '--force')
        for source in ('atuin/config.toml', 'bat/config'):
            self.assert_file_matches(self.home / '.config' / source, f'common/.config/{source}')

    def test_invalid_selected_overrides_fail_before_any_changes(self):
        self.forbid_app_execution()
        self.mock_command('mkdir', 'touch "$HOME/attempted-directory-creation"; exit 99')
        (self.home / '.vimrc.local').write_text('my configuration')
        overrides = (
            ('ATUIN_CONFIG_DIR', {'ATUIN_HOME': str(self.work / 'atuin')}),
            ('ATUIN_HOME', {}),
            ('BAT_CONFIG_PATH', {'BAT_CONFIG_DIR': str(self.work / 'bat')}),
            ('BAT_CONFIG_DIR', {}),
        )
        modes = ((), ('--force',), ('--dry-run',), ('--force', '--dry-run'))
        before = snapshot_tree(self.root)
        for variable, lower in overrides:
            for value in ('', 'relative'):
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
        self.forbid_app_execution()
        before = snapshot_tree(self.home)
        for force in (True, False):
            flags = ('--force',) if force else ()
            preview = self.run_installer('zsh', *flags, '--dry-run', code=int(force))
            self.assertIn('ATUIN_CONFIG_DIR', preview.stderr)
            self.assertEqual(before, snapshot_tree(self.home))
            applied = self.run_installer('zsh', *flags, code=int(force))
            self.assertEqual(preview.stderr, applied.stderr)
        self.assertTrue((self.home / '.zshenv').exists())
        self.assertFalse((self.home / 'ran-an-application').exists())
        self.assertFalse((self.home / '.config/atuin/config.toml').exists())

    def test_existing_legacy_layout_only_updates_config_files(self):
        self.forbid_app_execution()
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

    def test_explicit_atuin_home_without_program_and_unconfirmed_support(self):
        self.env.update(ATUIN_HOME=str(self.work / 'atuin'), BAT_CONFIG_DIR=str(self.work / 'bat'))
        self.run_installer('zsh')
        self.assert_file_matches(self.work / 'atuin/config.toml', 'common/.config/atuin/config.toml')
        self.assert_file_matches(self.work / 'bat/config', 'common/.config/bat/config')
        self.forbid_app_execution()
        before = snapshot_tree(self.home)
        self.run_installer('zsh', '--force', code=1)
        self.assertEqual(before, snapshot_tree(self.home))

    def test_two_existing_layouts_require_confirmation(self):
        for name in ('.config/atuin/config.toml', '.atuin/config.toml'):
            destination = self.home / name
            destination.parent.mkdir(parents=True)
            destination.write_text(name)
        result = self.run_installer('zsh', '--force', '--dry-run', code=1)
        self.assertIn('Set ATUIN_CONFIG_DIR explicitly', result.stderr)
        self.assertFalse((self.home / '.zshenv').exists())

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
