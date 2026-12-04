import os

from support import IsolatedTest, ROOT, snapshot_tree


class InstallEngine(IsolatedTest):
    def test_install_preview_order_and_idempotence(self):
        before = snapshot_tree(self.root)
        preview = self.run_installer('vim', '-n')
        self.assertEqual(before, snapshot_tree(self.root))
        self.assertFalse(self.lock().exists())
        install = self.run_installer('vim')
        preview_files = [line.removeprefix('[DRY-RUN] ') for line in preview.stdout.splitlines()
                         if line.startswith('[DRY-RUN] [NEW]')]
        applied = [line for line in install.stdout.splitlines() if line.startswith('[NEW]')]
        self.assertEqual(applied, preview_files)
        self.assertIn('~/.vimrc ', applied[-1])
        expected = ('config/options.vim', 'config/clang-format/v23.vim',
                    'autoload/dotvim/session.vim', 'autoload/xolox/session.vim', 'coc.vim')
        for relative in expected:
            self.assert_file_matches(self.home / '.vim/dotvim' / relative, f'vim/{relative}')
        self.assert_file_matches(self.home / '.vimrc', 'vim/.vimrc')
        self.assert_file_matches(self.home / '.vimrc.local', 'vim/.vimrc.local')
        self.assert_file_matches(self.home / '.vim/coc-settings.json', 'vim/coc-settings.json')
        before = snapshot_tree(self.home)
        self.run_installer('vim', '--force')
        self.assertEqual(before, snapshot_tree(self.home))
        self.assertEqual(self.backup_runs(), [])

    def test_default_preservation_and_force_scope(self):
        self.run_installer('vim')
        targets = [path for path in (self.home / '.vim/dotvim').rglob('*') if path.is_file()]
        targets.append(self.home / '.vimrc')
        self.assertGreater(len(targets), 25)
        for target in targets:
            target.write_text('old managed text')
        for relative in ('.vimrc.local', '.vim/coc-settings.json', '.vim/coc.vim', '.vim_data/session'):
            target = self.home / relative
            target.parent.mkdir(exist_ok=True)
            target.write_text('my own text')
        before = snapshot_tree(self.home)
        self.run_installer('vim', '--skip-existing')
        self.assertEqual(before, snapshot_tree(self.home))
        self.run_installer('vim', '--force')
        for target in targets:
            relative = '.vimrc' if target.name == '.vimrc' else target.relative_to(self.home / '.vim/dotvim')
            self.assert_file_matches(target, f'vim/{relative}')
        for relative in ('.vimrc.local', '.vim/coc-settings.json', '.vim/coc.vim', '.vim_data/session'):
            self.assertEqual((self.home / relative).read_text(), 'my own text')

    def test_identical_content_with_different_mode_has_backup(self):
        target = self.home / '.vimrc'
        target.write_bytes((ROOT / 'vim/.vimrc').read_bytes())
        target.chmod(0o600)
        self.run_installer('vim')
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.run_installer('vim', '--force')
        self.assert_file_matches(target, 'vim/.vimrc')
        backup = self.backup_runs()[0] / 'home/.vimrc'
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(backup.read_bytes(), target.read_bytes())

    def test_missing_required_source_preflight(self):
        checkout = self.copy_checkout()
        (checkout / 'vim/config/options.vim').unlink()
        before = snapshot_tree(self.home)
        for flags in ((), ('-n', '-f')):
            result = self.run_installer('vim', *flags, code=1)
            self.assertIn('Missing or unreadable source', result.stderr)
            self.assertEqual(before, snapshot_tree(self.home))
        self.assertFalse(self.lock().exists())

    def test_managed_symlink_has_its_own_backup(self):
        self.simulate_platform('Linux')
        self.run_installer('zsh')
        target = self.home / '.zsh/.zkbd/xterm-256color-unknown-linux-gnu'
        expected = self.home / '.zsh/.zkbd/xterm-256color-ubuntu-linux-gnu'
        self.assertEqual(target.readlink(), expected)
        outside = self.work / 'data'
        outside.write_text('untouched')
        target.unlink()
        target.symlink_to(outside)
        self.run_installer('zsh')
        self.assertEqual(target.readlink(), outside)
        self.run_installer('zsh', '--force')
        self.assertEqual(target.readlink(), expected)
        backup = self.backup_runs()[0] / 'home' / target.relative_to(self.home)
        self.assertEqual(os.readlink(backup), str(outside))
        self.assertEqual(outside.read_text(), 'untouched')
