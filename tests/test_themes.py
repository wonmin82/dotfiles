"""Offline tests for the actual theme consumers and saved-profile API boundary."""

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import importlib
import io
import os
import plistlib
import sys
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from support import IsolatedTest, ROOT, snapshot_tree

sys.path.insert(0, str(ROOT / 'zsh/runtime/commands'))
try:
    import iterm2_apply_colors as profiles
    import theme_assets as assets
finally:
    sys.path.pop(0)


def color(red=0.1):
    return {
        'Red Component': red, 'Green Component': 0.2, 'Blue Component': 0.3,
        'Alpha Component': 1, 'Color Space': 'sRGB',
    }


def preset():
    return {key: color(0.8) for key in assets.ITERM_CORE | {'Cursor Color'}}


def delta_source():
    sections = []
    for flavor, name in assets.DELTA_FLAVORS.items():
        tone = 'light' if flavor == 'latte' else 'dark'
        sections.append(f'[delta "catppuccin-{flavor}"]\n'
                        f'  {tone} = true\n  syntax-theme = Catppuccin {name}\n'
                        '  plus-style = syntax "#224466"\n  minus-style = syntax "#884422"\n'
                        '  map-styles = \\\n\tbold purple => syntax "#663399"\n')
    return ''.join(sections).encode()


class ThemeAssets(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.env['XDG_CONFIG_HOME'] = str(self.xdg / 'config')
        self.cache = self.home / '.zsh_data' / 'cache'
        self.asset = self.fixtures / 'response'
        self.trace = self.fixtures / 'curl-calls'
        self.env.update(TEST_ASSET=str(self.asset), TEST_CURL_TRACE=str(self.trace))
        self.git = self.require_command('git')
        env_patch = patch.dict(os.environ, self.env, clear=True)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        self.curl = str(self.mock_command('curl', r'''
printf '%s\n' "$@" >> "$TEST_CURL_TRACE"
cat "$TEST_ASSET"
printf '\n%s' "${TEST_HTTP_STATUS:-200}"
'''))

    def test_preset_get_compare_validation_and_offline_reuse(self):
        raw = plistlib.dumps(preset())
        self.asset.write_bytes(raw)
        validated, result = assets.prepare_iterm(self.cache, self.curl, refresh=True)
        self.assertEqual(result, 'updated')
        self.assertEqual(set(validated), set(preset()))
        path = self.cache / 'themes/iterm2' / assets.ITERM_FILENAME
        original = snapshot_tree(path.parent)
        arguments = self.trace.read_text().splitlines()
        self.assertEqual(arguments[-2:], ['--', assets.ITERM_URL])
        self.assertEqual(arguments[:5], ['-q', '--silent', '--show-error', '--fail', '--proto'])
        self.assertEqual(arguments[5], '=https')
        self.assertNotIn('--location', arguments)
        self.assertEqual(assets.prepare_iterm(self.cache, '')[1], 'cached')
        self.assertEqual(self.trace.read_text().splitlines(), arguments)
        self.assertEqual(assets.prepare_iterm(self.cache, self.curl, refresh=True)[1], 'unchanged')
        self.assertEqual(self.trace.read_text().splitlines(), arguments * 2)
        self.assertEqual(snapshot_tree(path.parent), original)

        cases = [
            ({'Background Color': color()}, '200'),
            (dict(preset(), **{'Ansi 1 Color': color(float('nan'))}), '200'),
            (dict(preset(), **{'Ansi 1 Color': color(True)}), '200'),
            (dict(preset(), Transparency=0.4), '200'),
            (preset(), '206'),
            (preset(), '302'),
        ]
        for payload, code in cases:
            with self.subTest(code=code, keys=list(payload)[:1]), patch.dict(os.environ, TEST_HTTP_STATUS=code):
                self.asset.write_bytes(plistlib.dumps(payload))
                with self.assertRaises(assets.ThemeError):
                    assets.prepare_iterm(self.cache, self.curl, refresh=True)
                self.assertEqual(snapshot_tree(path.parent), original)
        self.asset.write_bytes(raw.replace(b'<key>Ansi 1 Color</key>', b'<key>Ansi 2 Color</key>'))
        with self.assertRaises(assets.ThemeError):
            assets.prepare_iterm(self.cache, self.curl, refresh=True)
        self.asset.write_bytes(b'x' * (assets.MAX_BYTES + 10))
        with self.assertRaises(assets.ThemeError):
            assets.prepare_iterm(self.cache, self.curl, refresh=True)
        self.assertEqual(snapshot_tree(path.parent), original)

    def test_publication_preserves_previous_file_and_protects_aliases(self):
        path = self.cache / 'ls-colors'
        self.assertEqual(assets.publish(path, b'old'), 'updated')
        old = snapshot_tree(path.parent)
        with patch.object(assets.os, 'replace', side_effect=PermissionError('fixture')):
            with self.assertRaisesRegex(PermissionError, "fixture"):
                assets.publish(path, b'new')
        self.assertEqual(snapshot_tree(path.parent), old)
        backup = self.fixtures / 'linked'
        os.link(path, backup)
        with self.assertRaises(assets.ThemeError):
            assets.publish(path, b'new')
        backup.unlink()
        path.unlink()
        path.symlink_to(self.fixtures / 'missing')
        with self.assertRaises(assets.ThemeError):
            assets.publish(path, b'new')
        self.assertTrue(path.is_symlink())
        untrusted = self.home / 'untrusted'
        untrusted.mkdir(mode=0o777)
        untrusted.chmod(0o777)
        with self.assertRaises(assets.ThemeError):
            assets.publish(untrusted / 'asset', b'new')

    def test_concurrent_publishers_keep_whole_files_visible(self):
        path = self.cache / 'ls-colors'
        contents = (b'previous\n' * 64, b'first\n' * 80, b'second\n' * 96)
        assets.publish(path, contents[0])
        ready, release = Event(), Event()
        replace = os.replace

        def pause_first(candidate, target, **kwargs):
            if not ready.is_set():
                ready.set()
                if not release.wait(5):
                    raise TimeoutError('fixture publication never released')
            replace(candidate, target, **kwargs)

        with patch.object(assets.os, 'replace', side_effect=pause_first), ThreadPoolExecutor(2) as pool:
            first = pool.submit(assets.publish, path, contents[1])
            try:
                self.assertTrue(ready.wait(5))
                second = pool.submit(assets.publish, path, contents[2])
                self.assertEqual(path.read_bytes(), contents[0])
            finally:
                release.set()
            self.assertEqual(first.result(timeout=5), 'updated')
            self.assertEqual(second.result(timeout=5), 'updated')
        self.assertEqual(path.read_bytes(), contents[2])
        self.assertEqual(list(path.parent.iterdir()), [path])

    def test_delta_extracts_mocha_and_rejects_non_color_config(self):
        git = self.git
        raw = delta_source()
        content = assets.delta_feature(git, raw)
        keys = assets.delta_entries(git, content)
        self.assertTrue(all(key.startswith('delta.catppuccin-mocha.') for key in keys))
        self.assertEqual(keys['delta.catppuccin-mocha.map-styles'], 'bold purple => syntax #663399')
        for invalid in (
            raw + b'[include]\n path = /tmp/unexpected\n',
            raw + b'[includeIf "gitdir:/tmp"]\n path = /tmp/unexpected\n',
            raw + b'[alias]\n', raw + b'[credential]\n helper = cache\n',
            raw + b' pager = hijack\n', raw + b' plus-style = bold\n',
            raw.replace(b'syntax "#224466"', b'"#zz4466"'),
            raw.replace(b'Catppuccin Mocha', b'unknown'),
            raw.replace(b'  dark = true\n', b''),
            raw.replace(b'catppuccin-frappe', b'catppuccin-latte'),
        ):
            with self.subTest(data=invalid[-70:]), self.assertRaises(assets.ThemeError):
                assets.delta_feature(git, invalid)

    def test_delta_refresh_checks_runtime_binary_and_keeps_candidate_on_error(self):
        git = self.git
        delta = str(self.mock_command('delta', r'''
[[ $MISE_AUTO_INSTALL == false && $MISE_OFFLINE == true ]] || exit 42
if [[ $* == '--no-gitconfig --list-syntax-themes' ]]; then
    printf 'dark\t%s\n' "${TEST_SYNTAX:-Catppuccin Mocha}"
elif [[ $* == '--paging=never --features=catppuccin-mocha --color-only' ]]; then
    [[ -r $GIT_CONFIG_GLOBAL ]] || exit 44
    grep -q 'delta "catppuccin-mocha"' "$GIT_CONFIG_GLOBAL" || exit 45
    cat
else
    exit 43
fi
'''))
        args = SimpleNamespace(git=git, tool=delta, curl=self.curl)
        self.asset.write_bytes(delta_source())
        with patch.dict(os.environ, MISE_AUTO_INSTALL='false', MISE_OFFLINE='true'):
            self.assertIn('updated', assets.refresh_delta(args, self.cache))
            directory = self.cache / 'themes/delta'
            old = snapshot_tree(directory)
            with patch.dict(os.environ, TEST_SYNTAX='old'):
                with self.assertRaises(assets.Unsupported):
                    assets.refresh_delta(args, self.cache)
            self.asset.write_bytes(delta_source() + b'[pager]\n diff = less\n')
            with self.assertRaises(assets.ThemeError):
                assets.refresh_delta(args, self.cache)
            self.assertEqual(snapshot_tree(directory), old)
        gitconfig = (ROOT / 'common/.gitconfig').read_text()
        self.assertNotIn('catppuccin', gitconfig)
        self.assertIn('exec delta --color-only', gitconfig)

    def test_git_pager_and_filter_follow_path_without_forcing_features(self):
        config = ROOT / 'common/.gitconfig'
        git = self.git
        pager = self.run_command([git, 'config', '--file', str(config), 'core.pager']).stdout.strip()
        diff = self.run_command([git, 'config', '--file', str(config), 'interactive.diffFilter']).stdout.strip()
        self.assertEqual(self.run_command([git, 'config', '--file', str(config),
                                           '--get-regexp', r'^delta\.']).stdout.splitlines(),
                         ['delta.navigate true', 'delta.line-numbers true', 'delta.side-by-side false'])
        self.env['DELTA_FEATURES'] = '+my-feature'
        for version in ('new', 'old'):
            self.mock_command('delta', f'printf "%s <%s> <%s>\\n" {version} "$*" "$DELTA_FEATURES"')
            self.assertEqual(self.run_command(['/bin/sh', '-c', pager]).stdout.strip(),
                             f'{version} <> <+my-feature>')
            self.assertEqual(self.run_command(['/bin/sh', '-c', diff]).stdout.strip(),
                             f'{version} <--color-only> <+my-feature>')
        (self.bin / 'delta').unlink()
        self.mock_command('less', 'printf "less fallback\\n"')
        self.assertEqual(self.run_command(['/bin/sh', '-c', pager]).stdout, 'less fallback\n')
        self.mock_command('cat', 'printf "cat fallback\\n"')
        self.assertEqual(self.run_command(['/bin/sh', '-c', diff]).stdout, 'cat fallback\n')
        (self.bin / 'less').unlink()
        self.assertEqual(self.run_command(['/bin/sh', '-c', pager]).stdout, 'cat fallback\n')

    def test_atuin_legacy_and_modern_search_location(self):
        home = self.home
        legacy = self.xdg / 'config/atuin/themes'
        config = self.root / 'actual-config'
        themes = self.root / 'actual-themes'
        custom = self.root / 'custom-atuin-home'
        self.assertEqual(assets.atuin_theme_dir(home, modern=False), legacy)
        self.assertEqual(assets.atuin_theme_dir(home, modern=True), home / '.atuin/themes')
        legacy.mkdir(parents=True)
        with patch.dict(os.environ, ATUIN_CONFIG_DIR=str(config)):
            self.assertEqual(assets.atuin_theme_dir(home, modern=False), config / 'themes')
            self.assertEqual(assets.atuin_theme_dir(home, modern=True), legacy)
            (config / 'themes').mkdir(parents=True)
            self.assertEqual(assets.atuin_theme_dir(home, modern=True), config / 'themes')
            with patch.dict(os.environ, ATUIN_THEME_DIR=str(themes), ATUIN_HOME=str(custom)):
                self.assertEqual(assets.atuin_theme_dir(home, modern=False), themes)
                self.assertEqual(assets.atuin_theme_dir(home, modern=True), custom / 'themes')
        with patch.dict(os.environ, ATUIN_THEME_DIR=str(themes)):
            self.assertEqual(assets.atuin_theme_dir(home, modern=True), themes)
            (home / '.atuin/themes').mkdir(parents=True)
            self.assertEqual(assets.atuin_theme_dir(home, modern=True), home / '.atuin/themes')

    def test_atuin_publishes_owned_data_without_changing_selection(self):
        atuin = str(self.mock_command('atuin', 'printf "%s\\n" "${TEST_ATUIN_VERSION:-atuin 18.29.0}"'))
        args = SimpleNamespace(tool=atuin, curl=self.curl)
        config_dir = self.home / '.atuin'
        config_dir.mkdir()
        config = config_dir / 'config.toml'
        config.write_text('[theme]\nname = "user"\n')
        template = ('[theme]\nname = "' + assets.ATUIN_NAME + '"\n{parent}\n[colors]\n' +
                    ''.join(f'{key} = "#123456"\n' for key in sorted(assets.ATUIN_CORE_COLORS)))
        self.asset.write_text(template.format(parent=''))
        if sys.version_info < (3, 11):
            with self.assertRaises(assets.Unsupported):
                assets.refresh_atuin(args, self.home)
            return
        theme = config_dir / 'themes' / assets.ATUIN_FILENAME
        theme.parent.mkdir()
        theme.write_text('# unknown content\n')
        theme.chmod(0o600)
        with self.assertRaisesRegex(assets.ThemeError, 'unknown ownership'):
            assets.refresh_atuin(args, self.home)
        self.assertFalse(self.trace.exists())
        theme.unlink()
        self.assertIn('updated', assets.refresh_atuin(args, self.home))
        tomllib = importlib.import_module('tomllib')
        self.assertEqual(tomllib.loads(theme.read_text())['theme']['name'], assets.ATUIN_MANAGED_NAME)
        old = snapshot_tree(config_dir)
        self.assertIn('unchanged', assets.refresh_atuin(args, self.home))
        self.assertEqual(snapshot_tree(config_dir), old)
        for parent in ('parent = "../user"', 'parent = "dotfiles-catppuccin-mocha-mauve"'):
            self.asset.write_text(template.format(parent=parent))
            with self.assertRaises(assets.ThemeError):
                assets.refresh_atuin(args, self.home)
            self.assertEqual(snapshot_tree(config_dir), old)
        self.asset.write_text(template.format(parent='parent = "default"').replace('#123456', '#654321'))
        self.assertIn('updated', assets.refresh_atuin(args, self.home))
        theme.write_text(theme.read_text() + '# edit\n')
        edited = snapshot_tree(config_dir)
        with self.assertRaisesRegex(assets.ThemeError, 'edited'):
            assets.refresh_atuin(args, self.home)
        self.assertEqual(snapshot_tree(config_dir), edited)
        self.assertEqual(config.read_text(), '[theme]\nname = "user"\n')


class FakeColor:
    def from_dict(self, values):
        self.values = dict(values)


class FakeProfile:
    def __init__(self, connection, guid, name, **properties):
        self.connection = connection
        self.guid = guid
        self.name = name
        self.session_id = None
        self.original_guid = None
        self.dynamic_profile_file_name = properties.pop('dynamic', None)
        self.dynamic_profile_parent_name = properties.pop('parent', None)
        self.data = {key: color() for key in assets.ITERM_CORE}
        self.data.update({'Cursor Color': color(), 'Font': 'kept', 'Transparency': 0.3,
                          profiles.SPLIT_COLORS: False, **properties})

    @property
    def all_properties(self):
        return self.data.copy()

    @staticmethod
    async def async_get(connection, guids):
        return [profile for profile in connection.items if guids is None or profile.guid in guids]

    @staticmethod
    async def async_get_default(connection):
        return connection.items[0]

    def __getattr__(self, name):
        keys = {f'async_set_{key.lower().replace(" ", "_")}': key for key in preset()}
        if name not in keys:
            raise AttributeError(name)
        key = keys[name]

        async def set_color(value):
            self.connection.writes.append((self.guid, key))
            if (self.guid, key) == self.connection.fail:
                raise ValueError('injected write failure')
            if (self.guid, key) == self.connection.ignore:
                return
            if (self.guid, key) == self.connection.rollback_fail and value.values['Red Component'] == 0.1:
                raise ValueError('injected rollback failure')
            self.data[key] = value.values
        return set_color


class ItermProfiles(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.cache = self.home / '.zsh_data/cache'
        self.connection = SimpleNamespace(writes=[], fail=None, ignore=None, rollback_fail=None)
        self.parent = FakeProfile(self.connection, 'guid-1', 'Default')
        self.backup = FakeProfile(self.connection, 'guid-2', 'Local')
        self.split = FakeProfile(self.connection, 'guid-3', 'Local', **{profiles.SPLIT_COLORS: True})
        self.dynamic = FakeProfile(self.connection, 'guid-4', 'Child', dynamic='dynamic.json', parent='Default')
        self.unknown = FakeProfile(self.connection, 'guid-5', 'Unknown')
        del self.unknown.data[profiles.SPLIT_COLORS]
        self.connection.items = [self.parent, self.backup, self.split, self.dynamic, self.unknown]
        self.output = io.StringIO()
        known = {key: assets.color_components(value) for key, value in preset().items()}
        self.acquire = patch.object(profiles, 'prepare_iterm', return_value=(known, 'cached'))
        mock_sdk = SimpleNamespace(Profile=FakeProfile, Color=FakeColor)
        state = patch.dict(sys.modules, iterm2=mock_sdk)
        state.start()
        self.addCleanup(state.stop)

    def invoke(self, **options):
        args = dict(profile=[], guid=[], all=False, list=False, dry_run=False)
        args.update(options)
        with redirect_stdout(self.output), redirect_stderr(self.output):
            asyncio.run(profiles.process(self.connection, argparse.Namespace(**args), self.cache, 'curl'))

    def test_read_only_and_unsupported_targets_never_acquire_or_write(self):
        with self.acquire as fetch:
            self.invoke(list=True)
            self.invoke(dry_run=True, profile=['Default'])
            self.invoke(dry_run=True, all=True)
            self.assertIn('Preset validation pending', self.output.getvalue())
            self.assertIn("may inherit colors through 'Default'", self.output.getvalue())
            for options in (dict(profile=['Local']), dict(profile=['Missing']),
                            dict(guid=['guid-3']), dict(profile=['Default', 'Child']),
                            dict(guid=['guid-5'])):
                with self.subTest(options=options), self.assertRaises(assets.ThemeError):
                    self.invoke(**options)
            fetch.assert_not_called()
        self.assertFalse(self.connection.writes)
        self.assertFalse(self.cache.exists())

    def test_explicit_apply_verifies_core_colors_and_repeat_is_noop(self):
        before = [profile.data.copy() for profile in self.connection.items]
        with self.acquire as fetch:
            self.invoke(profile=['Default'], guid=['guid-1', 'guid-2'])
            writes = self.connection.writes.copy()
            self.invoke(all=True)
            self.assertEqual(self.connection.writes, writes)
            self.assertEqual(fetch.call_count, 2)
        self.assertEqual({guid for guid, _ in writes}, {'guid-1', 'guid-2'})
        for item in (self.parent, self.backup):
            self.assertEqual({key: item.data[key] for key in preset()}, preset())
        self.assertEqual([item.data for item in self.connection.items[2:]], before[2:])
        self.assertEqual(self.parent.data['Transparency'], 0.3)
        self.assertEqual(self.parent.data['Font'], 'kept')

    def test_partial_write_and_failed_readback_restore_colors(self):
        original = self.parent.data.copy()
        for fault in ('fail', 'ignore'):
            with self.subTest(fault=fault), self.acquire:
                setattr(self.connection, fault, ('guid-1', 'Ansi 13 Color'))
                try:
                    with self.assertRaises(ValueError):
                        self.invoke(guid=['guid-1'])
                finally:
                    setattr(self.connection, fault, None)
                self.assertEqual(self.parent.data, original)
        self.assertIn('0 could not be verified', self.output.getvalue())
        self.connection.fail = ('guid-1', 'Ansi 13 Color')
        self.connection.rollback_fail = ('guid-1', 'Ansi 10 Color')
        with self.acquire, self.assertRaises(ValueError):
            self.invoke(guid=['guid-1'])
        self.assertIn('1 could not be verified', self.output.getvalue())

    def test_help_and_ssh_boundary_do_not_contact_api(self):
        with patch.object(profiles.subprocess, 'run') as command:
            with patch.object(sys, 'argv', ['iterm2-apply-colors', '--help']), redirect_stdout(self.output):
                with self.assertRaises(SystemExit) as error:
                    profiles.main()
                self.assertEqual(error.exception.code, 0)
            with patch.object(sys, 'argv', ['iterm2-apply-colors', '--list']), \
                    patch.object(sys, 'platform', 'darwin'), patch.dict(os.environ, SSH_TTY='/dev/ttys001'), \
                    redirect_stderr(self.output):
                self.assertEqual(profiles.main(), 1)
            command.assert_not_called()
        self.assertIn('requires a local macOS session', self.output.getvalue())
