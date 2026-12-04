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
            self.assert_file_matches(self.home / '.vim/dotvim' / relative, f'vim/runtime/{relative}')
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
        self.run_installer('vim')
        self.assertEqual(before, snapshot_tree(self.home))
        self.run_installer('vim', '--force')
        for target in targets:
            relative = ('.vimrc' if target.name == '.vimrc'
                        else 'runtime/' + target.relative_to(self.home / '.vim/dotvim').as_posix())
            self.assert_file_matches(target, f'vim/{relative}')
        for relative in ('.vimrc.local', '.vim/coc-settings.json', '.vim/coc.vim', '.vim_data/session'):
            self.assertEqual((self.home / relative).read_text(), 'my own text')

    def test_force_preserves_safe_mode_and_skips_equal_contents(self):
        target = self.home / '.vimrc'
        target.write_bytes((ROOT / 'vim/.vimrc').read_bytes())
        target.chmod(0o600)
        identity = target.stat().st_ino
        self.run_installer('vim', '--force')
        self.assertEqual(target.stat().st_ino, identity)
        self.assertEqual(self.backup_runs(), [])
        target.write_text('user config')
        self.run_installer('vim', '--force')
        self.assertEqual(target.read_bytes(), (ROOT / 'vim/.vimrc').read_bytes())
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        backup = self.backup_runs()[0] / 'home/.vimrc'
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(backup.read_text(), 'user config')

    def test_rejects_unsafe_user_mode_without_replacing(self):
        target = self.home / '.vimrc'
        target.write_text('unsafe mode')
        target.chmod(0o666)
        before = snapshot_tree(self.home)
        for flags in ((), ('--force',), ('--dry-run', '--force')):
            self.assertIn('Unsafe owner or permissions', self.run_installer('vim', *flags, code=1).stderr)
            self.assertEqual(snapshot_tree(self.home), before)

    def test_missing_required_source_preflight(self):
        checkout = self.copy_checkout()
        (checkout / 'vim/.vimrc').unlink()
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

    def test_runtime_discovery_and_required_sources(self):
        checkout = self.copy_checkout()
        source = checkout / 'vim/runtime'
        for relative in ('config/new.vim', 'config/clang-format/v24.vim', 'autoload/dotvim/new.vim',
                         'autoload/xolox/new.vim', 'after/plugin/sub dir/추가 [mode] #1.vim',
                         r'indent/nested/back\slash.data'):
            path = source / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('" additional module\n')
        expected = {file.relative_to(source) for file in source.rglob('*') if file.is_file()}
        for relative in ('config/.dotfiles-stage.vim', 'config/old.bak.vim', 'docs/notes.txt',
                         'fixtures/input.vim', 'after/tests/fixture.vim', 'after/README.md',
                         'after/temporary.tmp.vim', 'after/autosave.vim~'):
            path = source / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('ignore')
        runtime = self.home / '.vim/dotvim'
        self.env['LC_ALL'] = 'en_US.UTF-8'
        preview = self.run_installer('vim', '--dry-run', '--verbose')
        self.env['LC_ALL'] = 'C'
        other_preview = self.run_installer('vim', '--dry-run', '--verbose')
        def sources(result):
            return [line for line in result.stdout.splitlines() if line.startswith('[INFO] Source: ')]
        self.assertEqual(sources(preview), sources(other_preview))
        expected_order = sorted(expected, key=lambda path: os.fsencode(path.as_posix()))
        preview_targets = [line.split(' -> ', 1)[1].removesuffix(' (missing)')
                           for line in sources(preview)]
        self.assertEqual(preview_targets[-1], str(self.home / '.vimrc'))
        self.assertEqual(preview_targets[2:-1], [str(runtime / relative) for relative in expected_order])
        result = self.run_installer('vim')
        self.assertIn('~/.vimrc ', [line for line in result.stdout.splitlines()
                                   if line.startswith('[NEW]')][-1])
        self.assertEqual(expected, {file.relative_to(runtime) for file in runtime.rglob('*') if file.is_file()})
        for relative in expected:
            (runtime / relative).write_text('old')
        self.run_installer('vim', '-f')
        for relative in expected:
            self.assertEqual((runtime / relative).read_bytes(), (source / relative).read_bytes())
        before = snapshot_tree(self.home)
        self.run_installer('vim', '-f')
        self.assertEqual(before, snapshot_tree(self.home))
        (source / 'config/foreign.vim').symlink_to(self.work / 'missing')
        self.run_installer('vim', '-f', code=1)
        self.assertEqual(before, snapshot_tree(self.home))
