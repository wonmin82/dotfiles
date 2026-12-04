import os

from support import IsolatedTest, snapshot_tree


class ManifestDeclarations(IsolatedTest):
    def append(self, scope, declarations):
        manifest = self.copy_checkout() / 'manifests' / f'{scope}.sh'
        with manifest.open('a') as stream:
            stream.write('\n' + declarations + '\n')

    def test_shared_declaration_selects_ubuntu_and_protects_its_catalog_destination(self):
        self.append('ubuntu', 'file ubuntu/.inputrc ".config/example test"')
        self.simulate_platform('Linux', distro='ubuntu')
        self.run_installer('ubuntu')
        target = self.home / '.config/example test'
        self.assert_file_matches(target, 'ubuntu/.inputrc')

        target.unlink()
        self.simulate_platform('CYGWIN_NT-10.0')
        self.assertNotIn(str(target), self.run_installer('cygwin', '-n', '-v').stdout)
        self.simulate_platform('Darwin')
        self.env['BAT_CONFIG_PATH'] = str(target)
        before = snapshot_tree(self.root)
        result = self.run_installer('zsh', '-n', '-v', code=1)
        self.assertIn('overlaps a declared destination', result.stderr)
        self.assertEqual(before, snapshot_tree(self.root))

    def test_catalog_expands_runtime_and_reserves_platform_alternatives_without_probes(self):
        checkout = self.copy_checkout()
        added = checkout / 'vim/runtime/after/plugin/example.vim'
        added.parent.mkdir(parents=True)
        added.write_text('" New runtime file\n')
        before = snapshot_tree(self.root)
        result = self.run_command(['/bin/bash', '-c', """
set -euo pipefail
source "$1"
installer_init zsh 'Catalog fixture' --change-shell
installer_setup
platform=synology
plan_app_configs() { echo 'unexpected app planning' >&2; return 77; }
plan_shell_change() { echo 'unexpected shell planning' >&2; return 78; }
collect_declared_targets
(( plan_size == 0 ))
printf '%s\\n' "${declared_targets[@]}"
""", 'catalog', str(checkout / 'install-zsh-config.sh')])
        expected = (
            '.profile', '.zshenv', '.zsh/.zprofile', '.zsh/.zkbd/xterm-256color-unknown-linux-gnu',
            '.vimrc.local', '.vim/coc-settings.json', '.vim/dotvim/after/plugin/example.vim',
        )
        paths = set(result.stdout.splitlines())
        self.assertTrue({str(self.home / relative) for relative in expected} <= paths)
        self.assertIn('/etc/apt/apt.conf.d/99retries', paths)
        self.assertEqual(before, snapshot_tree(self.root))

        self.simulate_platform('Linux')
        self.env['ATUIN_CONFIG_DIR'] = str(self.home / '.vim/dotvim/after/plugin/example.vim')
        self.assertIn('overlaps a declared destination', self.run_installer('zsh', '-n', code=1).stderr)

    def test_invalid_declarations_fail_before_writes_even_with_following_entries(self):
        checkout = self.copy_checkout()
        manifest = checkout / 'manifests/vim.sh'
        original = manifest.read_text()
        (checkout / 'outside').symlink_to(self.fixtures, target_is_directory=True)
        (self.fixtures / 'private').write_text('external source')
        cases = (
            ('file vim/.vimrc', 'Expected file'),
            ('file vim/.vimrc unused unknown', 'Expected file'),
            ('initial vim/.vimrc temporary extra', 'Expected initial'),
            ('link .vimrc', 'Expected link'),
            ('link self self', 'Link target must be outside'),
            ('system_file vim/.vimrc /etc/example', 'requires the Ubuntu system manifest'),
            ('tree vim/runtime', 'Expected tree'),
            ('file vim/missing missing', 'Missing or unreadable source'),
            ('file ../private escaped', 'Invalid repository-relative source'),
            ('file outside/private escaped', 'Missing or unsafe source directory'),
            ('file vim/.vimrc /tmp/escaped', 'Invalid HOME-relative destination'),
            ('file vim/.vimrc ../escaped', 'Invalid HOME-relative destination'),
            ('file vim/.vimrc .dotfiles-backup/new', 'Unsafe installation target'),
        )
        for declaration, message in cases:
            with self.subTest(declaration=declaration):
                manifest.write_text(declaration + '\n' + original)
                before = snapshot_tree(self.home)
                for flags in ((), ('--force', '--dry-run')):
                    self.assertIn(message, self.run_installer('vim', *flags, code=1).stderr)
                    self.assertEqual(before, snapshot_tree(self.home))
                self.assertFalse(self.lock().exists())

    def test_tree_rejects_unsafe_sources_and_unsupported_entries(self):
        checkout = self.copy_checkout()
        manifest = checkout / 'manifests/vim.sh'
        original = manifest.read_text()
        extra = checkout / 'extra'
        extra.mkdir()
        (extra / '.ignored').touch()
        (self.fixtures / 'external').write_text('outside checkout')
        (checkout / 'external').symlink_to(self.fixtures, target_is_directory=True)
        cases = (
            ('tree missing .other', 'Missing or unreadable source'),
            ('tree vim/.vimrc .other', 'Missing or unreadable source'),
            ('tree extra .other', 'Empty deployment tree'),
            ('tree ../fixtures .other', 'Expected tree'),
            ('tree external .other', 'Missing or unreadable source'),
            ('tree external/nested .other', 'Missing or unsafe source directory'),
            ('tree extra ../escaped', 'Expected tree'),
        )
        for declaration, message in cases:
            with self.subTest(declaration=declaration):
                manifest.write_text(original + '\n' + declaration + '\n')
                self.assertIn(message, self.run_installer('vim', '-n', code=1).stderr)

        manifest.write_text(original)
        source = checkout / 'vim/runtime'
        (source / 'docs').mkdir()
        for relative, create, message in (
            ('docs/.unexpected', lambda path: path.symlink_to(self.fixtures), 'Unexpected symbolic link'),
            ('outside.vim', lambda path: path.symlink_to(self.fixtures / 'external'), 'Unexpected symbolic link'),
            ('special.vim', os.mkfifo, 'unsupported file type'),
            ('line\nbreak.vim', lambda path: path.touch(), 'Unsupported path'),
        ):
            with self.subTest(relative=relative):
                path = source / relative
                create(path)
                before = snapshot_tree(self.home)
                self.assertIn(message, self.run_installer('vim', '--force', code=1).stderr)
                self.assertEqual(before, snapshot_tree(self.home))
                path.unlink()

    def test_failed_traversal_does_not_publish_a_partial_tree(self):
        self.mock_command('find', '/usr/bin/find "$@"\nexit 23')
        before = snapshot_tree(self.root)
        result = self.run_installer('vim', '--force', code=1)
        self.assertIn('Could not scan deployment tree', result.stderr)
        self.assertEqual(before, snapshot_tree(self.root))
        self.assertFalse(self.lock().exists())

    def test_duplicate_and_ancestor_conflicts_with_expanded_targets(self):
        checkout = self.copy_checkout()
        manifest = checkout / 'manifests/vim.sh'
        original = manifest.read_text()
        before = snapshot_tree(self.home)
        for declaration in (
            'initial vim/.vimrc .vim/dotvim/config/options.vim',
            'file vim/.vimrc .vim/dotvim/config/options.vim/child',
            'file vim/.vimrc .vim/dotvim/config',
            'file vim/.vimrc .vim/dotvim/CONFIG/OPTIONS.VIM',
            'tree vim/runtime .vim/dotvim',
        ):
            with self.subTest(declaration=declaration):
                manifest.write_text(original + '\n' + declaration + '\n')
                self.assertIn('Conflicting installation targets', self.run_installer('vim', '-n', code=1).stderr)
                self.assertEqual(before, snapshot_tree(self.home))

    def test_force_replaces_one_tree_file_and_preserves_unmanaged_paths(self):
        checkout = self.copy_checkout()
        source = checkout / 'vim/runtime/plugin/new.vim'
        source.parent.mkdir()
        source.write_text('" New runtime file\n')
        tree = self.home / '.vim/dotvim'
        directory = tree / 'plugin'
        directory.mkdir(parents=True)
        existing = directory / 'new.vim'
        existing.write_text('original text')
        existing.chmod(0o600)
        other = directory / 'user.vim'
        os.link(existing, other)
        prior = directory.stat().st_ino, other.stat().st_ino
        self.run_installer('vim')
        self.assertEqual(existing.read_text(), 'original text')
        self.run_installer('vim', '--force')
        self.assertEqual(existing.read_text(), source.read_text())
        self.assertEqual(existing.stat().st_mode & 0o777, 0o600)
        self.assertEqual(other.read_text(), 'original text')
        self.assertEqual((directory.stat().st_ino, other.stat().st_ino), prior)
        backup = self.backup_runs()[0] / 'home' / existing.relative_to(self.home)
        self.assertEqual(backup.read_text(), 'original text')
        source.unlink()
        self.run_installer('vim', '--force')
        self.assertTrue(existing.is_file())
        self.assertEqual(other.read_text(), 'original text')
