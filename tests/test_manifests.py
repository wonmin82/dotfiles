import os

from support import IsolatedTest, ROOT, snapshot_tree


class ManifestDeclarations(IsolatedTest):
    def append(self, scope, declarations):
        manifest = self.copy_checkout() / 'manifests' / f'{scope}.sh'
        with manifest.open('a') as stream:
            stream.write('\n' + declarations + '\n')

    def add_vim_declarations(self, declarations):
        manifest = self.copy_checkout() / 'manifests/vim.sh'
        original = manifest.read_text()
        loader = 'file vim/.vimrc .vimrc\n'
        self.assertTrue(original.endswith(loader))
        manifest.write_text(original.removesuffix(loader) + declarations + '\n' + loader)

    def test_shared_declaration_selects_ubuntu_and_protects_its_catalog_destination(self):
        self.append('ubuntu', 'file ubuntu/.inputrc ".config/example test"')
        self.simulate_platform('Linux', distro='ubuntu')
        self.run_installer('ubuntu')
        target = self.home / '.config/example test'
        self.assert_file_matches(target, 'ubuntu/.inputrc')

        target.unlink()
        self.simulate_platform('Linux', distro='synology')
        self.assertNotIn(str(target), self.run_installer('synology', '-n', '-v').stdout)
        self.simulate_platform('Darwin')
        self.env['BAT_CONFIG_PATH'] = str(target)
        before = snapshot_tree(self.root)
        result = self.run_installer('zsh', '-n', '-v', code=1)
        self.assertIn('overlaps a declared destination', result.stderr)
        self.assertEqual(before, snapshot_tree(self.root))

    def catalog(self, platform='synology'):
        before = snapshot_tree(self.root)
        result = self.run_command(['/bin/bash', '-c', """
set -euo pipefail
source "$1"
installer_init zsh 'Catalog fixture' --change-shell
installer_setup
platform=$2
manifest_collection=plan manifest_scope=zsh manifest_platform=$platform manifest_home=$HOME
plan_entry 'Fixture plan' file "$repo_dir/vim/.vimrc" "$HOME/fixture-plan"
root_account_home() { printf '%s\\n' "$HOME/root fixture"; }
plan_app_configs() { echo 'unexpected app planning' >&2; return 77; }
plan_shell_change() { echo 'unexpected shell planning' >&2; return 78; }
collect_declared_targets
(( plan_size == 1 ))
[[ ${sections[0]} == 'Fixture plan' && ${kinds[0]} == file &&
   ${sources[0]} == "$repo_dir/vim/.vimrc" && ${targets[0]} == "$HOME/fixture-plan" ]]
[[ $platform == "$2" && $manifest_collection == plan && $manifest_scope == zsh && $manifest_platform == "$2" ]]
[[ $manifest_home == "$HOME" && $- == *e* ]]
printf '%s\\n' "${declared_targets[@]}"
""", 'catalog', str(self.checkout / 'install-zsh-config.sh'), platform])
        self.assertEqual(before, snapshot_tree(self.root))
        return result.stdout.splitlines()

    def test_catalog_reserves_xdg_file_once_across_applicable_scopes(self):
        self.env['XDG_CONFIG_HOME'] = str(self.home / 'custom config')
        target = self.home / 'custom config/liquidpromptrc'
        self.assertEqual(self.catalog().count(str(target)), 1)
        preview = self.run_installer('zsh', '-n', '-v')
        self.assertIn(f'liquidpromptrc -> {target}', preview.stdout)
        self.env['XDG_CONFIG_HOME'] = 'relative'
        self.assertNotIn(str(target), self.catalog())

    def test_catalog_keeps_distinct_xdg_declarations_with_the_same_destination(self):
        self.append('zsh', '''
if [[ $manifest_platform == synology ]]; then
    xdg_file common/.config/liquidpromptrc liquidpromptrc
fi''')
        target = self.home / '.config/liquidpromptrc'
        self.assertEqual(self.catalog().count(str(target)), 2)
        before = snapshot_tree(self.root)
        result = self.run_installer('zsh', '-f', code=1)
        self.assertIn(f'overlaps a declared destination: {target} ({target})', result.stderr)
        self.assertEqual(before, snapshot_tree(self.root))

    def test_xdg_file_overlaps_static_targets_in_alternate_scopes(self):
        manifest = self.copy_checkout() / 'manifests/ubuntu.sh'
        original = manifest.read_text()
        target = self.home / '.config/liquidpromptrc'
        target.parent.mkdir()
        target.write_text('existing config')
        os.link(target, self.home / 'hard link')
        for alternate in ('.config/liquidpromptrc', '.config/LIQUIDPROMPTRC', '.config',
                          '.config/liquidpromptrc/child', 'hard link'):
            with self.subTest(alternate=alternate):
                manifest.write_text(original + f'file ubuntu/.inputrc "{alternate}"\n')
                before = snapshot_tree(self.root)
                result = self.run_installer('zsh', '-f', code=1)
                self.assertIn(f'overlaps a declared destination: {target} ({self.home / alternate})',
                              result.stderr)
                self.assertEqual(before, snapshot_tree(self.root))

    def test_catalog_expands_runtime_and_reserves_platform_alternatives_without_probes(self):
        checkout = self.copy_checkout()
        added = checkout / 'vim/runtime/after/plugin/example.vim'
        added.parent.mkdir(parents=True)
        added.write_text('" New runtime file\n')
        expected = (
            '.profile', '.zshenv', '.zsh/.zprofile', '.zsh/.zkbd/xterm-256color-unknown-linux-gnu',
            '.vimrc.local', '.vim/coc-settings.json', '.vim/dotvim/after/plugin/example.vim',
        )
        paths = set(self.catalog())
        self.assertTrue({str(self.home / relative) for relative in expected} <= paths)
        self.assertIn('/etc/apt/apt.conf.d/99retries', paths)
        ubuntu_paths = set(self.catalog('ubuntu'))
        self.assertEqual(ubuntu_paths - paths, {
            str(self.home / 'root fixture/.config/pip/pip.conf'),
            str(self.home / 'root fixture/.config/fontconfig/fonts.conf'),
        })

        self.simulate_platform('Linux')
        self.env['ATUIN_CONFIG_DIR'] = str(self.home / '.vim/dotvim/after/plugin/example.vim')
        self.assertIn('overlaps a declared destination', self.run_installer('zsh', '-n', code=1).stderr)

    def test_catalog_covers_each_zsh_platform_and_standalone_macos_scope(self):
        platforms = ('macos', 'ubuntu', 'linux', 'synology')
        for platform in platforms:
            self.append('zsh', f'''
if [[ $manifest_scope == zsh && $manifest_platform == {platform} ]]; then
    file zsh/runtime/integrations/cli.zsh .zsh/{platform}/config.toml
    file zsh/runtime/integrations/cli.zsh .zsh/shared
fi
''')
        paths = self.catalog('macos')
        for platform in platforms:
            self.assertIn(str(self.home / f'.zsh/{platform}/config.toml'), paths)
        self.assertEqual(paths.count(str(self.home / '.zsh/shared')), 1)

        self.simulate_platform('Darwin')
        self.run_installer('zsh')
        self.assert_file_matches(self.home / '.zsh/macos/config.toml', 'zsh/runtime/integrations/cli.zsh')
        self.assert_file_matches(self.home / '.zsh/shared', 'zsh/runtime/integrations/cli.zsh')
        before = snapshot_tree(self.root)
        for platform in platforms[1:]:
            directory = self.home / '.zsh' / platform
            self.assertFalse(directory.exists())
            for variable, value in (('ATUIN_CONFIG_DIR', directory), ('BAT_CONFIG_PATH', directory / 'config.toml')):
                with self.subTest(platform=platform, variable=variable):
                    self.env[variable] = str(value)
                    result = self.run_installer('zsh', '--force', '--dry-run', code=1)
                    self.assertIn('overlaps a declared destination', result.stderr)
                    del self.env[variable]
        self.assertEqual(before, snapshot_tree(self.root))

    def test_catalog_covers_vim_platforms_and_both_install_scopes(self):
        platforms = ('macos', 'ubuntu', 'linux', 'synology', 'other')
        platform_declarations = ''.join(f'''
if [[ $manifest_platform == {platform} ]]; then
    file vim/coc-settings.json .vim/{platform}/config.toml
    file vim/coc-settings.json .vim/shared
fi
''' for platform in platforms)
        self.add_vim_declarations(platform_declarations + '''
if [[ $manifest_scope == vim ]]; then
    file vim/coc-settings.json .vim/standalone/config.toml
fi
if [[ $manifest_scope == macos ]]; then
    file vim/coc-settings.json .vim/integrated/config.toml
fi
if [[ $manifest_scope == vim && $manifest_platform == synology ]]; then
    file vim/coc-settings.json .vim/synology-standalone/config.toml
fi
''')
        variants = set(platforms) | {'standalone', 'integrated', 'synology-standalone'}
        destinations = {variant: str(self.home / '.vim' / variant / 'config.toml') for variant in variants}
        for host in ('linux', 'macos'):
            with self.subTest(catalog_host=host):
                paths = self.catalog(host)
                self.assertEqual(set(destinations.values()) - set(paths), set())
                self.assertEqual(paths.count(str(self.home / '.vim/shared')), 1)
                self.assertEqual(paths.count(str(self.home / '.vim/dotvim/config/paths.vim')), 1)

        for installer, kernel, selected in (
            ('vim', 'Linux', {'linux', 'standalone'}),
            ('vim', 'Darwin', {'macos', 'standalone'}),
            ('vim', 'FreeBSD', {'other', 'standalone'}),
            ('mac', 'Darwin', {'macos', 'integrated'}),
        ):
            with self.subTest(installer=installer, kernel=kernel):
                self.simulate_platform(kernel)
                output = self.run_installer(installer, '--dry-run', '--verbose').stdout
                targets = [line.split(' -> ', 1)[1].removesuffix(' (missing)')
                           for line in output.splitlines() if line.startswith('[INFO] Source: ')]
                self.assertEqual(selected, {name for name, path in destinations.items() if path in targets})
                vim_loader = targets.index(str(self.home / '.vimrc'))
                self.assertTrue(all(targets.index(destinations[name]) < vim_loader for name in selected))
                if installer == 'mac':
                    self.assertIn(str(self.home / '.zsh/.zshrc'), targets[vim_loader + 1:])
                    self.assertEqual(targets[-1], str(self.home / '.zshenv'))
                else:
                    self.assertEqual(vim_loader, len(targets) - 1)

        self.simulate_platform('FreeBSD')
        rejection = self.run_installer('zsh', '--dry-run', code=1)
        self.assertIn('This installer requires zsh (detected other)', rejection.stderr)

        self.simulate_platform('Darwin')
        before = snapshot_tree(self.root)
        for variable, value, declared in (
            ('ATUIN_CONFIG_DIR', self.home / '.vim/linux', destinations['linux']),
            ('BAT_CONFIG_PATH', destinations['other'], destinations['other']),
            ('BAT_CONFIG_PATH', self.home / '.vim/standalone', destinations['standalone']),
            ('BAT_CONFIG_PATH', destinations['integrated'] + '/child', destinations['integrated']),
            ('BAT_CONFIG_PATH', destinations['synology-standalone'], destinations['synology-standalone']),
        ):
            with self.subTest(variable=variable, value=value):
                self.env[variable] = str(value)
                try:
                    for flags in ((), ('--dry-run',)):
                        result = self.run_installer('zsh', '--force', *flags, code=1)
                        self.assertIn('overlaps a declared destination', result.stderr)
                        self.assertIn(declared, result.stderr)
                        self.assertEqual(before, snapshot_tree(self.root))
                finally:
                    del self.env[variable]

    def test_catalog_fails_for_invalid_alternate_vim_declaration(self):
        self.add_vim_declarations('''
if [[ $manifest_scope == vim && $manifest_platform == other ]]; then
    file vim/coc-settings.json ../unsafe-vim-target
fi
''')
        (self.home / '.zshenv').write_text('user configuration\n')
        self.mock_command('mkdir', 'touch "$HOME/attempted-write"; exit 77')
        self.assert_catalog_failure('Invalid HOME-relative destination: ../unsafe-vim-target')

    def test_zsh_modules_precede_startup_files_and_follow_file_policy(self):
        runtime = self.home / '.zsh/runtime'
        modules = {name: runtime / name for name in (
            'integrations/kervlo.zsh', 'integrations/mise.zsh',
            'terminal/colors.zsh',
        )}
        sources = ROOT / 'zsh/runtime'
        self.assertEqual({category.name: len(list(category.glob('*.zsh'))) for category in sources.iterdir()}, {
            'environment': 3, 'plugins': 7, 'completion': 5, 'maintenance': 3, 'terminal': 4,
            'shell': 3, 'integrations': 8, 'commands': 4,
        })
        macos_modules = {runtime / name for name in (
            'integrations/homebrew.zsh', 'integrations/iterm2.zsh',
        )}
        shared = {
            self.home / '.local/libexec/dotfiles/theme_assets.py': 'zsh/runtime/commands/theme_assets.py',
            self.home / '.local/libexec/dotfiles/pager_colors.py': 'zsh/runtime/commands/pager_colors.py',
            self.home / '.local/libexec/dotfiles/pager-colors.sh': 'common/pager-colors.sh',
        }
        iterm_command = self.home / '.local/libexec/dotfiles/iterm2_apply_colors.py'
        runtime_files = {runtime / path.relative_to(sources) for path in sources.glob('*/*.zsh')}
        runtime_files.add(runtime / 'maintenance/metadata.py')
        # The generic Linux classification avoids host account lookups on macOS runners.
        for installer, kernel, distro in (
            ('zsh', 'Darwin', 'linux'), ('mac', 'Darwin', 'linux'),
            ('zsh', 'Linux', 'linux'), ('zsh', 'Linux', 'synology'),
        ):
            with self.subTest(installer=installer, kernel=kernel, distro=distro):
                self.simulate_platform(kernel, distro=distro)
                before = snapshot_tree(self.home)
                output = self.run_installer(installer, '--dry-run', '--verbose').stdout
                targets = [line.split(' -> ', 1)[1].removesuffix(' (missing)')
                           for line in output.splitlines() if line.startswith('[INFO] Source: ')]
                startup = [self.home / '.zsh/.zshrc', self.home / '.zshenv']
                expected = runtime_files
                if kernel == 'Darwin':
                    startup.append(self.home / '.zsh/.zprofile')
                else:
                    expected = runtime_files - macos_modules
                    if distro == 'synology':
                        startup.append(self.home / '.profile')
                expected = expected | shared.keys()
                if kernel == 'Darwin':
                    expected.add(iterm_command)
                declared = [target for target in targets if target.startswith(
                    (f'{runtime}/', f'{self.home}/.local/libexec/dotfiles/'))]
                self.assertCountEqual(declared, map(str, expected))
                self.assertLess(max(map(targets.index, declared)), min(targets.index(str(path)) for path in startup))
                self.assertEqual(targets[-1], str(self.home / '.zshenv'))
                self.assertEqual(snapshot_tree(self.home), before)
                self.assertFalse((self.xdg / 'data').exists())
                self.assertFalse((self.xdg / 'cache').exists())

        self.simulate_platform('Linux')
        self.run_installer('zsh')
        self.assertFalse((self.xdg / 'data').exists())
        self.assertFalse((self.xdg / 'cache').exists())
        for path in runtime_files - macos_modules:
            self.assert_file_matches(path, f'zsh/runtime/{path.relative_to(runtime)}')
        for path, source in shared.items():
            self.assert_file_matches(path, source)
        self.assertFalse(iterm_command.exists())
        protected = (
            self.home / '.zsh/runtime/commands/custom.zsh',
            self.home / '.zsh_data/.zsh_history',
            self.home / '.zsh_data/antidote/loader.zsh',
            self.home / '.zsh_data/.zcompdump-dotfiles.1.1',
        )
        for path in protected:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('user state\n')
        for name, module in modules.items():
            self.assert_file_matches(module, f'zsh/runtime/{name}')
            module.write_text('# local change\n')
        self.run_installer('zsh')
        for module in modules.values():
            self.assertEqual(module.read_text(), '# local change\n')
        self.run_installer('zsh', '--force')
        for name, module in modules.items():
            self.assert_file_matches(module, f'zsh/runtime/{name}')
            backup = self.backup_runs()[0] / f'home/.zsh/runtime/{name}'
            self.assertEqual(backup.read_text(), '# local change\n')
        for path in protected:
            self.assertEqual(path.read_text(), 'user state\n')

    def test_git_only_helpers_and_personal_config_file_policy(self):
        self.simulate_platform('Linux', distro='synology')
        personal = self.home / '.gitconfig.local'
        before = snapshot_tree(self.home)
        self.run_installer('synology', '--dry-run', '--verbose')
        self.assertEqual(snapshot_tree(self.home), before)
        self.run_installer('synology')
        self.assert_file_matches(personal, 'common/.gitconfig.local')
        self.assert_file_matches(self.home / '.local/libexec/dotfiles/pager-colors.sh', 'common/pager-colors.sh')
        self.assert_file_matches(self.home / '.local/libexec/dotfiles/pager_colors.py',
                                 'zsh/runtime/commands/pager_colors.py')
        self.assertFalse((self.home / '.zshenv').exists())
        personal.write_text('[delta]\n    syntax-theme = TwoDark\n')
        old = self.home / '.dotfiles'
        old.mkdir()
        (old / 'pager-colors.sh').write_text('unmanaged data\n')
        original = snapshot_tree(self.home)
        self.run_installer('synology')
        self.run_installer('synology', '--force')
        self.assertEqual(snapshot_tree(self.home), original)
        libexec = self.home / '.local/libexec/dotfiles'
        for path in (personal, libexec, libexec / 'pager-colors.sh',
                     libexec / 'iterm2_apply_colors.py'):
            with self.subTest(path=path):
                self.env['BAT_CONFIG_PATH'] = str(path)
                result = self.run_installer('zsh', '--dry-run', code=1)
                self.assertIn('overlaps a declared destination', result.stderr)
                self.assertEqual(snapshot_tree(self.home), original)

    def test_runtime_destination_in_catalog_outside_its_platform(self):
        self.simulate_platform('Linux')
        self.env['BAT_CONFIG_PATH'] = str(self.home / '.zsh/runtime/integrations/iterm2.zsh')
        before = snapshot_tree(self.home)
        result = self.run_installer('zsh', '--force', '--dry-run', code=1)
        self.assertIn('overlaps a declared destination', result.stderr)
        self.assertIn(self.env['BAT_CONFIG_PATH'], result.stderr)
        self.assertEqual(snapshot_tree(self.home), before)

    def test_zsh_reserves_missing_vim_and_other_static_sources(self):
        checkout = self.copy_checkout()
        for source in ('vim/runtime/config/paths.vim', 'ubuntu/.bash_aliases'):
            (checkout / source).unlink()
        self.simulate_platform('Linux')
        self.run_installer('zsh')
        self.assertTrue((self.home / '.zshenv').is_file())
        self.assertFalse((self.home / '.vimrc').exists())
        before = snapshot_tree(self.root)
        for relative in ('.vim/dotvim/config/paths.vim', '.bash_aliases'):
            self.env['BAT_CONFIG_PATH'] = str(self.home / relative)
            result = self.run_installer('zsh', '--force', code=1)
            self.assertIn('overlaps a declared destination', result.stderr)
        self.assertEqual(before, snapshot_tree(self.root))

    def test_required_vim_sources_fail_before_install_even_with_existing_runtime(self):
        source = self.copy_checkout() / 'vim/runtime'
        self.run_installer('vim')
        for relative in ('config/paths.vim', 'config/options.vim', 'config/clang-format/legacy.vim',
                         'autoload/dotvim/format.vim', 'autoload/dotvim/session.vim',
                         'autoload/xolox/session.vim', 'coc.vim'):
            with self.subTest(relative=relative):
                original = source / relative
                original.rename(self.fixtures / 'held')
                self.assertTrue((self.home / '.vim/dotvim' / relative).is_file())
                before = snapshot_tree(self.root)
                errors = [self.run_installer('vim', '--force', *flags, code=1).stderr
                          for flags in ((), ('--dry-run',))]
                self.assertEqual(errors[0], errors[1])
                self.assertIn(str(original), errors[0])
                self.assertEqual(before, snapshot_tree(self.root))
                self.assertFalse(self.lock().exists())
                self.assertEqual(self.backup_runs(), [])
                (self.fixtures / 'held').rename(original)

    def test_editor_and_patch_artifacts_are_absent_from_plan_and_catalog(self):
        checkout = self.copy_checkout()
        tree = checkout / 'vim/runtime'
        ignored = ('config/options.vim.orig', 'config/options.vim.rej', 'config/#options.vim#',
                   'config/options.vim~', 'config/options.vim.bak', 'config/options.vim.tmp',
                   'config/options.tmp.vim', 'config/.options.vim.swp', 'config/.options.vim.swo',
                   'docs/example.txt', 'tests/example.vim', 'fixtures/example.vim', '.DS_Store')
        flags = ('--dry-run', '--verbose')
        original = self.run_installer('vim', *flags).stdout
        original_catalog = self.catalog()
        for relative in ignored:
            path = tree / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        self.assertEqual(original, self.run_installer('vim', *flags).stdout)
        self.assertEqual(original_catalog, self.catalog())
        nested = tree / 'after/plugin/추가 file.data'
        nested.parent.mkdir(parents=True)
        nested.write_text('deployable resource')
        installed = self.home / '.vim/dotvim' / nested.relative_to(tree)
        self.assertIn(str(installed), self.catalog())
        self.run_installer('vim')
        self.assertEqual(installed.read_bytes(), nested.read_bytes())
        for relative in ignored:
            self.assertFalse((self.home / '.vim/dotvim' / relative).exists())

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
            ('xdg_file vim/.vimrc ../escape', 'Expected xdg_file'),
            ('require_source vim/.vimrc /etc/example', 'Expected require_source'),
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
            ('options.vim.orig', lambda path: path.symlink_to(self.fixtures), 'Unexpected symbolic link'),
            ('docs/ignored.vim.rej', os.mkfifo, 'unsupported file type'),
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

    def assert_catalog_failure(self, reason):
        self.simulate_platform('Linux')
        before = snapshot_tree(self.root)
        errors = [self.run_installer('zsh', '--force', *flags, code=1).stderr
                  for flags in ((), ('--dry-run',))]
        self.assertEqual(errors[0], errors[1])
        self.assertIn('manifests/vim.sh', errors[0])
        self.assertIn(reason, errors[0])
        self.assertIn('Cannot complete destination conflict checks for the zsh installation', errors[0])
        self.assertEqual(before, snapshot_tree(self.root))
        self.assertEqual(self.backup_runs(), [])
        self.assertFalse(self.lock().exists())

    def test_failed_traversal_does_not_use_a_partial_tree_or_catalog(self):
        self.mock_command('mkdir', 'touch "$HOME/attempted-write"; exit 77')
        for tool in ('find', 'sort'):
            with self.subTest(tool=tool):
                original = (self.bin / tool).resolve()
                self.mock_command(tool, f'{original} "$@"\nexit 23')
                before = snapshot_tree(self.root)
                result = self.run_installer('vim', '--force', code=1)
                self.assertIn('Could not scan deployment tree', result.stderr)
                self.assertEqual(before, snapshot_tree(self.root))
                self.assert_catalog_failure('Could not scan deployment tree')
                (self.bin / tool).unlink()
                (self.bin / tool).symlink_to(original)

    def test_catalog_aborts_if_vim_tree_cannot_be_safely_enumerated(self):
        tree = self.copy_checkout() / 'vim/runtime'
        link = tree / 'backup.vim.orig'
        link.symlink_to(self.fixtures, target_is_directory=True)
        self.assert_catalog_failure(f'Unexpected symbolic link or unsupported file type in deployment tree: {link}')
        link.unlink()
        tree.rename(self.fixtures / 'runtime')
        self.assert_catalog_failure(f'Missing or unreadable source: {tree}')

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

    def test_package_templates_and_preexisting_layouts(self):
        """Issue #81 / T01–T03. Keep user files across every publication mode."""
        self.simulate_platform('Darwin')
        self.env['HOMEBREW_BUNDLE_FILE_GLOBAL'] = str(self.home / '.Brewfile')
        templates = ('.config/uv/uv.toml', '.config/mise/config.toml', '.bunfig.toml', '.Brewfile')
        self.assertTrue(all(line.startswith('#') for line in
                            (ROOT / 'common/.config/mise/config.toml').read_text().splitlines()))
        before = snapshot_tree(self.home)
        self.run_installer('mac', '--dry-run', '--force')
        self.assertEqual(before, snapshot_tree(self.home))
        self.run_installer('mac')
        for relative in templates:
            self.assert_file_matches(self.home / relative, 'common/' + relative)
            (self.home / relative).write_text('personal')
        pip = self.home / '.config/pip/pip.conf'
        pip.write_text('[global]\nno-cache-dir = false\n')
        self.run_installer('mac')
        self.assertIn('no-cache-dir', pip.read_text())
        self.run_installer('mac', '--force')
        self.assert_file_matches(pip, 'common/.config/pip/pip.conf')
        self.assertIn('no-cache-dir', (self.backup_runs()[0] / 'home/.config/pip/pip.conf').read_text())
        for relative in templates:
            self.assertEqual((self.home / relative).read_text(), 'personal')
        bun = self.home / '.bunfig.toml'
        bun.unlink()
        legacy = self.home / '.bun/install/global/node_modules'
        legacy.mkdir(parents=True)
        (legacy / 'example').mkdir()
        self.run_installer('zsh', '--force')
        self.assertFalse(bun.exists())
        (legacy / 'example').rmdir()
        self.run_installer('zsh')
        self.assertTrue(bun.exists())
        bun.unlink()
        bun.symlink_to('missing')
        self.run_installer('zsh', '--force')
        self.assertTrue(bun.is_symlink())

    def test_package_setting_conflicts_even_when_skipped(self):
        """Issue #81 / T02. One reservation policy for static and dynamic entries."""
        self.simulate_platform('Darwin')
        brew = self.home / '.config/homebrew/Brewfile'
        brew.parent.mkdir(parents=True)
        brew.write_text('personal')
        for key, name in (('UV_CONFIG_FILE', '.bunfig.toml'), ('UV_CONFIG_FILE', '.config/pip/pip.conf'),
                          ('MISE_GLOBAL_CONFIG_FILE', '.zshenv'), ('BAT_CONFIG_PATH', '.config/.bunfig.toml'),
                          ('BAT_CONFIG_PATH', '.config/homebrew/Brewfile')):
            with self.subTest(key=key, name=name):
                self.env[key] = str(self.home / name)
                if key == 'BAT_CONFIG_PATH':
                    self.env['XDG_CONFIG_HOME'] = str(self.home / '.config')
                before = snapshot_tree(self.home)
                self.run_installer('mac', '-f', '-n', code=1)
                self.run_installer('mac', '-f', code=1)
                self.assertEqual(before, snapshot_tree(self.home))
                del self.env[key]
        self.run_installer('mac')
        self.assertFalse((self.home / '.bunfig.toml').exists())
        self.assertFalse((self.home / '.Brewfile').exists())
        self.assertTrue((self.home / '.config/mise/config.toml').exists())
        self.assertTrue((self.home / '.config/uv/uv.toml').exists())

    def test_reserved_brew_npm_and_missing_link_targets(self):
        """PR82-R03/R08. Resolve active files before any publication or backup."""
        self.simulate_platform('Darwin')
        alternate = self.home / 'bundle'
        alternate.write_text('personal')
        npm = self.home / '.npmrc'
        npm.write_text('private')
        self.env.update(HOMEBREW_BUNDLE_FILE_GLOBAL=str(self.home / 'global'),
                        HOMEBREW_BUNDLE_FILE=str(alternate),
                        npm_config_userconfig=str(self.home / 'other npm'))
        for target in (alternate, npm, self.home / 'other npm', self.home / '.homebrew/Brewfile',
                       self.home / '.config/homebrew/Brewfile'):
            self.env['BAT_CONFIG_PATH'] = str(target)
            self.reject_package_collision()
        del self.env['BAT_CONFIG_PATH']
        self.env['NPM_CONFIG_USERCONFIG'] = str(self.home / '.zshenv')
        self.reject_package_collision()
        del self.env['NPM_CONFIG_USERCONFIG']
        link = self.home / 'uv-config'
        self.env['UV_CONFIG_FILE'] = str(link)
        link.symlink_to('.bunfig.toml')
        self.reject_package_collision()
        link.unlink()
        sub = self.home / 'sub'
        sub.mkdir()
        link.symlink_to('sub/other')
        (sub / 'other').symlink_to('../.bunfig.toml')
        self.reject_package_collision()
        (sub / 'other').unlink()
        (sub / 'other').symlink_to('../uv-config')
        self.reject_package_collision()
        (sub / 'other').unlink()
        (sub / 'other').symlink_to('../unrelated/missing')
        self.run_installer('zsh')
        self.assertTrue((self.home / '.bunfig.toml').is_file())
        self.assertFalse((self.home / '.Brewfile').exists())
        self.assertEqual(npm.read_text(), 'private')

    def reject_package_collision(self):
        before = snapshot_tree(self.home)
        for flags in (('-n',), (), ('-f',), ('-f', '-n')):
            with self.subTest(flags=flags):
                self.run_installer('zsh', *flags, code=1)
                self.assertEqual(before, snapshot_tree(self.home))

    def test_npm_prefix_links_preserve_bun_initialization(self):
        """PR82-R12. A normal npm prefix is independent of Bun's package store."""
        self.simulate_platform('Darwin')
        npm = self.home / '.local/lib/node_modules/foo/foo.js'
        npm.parent.mkdir(parents=True)
        npm.write_text('npm')
        link = self.home / '.local/bin/foo'
        link.parent.mkdir()
        link.symlink_to('../lib/node_modules/foo/foo.js')
        bun = self.home / '.bunfig.toml'
        before = snapshot_tree(self.home)
        self.run_installer('zsh', '-n')
        self.assertEqual(before, snapshot_tree(self.home))
        self.run_installer('zsh')
        self.assert_file_matches(bun, 'common/.bunfig.toml')
        if self.case_alias(npm.parent.parent, 'PR82-R18 npm'):
            bun.unlink()
            link.unlink()
            link.symlink_to('../lib/Node_Modules/foo/foo.js')
            self.assertTrue(link.samefile(npm))
            self.run_installer('zsh', '-f')
            self.assert_file_matches(bun, 'common/.bunfig.toml')
        bun.write_text('personal')
        self.run_installer('zsh', '-f')
        self.assertEqual(bun.read_text(), 'personal')
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.read_text(), 'npm')
        bun.unlink()
        (link.parent / 'other').symlink_to('../custom/node_modules/tool/cli')
        self.run_installer('zsh', '-f')
        self.assertFalse(bun.exists())

    def test_indirect_bun_layout_preserved(self):
        """PR82-R16. Follow file and parent links before choosing an initial layout."""
        self.simulate_platform('Darwin')
        root = self.home / 'old/install/global'
        package = root / 'node_modules/thing'
        package.mkdir(parents=True)
        (package / 'cli.js').write_text('original')
        (root / 'package.json').write_text('{"dependencies":{"thing":"1"}}')
        (self.home / 'hop').symlink_to('old/install/global/node_modules/thing/cli.js')
        (self.home / 'parent').symlink_to('old/install/global/node_modules/thing')
        link = self.home / '.local/bin/thing'
        link.parent.mkdir(parents=True)
        bun = self.home / '.bunfig.toml'
        original = snapshot_tree(root)
        targets = ['old/install/global/node_modules/thing/cli.js', 'hop', 'parent/cli.js']
        alternate = 'old/Install/Global/Node_Modules/thing/cli.js'
        insensitive = self.case_alias(package.parent, 'PR82-R18 installer')
        if insensitive:
            self.assertTrue((self.home / alternate).samefile(package / 'cli.js'))
            (self.home / 'alternate-hop').symlink_to(alternate)
            (self.home / 'alternate-parent').symlink_to(os.path.dirname(alternate))
            targets.extend([alternate, 'alternate-hop', 'alternate-parent/cli.js'])
        for dest in targets:
            link.symlink_to('../../' + dest)
            for flags in (('-n',), (), ('-f',), ()):
                with self.subTest(dest=dest, flags=flags):
                    before = snapshot_tree(self.home)
                    self.run_installer('zsh', *flags)
                    self.assertFalse(bun.exists())
                    self.assertEqual(str(link.readlink()), '../../' + dest)
                    self.assertEqual(snapshot_tree(root), original)
                    if '-n' in flags:
                        self.assertEqual(snapshot_tree(self.home), before)
            link.unlink()
        hidden = link.parent / '.hidden'
        hidden.symlink_to('../../hop')
        self.run_installer('zsh', '-f')
        self.assertFalse(bun.exists())
        hidden.unlink()
        for dest in ('missing', 'thing'):
            link.symlink_to(dest)
            self.run_installer('zsh', '-f')
            self.assertFalse(bun.exists())
            link.unlink()
        if not insensitive:
            unrelated = self.home / alternate
            unrelated.parent.mkdir(parents=True)
            unrelated.touch()
            self.assertFalse(unrelated.samefile(package / 'cli.js'))
            link.symlink_to(unrelated)
            self.run_installer('zsh')
            self.assert_file_matches(bun, 'common/.bunfig.toml')
            bun.unlink()
            link.unlink()
        uv = self.home / '.local/share/uv/tools/demo/bin/demo'
        uv.parent.mkdir(parents=True)
        uv.touch()
        link.symlink_to(uv)
        self.run_installer('zsh')
        self.assert_file_matches(bun, 'common/.bunfig.toml')
