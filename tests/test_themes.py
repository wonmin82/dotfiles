"""Offline tests for the actual theme consumers and saved-profile API boundary."""

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import importlib
import io
import os
from pathlib import Path
import plistlib
import re
import shutil
import signal
import subprocess
import sys
import time
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from support import IsolatedTest, ROOT, check_cancel, snapshot_tree, wait_group_exit

sys.path.insert(0, str(ROOT / 'zsh/runtime/commands'))
try:
    import iterm2_apply_colors as profiles
    import theme_assets as assets
    import pager_colors as pagers
finally:
    sys.path.pop(0)

ITERM_PGREP = ['/usr/bin/pgrep', '-a', '-x', '-u', str(os.geteuid()), 'iTerm2']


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
        self.cache = self.xdg / 'cache/dotfiles'
        self.themes = self.xdg / 'data/dotfiles/themes'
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

    def test_theme_batch_results_and_private_channel(self):
        zsh = shutil.which('zsh', path=os.defpath)
        if not zsh:
            self.skipTest('zsh unavailable')
        for name in ('atuin', 'delta', 'mc', 'vivid'):
            self.mock_command(name, 'exit 93')
        helper = self.home / '.local/libexec/dotfiles/theme_assets.py'
        helper.parent.mkdir(parents=True)
        helper.touch()
        self.mock_command('python3', r"""
if [[ $2 == -c ]]; then echo ok; exit 0; fi
echo "$3" >> "$HOME/calls"
echo "$3: human output"
[[ ${!#} == --batch ]] || exit 0
case ${!3} in
    missing) ;;
    duplicate) printf updatedupdated >&3 ;;
    partial) printf updated >&3; exit 49 ;;
    [0-9]*) exit "${!3}" ;;
    *) printf %s "${!3}" >&3 ;;
esac
""")
        targets = ['iterm2', 'atuin', 'delta', 'mc', 'lscolors']
        for outcomes, counts, rc in (
            (['updated'] * 5, (5, 0, 0, 0), 0),
            (['unchanged'] * 5, (0, 5, 0, 0), 0),
            (['skipped'] * 5, (0, 0, 5, 0), 0),
            (['updated', 'skipped', 'unchanged', 'partial', '11'], (1, 1, 1, 2), 1),
            (['bogus', 'duplicate', 'missing', '48', '49'], (0, 0, 0, 5), 1),
            (['unchanged', '130'], None, 130), (['updated', '143'], None, 143),
        ):
            with self.subTest(outcomes=outcomes):
                self.env.update(zip(targets, outcomes))
                (self.home / 'calls').write_text('')
                result = self.run_command([zsh, '-dfc', r"""
_SYSENV_OS=macos
_dotfiles_base_initialized=1
source "$1/../startup/zshenv.zsh"
source "$1/terminal/colors.zsh"
source "$1/commands/maintenance.zsh"
exec 3>&1 4>&1
setopt multios
update-themes
rc=$?
[[ -o multios ]] || exit 80
print three >&3
print four >&4
exit $rc
""", 'themes', str(ROOT / 'zsh/runtime')], code=rc)
                self.assertEqual((self.home / 'calls').read_text().splitlines(), targets[:len(outcomes)])
                expected = [f'{target}: human output' for target in targets[:len(outcomes)]]
                if counts:
                    expected.append('update-themes: %d updated, %d unchanged, %d skipped, %d failed.' % counts)
                self.assertEqual(result.stdout.splitlines(), [*expected, 'three', 'four'])
                self.assertEqual(result.stderr.count('invalid theme refresh result'), 3 if 'bogus' in outcomes else 0)

    def test_theme_python_path_order_and_failures(self):
        zsh = shutil.which('zsh', path=os.defpath)
        if not zsh:
            self.skipTest('zsh unavailable')
        for name in ('atuin', 'mc', 'delta', 'vivid', 'mise'):
            self.mock_command(name, 'exit 98')
        helper = self.home / '.local/libexec/dotfiles/theme_assets.py'
        helper.parent.mkdir(parents=True)
        helper.touch()
        self.env['EXPECTED_MC'] = str(self.bin / 'mc')
        candidates = {}
        for minor in (8, 9, 10, 14):
            directory = self.work / str(minor)
            directory.mkdir()
            python = directory / 'python3'
            python.write_text(f'#!/bin/bash\nminor={minor}\n' + r'''
[[ $1 == -IB ]] || exit 80
if [[ $2 == -c ]]; then
    if [[ $minor == 10 && -n ${ERROR-} ]]; then exit "$ERROR"; fi
    if (( minor < $4 )); then echo old; else echo ok; fi
else
    if [[ $3 == mc ]]; then
        count=0
        for ((i=4; i<=$#; i++)); do
            [[ ${!i} == --tool ]] || continue
            ((i++))
            [[ ${!i} == "$EXPECTED_MC" ]] || exit 81
            ((count++))
        done
        [[ $count == 1 ]] || exit 82
    fi
    echo "$3 $minor"
    [[ ${!#} != --batch ]] || printf unchanged >&3
    exit "${HELPER_STATUS:-0}"
fi
''')
            python.chmod(0o755)
            candidates[minor] = directory
        runtime = self.work / 'latest'
        runtime.symlink_to(candidates[10])
        excluded = []
        for name in ('shims', 'linked', 'broken', 'missing', 'disabled', 'dispatch'):
            directory = self.work / name
            directory.mkdir()
            excluded.append(directory)
            python = directory / 'python3'
            if name == 'shims':
                python.write_text('#!/bin/sh\nexit 99\n')
                python.chmod(0o755)
            elif name == 'linked':
                os.link(self.bin / 'mise', python)
            elif name == 'broken':
                python.symlink_to('absent')
            elif name == 'disabled':
                python.touch()
            elif name == 'dispatch':
                other = self.mock_command('mise.2026.12.14', 'exit 97')
                python.symlink_to(other)
                (directory / 'mc').symlink_to(other)

        def refresh(*dirs, target='', code=0):
            self.env['PATH'] = os.pathsep.join(map(str, [*excluded, *dirs, self.bin]))
            return self.run_command([zsh, '-dfc', '''
_SYSENV_OS=macos
_dotfiles_base_initialized=1
source "$1/../startup/zshenv.zsh"
source "$1/terminal/colors.zsh"
source "$1/commands/maintenance.zsh"
shift
update-themes "$@"
''', 'themes', str(ROOT / 'zsh/runtime'), *([target] if target else [])], code=code).stdout.splitlines()

        self.assertEqual(refresh(runtime, candidates[14]), [
            'iterm2 10', 'atuin 14', 'delta 10', 'mc 10', 'lscolors 10', 'update-themes: 0 updated, 5 unchanged, 0 skipped, 0 failed.'])
        self.assertEqual(refresh(candidates[8], candidates[9]), [
            'iterm2 9', 'atuin: skipped: installed Python 3.11+ unavailable',
            'delta 9', 'mc 9', 'lscolors 9', 'update-themes: 0 updated, 4 unchanged, 1 skipped, 0 failed.'])
        self.assertEqual(refresh(candidates[14], runtime, target='mc'), ['mc 14'])
        runtime.unlink()
        self.assertEqual(refresh(runtime, candidates[9], target='mc'), ['mc 9'])
        runtime.symlink_to(candidates[14])
        self.assertEqual(refresh(runtime, candidates[9], target='mc'), ['mc 14'])
        candidates[10].joinpath('python3').chmod(0o644)
        self.assertEqual(refresh(candidates[10], runtime, target='mc'), ['mc 14'])
        candidates[10].joinpath('python3').chmod(0o755)
        for rc in (0, 11, 48, 130, 143):
            self.env['ERROR'] = str(rc)
            self.assertEqual(refresh(candidates[10], runtime, target='atuin', code=rc or 1), [])
        del self.env['ERROR']
        self.env['HELPER_STATUS'] = '49'
        self.assertEqual(refresh(candidates[10], runtime, target='mc', code=49), ['mc 10'])


    def test_iterm_availability_checks_installation_before_ancestor_process(self):
        for bundle in (Path('/Applications/iTerm.app'), self.home / 'Applications/iTerm2.app'):
            with self.subTest(bundle=bundle), patch.object(sys, 'platform', 'darwin'), \
                    patch.object(Path, 'is_file', autospec=True,
                                 side_effect=lambda path: path == bundle / 'Contents/Info.plist'), \
                    patch.object(assets.subprocess, 'run') as command:
                self.assertTrue(assets.iterm_available(self.home))
                command.assert_not_called()

        for running in (True, False):
            def pgrep(arguments, **kwargs):
                return SimpleNamespace(returncode=0 if running and arguments == ITERM_PGREP else 1)

            with self.subTest(running=running), patch.object(sys, 'platform', 'darwin'), \
                    patch.object(Path, 'is_file', return_value=False), \
                    patch.object(assets.subprocess, 'run', side_effect=pgrep) as command:
                self.assertEqual(assets.iterm_available(self.home), running)
                command.assert_called_once_with(ITERM_PGREP, stdin=subprocess.DEVNULL,
                                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)

        with patch.object(sys, 'platform', 'linux'), patch.object(Path, 'is_file') as installed, \
                patch.object(assets.subprocess, 'run') as command:
            self.assertFalse(assets.iterm_available(self.home))
            installed.assert_not_called()
            command.assert_not_called()

    def test_preset_get_compare_validation_and_offline_reuse(self):
        raw = plistlib.dumps(preset())
        self.asset.write_bytes(raw)
        validated, result = assets.prepare_iterm(self.themes, self.curl, refresh=True)
        self.assertEqual(result, 'updated')
        self.assertEqual(set(validated), set(preset()))
        path = self.themes / assets.ITERM_PRESET_PATH
        original = snapshot_tree(path.parent)
        arguments = self.trace.read_text().splitlines()
        self.assertEqual(arguments[-2:], ['--', assets.ITERM_URL])
        self.assertEqual(arguments[:5], ['-q', '--silent', '--show-error', '--fail', '--proto'])
        self.assertEqual(arguments[5], '=https')
        self.assertNotIn('--location', arguments)
        self.assertEqual(assets.prepare_iterm(self.themes, '')[1], 'cached')
        self.assertEqual(self.trace.read_text().splitlines(), arguments)
        self.assertEqual(assets.prepare_iterm(self.themes, self.curl, refresh=True)[1], 'unchanged')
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
                    assets.prepare_iterm(self.themes, self.curl, refresh=True)
                self.assertEqual(snapshot_tree(path.parent), original)
        self.asset.write_bytes(raw.replace(b'<key>Ansi 1 Color</key>', b'<key>Ansi 2 Color</key>'))
        with self.assertRaises(assets.ThemeError):
            assets.prepare_iterm(self.themes, self.curl, refresh=True)
        self.asset.write_bytes(b'x' * (assets.MAX_BYTES + 10))
        with self.assertRaises(assets.ThemeError):
            assets.prepare_iterm(self.themes, self.curl, refresh=True)
        self.assertEqual(snapshot_tree(path.parent), original)

    def test_publication_preserves_previous_file_and_protects_aliases(self):
        path = self.themes / 'vivid/ls-colors'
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
        path = self.themes / 'vivid/ls-colors'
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
elif [[ " $* " == *' --syntax-theme=Catppuccin Mocha '* ]]; then
    [[ " $* " == *' --dark '* && $GIT_CONFIG_GLOBAL == /dev/null ]] || exit 44
    printf '\033[31m'
    cat
    printf '\033[0m'
else
    exit 43
fi
'''))
        args = SimpleNamespace(git=git, tool=delta, curl=self.curl)
        self.asset.write_bytes(delta_source())
        with patch.dict(os.environ, MISE_AUTO_INSTALL='false', MISE_OFFLINE='true'):
            self.assertIn('updated', assets.refresh_delta(args, self.themes))
            directory = self.themes / 'delta'
            old = snapshot_tree(directory)
            with patch.dict(os.environ, TEST_SYNTAX='old'):
                with self.assertRaises(assets.Unsupported):
                    assets.refresh_delta(args, self.themes)
            self.asset.write_bytes(delta_source() + b'[pager]\n diff = less\n')
            with self.assertRaises(assets.ThemeError):
                assets.refresh_delta(args, self.themes)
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

    def test_atuin_release_boundaries_and_applicable_overrides(self):
        for version, expected in (
            ('18.17.9', None), ('18.18.0', 'legacy'), ('18.23.9 (NO_GIT)', 'legacy'),
            ('18.24.0-rc.1+build.2 (aBc789)', 'modern'), ('18.29.0', 'modern'),
            ('18.30.0', 'modern'), ('19.0.0', 'modern'), ('20.1.2-alpha+meta', 'modern'),
            ('20.1.2 (INVALID)', None), ('20.1', None), ('development', None),
        ):
            with self.subTest(version=version):
                if expected is None:
                    with self.assertRaises(assets.Unsupported):
                        assets.atuin_theme_family(f'atuin {version}\n'.encode())
                else:
                    self.assertEqual(assets.atuin_theme_family(f'atuin {version}\n'.encode()), expected)
        with patch.dict(os.environ, ATUIN_HOME=str(self.home / 'modern'),
                        ATUIN_THEME_DIR='relative', ATUIN_CONFIG_DIR='relative', XDG_CONFIG_HOME='relative'):
            self.assertEqual(assets.atuin_theme_dir(self.home, True), self.home / 'modern/themes')
        with patch.dict(os.environ, ATUIN_CONFIG_DIR='relative', XDG_CONFIG_HOME='relative',
                        ATUIN_THEME_DIR=str(self.home / 'legacy')):
            self.assertEqual(assets.atuin_theme_dir(self.home, False), self.home / 'legacy')
        with patch.dict(os.environ, ATUIN_THEME_DIR='relative'):
            with self.assertRaises(assets.ThemeError):
                assets.atuin_theme_dir(self.home, False)

    def test_home_alias_resolves_only_the_verified_anchor(self):
        alias = self.root / 'home-alias'
        alias.symlink_to(self.home, target_is_directory=True)
        with patch.dict(os.environ, HOME=str(alias), XDG_CACHE_HOME=str(alias / 'custom cache')):
            self.assertEqual(assets.canonical_home(), self.home)
            cache = assets.theme_cache(self.home)
            self.assertEqual(assets.publish(cache / 'fixture', b'normal'), 'updated')
            self.assertEqual((alias / 'custom cache/dotfiles/fixture').read_bytes(), b'normal')
            (cache / 'link').symlink_to(self.fixtures, target_is_directory=True)
            with self.assertRaises(OSError):
                assets.publish(cache / 'link/unexpected', b'blocked')
            with self.assertRaises(OSError):
                assets.publish(assets.home_relative(str(alias / 'custom cache/dotfiles/link'), self.home)
                               / 'unexpected', b'blocked')
        untrusted = self.root / 'writable'
        untrusted.mkdir()
        untrusted.chmod(0o777)
        other = untrusted / 'home'
        other.symlink_to(self.home, target_is_directory=True)
        with patch.dict(os.environ, HOME=str(other)), self.assertRaises(assets.ThemeError):
            assets.canonical_home()
        self.assertFalse((self.fixtures / 'unexpected').exists())

    def test_common_cache_uses_only_applicable_xdg_override(self):
        default = self.home / '.cache/dotfiles'
        external = self.xdg / "external cache '[]'"
        alias = self.xdg / 'alias'
        alias.symlink_to(external, target_is_directory=True)
        writable = self.xdg / 'writable'
        writable.mkdir()
        writable.chmod(0o777)
        for value, expected in ((None, default), ('', default), ('relative', default),
                                (str(external), external / 'dotfiles')):
            with self.subTest(value=value), patch.dict(os.environ, ZSHDATADIR=str(self.work)):
                if value is None:
                    os.environ.pop('XDG_CACHE_HOME', None)
                else:
                    os.environ['XDG_CACHE_HOME'] = value
                cache = assets.theme_cache(assets.canonical_home())
                self.assertEqual(cache, expected)
                self.assertIsNone(assets.cached(cache / assets.DELTA_FEATURE_PATH))
                self.assertFalse(cache.exists())
        for value in (alias, writable, f'/{external}', str(writable / '..' / external.name)):
            with self.subTest(value=value), patch.dict(os.environ, XDG_CACHE_HOME=str(value)):
                with self.assertRaises((OSError, assets.ThemeError)):
                    cache = assets.theme_cache(assets.canonical_home())
                    assets.publish(cache / assets.DELTA_FEATURE_PATH, b'blocked')
        self.assertFalse(default.exists())
        self.assertFalse(external.exists())
        self.assertFalse(list(writable.iterdir()))

    def test_data_root_is_independent_and_old_theme_paths_are_ignored(self):
        default = self.home / '.local/share/dotfiles/themes'
        custom = self.xdg / 'custom data []'
        with patch.dict(os.environ, XDG_DATA_HOME='', XDG_CACHE_HOME='//unsafe'):
            for value in (None, '', 'relative'):
                if value is None:
                    os.environ.pop('XDG_DATA_HOME')
                else:
                    os.environ['XDG_DATA_HOME'] = value
                self.assertEqual(assets.theme_data(self.home), default)
            os.environ['XDG_DATA_HOME'] = str(custom)
            self.assertEqual(assets.theme_data(self.home), custom / 'dotfiles/themes')
            self.assertFalse(custom.exists())
        alias = self.root / 'home alias'
        alias.symlink_to(self.home)
        with patch.dict(os.environ, HOME=str(alias), XDG_DATA_HOME=str(alias / 'custom data')):
            self.assertEqual(assets.theme_data(assets.canonical_home()), self.home / 'custom data/dotfiles/themes')
        legacy = self.cache / 'themes'
        path = legacy / assets.ITERM_PRESET_PATH
        path.parent.mkdir(parents=True)
        path.write_bytes(plistlib.dumps(preset()))
        path.chmod(0o600)
        (legacy / 'vivid').symlink_to(self.work)
        before = snapshot_tree(legacy)
        self.asset.write_bytes(plistlib.dumps(preset()))
        with self.assertRaises(assets.Unsupported):
            assets.prepare_iterm(assets.theme_data(self.home), '')
        assets.prepare_iterm(assets.theme_data(self.home), self.curl)
        self.assertEqual((self.themes / assets.ITERM_PRESET_PATH).read_bytes(), path.read_bytes())
        self.assertEqual(snapshot_tree(legacy), before)
        for bad in ('//unsafe', f'{self.home}/../unexpected', str(self.home / 'unsafe\npath')):
            with patch.dict(os.environ, XDG_DATA_HOME=bad), self.assertRaises(assets.ThemeError):
                assets.theme_data(self.home)
        with patch.dict(os.environ, XDG_DATA_HOME='//unsafe'):
            self.assertEqual(assets.theme_cache(self.home), self.cache)

    def test_capability_evidence_is_bounded_and_invalidated(self):
        path = self.cache / 'capabilities/bat.json'
        outcomes = iter((True, False, True, True))
        calls = []

        def check():
            calls.append(None)
            return next(outcomes)

        self.assertTrue(pagers.capability(path, ('one',), check))
        self.assertTrue(pagers.capability(path, ('one',), check))
        self.assertFalse(pagers.capability(path, ('replacement',), check))
        self.assertFalse(pagers.capability(path, ('replacement',), check))
        for corrupt in ('invalid', '{"compatible": true}'):
            path.write_text(corrupt)
            self.assertFalse(pagers.capability(path, ('replacement',), check))
            self.assertTrue(pagers.capability(path, ('replacement',), check))
        self.assertEqual(len(calls), 4)
        self.assertEqual(list(path.parent.iterdir()), [path])
        bad_path = path.with_name('batcat.json')
        bad_path.symlink_to(path)
        with self.assertRaises(assets.ThemeError):
            pagers.capability(bad_path, ('replacement',), check)

    def test_real_executable_identity_and_legacy_mise_shim(self):
        real = shutil.which('true', path=os.defpath)
        first = self.root / 'first'
        later = self.root / 'later'
        first.mkdir()
        later.mkdir()
        tool = first / 'delta'
        shutil.copy(real, tool)
        shutil.copy(real, later / 'delta')
        with patch.dict(os.environ, PATH=f'{first}:{later}'):
            one = pagers.installed_executable('delta')
            self.assertEqual(one[1], str(tool))
            temp = first / 'replacement'
            shutil.copy(real, temp)
            temp.replace(tool)
            self.assertNotEqual(pagers.installed_executable('delta'), one)
            tool.unlink()
            tool.symlink_to(later / 'delta')
            self.assertEqual(pagers.installed_executable('delta')[1], str(later / 'delta'))
            tool.unlink()
            shutil.copy(real, first / 'mise')
            os.link(first / 'mise', tool)
            self.assertIsNone(pagers.installed_executable('delta'))
            tool.unlink()
            shims = self.root / 'shims'
            shims.mkdir()
            (shims / 'delta').symlink_to(later / 'delta')
            with patch.dict(os.environ, PATH=f'{shims}:{later}'):
                self.assertIsNone(pagers.installed_executable('delta'))

    def test_fallback_exec_preserves_stream_and_exit(self):
        helper = ROOT / 'common/pager-colors.sh'
        self.mock_command('delta', r'''
printf '%s\n' "$*" >&2
cat
exit 39
''')
        exact = b'line one\nline two has no final newline'
        result = subprocess.run(['/bin/sh', str(helper), 'delta', '--color-only'],
                                env=self.env, input=exact, capture_output=True, timeout=5)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (39, exact, b'--color-only\n'))
        self.mock_command('delta', 'kill -TERM "$$"')
        interrupted = subprocess.run(['/bin/sh', str(helper), 'delta'],
                                     env=self.env, input=exact, capture_output=True, timeout=5)
        self.assertEqual(interrupted.returncode, -15)

    def test_pager_linked_package(self):
        """PR82-R18. Do not use a linked package as the pager planner."""
        installed = self.home / '.local/libexec/dotfiles'
        installed.mkdir(parents=True)
        for name in ('pager_colors.py', 'theme_assets.py'):
            (installed / name).touch()
        self.mock_command('delta', 'echo fallback')
        planner = self.mock_command('planner', 'echo called >> "$HOME/trace"; exit 1')
        modules = self.home / 'node_modules'
        modules.mkdir()
        (modules / 'sample').symlink_to(self.bin)
        shared = self.case_alias(modules, 'PR82-R18 pager')
        if not shared:
            (self.home / 'Node_Modules').mkdir()
            (self.home / 'Node_Modules/sample').symlink_to(self.bin)
        dedicated = self.home / '.local/share/bun/bin'
        dedicated.mkdir(parents=True)
        (dedicated / 'python3').symlink_to(planner)
        (self.bin / 'python3').symlink_to(dedicated / 'python3')
        self.run_command(['/bin/sh', str(ROOT / 'common/pager-colors.sh'), 'delta'])
        self.assertFalse((self.home / 'trace').exists())
        for spelling in ('node_modules', 'Node_Modules'):
            python = self.bin / 'python3'
            python.unlink(missing_ok=True)
            python.symlink_to(self.home / spelling / 'sample' / planner.name)
            result = self.run_command(['/bin/sh', str(ROOT / 'common/pager-colors.sh'), 'delta'])
            self.assertEqual(result.stdout.strip(), 'fallback')
            self.assertEqual((self.home / 'trace').exists(), spelling != 'node_modules' and not shared)

    def test_optional_pager_planner_failures_execute_once(self):
        helper = ROOT / 'common/pager-colors.sh'
        installed = self.home / '.local/libexec/dotfiles'
        installed.mkdir(parents=True)
        for name in ('pager_colors.py', 'theme_assets.py'):
            shutil.copyfile(ROOT / 'zsh/runtime/commands' / name, installed / name)
        trace = self.fixtures / 'executions'
        self.env['TRACE'] = str(trace)
        data = b'unchanged without a final newline'
        for name in ('delta', 'bat'):
            self.mock_command(name, r'''
printf '%s\0' "$@" >> "$TRACE"
cat
printf 'original stderr\n' >&2
exit 39
''')
            cmd = ['/bin/sh', str(helper), name, '--', "-a 'quote'\nline", '']
            for python_body in (None, 'exit 15', 'exit 71', 'exit 126', 'exit 137',
                                'printf "dotfiles-mocha-v1\n--pager=bad\nend\n"',
                                'printf "dotfiles-mocha-v1\n--theme=Catppuccin Mocha\n--theme=Catppuccin Mocha\nend\n"',
                                'printf "dotfiles-mocha-v1\n--theme=Catppuccin Mocha\n\nend\n"',
                                'printf "dotfiles-mocha-v1\n--theme=Catppuccin Mocha\n"'):
                with self.subTest(name=name, python=python_body):
                    python = self.bin / 'python3'
                    python.unlink(missing_ok=True)
                    if python_body:
                        self.mock_command('python3', '[[ $MISE_AUTO_INSTALL == false && $MISE_OFFLINE == true ]]\n'
                                          'if read -r line; then exit 98; fi\n' + python_body)
                    trace.write_bytes(b'')
                    result = subprocess.run(cmd, env=self.env, input=data, capture_output=True, timeout=5)
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (39, data, b'original stderr\n'))
                    self.assertEqual(trace.read_bytes(), b"--\0-a 'quote'\nline\0\0")
            self.mock_command('python3', 'printf python >> "$TRACE"; exit 71')
            for mode in ('off', 'unknown'):
                trace.write_bytes(b'')
                env = dict(self.env, **{f'DOTFILES_{name.upper()}_THEME_MODE': mode})
                result = subprocess.run(cmd, env=env, input=data, capture_output=True, timeout=5)
                self.assertEqual((result.returncode, result.stdout), (39, data))
                self.assertEqual(trace.read_bytes(), b"--\0-a 'quote'\nline\0\0")
            options = (['--dark', '--syntax-theme=Catppuccin Mocha',
                        '--plus-style=syntax #123456', '--minus-style=syntax #654321']
                       if name == 'delta' else ['--theme=Catppuccin Mocha'])
            records = ['dotfiles-mocha-v1', *options, 'end']
            self.mock_command('python3', 'printf "%s\\n" ' + ' '.join(f"'{word}'" for word in records))
            trace.write_bytes(b'')
            result = subprocess.run(cmd, env=self.env, input=data, capture_output=True, timeout=5)
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (39, data, b'original stderr\n'))
            applied = options if os.access('/usr/bin/perl', os.X_OK) else []
            self.assertEqual(trace.read_bytes(), b''.join(word.encode() + b'\0' for word in applied) +
                             b"--\0-a 'quote'\nline\0\0")
            (self.bin / 'python3').unlink()

    @unittest.skipUnless(os.access('/usr/bin/perl', os.X_OK), 'system Perl supervisor unavailable')
    def test_delta_full_style_plan_preserves_argument_boundaries(self):
        from pager_theme_acceptance import FEATURE, STYLES

        options = assets.delta_arguments(FEATURE)
        settings = dict(line.split(' = ', 1) for line in STYLES.splitlines())
        self.assertEqual(set(settings), assets.DELTA_STYLES |
                         {'dark', 'syntax-theme', 'map-styles', 'blame-palette'})
        self.assertEqual(options, ['--dark' if key == 'dark' else f'--{key}={value}'
                                  for key, value in settings.items()])
        installed = self.home / '.local/libexec/dotfiles'
        installed.mkdir(parents=True)
        for name in ('pager_colors.py', 'theme_assets.py'):
            shutil.copyfile(ROOT / 'zsh/runtime/commands' / name, installed / name)
        self.mock_command('delta', r'''printf '%s\0' "$@"; exit 41''')
        cmd = ['/bin/sh', str(ROOT / 'common/pager-colors.sh'), 'delta', '-odd \nfile', '']
        for args, accepted in ((options, True), (options + [options[0]], False),
                               (options + ['--pager=unsafe'], False),
                               ([*options, '--map-styles=#112233;cat'], False)):
            with self.subTest(accepted=accepted, options=len(args)):
                plan = '\n'.join(('dotfiles-mocha-v1', *args, 'end', ''))
                fixture = self.fixtures / 'plan'
                fixture.write_text(plan)
                self.env['PLAN'] = str(fixture)
                self.mock_command('python3', 'cat "$PLAN"')
                result = subprocess.run(cmd, env=self.env, capture_output=True, timeout=5)
                expected = [*options, *cmd[3:]] if accepted else cmd[3:]
                self.assertEqual((result.returncode, result.stdout),
                                 (41, b''.join(arg.encode() + b'\0' for arg in expected)))

    def _planner_stage(self, evidence):
        try:
            stage = (evidence / 'stage').read_bytes()
        except FileNotFoundError:
            self.fail('planner stage missing')
        record = re.fullmatch(rb'([1-9][0-9]{0,9}) ([1-9][0-9]{0,9}) ([1-9][0-9]{0,9})\n', stage)
        self.assertIsNotNone(record, f'incomplete or invalid planner stage: {stage[:128]!r}')
        identifiers = tuple(map(int, record.groups()))
        self.assertTrue(all(pid <= 2**31 - 1 for pid in identifiers),
                        f'out-of-range planner identifiers: {identifiers}')
        return identifiers

    def _planner_wait_status(self, evidence, pgid):
        try:
            status_record = (evidence / 'wait-status').read_bytes()
        except FileNotFoundError:
            raise self.failureException(f'planner wait-status missing for leader {pgid}') from None
        record = re.fullmatch(rb'([1-9][0-9]{0,9}) ([0-9]{1,5})\n', status_record)
        self.assertIsNotNone(record,
                             f'incomplete or invalid planner wait-status: {status_record[:128]!r}')
        waited, status = map(int, record.groups())
        self.assertLessEqual(waited, 2**31 - 1, f'out-of-range waited PID: {waited}')
        self.assertLessEqual(status, 0xffff, f'out-of-range raw wait status: {status}')
        self.assertEqual(waited, pgid,
                         f'waited PID mismatch: expected planner {pgid}, got {waited}, raw status {status}')
        if os.WIFSIGNALED(status):
            self.assertIn(os.WTERMSIG(status), signal.valid_signals(),
                          f'planner {pgid} raw wait status {status} encodes an invalid signal')
        else:
            self.assertTrue(os.WIFEXITED(status),
                            f'planner {pgid} raw wait status {status} does not show termination')
        return status

    def _planner_exited(self, supervisor, pgid, child):
        wait_group_exit(pgid)
        deadline = time.monotonic() + 1
        for pid in dict.fromkeys((supervisor, pgid, child)):
            while True:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                self.assertLess(time.monotonic(), deadline, f'planner process {pid} survived')
                time.sleep(0.01)
        self.assertEqual(list(self.tmp.glob('dotfiles-pager.*')), [])

    @contextmanager
    def _planner_fixture(self, command, evidence, scenario, stdin=subprocess.DEVNULL):
        evidence.mkdir()
        release = evidence / 'release'
        os.mkfifo(release, 0o600)
        # Only the fixture opens this pipe. Releasing its reads requires no saved PID,
        # even if it is killed before writing a complete stage.
        fd = os.open(release, os.O_RDWR | os.O_NONBLOCK)
        started = time.monotonic()
        try:
            with patch.dict(self.env, PLANNER_EVIDENCE=str(evidence), PLANNER_CASE=scenario,
                            TRACE=str(evidence / 'trace')):
                process = self.start_command(command, stdin=stdin, text=False)
            try:
                yield process
            except BaseException as error:
                elapsed = time.monotonic() - started
                status = process.returncode
                records = list(self.tmp.glob('dotfiles-pager.*'))
                observed = {}
                for name in ('supervisor', 'entered', 'initializing', 'stage', 'ready', 'outcome',
                             'wait-status', 'supervisor-stderr', 'trace'):
                    try:
                        with (evidence / name).open('rb') as marker:
                            observed[name] = marker.read(128)
                    except FileNotFoundError:
                        observed[name] = 'missing'
                    except OSError as read_error:
                        observed[name] = str(read_error)
                marker = next((name for name in ('ready', 'stage', 'initializing', 'entered')
                               if isinstance(observed[name], bytes)), 'no fixture entry recorded')
                stderr = 'unavailable'
                if status is not None and not process.stderr.closed:
                    try:
                        os.set_blocking(process.stderr.fileno(), False)
                        stderr = process.stderr.read(128)
                    except OSError as read_error:
                        stderr = str(read_error)
                cleanup = 'fixture released; launcher stopped'
                try:
                    try:
                        os.write(fd, b'\n\n\n\n')
                        self.stop_command(process)
                    finally:
                        process.stdout.close()
                        process.stderr.close()
                except (OSError, RuntimeError, subprocess.TimeoutExpired) as stop_error:
                    cleanup = f'fixture cleanup unconfirmed: {stop_error}'
                if not isinstance(error, (AssertionError, OSError, RuntimeError,
                                          subprocess.TimeoutExpired)):
                    raise
                interrupt = getattr(process, 'planner_interrupt', None)
                fallback = isinstance(observed['trace'], bytes)
                raise self.failureException(
                    f'{evidence.name}: {error}\nlauncher PID={process.pid}, exit={status}, '
                    f'elapsed={elapsed:.2f}s, scenario={scenario}, last marker={marker}, '
                    f'interrupt sent={interrupt}, fallback observed={fallback}, '
                    f'launcher stderr={stderr!r}, evidence={observed}, '
                    f'records={records}, {cleanup}'
                ) from error
        finally:
            os.close(fd)

    def _instrument_planner_supervisor(self, script, deadline):
        self.assertEqual(script.count(' + 16;'), 1, 'expected one production planner deadline')
        short = script.replace(' + 16;', f' + {deadline};')
        # Keep the original loop and cleanup. The copy gives fixture startup its
        # own bounded window and records which guard actually stopped planning.
        loop = 'while (!$interrupt && (my $left = $deadline - clock_gettime(CLOCK_MONOTONIC)) > 0) {'
        size_guard = '    last if !defined($length) || length($output) + $length > $limit;'
        diagnostics = {
            'my $status = $?;': 'my $status = $?;\nevidence("wait-status", $waited, $status);',
            '3>&- 2>/dev/null &': '3>&- 2>"$PLANNER_EVIDENCE/supervisor-stderr" &',
        }
        self.assertEqual(short.count(loop), 1, 'expected one planner deadline loop')
        self.assertEqual(short.count(size_guard), 1, 'expected one planner output size guard')
        for old, new in diagnostics.items():
            self.assertEqual(short.count(old), 1, f'expected one supervisor anchor: {old!r}')
            short = short.replace(old, new)
        return short.replace(loop, '''
sub evidence {
    my ($name, @fields) = @_;
    if (open(my $file, ">", "$ENV{PLANNER_EVIDENCE}/$name")) {
        print $file join(" ", @fields), "\\n";
        close($file);
    }
}
evidence("supervisor", $$, $child);
my $prepared = 0;
while (!$interrupt) {
    my $now = clock_gettime(CLOCK_MONOTONIC);
    if (!$prepared && $now < $deadline && -f "$ENV{PLANNER_EVIDENCE}/ready") {
        $prepared = 1;
        $deadline = $now + FIXTURE_SECONDS;
    }
    my $left = $deadline - $now;
    if ($left <= 0) {
        evidence("outcome", $prepared ? "deadline" : "readiness deadline");
        last;
    }
'''.strip().replace('FIXTURE_SECONDS', str(deadline))).replace(size_guard, '''
    last unless defined($length);
    if (length($output) + $length > $limit) {
        evidence("outcome", "overflow");
        last;
    }
'''.rstrip())

    @unittest.skipUnless(os.access('/usr/bin/perl', os.X_OK), 'system Perl supervisor unavailable')
    def test_planner_deadline_size_and_interrupt_clean_up(self):
        installed = self.home / '.local/libexec/dotfiles'
        installed.mkdir(parents=True)
        for name in ('pager_colors.py', 'theme_assets.py'):
            shutil.copyfile(ROOT / 'zsh/runtime/commands' / name, installed / name)
        helper = self.fixtures / 'pager-colors.sh'
        script = (ROOT / 'common/pager-colors.sh').read_text()
        deadline = 2
        helper.write_text(self._instrument_planner_supervisor(script, deadline))
        self.mock_command('delta', r'''
printf '%s\0' "$@" >> "$TRACE"
cat
exit 47
''')
        arguments = ["-odd 'file'\nline", '']
        original = b''.join(arg.encode() + b'\0' for arg in arguments)
        command = ['/bin/sh', str(helper), 'delta', *arguments]
        data = b'original stdin without newline'
        input_file = self.fixtures / 'stdin'
        input_file.write_bytes(data)
        planner = self.mock_command('python3', r'''
case $PLANNER_CASE in
    preflight) printf 'planner fixture ready\n'; exit 0 ;;
    record) exec cat "$PAYLOAD" ;;
esac
: >"$PLANNER_EVIDENCE/entered"
cd "$PLANNER_EVIDENCE"
# Open both ends so startup and cleanup never block while opening the FIFO.
exec 4<>release
: >initializing
case $PLANNER_CASE in
    stubborn)
        trap "" TERM
        child=$$
        ;;
    hang|late|overflow|closing)
        if [[ $PLANNER_CASE == closing ]]; then exec >&-; fi
        (read -r -t 20 -u 4 || :) &
        child=$!
        trap 'wait "$child" || :; exit 143' TERM
        ;;
    *) exit 96 ;;
esac
printf '%s %s %s\n' "$PPID" "$$" "$child" >stage
ready() { printf '%s\n' "$PLANNER_CASE" >ready; }
case $PLANNER_CASE in
    stubborn)
        ready
        read -r -t 20 -u 4 || :
        ;;
    late)
        ready
        if ! read -r -t 5 -u 4; then printf 'late plan\n'; fi
        ;;
    overflow)
        ready
        cat "$PAYLOAD"
        wait "$child"
        ;;
    hang|closing)
        ready
        wait "$child"
        ;;
esac
''')
        # Prepare this executable once, without creating scenario evidence or children.
        with patch.dict(self.env, PLANNER_CASE='preflight'):
            prepared = self.run_command([str(planner)], code=None, timeout=5)
        self.assertEqual((prepared.returncode, prepared.stdout, prepared.stderr),
                         (0, 'planner fixture ready\n', ''), 'planner fixture preflight failed')

        payload = self.fixtures / 'oversized-plan'
        payload.write_bytes(b'x' * 16384)
        self.env['PAYLOAD'] = str(payload)
        for scenario in ('hang', 'late', 'overflow', 'stubborn'):
            with self.subTest(scenario=scenario):
                evidence = self.fixtures / scenario
                with input_file.open('rb') as stdin, self._planner_fixture(
                        command, evidence, scenario, stdin) as process:
                    out, err = self.wait_command(process, 7)
                    self.assertEqual((process.returncode, out, err), (47, data, b''))
                    self.assertEqual((evidence / 'trace').read_bytes(), original)
                    outcome = evidence / 'outcome'
                    observed = outcome.read_text().strip() if outcome.is_file() else 'unobserved'
                    self.assertTrue((evidence / 'ready').is_file(),
                                    f'planner readiness missing (guard: {observed}, {deadline}s)')
                    self.assertEqual((evidence / 'ready').read_text(), scenario + '\n')
                    supervisor, pgid, child = self._planner_stage(evidence)
                    self.assertEqual((evidence / 'supervisor').read_text(), f'{supervisor} {pgid}\n')
                    self.assertNotEqual(supervisor, pgid)
                    self.assertEqual(child == pgid, scenario == 'stubborn')
                    self.assertEqual(observed, 'overflow' if scenario == 'overflow' else 'deadline')
                    status = self._planner_wait_status(evidence, pgid)
                    if scenario == 'stubborn':
                        if not os.WIFSIGNALED(status):
                            self.fail(f'planner {pgid} exited with code {os.WEXITSTATUS(status)} '
                                      f'(raw wait status {status}); expected SIGKILL')
                        terminating_signal = os.WTERMSIG(status)
                        self.assertEqual(terminating_signal, signal.SIGKILL,
                                         f'planner {pgid} terminated by signal {terminating_signal} '
                                         f'(raw wait status {status}); expected SIGKILL')
                    self._planner_exited(supervisor, pgid, child)

        options = ['--dark', '--syntax-theme=Catppuccin Mocha', '--minus-style=syntax #123456',
                   '--plus-style=syntax #abcdef']
        raw = '\n'.join(('dotfiles-mocha-v1', *options, 'end', '')).encode()
        for size in (8192, 8193):
            with self.subTest(bytes=size):
                padding = b' ' * (size - len(raw))
                evidence = self.fixtures / f'bytes-{size}'
                evidence.mkdir()
                payload = evidence / 'payload'
                trace = evidence / 'trace'
                payload.write_bytes(raw.replace(b'\nend\n', padding + b'\nend\n'))
                env = dict(self.env, PLANNER_CASE='record', PLANNER_EVIDENCE=str(evidence),
                           PAYLOAD=str(payload), TRACE=str(trace))
                result = subprocess.run(command, input=data, env=env, timeout=5, capture_output=True)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (47, data, b''))
                themed = ('\0'.join(options).encode() + padding + b'\0') if size == 8192 else b''
                self.assertEqual(trace.read_bytes(), themed + original)
                if size == 8193:
                    self.assertEqual((evidence / 'outcome').read_text(), 'overflow\n')
                self.assertEqual(list(self.tmp.glob('dotfiles-pager.*')), [])

        helper.write_text(script)
        for interrupt in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
            for target in ('launcher', 'supervisor', 'group', 'supervisor after EOF'):
                with self.subTest(signal=interrupt, target=target):
                    evidence = self.fixtures / f'{interrupt.name}-{target}'
                    # The closing fixture closes stdout before readiness. The supervisor
                    # observes EOF independently in its read loop.
                    scenario = 'closing' if target.endswith('EOF') else 'hang'
                    with self._planner_fixture(command, evidence, scenario) as process:
                        limit = time.monotonic() + 8
                        while not (evidence / 'ready').is_file():
                            check_cancel()
                            self.assertIsNone(process.poll(), 'launcher exited before planner readiness')
                            self.assertLess(time.monotonic(), limit, 'planner readiness wait expired')
                            time.sleep(0.01)
                        supervisor, pgid, child = self._planner_stage(evidence)
                        self.assertIsNone(process.poll(),
                                          'launcher exited after readiness before interrupt')
                        self.assertNotEqual(supervisor, process.pid)
                        self.assertEqual(os.getpgid(supervisor), process.pid)
                        self.assertEqual(os.getsid(pgid), process.pid)
                        self.assertEqual((os.getpgid(pgid), os.getpgid(child)), (pgid, pgid))
                        records = list(self.tmp.glob('dotfiles-pager.*'))
                        self.assertEqual(len(records), 1)
                        info = records[0].stat()
                        self.assertEqual((info.st_uid, info.st_mode & 0o777, info.st_nlink),
                                         (os.geteuid(), 0o600, 1))
                        if target == 'group':
                            os.killpg(process.pid, interrupt)
                        else:
                            os.kill(supervisor if target.startswith('supervisor') else process.pid,
                                    interrupt)
                        process.planner_interrupt = interrupt.name
                        self.wait_command(process, 3)
                        self.assertIn(process.returncode, (-interrupt, 128 + interrupt),
                                      'unexpected launcher exit status after interrupt')
                        self.assertFalse((evidence / 'trace').exists(), 'fallback ran after interrupt')
                        self._planner_exited(supervisor, pgid, child)

    @unittest.skipUnless(os.access('/usr/bin/perl', os.X_OK), 'system Perl supervisor unavailable')
    def test_planner_group_setup_fails_closed(self):
        installed = self.home / '.local/libexec/dotfiles'
        installed.mkdir(parents=True)
        for name in ('pager_colors.py', 'theme_assets.py'):
            (installed / name).touch()
        script = (ROOT / 'common/pager-colors.sh').read_text()
        # Gate only the disposable supervisor so the child observes a real,
        # deterministic group before the test controls the syscall result.
        replacements = (
            ('my $child = fork();', '''
sub group_evidence {
    my ($name, @fields) = @_;
    open(my $file, ">", "$ENV{GROUP_EVIDENCE}/$name") or die $!;
    print $file join(" ", @fields), "\\n";
    close($file) or die $!;
}
my $case = $ENV{GROUP_CASE};
pipe(my $configured, my $configure) or exit 1;
my $child = fork();'''.lstrip()),
            ('    unless (defined setpgid(0, 0)) {', '''
    close $configure;
    sysread($configured, my $token, 1) == 1 or _exit(98);
    close $configured;
    group_evidence("initial-group", $$, getpgrp());
    my $assigned;
    if ($case eq "child-only") {
        $assigned = setpgid(0, 0);
        defined($assigned) or _exit(99);
    } else {
        $! = $case eq "other-error" ? POSIX::EINVAL() : EPERM;
    }
    unless (defined $assigned) {'''.lstrip('\n')),
            ('        my $pgid = getpgrp();', '''
        my $pgid = $case eq "lookup-failed" ? undef : getpgrp();
        group_evidence("group-lookup", $pgid // "unavailable");'''.lstrip('\n')),
            ('    exec { $ARGV[0] } @ARGV or _exit(1);', '''
    group_evidence("exec-group", $$, getpgrp());
    exec { $ARGV[0] } @ARGV or _exit(1);'''.lstrip('\n')),
            ('setpgid($child, $child);', '''
close $configured;
my $parent_assignment = "failed";
if ($case eq "wrong-group") {
    $parent_assignment = "withheld";
} elsif ($case ne "child-only" && $case ne "both-denied") {
    defined(setpgid($child, $child)) or die $!;
    $parent_assignment = "assigned";
}
group_evidence("supervisor", $$, getpgrp(), $child, $parent_assignment);
syswrite($configure, "1") == 1 or die $!;
close $configure;'''.lstrip()),
            ('my $status = $?;', 'my $status = $?;\ngroup_evidence("wait-status", $waited, $status);'),
        )
        for anchor, replacement in replacements:
            self.assertEqual(script.count(anchor), 1, f'expected one group setup anchor: {anchor!r}')
            script = script.replace(anchor, replacement)
        helper = self.fixtures / 'group-setup.sh'
        helper.write_text(script)
        self.mock_command('python3', r'''
: >"$GROUP_EVIDENCE/entered"
printf 'dotfiles-mocha-v1\n--theme=Catppuccin Mocha\nend\n'
''')
        self.mock_command('bat', r'''printf '%s\0' "$@" >"$GROUP_EVIDENCE/argv"; exit 47''')

        for scenario, assignment, accepted in (
            ('already-grouped', 'assigned', True),
            ('wrong-group', 'withheld', False),
            ('lookup-failed', 'assigned', False),
            ('other-error', 'assigned', False),
            ('child-only', 'failed', True),
            ('both-denied', 'failed', False),
        ):
            with self.subTest(scenario=scenario):
                evidence = self.fixtures / scenario
                evidence.mkdir()
                with patch.dict(self.env, GROUP_CASE=scenario, GROUP_EVIDENCE=str(evidence)):
                    launcher = self.start_command(['/bin/sh', str(helper), 'bat', '--', '-odd file', ''])
                out, err = self.wait_command(launcher, 5)
                self.assertEqual((launcher.returncode, out, err), (47, '', ''))
                supervisor, launcher_group, leader, parent_result = (
                    (evidence / 'supervisor').read_text().split())
                supervisor, launcher_group, leader = map(int, (supervisor, launcher_group, leader))
                self.assertEqual((launcher_group, parent_result), (launcher.pid, assignment))
                self.assertNotIn(leader, (supervisor, launcher_group))
                initial_group = leader if assignment == 'assigned' else launcher_group
                self.assertEqual((evidence / 'initial-group').read_text(), f'{leader} {initial_group}\n')
                if scenario in ('already-grouped', 'wrong-group', 'both-denied', 'lookup-failed'):
                    observed = 'unavailable' if scenario == 'lookup-failed' else str(initial_group)
                    self.assertEqual((evidence / 'group-lookup').read_text(), observed + '\n')
                else:
                    self.assertFalse((evidence / 'group-lookup').exists())
                if accepted:
                    self.assertTrue((evidence / 'exec-group').is_file(), 'verified planner did not reach exec')
                    self.assertEqual((evidence / 'exec-group').read_text(), f'{leader} {leader}\n')
                    self.assertTrue((evidence / 'entered').is_file(), 'planner exec did not reach the fixture')
                else:
                    self.assertFalse((evidence / 'exec-group').exists(), 'unverified planner reached exec')
                    self.assertFalse((evidence / 'entered').exists(), 'unverified planner ran the fixture')
                    status = self._planner_wait_status(evidence, leader)
                    self.assertTrue(os.WIFEXITED(status))
                    self.assertEqual(os.WEXITSTATUS(status), 1)
                themed = b'--theme=Catppuccin Mocha\0' if accepted else b''
                self.assertEqual((evidence / 'argv').read_bytes(), themed + b'--\0-odd file\0\0')
                self._planner_exited(supervisor, leader, leader)

    @unittest.skipUnless(os.access('/usr/bin/perl', os.X_OK), 'system Perl supervisor unavailable')
    def test_planner_signal_status_survives_a_probe_holding_stdout(self):
        installed = self.home / '.local/libexec/dotfiles'
        installed.mkdir(parents=True)
        (installed / 'theme_assets.py').touch()
        (installed / 'pager_colors.py').write_text('''
import os
from pathlib import Path
import signal
import subprocess

def plan(_):
    if os.environ['PLANNER_DISPOSITION'] == 'default':
        signal.signal(int(os.environ['PLANNER_SIGNAL']), signal.SIG_DFL)
    if os.environ['PLANNER_PIPE'] == 'closed':
        os.close(1)
    probe = subprocess.Popen(['/bin/sleep', '10'])
    stage = Path(os.environ['STAGE'])
    with stage.with_suffix('.tmp').open('w') as stream:
        print(os.getppid(), os.getpid(), probe.pid, file=stream)
    stage.with_suffix('.tmp').replace(stage)
    if os.environ['PLANNER_DISPOSITION'] == 'ordinary':
        return 15
    return probe.wait()
''')
        (self.bin / 'python3').symlink_to(sys.executable)
        stage = self.fixtures / 'stage'
        trace = self.fixtures / 'tool'
        self.env.update(STAGE=str(stage), TRACE=str(trace))
        for name in ('delta', 'bat'):
            self.mock_command(name, 'printf "unexpected fallback\n" >> "$TRACE"; exit 47')
        helper = ROOT / 'common/pager-colors.sh'
        for interrupt in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
            for disposition in ('default', 'handled'):
                for target in ('leader', 'group', 'leader after EOF'):
                    with self.subTest(signal=interrupt, disposition=disposition, target=target):
                        stage.unlink(missing_ok=True)
                        trace.unlink(missing_ok=True)
                        self.env.update(PLANNER_DISPOSITION=disposition, PLANNER_SIGNAL=str(int(interrupt)),
                                        PLANNER_PIPE='closed' if target.endswith('EOF') else 'open')
                        name = 'bat' if disposition == 'handled' else 'delta'
                        launcher = self.start_command(['/bin/sh', str(helper), name])
                        deadline = time.monotonic() + 8
                        while not stage.exists():
                            self.assertIsNone(launcher.poll(), 'launcher exited before planner readiness')
                            self.assertLess(time.monotonic(), deadline, 'planner never started')
                            time.sleep(0.01)
                        supervisor, leader, probe = map(int, stage.read_text().split())
                        send = os.killpg if target == 'group' else os.kill
                        send(leader, interrupt)
                        stdout, stderr = self.wait_command(launcher, 3)
                        self.assertIn(launcher.returncode, (-interrupt, 128 + interrupt))
                        self.assertEqual((stdout, stderr), ('', ''))
                        self.assertFalse(trace.exists())
                        wait_group_exit(leader, timeout=2)
                        for pid in (supervisor, leader, probe):
                            with self.assertRaises(ProcessLookupError):
                                os.kill(pid, 0)
                        self.assertEqual(list(self.tmp.glob('dotfiles-pager.*')), [])

        stage.unlink()
        trace.unlink(missing_ok=True)
        self.env.update(PLANNER_DISPOSITION='ordinary', PLANNER_PIPE='open')
        result = self.run_command(['/bin/sh', str(helper), 'delta'], code=47, timeout=3)
        self.assertEqual((result.stdout, result.stderr), ('', ''))
        self.assertEqual(trace.read_text(), 'unexpected fallback\n')
        supervisor, leader, probe = map(int, stage.read_text().split())
        wait_group_exit(leader, timeout=2)
        for pid in (supervisor, leader, probe):
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)
        self.assertEqual(list(self.tmp.glob('dotfiles-pager.*')), [])

    @unittest.skipUnless(os.access('/usr/bin/perl', os.X_OK), 'system Perl supervisor unavailable')
    def test_launcher_interrupt_during_record_creation_and_after_plan(self):
        installed = self.home / '.local/libexec/dotfiles'
        installed.mkdir(parents=True)
        for name in ('pager_colors.py', 'theme_assets.py'):
            (installed / name).touch()
        self.mock_command('python3', "printf '%s\\n' dotfiles-mocha-v1 '--theme=Catppuccin Mocha' end")
        self.mock_command('bat', 'printf "unexpected fallback\n"; exit 47')
        stage = self.fixtures / 'stage'
        release = self.fixtures / 'release'
        self.env.update(STAGE=str(stage), RELEASE=str(release), TEST_TMP=str(self.tmp))
        original = (ROOT / 'common/pager-colors.sh').read_text()
        helper = self.fixtures / 'pager-colors.sh'
        checkpoint = '''
    : > "$STAGE"
    while [ ! -f "$RELEASE" ]; do /bin/sleep 0.01; done
'''
        record = 'command -p mktemp /tmp/dotfiles-pager.XXXXXXXX'
        wait = 'if wait "$planner_pid" 2>/dev/null; then'
        self.assertIn(record, original)
        self.assertIn(wait, original)
        for point, script in (
            ('creating record', original.replace(record, '''
    name=$(command -p mktemp "$TEST_TMP"/dotfiles-pager.XXXXXXXX) || return 1
''' + checkpoint + '    printf "%s\\n" "$name"')),
            ('after normal planner exit', original.replace(wait, wait + checkpoint)),
        ):
            helper.write_text(script)
            self.env['TMPDIR'] = '' if point == 'creating record' else str(self.tmp)
            for interrupt in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
                with self.subTest(point=point, signal=interrupt):
                    stage.unlink(missing_ok=True)
                    release.unlink(missing_ok=True)
                    launcher = self.start_command(['/bin/sh', str(helper), 'bat'])
                    try:
                        deadline = time.monotonic() + 8
                        while not stage.exists():
                            self.assertIsNone(launcher.poll(), 'launcher exited before the checkpoint')
                            self.assertLess(time.monotonic(), deadline, 'launcher never reached checkpoint')
                            time.sleep(0.01)
                        self.assertEqual(len(list(self.tmp.glob('dotfiles-pager.*'))), 1)
                        os.kill(launcher.pid, interrupt)
                    finally:
                        release.touch()
                    stdout, stderr = self.wait_command(launcher, 3)
                    self.assertIn(launcher.returncode, (-interrupt, 128 + interrupt))
                    self.assertEqual((stdout, stderr), ('', ''))
                    self.assertEqual(list(self.tmp.glob('dotfiles-pager.*')), [])

    @unittest.skipUnless(os.access('/usr/bin/perl', os.X_OK), 'system Perl supervisor unavailable')
    def test_pager_record_uses_safe_absolute_tmpdir(self):
        installed = self.home / '.local/libexec/dotfiles'
        installed.mkdir(parents=True)
        for name in ('pager_colors.py', 'theme_assets.py'):
            (installed / name).touch()
        temporary = self.tmp / "temporary 'space' #[]"
        temporary.mkdir()
        fallback = self.tmp / 'fallback'
        fallback.mkdir()
        writable = self.tmp / 'unsafe'
        writable.mkdir(mode=0o777)
        writable.chmod(0o777)
        alias = self.tmp / 'alias'
        alias.symlink_to(temporary, target_is_directory=True)
        helper = self.fixtures / 'pager-colors.sh'
        # Observe the default branch without inspecting the host's /tmp.
        helper.write_text((ROOT / 'common/pager-colors.sh').read_text().replace(
            '/tmp/dotfiles-pager.XXXXXXXX', '"$TEST_FALLBACK"/dotfiles-pager.XXXXXXXX'))
        self.env.update(TEST_FALLBACK=str(fallback), TEST_TEMPORARY=str(temporary),
                        TEST_RECORD=str(self.fixtures / 'observed'),
                        TEST_PATH_MKTEMP=str(self.fixtures / 'unexpected-mktemp'))
        self.mock_command('python3', '''
shopt -s nullglob
records=("$TEST_TEMPORARY"/dotfiles-pager.* "$TEST_FALLBACK"/dotfiles-pager.*)
printf '%s\n' "${records[@]}" > "$TEST_RECORD"
exit 1
''')
        self.mock_command('bat', 'printf "%s" "$1"')
        self.mock_command('mktemp', 'printf "unexpected" > "$TEST_PATH_MKTEMP"; exit 99')
        cases = [(value, fallback) for value in (
            None, '', 'relative', str(alias), str(writable), str(self.tmp / 'missing'),
            str(temporary / '..'),
        )]
        cases.append((str(temporary), temporary))
        if sys.platform == 'darwin' and temporary.is_relative_to('/private/var'):
            system_alias = Path('/var') / temporary.relative_to('/private/var')
            if system_alias.resolve() == temporary:
                cases.append((str(system_alias), temporary))
        for value, expected in cases:
            with self.subTest(tmpdir=value):
                env = dict(self.env)
                if value is None:
                    del env['TMPDIR']
                else:
                    env['TMPDIR'] = value
                result = subprocess.run(['/bin/sh', str(helper), 'bat', 'original'], env=env,
                                        capture_output=True, timeout=5)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b'original', b''))
                observed, = (self.fixtures / 'observed').read_text().splitlines()
                self.assertTrue(observed.startswith(str(expected / 'dotfiles-pager.')), observed)
                self.assertEqual(list(self.tmp.rglob('dotfiles-pager.*')), [])
                self.assertFalse((self.fixtures / 'unexpected-mktemp').exists())

    def test_posix_fallback_preserves_path_and_wrapper_execution(self):
        installed = self.home / '.local/libexec/dotfiles'
        installed.mkdir(parents=True)
        for name in ('pager_colors.py', 'theme_assets.py'):
            shutil.copyfile(ROOT / 'zsh/runtime/commands' / name, installed / name)
        (self.bin / 'python3').symlink_to(sys.executable)
        later = self.work / 'later'
        later.mkdir()
        original = later / 'original'
        target = self.bin / 'delta'
        helper = ROOT / 'common/pager-colors.sh'
        body = 'printf "%s\\0" "$@"; cat; exit 41\n'
        for kind in ('native', 'script', 'no shebang', 'symlink', 'hard link',
                     'relative PATH', 'mise shim', 'non-executable', 'missing', 'module failure'):
            with self.subTest(kind=kind):
                env = self.env.copy()
                target.unlink(missing_ok=True)
                original.unlink(missing_ok=True)
                original.write_text(body)
                original.chmod(0o755)
                if kind == 'native':
                    shutil.copyfile(self.require_command('cat'), target)
                    target.chmod(0o755)
                elif kind == 'script':
                    target.write_text('#!/bin/sh\n' + body)
                    target.chmod(0o755)
                elif kind in ('symlink', 'relative PATH'):
                    target.symlink_to(original)
                    if kind == 'relative PATH':
                        env['PATH'] = '../bin:' + str(self.bin)
                elif kind == 'hard link':
                    os.link(original, target)
                elif kind == 'mise shim':
                    shims = later / 'shims'
                    shims.mkdir()
                    (shims / 'delta').symlink_to(original)
                    env['PATH'] = f'{shims}:{self.bin}'
                elif kind != 'missing':
                    target.write_text(body)
                    target.chmod(0o600 if kind == 'non-executable' else 0o755)
                    if kind == 'module failure':
                        (installed / 'pager_colors.py').write_text('raise ImportError("fixture")\n')
                arguments = ['delta'] if kind == 'native' else ['delta', "file 'with'\nspaces", '']
                expected = subprocess.run(['/bin/sh', '-c', 'exec "$@"', str(helper), *arguments],
                                          cwd=self.work, env=env, input=b'no newline',
                                          capture_output=True, timeout=5)
                result = subprocess.run(['/bin/sh', str(helper), *arguments], cwd=self.work,
                                        env=env, input=b'no newline', capture_output=True, timeout=5)
                self.assertEqual((result.returncode, result.stdout),
                                 (expected.returncode, expected.stdout))
                if kind not in ('missing', 'non-executable'):
                    self.assertEqual(result.stderr, expected.stderr)

    def test_bat_system_config_diagnosis_is_cached_and_reread(self):
        user = self.xdg / 'config/bat/config'
        user.parent.mkdir(parents=True)
        user.write_text('--paging=never\n')
        cache_dir = self.xdg / 'cache/bat'
        expected = ['--theme=Catppuccin Mocha']
        for index, (report, discoverable) in enumerate((
                ('/etc/bat/config', True), (str(self.fixtures / 'prefix/bat/config'), True),
                ('relative/bat/config', False), (None, False))):
            with self.subTest(system_path=report):
                # The /etc case validates the diagnostic but reads a fixture.
                system = self.fixtures / f'prefix-{index}/bat/config'
                system.parent.mkdir(parents=True)
                calls = []

                def probe(argv, **kwargs):
                    option = argv[1:]
                    calls.append(option)
                    if option == ['--no-config', '--diagnostic']:
                        if report is None:
                            return b'Diagnostic unavailable\n'
                        return ("bat diagnostic\n#### System Config file\n\n"
                                f"Could not read contents of '{report}': "
                                "No such file or directory (os error 2).\n\n#### Config file\n").encode()
                    if option == ['--config-file']:
                        return os.fsencode(user) + b'\n'
                    if option == ['--cache-dir']:
                        return os.fsencode(cache_dir) + b'\n'
                    if option == ['--no-config', '--list-themes']:
                        return b'Catppuccin Mocha\n'
                    return b'\x1b[31mprint("dotfiles")\x1b[0m\n'

                read = pagers.bat_config_identity
                def config_identity(path):
                    return read(system if str(path) == report else path)

                target = ('/bin/bat', '/bin/bat', index)
                with patch.object(pagers, 'probe', probe), patch.object(pagers, 'bat_config_identity', config_identity):
                    for _ in range(2):
                        self.assertEqual(pagers.bat_colors('bat', target, [], self.home, self.cache),
                                         expected if discoverable else [])
                    self.assertEqual(calls.count(['--no-config', '--diagnostic']), 1)
                    if discoverable:
                        system.write_text('--theme=TwoDark\n')
                        self.assertEqual(pagers.bat_colors('bat', target, [], self.home, self.cache), [])
                        system.unlink()
                        self.assertEqual(pagers.bat_colors('bat', target, [], self.home, self.cache), expected)
                        self.assertEqual(calls.count(['--no-config', '--diagnostic']), 1)

    def test_bat_unknown_system_path_expires_and_recovers(self):
        system = self.fixtures / 'custom prefix/bat/config'
        system.parent.mkdir(parents=True)
        system.write_text('--theme=TwoDark\n')
        target = ('/bin/bat', '/bin/bat', 'one')
        record_path = self.cache / 'capabilities/bat.json'
        diagnostic = ['--no-config', '--diagnostic']
        calls = []
        diagnostics_supported = True

        def probe(argv, **kwargs):
            options = argv[1:]
            calls.append(options)
            if options == diagnostic:
                if not diagnostics_supported:
                    return None
                if system.exists():
                    return b'\n#### System Config file\n\n`\n--theme=TwoDark\n`\n'
                return (f"\n#### System Config file\n\nCould not read contents of '{system}': "
                        "No such file or directory (os error 2).\n\n#### Config file\n").encode()
            if options == ['--config-file']:
                return os.fsencode(self.xdg / 'config/bat/config') + b'\n'
            if options == ['--cache-dir']:
                return os.fsencode(self.xdg / 'cache/bat') + b'\n'
            if options == ['--no-config', '--list-themes']:
                return b'Catppuccin Mocha\n'
            return b'\x1b[31mprint("dotfiles")\x1b[0m\n'

        def colors():
            return pagers.bat_colors('bat', target, [], self.home, self.cache)

        with patch.object(pagers, 'probe', probe), patch.object(pagers.time, 'time', return_value=1000) as clock:
            self.assertEqual(colors(), [])
            negative = pagers.read_capability(record_path)
            self.assertIsNone(negative['system_config'])
            self.assertEqual(negative['checked_at'], 1000)
            system.unlink()
            clock.return_value += pagers.BAT_DIAGNOSTIC_RETRY - 1
            self.assertEqual(colors(), [])
            self.assertEqual(calls, [diagnostic])
            clock.return_value += 1
            expected = ['--theme=Catppuccin Mocha']
            self.assertEqual(colors(), expected)
            self.assertEqual(colors(), expected)
            self.assertEqual(calls.count(diagnostic), 2)

            system.write_text('--theme=TwoDark\n')
            self.assertEqual(colors(), [])
            new = system.with_name('replacement')
            new.write_text('--paging=never\n')
            new.replace(system)
            self.assertEqual(colors(), expected)
            system.unlink()
            self.assertEqual(colors(), expected)
            self.assertEqual(calls.count(diagnostic), 2)

            diagnostics_supported = False
            target = (*target[:2], 'replaced')
            self.assertEqual(colors(), [])
            self.assertEqual(colors(), [])
            self.assertEqual(calls.count(diagnostic), 3)
            diagnostics_supported = True
            old = pagers.read_capability(record_path)
            del old['checked_at']
            pagers.save_capability(record_path, old)
            self.assertEqual(colors(), expected)
            self.assertEqual(calls.count(diagnostic), 4)

            bad = pagers.read_capability(record_path)
            bad['system_config'] = '../etc/bat/config'
            pagers.save_capability(record_path, bad)
            self.assertEqual(colors(), [])
            self.assertEqual(colors(), expected)
            self.assertEqual(calls.count(diagnostic), 5)

    def test_priority_is_rechecked_for_git_and_bat(self):
        command = self.bin / 'git'
        command.unlink()
        command.symlink_to(self.git)
        config = self.home / '.gitconfig'
        config.write_text('[delta]\n  navigate = true\n  line-numbers = false\n')
        with patch.dict(os.environ, clear=True, HOME=str(self.home), PATH=str(self.bin)):
            self.assertEqual(pagers.delta_functional(), ('--line-numbers=false', '--navigate'))
            personal = self.home / '.gitconfig.local'
            personal.write_text('[delta]\n  syntax-theme =\n')
            with config.open('a') as stream:
                stream.write('[include]\n  path = ~/.gitconfig.local\n')
            self.assertIsNone(pagers.delta_functional())
            personal.unlink()
            for key in ('GIT_CONFIG_PARAMETERS', 'GIT_CONFIG_COUNT', 'DELTA_FEATURES', 'BAT_THEME'):
                with patch.dict(os.environ, {key: ''}):
                    self.assertIsNone(pagers.delta_functional())
        self.assertTrue(pagers.bat_rendering(['--paging=never', '--', '-a \'quote\'\nfile']))
        for argv in (['--theme='], ['--theme-dark', 'Mocha'], ['--no-config'], ['cache'],
                     ['--list-themes'], ['--diagnostic'], ['--help'], ['-V']):
            self.assertFalse(pagers.bat_rendering(argv))
        bat_config = self.home / 'bat.config'
        bat_config.write_text('# user settings\n--color=always\n')
        self.assertTrue(pagers.bat_config_identity(bat_config))
        bat_config.write_text('--theme="TwoDark"\n')
        self.assertIsNone(pagers.bat_config_identity(bat_config))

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

    def test_atuin_activates_exact_base_with_backup_and_separate_paths(self):
        try:
            importlib.import_module('tomllib')
        except ImportError:
            return
        tool = self.mock_command('atuin', 'printf "atuin 19.0.0\\n"')
        args = SimpleNamespace(tool=str(tool), curl=self.curl)
        config = self.home / '.config/alternate/config.toml'
        config.parent.mkdir(parents=True)
        base = (ROOT / 'common/.config/atuin/config.toml').read_bytes()
        config.write_bytes(base)
        config.chmod(0o640)
        os.environ.update(ATUIN_CONFIG_DIR=str(config.parent), ATUIN_HOME=str(self.home / 'data'))
        history = config.parent / 'history.db'
        history.write_bytes(b'user history')
        self.asset.write_text('[theme]\nname = "catppuccin-mocha-mauve"\n[colors]\n' +
                              ''.join(f'{key} = "#123456"\n' for key in sorted(assets.ATUIN_CORE_COLORS)))
        with patch.dict(os.environ, ATUIN_THEME__NAME=''):
            self.assertIn('ATUIN_THEME__NAME preserved', assets.refresh_atuin(args, self.home))
        self.assertEqual(config.read_bytes(), base)
        with patch.object(assets, 'backup_theme_config', side_effect=PermissionError('fixture')):
            with self.assertRaisesRegex(assets.ThemeError, 'asset unchanged.*activation failed'):
                assets.refresh_atuin(args, self.home)
        self.assertEqual(config.read_bytes(), base)
        self.assertIn('managed theme activated', assets.refresh_atuin(args, self.home))
        self.assertEqual(config.read_bytes(), base + assets.ATUIN_SELECTION)
        self.assertEqual(config.stat().st_mode & 0o777, 0o640)
        backup, = self.backup_runs()
        self.assertEqual((backup / 'config.toml').read_bytes(), base)
        self.assertEqual(history.read_bytes(), b'user history')
        snapshot = snapshot_tree(self.home)
        self.assertIn('already selected', assets.refresh_atuin(args, self.home))
        self.assertEqual(snapshot_tree(self.home), snapshot)

        config.write_bytes(base)
        with patch.object(assets.os, 'replace', side_effect=OSError('rename fixture')):
            with self.assertRaisesRegex(assets.ThemeError, 'asset unchanged.*activation failed.*rename fixture'):
                assets.refresh_atuin(args, self.home)
        self.assertEqual(config.read_bytes(), base)
        config.unlink()
        alternate = self.work / 'user-config'
        alternate.write_bytes(base)
        for link in (lambda: config.symlink_to(alternate), lambda: os.link(alternate, config)):
            link()
            self.assertIn('not eligible', assets.refresh_atuin(args, self.home))
            self.assertEqual(alternate.read_bytes(), base)
            config.unlink()


class McThemes(IsolatedTest):
    skin = ('[skin]\n description = Fixture\n[Lines]\n horiz = ─\n vert = │\n'
            ' lefttop = ╭\n righttop = ╮\n leftbottom = ╰\n rightbottom = ╯\n'
            '[core]\n _default_ = magenta;gray\n selected = black;brightcyan\n'
            '[help]\n helpitalic = red;black;italic\n[widget-common]\n sort-sign-up = ↑\n').encode()

    def setUp(self):
        super().setUp()
        self.zsh = shutil.which('zsh')
        self.config = self.xdg / 'custom config/mc/ini'
        self.theme = self.xdg / 'data/mc/skins' / (assets.MC_NAME + '.ini')
        self.sysconfig = self.fixtures / 'system config'
        self.sysdata = self.fixtures / 'system data'
        self.env.update(XDG_CONFIG_HOME=str(self.config.parent.parent), TEST_HOME=str(self.home),
                        TEST_SYSTEM_CONFIG=str(self.sysconfig), TEST_SYSTEM_DATA=str(self.sysdata))
        self.tool = self.mock_command('mc', r'''
[[ $HOME != "$TEST_HOME" && $LC_ALL == C ]]
if [[ $1 == --version ]]; then
    printf 'GNU Midnight Commander %s\n' "${TEST_MC_VERSION:-4.8.33}"
    exit
fi
[[ ${TEST_MC_SIGNAL-} != yes ]] || kill -TERM $$
[[ ${TEST_MC_SHORT-} != yes || $1 == -F ]] || exit 2
[[ ${TEST_MC_REPORT-} != fail ]] || exit 3
cfg=${XDG_CONFIG_HOME:-$HOME/.config}/mc
data=${XDG_DATA_HOME:-$HOME/.local/share}/mc
if [[ ${TEST_MC_VERSION-} == 4.8.18 ]]; then
    if [[ ${TEST_MC_SHARED_HOME-} == yes ]]; then [[ $MC_HOME == "$HOME" ]]; fi
    if [[ -n ${MC_HOME-} ]]; then
        cfg=$MC_HOME/.config/mc
        data=$MC_HOME/.local/share/mc
    fi
    mkdir -p "$cfg" "$data"
elif [[ -n ${MC_PROFILE_ROOT-} && $MC_PROFILE_ROOT != "$HOME" ]]; then
    cfg=$MC_PROFILE_ROOT/.config/mc
    data=$MC_PROFILE_ROOT/.local/share/mc
elif [[ ${TEST_MC_REPORT-} == legacy ]]; then
    cfg=$HOME/.mc
    data=$HOME/.mc
fi
printf '[System data]\n    Config directory: %s/\n    Data directory: %s/\n' \
    "$TEST_SYSTEM_CONFIG" "$TEST_SYSTEM_DATA"
printf '[User data]\n    Config directory: %s/\n    Data directory: %s/\n\tskins: %s/skins/\n' \
    "$cfg" "$data" "$data"
if [[ ${TEST_MC_REPORT-} == ambiguous ]]; then printf '\tskins: %s/elsewhere/\n' "$data"; fi
''')
        self.check_process = assets.mc_closed
        for patcher in (patch.dict(os.environ, self.env, clear=True),
                        patch.object(assets, 'download', return_value=self.skin),
                        patch.object(assets, 'mc_closed')):
            patcher.start()
            self.addCleanup(patcher.stop)

    def refresh(self, tool=None):
        args = SimpleNamespace(tool=str(self.tool) if tool is None else tool, curl='fixture-curl')
        self.output = io.StringIO()
        with redirect_stdout(self.output):
            return assets.refresh_mc(args, self.home)

    def write_config(self, payload):
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.write_bytes(payload)
        self.config.chmod(0o640)

    def test_native_report_translates_environment_without_writes(self):
        for values, config, theme in (
            ({}, self.config, self.theme),
            ({'MC_HOME': str(self.home / 'ignored legacy root')}, self.config, self.theme),
            ({'MC_HOME': str(self.home / 'ignored legacy root'),
              'MC_PROFILE_ROOT': str(self.home / 'profile space'), 'TEST_MC_SHORT': 'yes'},
             self.home / 'profile space/.config/mc/ini',
             self.home / f'profile space/.local/share/mc/skins/{assets.MC_NAME}.ini'),
            ({'TEST_MC_REPORT': 'legacy'}, self.home / '.mc/ini',
             self.home / f'.mc/skins/{assets.MC_NAME}.ini'),
        ):
            with self.subTest(values=values), patch.dict(os.environ, values):
                before = snapshot_tree(self.home)
                self.assertEqual(assets.mc_report(self.tool, self.home),
                                 (config, theme, [f'{self.sysconfig}/', f'{self.sysdata}/']))
                self.assertEqual(snapshot_tree(self.home), before)
        for fault in ('fail', 'ambiguous'):
            with self.subTest(fault=fault), patch.dict(os.environ, TEST_MC_REPORT=fault), \
                    self.assertRaises(assets.Unsupported):
                self.refresh()
        with patch.dict(os.environ, TEST_MC_SIGNAL='yes'), self.assertRaises(SystemExit) as signal_result:
            self.refresh()
        self.assertEqual(signal_result.exception.code, 143)
        with patch.object(assets, 'probe', return_value=None) as probe, self.assertRaises(assets.Unsupported):
            self.refresh()
        self.assertEqual([call.args[0][-1] for call in probe.call_args_list], ['--datadir-info', '-F'])
        with self.assertRaises(assets.Unsupported):
            self.refresh(tool='')
        shim = self.work / 'shims/mc'
        shim.parent.mkdir()
        shim.symlink_to(self.tool)
        with self.assertRaises(assets.Unsupported):
            self.refresh(tool=str(shim))
        assets.download.assert_not_called()

    def test_legacy_mc_home_is_isolated_and_mapped(self):
        custom = self.home / 'legacy root'
        legacy = self.home / 'ignored modern root'
        alias = self.root / 'home alias'
        alias.symlink_to(self.home)
        filename = self.theme.name
        for overrides, config, skin in (
            ({}, self.config, self.theme),
            ({'MC_HOME': ''}, self.config, self.theme),
            ({'MC_HOME': str(custom)}, custom / '.config/mc/ini', custom / '.local/share/mc/skins' / filename),
            ({'MC_HOME': str(self.home), 'TEST_MC_SHARED_HOME': 'yes'},
             self.home / '.config/mc/ini', self.home / '.local/share/mc/skins' / filename),
            ({'HOME': str(alias), 'MC_HOME': str(alias / custom.name), 'MC_PROFILE_ROOT': str(legacy)},
             custom / '.config/mc/ini', custom / '.local/share/mc/skins' / filename),
        ):
            with self.subTest(overrides=overrides), patch.dict(os.environ, TEST_MC_VERSION='4.8.18', **overrides):
                before = snapshot_tree(self.home), snapshot_tree(self.xdg)
                env = os.environ.copy()
                self.assertEqual(assets.mc_report(self.tool, assets.canonical_home()), (config, skin, []))
                self.assertEqual((snapshot_tree(self.home), snapshot_tree(self.xdg)), before)
                self.assertEqual(os.environ, env)

    def test_unsafe_legacy_mc_home_cannot_change_settings_or_skin(self):
        outside = self.fixtures / 'profile'
        outside.mkdir()
        alias = self.home / 'unverified alias'
        alias.symlink_to(outside)
        before = snapshot_tree(self.home), snapshot_tree(self.fixtures)
        with patch.dict(os.environ, TEST_MC_VERSION='4.8.18', MC_HOME='relative'):
            with self.assertRaises(assets.Unsupported):
                self.refresh()
        with patch.dict(os.environ, TEST_MC_VERSION='4.8.18', MC_HOME=str(alias)):
            with self.assertRaises(OSError):
                self.refresh()
        self.assertEqual((snapshot_tree(self.home), snapshot_tree(self.fixtures)), before)
        assets.download.assert_not_called()

    def test_mc_process_checks_keep_exact_names_and_effective_uid(self):
        for platform, name, options in (
            ('linux', 'mc', []), ('linux', 'm' * 15, []), ('linux', 'é' * 7 + 'm', []),
            ('darwin', 'm' * 16, ['-a']),
        ):
            with self.subTest(platform=platform, name=name), patch.object(sys, 'platform', platform), \
                    patch.object(assets.os, 'access', return_value=True), \
                    patch.object(assets, 'probe', return_value=b'') as probe:
                self.check_process(Path(name))
                probe.assert_called_once_with(
                    ['/usr/bin/pgrep', *options, '-x', '-u', str(os.geteuid()), 'mc|mcedit|mcview|mcdiff|' + name],
                    ok_statuses=(0, 1), propagate_signal=True)

    def test_unverified_mc_process_states_defer_activation(self):
        with patch.object(assets.os, 'access', return_value=False), patch.object(assets, 'probe') as probe:
            with self.assertRaisesRegex(assets.Unsupported, 'process state could not be verified'):
                self.check_process(self.tool)
            probe.assert_not_called()
        for result in (b'123\n', b'unexpected output', FileNotFoundError('pgrep')):
            with self.subTest(result=result), patch.object(assets.os, 'access', return_value=True), \
                    patch.object(assets, 'probe', side_effect=[result]), self.assertRaises(assets.Unsupported):
                self.check_process(self.tool)
        native_probe = assets.probe
        for command in ('exit 2', 'exec sleep 5'):
            with self.subTest(command=command):
                pgrep = self.mock_command('pgrep', command)
                with patch.object(assets.os, 'access', return_value=True), \
                        patch.object(assets, 'probe', side_effect=lambda args, **kwargs: native_probe(
                            [str(pgrep), *args[1:]], timeout=0.25, **kwargs)), \
                        self.assertRaisesRegex(assets.Unsupported, 'process state could not be verified'):
                    self.check_process(self.tool)

    def test_long_linux_mc_names_refresh_skin_without_editing_ini(self):
        self.write_config(b'[Midnight-Commander]\nskin=default\n')
        before = snapshot_tree(self.config.parent)
        assets.mc_closed.side_effect = self.check_process
        for name, description in (('m' * 16, b'First'), ('é' * 8, b'Second')):
            with self.subTest(name=name), patch.object(sys, 'platform', 'linux'), \
                    patch.object(assets, 'mc_report', return_value=(self.config, self.theme, [])), \
                    patch.object(assets.os, 'access', return_value=True), \
                    patch.object(assets, 'probe', return_value=b'') as probe:
                self.tool = self.tool.rename(self.tool.with_name(name))
                assets.download.return_value = self.skin.replace(b'Fixture', description)
                self.assertIn('activation deferred: MC process state could not be verified', self.refresh())
                probe.assert_not_called()
                self.assertIn('skin updated', self.output.getvalue())
                self.assertEqual(self.theme.read_bytes().partition(b'\n')[2], assets.download.return_value)
                self.assertEqual(snapshot_tree(self.config.parent), before)
                self.assertFalse((self.home / '.dotfiles-backup').exists())

        # Check the native kernel name on a test-owned process when /proc is available.
        if sys.platform == 'linux' and Path('/proc/self/comm').is_file() and (self.bin / 'sleep').is_file():
            executable = self.work / 'mc-fixture-long-name'
            shutil.copy(self.bin / 'sleep', executable)
            with subprocess.Popen([str(executable), '5'], cwd=self.work, env=self.env) as process:
                try:
                    name = Path(f'/proc/{process.pid}/comm').read_bytes()
                    self.assertEqual(name, os.fsencode(executable.name)[:15] + b'\n')
                finally:
                    process.terminate()

    def test_mc_started_after_initial_check_prevents_ini_replacement(self):
        original = b'[Midnight-Commander]\nskin=default\n'
        self.write_config(original)
        assets.mc_closed.side_effect = (None, assets.Unsupported('MC is running'))
        self.assertIn('activation deferred: MC is running', self.refresh())
        self.assertEqual(assets.mc_closed.call_count, 2)
        self.assertTrue(self.theme.is_file())
        self.assertEqual(self.config.read_bytes(), original)
        backup, = (self.home / '.dotfiles-backup').glob('run.*/ini')
        self.assertEqual(backup.read_bytes(), original)

    def test_skin_validation_noop_and_conflicting_user_files(self):
        custom = b'[Midnight-Commander]\nskin=custom\n'
        self.write_config(custom)
        self.assertIn('preserved', self.refresh())
        original = snapshot_tree(self.theme.parent)
        self.assertIn(self.skin, self.theme.read_bytes())
        self.assertEqual(self.theme.stat().st_mode & 0o777, 0o600)
        assets.download.assert_called_once_with('fixture-curl', assets.MC_URL)
        self.refresh()
        self.assertIn('skin unchanged', self.output.getvalue())
        for invalid in (b'', self.skin + b'[core]\n', self.skin + b'sort-sign-up = +\n',
                        self.skin.replace(b'gray', b'background;$(command)'),
                        self.skin + b'[include]\n path=/ignored\n', self.skin * 1000):
            with self.subTest(invalid=invalid[-50:]):
                assets.download.return_value = invalid
                with self.assertRaises((assets.ThemeError, UnicodeError)):
                    self.refresh()
                self.assertEqual(snapshot_tree(self.theme.parent), original)
        default = custom.replace(b'custom', b'default')
        self.write_config(default)
        before = snapshot_tree(self.config.parent)
        assets.download.side_effect = assets.ThemeError('offline')
        with self.assertRaisesRegex(assets.ThemeError, 'offline'):
            self.refresh()
        self.assertEqual(snapshot_tree(self.theme.parent), original)
        assets.download.side_effect = None
        assets.download.return_value = self.skin.replace(b'Fixture', b'Next')
        with patch.object(assets.os, 'replace', side_effect=PermissionError('fixture')):
            with self.assertRaises(PermissionError):
                self.refresh()
        self.assertEqual(snapshot_tree(self.theme.parent), original)
        self.assertEqual(snapshot_tree(self.config.parent), before)
        self.assertFalse((self.home / '.dotfiles-backup').exists())
        self.write_config(custom)
        self.refresh()
        self.assertIn(b'Next', self.theme.read_bytes())
        for foreign in (self.skin, self.theme.read_bytes() + b'# edited\n'):
            self.theme.write_bytes(foreign)
            with self.assertRaisesRegex(assets.ThemeError, 'edited or has unknown ownership'):
                self.refresh()
            self.assertEqual(self.theme.read_bytes(), foreign)
        self.assertFalse((self.xdg / 'data/dotfiles').exists())
        self.assertFalse((self.xdg / 'cache').exists())

    def test_replaced_mc_executable_is_detected_before_skin_publication(self):
        def replaced(*args):
            self.mock_command('mc', 'exit 88')
            return self.skin

        assets.download.side_effect = replaced
        with self.assertRaisesRegex(assets.ThemeError, 'executable changed'):
            self.refresh()
        self.assertFalse(self.theme.exists())
        self.assertFalse(self.config.exists())

    def test_skin_and_ini_path_safety(self):
        self.write_config(b'[Midnight-Commander]\nskin=default\n')
        with patch.dict(os.environ, MC_SKIN=''):
            self.refresh()
        good = self.theme.read_bytes()
        source = self.work / 'linked'
        source.write_bytes(good)
        source.chmod(0o600)
        for case in ('symlink', 'hardlink', 'fifo', 'mode', 'shadow'):
            with self.subTest(case=case):
                self.theme.unlink(missing_ok=True)
                if case == 'symlink':
                    self.theme.symlink_to(source)
                elif case == 'hardlink':
                    os.link(source, self.theme)
                elif case == 'fifo':
                    os.mkfifo(self.theme, 0o600)
                elif case == 'mode':
                    self.theme.write_bytes(good)
                    self.theme.chmod(0o644)
                else:
                    self.theme.with_suffix('').symlink_to(source)
                with self.assertRaises(assets.ThemeError):
                    self.refresh()
                self.assertIn(b'skin=default', self.config.read_bytes())
        self.theme.with_suffix('').unlink()
        self.theme.write_bytes(good)
        self.theme.chmod(0o600)
        stat_path = os.stat

        def foreign_owner(path, *args, **options):
            info = stat_path(path, *args, **options)
            if path == self.theme.name and options.get('dir_fd') is not None:
                return SimpleNamespace(st_mode=info.st_mode, st_uid=os.geteuid() + 1)
            return info

        with patch.object(assets.os, 'stat', side_effect=foreign_owner), \
                self.assertRaisesRegex(assets.ThemeError, 'unsafe existing file'):
            self.refresh()
        self.theme.unlink()
        self.config.chmod(0o666)
        with self.assertRaisesRegex(assets.ThemeError, 'activation failed'):
            self.refresh()
        self.assertIn('skin updated', self.output.getvalue())
        self.assertIn(b'skin=default', self.config.read_bytes())
        self.assertFalse((self.home / '.dotfiles-backup').exists())

    def test_selection_preserves_native_ini_bytes_and_unchanged_files(self):
        base = b'# comment\r\n[Midnight-Commander]\r\nuse_internal_edit=1\r\n[Layout]\r\ncols=4'
        self.write_config(base)
        self.assertIn('activated', self.refresh())
        selected = base.replace(b'use_internal_edit', b'skin=dotfiles-catppuccin\r\nuse_internal_edit')
        self.assertEqual(self.config.read_bytes(), selected)
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o640)
        backup, = (self.home / '.dotfiles-backup').glob('run.*/ini')
        self.assertEqual(backup.read_bytes(), base)
        self.assertEqual(backup.stat().st_gid, self.config.stat().st_gid)
        before = snapshot_tree(self.home), snapshot_tree(self.config.parent)
        self.assertIn('preserved', self.refresh())
        self.assertEqual((snapshot_tree(self.home), snapshot_tree(self.config.parent)), before)
        original = selected.replace(b'skin=dotfiles-catppuccin', b'  skin =  default  ')
        self.write_config(original)
        before = snapshot_tree(self.home), snapshot_tree(self.config.parent)
        for value in ('', 'custom', 'default'):
            with self.subTest(MC_SKIN=value), patch.dict(os.environ, MC_SKIN=value):
                self.assertIn('MC_SKIN', self.refresh())
                self.assertEqual((snapshot_tree(self.home), snapshot_tree(self.config.parent)), before)
        self.assertIn('activated', self.refresh())
        self.assertEqual(self.config.read_bytes(), original.replace(b'default', b'dotfiles-catppuccin'))
        backups = [path.read_bytes() for path in (self.home / '.dotfiles-backup').glob('run.*/ini')]
        self.assertCountEqual(backups, (base, original))
        for value in (b'custom', b'', b'Default'):
            with self.subTest(skin=value):
                self.write_config(original.replace(b'default', value))
                before = snapshot_tree(self.home), snapshot_tree(self.config.parent)
                self.assertIn('preserved', self.refresh())
                self.assertEqual((snapshot_tree(self.home), snapshot_tree(self.config.parent)), before)

    def test_both_maintenance_commands_apply_the_same_mc_selection_policy(self):
        if not self.zsh:
            self.skipTest('zsh is unavailable on this host')
        (self.bin / 'python3').symlink_to(sys.executable)
        skin = self.fixtures / 'catppuccin.ini'
        skin.write_bytes(self.skin)
        self.mock_command('curl', '''
[[ ${TEST_MC_OFFLINE-} != yes ]] || exit 7
cat "$TEST_MC_SKIN"
printf '\\n200'
''')
        commands = ROOT / 'zsh/runtime/commands'
        helper = self.home / '.local/libexec/dotfiles/theme_assets.py'
        helper.parent.mkdir(parents=True)
        # Keep the subprocess offline and independent of any MC on the host.
        helper.write_text(f'''\
import os
import sys
from unittest.mock import patch
sys.path.insert(0, {str(commands)!r})
import theme_assets

def mc_closed(tool):
    if 'TEST_MC_PROCESS' in os.environ:
        raise theme_assets.Unsupported(os.environ['TEST_MC_PROCESS'])

with patch.object(theme_assets, 'mc_closed', mc_closed):
    sys.exit(theme_assets.main())
''')
        shell = '''\
_dotfiles_base_initialized=1
source "${1:h:h:h}/startup/zshenv.zsh"
source "$1"
source "$2"
shift 2
functions[fixture_refresh]=$functions[__dotfiles_refresh_theme]
__dotfiles_refresh_theme() {
    if [[ $1 == mc ]]; then
        fixture_refresh "$@"
    else
        theme_outcome=skipped
    fi
}
update-themes "$@"
'''
        section = b'[Midnight-Commander]\n'
        selected = section + b'skin=dotfiles-catppuccin\n'
        default = section + b'skin=default\n'
        for args in (('mc',), ()):
            for ini, overrides, expected, diagnostic in (
                (section, {}, selected, 'activated'),
                (default, {}, selected, 'activated'),
                (selected, {}, selected, 'preserved'),
                (section + b'skin=custom\n', {}, None, 'preserved'),
                (section + b'skin=\n', {}, None, 'preserved'),
                (default, {'MC_SKIN': 'custom'}, None, 'MC_SKIN selection preserved'),
                (default, {'MC_SKIN': 'default'}, None, 'MC_SKIN selection preserved'),
                (default, {'MC_SKIN': ''}, None, 'MC_SKIN selection preserved'),
                (None, {}, selected, 'activated'),
                (None, {'TEST_MC_VERSION': 'custom'}, None, 'defaults are unverified'),
                (default, {'TEST_MC_PROCESS': 'MC is running'}, None, 'activation deferred: MC is running'),
                (default, {'TEST_MC_PROCESS': 'process state could not be verified'}, None,
                 'activation deferred: process state could not be verified'),
                (default + b'skin=custom\n', {}, None, 'refresh failed: activation failed'),
                (default, {'TEST_MC_UNSAFE_INI': 'yes'}, None, 'refresh failed: activation failed'),
                (default, {'TEST_MC_OFFLINE': 'yes'}, None, 'refresh failed'),
            ):
                with self.subTest(args=args, ini=ini, overrides=overrides):
                    self.config.unlink(missing_ok=True)
                    if ini is not None:
                        self.write_config(ini)
                    if 'TEST_MC_UNSAFE_INI' in overrides:
                        self.config.chmod(0o666)
                    before = snapshot_tree(self.home), snapshot_tree(self.config.parent)
                    failed = diagnostic.startswith('refresh failed')
                    with patch.dict(self.env, TEST_MC_SKIN=str(skin), **overrides):
                        result = self.run_command(
                            [self.zsh, '-dfc', shell, 'mc-themes', str(ROOT / 'zsh/runtime/terminal/colors.zsh'),
                             str(commands / 'maintenance.zsh'), *args], code=int(failed))
                    self.assertIn(diagnostic, result.stderr if failed else result.stdout)
                    self.assertEqual(result.stdout.count('mc: skin '), int('TEST_MC_OFFLINE' not in overrides))
                    if not args:
                        updated = int(diagnostic == 'activated')
                        unchanged = int(not failed and not updated)
                        self.assertIn(f'{updated} updated, {unchanged} unchanged, 4 skipped, {int(failed)} failed.',
                                      result.stdout)
                    if expected is None or expected == ini:
                        self.assertEqual((snapshot_tree(self.home), snapshot_tree(self.config.parent)), before)
                    else:
                        self.assertEqual(self.config.read_bytes(), expected)

    def test_invalid_configuration_and_concurrent_edits_are_preserved(self):
        for invalid in (b'[Midnight-Commander]\nskin=default\nskin=other\n',
                        b'[Midnight-Commander]\nSkin=default\n', b'broken',
                        b'[Midnight-Commander]\n' + b' ' * (assets.MAX_BYTES // 2) + b'incomplete\n',
                        b'[Midnight-Commander]\n[Midnight-Commander]\n'):
            self.write_config(invalid)
            with self.assertRaisesRegex(assets.ThemeError, 'activation failed'):
                self.refresh()
            self.assertIn('skin ', self.output.getvalue())
            self.assertEqual(self.config.read_bytes(), invalid)
        original = b'[Midnight-Commander]\nskin=default\n'
        self.write_config(original)
        with patch.object(assets, 'mc_closed', side_effect=assets.Unsupported('MC is running')):
            self.assertIn('activation deferred: MC is running', self.refresh())
        self.assertEqual(self.config.read_bytes(), original)

        external = original.replace(b'default', b'other')
        backup = assets.backup_theme_config

        def changed(*args):
            location = backup(*args)
            self.config.write_bytes(external)
            return location

        with patch.object(assets, 'backup_theme_config', side_effect=changed), \
                self.assertRaisesRegex(assets.ThemeError, 'activation failed.*destination changed'):
            self.refresh()
        self.assertEqual(self.config.read_bytes(), external)
        copy, = (self.home / '.dotfiles-backup').glob('run.*/ini')
        self.assertEqual(copy.read_bytes(), original)

    def test_missing_ini_inherits_native_defaults_only_when_verified(self):
        with patch.dict(os.environ, TEST_MC_VERSION='custom'):
            self.assertIn('defaults are unverified', self.refresh())
        self.assertFalse(self.config.exists())
        self.assertTrue(self.theme.is_file())
        self.sysconfig.mkdir()
        self.sysdata.mkdir()
        system = self.sysconfig / 'mc.ini'
        inherited = b'# native default\n[Midnight-Commander]\nuse_internal_edit=1\nskin=default\n'
        system.write_bytes(inherited)
        (self.sysdata / 'mc.ini').write_bytes(b'[Layout]\ncols=2\n')
        self.assertIn('activated', self.refresh())
        self.assertEqual(self.config.read_bytes(), inherited.replace(b'skin=default', b'skin=dotfiles-catppuccin'))
        self.assertEqual(system.read_bytes(), inherited)
        self.assertFalse((self.home / '.dotfiles-backup').exists())
        self.config.unlink()
        system.unlink()
        self.assertIn('activated', self.refresh())
        self.assertIn(b'cols=2\n', self.config.read_bytes())
        self.config.unlink()
        (self.sysdata / 'mc.ini').unlink()
        self.sysconfig.chmod(0o777)
        self.assertIn('defaults could not be verified', self.refresh())
        self.assertFalse(self.config.exists())
        self.sysconfig.chmod(0o755)
        self.assertIn('activated', self.refresh())
        self.assertEqual(self.config.read_bytes(), b'[Midnight-Commander]\nskin=dotfiles-catppuccin\n')


@unittest.skipUnless(sys.platform == 'darwin', 'native uv lookup guard requires macOS')
class ItermScriptEnvironment(IsolatedTest):
    def wheel(self, name, body, dependency=''):
        directory = self.fixtures / 'wheels'
        directory.mkdir(exist_ok=True)
        info = f'{name}-1.0.dist-info'
        with zipfile.ZipFile(directory / f'{name}-1.0-py3-none-any.whl', 'w') as wheel:
            wheel.writestr(name + '/__init__.py', body)
            wheel.writestr(info + '/METADATA', f'Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n'
                           + (f'Requires-Dist: {dependency}\n' if dependency else ''))
            wheel.writestr(info + '/WHEEL', 'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n')
            wheel.writestr(info + '/RECORD', f'{name}/__init__.py,,\n{info}/METADATA,,\n'
                           f'{info}/WHEEL,,\n{info}/RECORD,,\n')
        return directory

    def test_uv_sdk_setup_with_user_preference(self):
        config = self.home / '.config/uv/uv.toml'
        config.parent.mkdir(parents=True)
        config.write_bytes((ROOT / 'common/.config/uv/uv.toml').read_bytes())
        self.test_uv_sdk_setup_and_guarded_offline_reuse()

    def test_uv_sdk_setup_and_guarded_offline_reuse(self):
        uv = self.require_command('uv')
        libexec = self.home / '.local/libexec/dotfiles'
        libexec.mkdir(parents=True)
        sources = ROOT / 'zsh/runtime/commands'
        shutil.copy(sources / 'theme_assets.py', libexec)
        script = libexec / 'iterm2_apply_colors.py'
        pgrep = self.mock_command('pgrep', '[[ $# == 5 && $1 == -a && $2 == -x && $3 == -u && '
                                        '$4 == "$EUID" && $5 == iTerm2 ]]')
        code = (sources / script.name).read_text().replace("'/usr/bin/pgrep'", repr(str(pgrep)))
        script.write_text(code)
        self.wheel('dotfiles_fixture_dep', 'READY = True\n')
        wheels = self.wheel('iterm2', '''\
import asyncio
from dotfiles_fixture_dep import READY
assert READY
class Color:
    pass
class Profile:
    @staticmethod
    async def async_get(connection, guids):
        assert guids is None
        return []
class Connection:
    def run_until_complete(self, callback, retry=False):
        assert retry is False
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        return loop.run_until_complete(callback(self))
''', 'dotfiles-fixture-dep')
        cache = self.xdg / 'uv cache'
        self.env.update(DOTFILES_ITERM_UV=uv, UV_CACHE_DIR=str(cache),
                        UV_OFFLINE='1', UV_NO_INDEX='1', UV_FIND_LINKS=str(wheels),
                        VIRTUAL_ENV=str(self.work / '.venv'), UV_PROJECT_ENVIRONMENT=str(self.work / 'wrong'))
        (self.work / 'pyproject.toml').write_text('[project]\nname = "unrelated"\nrequires-python = ">=99"\n')
        (self.work / '.python-version').write_text('99\n')
        command = [sys.executable, '-EBs', str(script)]
        for bad in ('--list', '--all', '--dry-run', '--profile=Default', '--guid=example'):
            self.run_command(command + ['--setup', bad], code=2)
        self.assertIn('--setup', self.run_command(command + ['--list'], code=1).stderr)
        self.assertFalse(cache.exists())
        ready = self.run_command(command + ['--setup'])
        self.assertIn('SDK environment is ready', ready.stdout)
        before = snapshot_tree(self.root)
        self.run_command(command + ['--list'])
        self.assertIn('no eligible', self.run_command(command + ['--all', '--dry-run'], code=1).stderr)
        self.assertEqual(snapshot_tree(self.root), before)
        self.assertFalse((self.work / '.venv').exists())

        def prepared_paths():
            lookup_env = {key: value for key, value in self.env.items()
                          if key not in ('VIRTUAL_ENV', 'UV_PROJECT_ENVIRONMENT')}
            with patch.object(self, 'env', lookup_env):
                result = self.run_command([uv, 'python', 'find', '--script', str(script),
                                           '--offline', '--no-python-downloads', '--no-config'])
            interpreter = Path(result.stdout.strip())
            environment = interpreter.parent.parent
            self.assertTrue(environment.resolve().is_relative_to(cache))
            result = self.run_command([interpreter, '-EBs', '-c',
                                       'import sysconfig; print(sysconfig.get_path("purelib"))'])
            packages = Path(result.stdout.strip())
            self.assertTrue(packages.resolve().is_relative_to(environment))
            return interpreter, environment, packages

        _, environment, _ = prepared_paths()
        before = snapshot_tree(environment)
        self.assertIn('SDK environment is ready', self.run_command(command + ['--setup']).stdout)
        self.assertEqual(snapshot_tree(environment), before)

        def expect_read_only_failure(expected, *args):
            before = snapshot_tree(self.root)
            result = self.run_command(command + list(args or ('--list',)), code=1)
            self.assertIn(expected, result.stderr)
            self.assertIn('--setup', result.stderr)
            after = snapshot_tree(self.root)
            # A transient uv cache lock can update the cache root's mtime.
            cache_entry = Path(self.env['UV_CACHE_DIR']).relative_to(self.root)
            for snapshot in (before, after):
                if cache_entry in snapshot:
                    entry = snapshot[cache_entry]
                    snapshot[cache_entry] = entry[:3] + entry[4:]
            self.assertEqual(after, before)

        def corrupt_dependency(packages):
            module = packages / 'dotfiles_fixture_dep/__init__.py'
            # Install a new file so an uv wheel-cache hard link stays intact.
            module.unlink()
            module.write_text('raise ImportError("corrupt fixture dependency")\n')

        for damage, expected in (
            ('environment', 'PEP 723'),
            ('SDK', 'SDK import failed'),
            ('dependency', 'corrupt fixture dependency'),
            ('interpreter', 'PEP 723'),
        ):
            with self.subTest(damage=damage):
                interpreter, environment, packages = prepared_paths()
                if damage == 'environment':
                    shutil.rmtree(environment)
                    self.assertTrue(cache.is_dir())
                elif damage == 'SDK':
                    shutil.rmtree(packages / 'iterm2')
                elif damage == 'dependency':
                    corrupt_dependency(packages)
                else:
                    interpreter.unlink()
                    interpreter.symlink_to(self.work / 'missing-python')
                for opts in (['--list'], ['--profile', 'Default', '--dry-run'], ['--all']):
                    expect_read_only_failure(expected, *opts)
                ready = self.run_command(command + ['--setup'])
                self.assertIn('SDK environment is ready', ready.stdout)
                before = snapshot_tree(self.root)
                self.run_command(command + ['--list'])
                self.assertEqual(snapshot_tree(self.root), before)

        self.env['DOTFILES_ITERM_UV'] = str(self.mock_command('old-uv', '''
[[ $1 == --version ]] || exit 99
printf 'uv 0.13.0\\n'
'''))
        expect_read_only_failure('uv script environment lookup is unsupported')
        self.env['DOTFILES_ITERM_UV'] = uv
        # Another cache containing a valid environment for a different script
        # must not satisfy this script's lookup or cause a new environment.
        other_cache = self.xdg / 'other uv cache'
        self.env['UV_CACHE_DIR'] = str(other_cache)
        other_script = script.with_name('other_script.py')
        other_script.write_text(code)
        self.run_command(command[:-1] + [str(other_script), '--setup'])
        expect_read_only_failure('PEP 723')
        self.env['UV_CACHE_DIR'] = str(cache)

        script.write_text(code.replace('dependencies = ["iterm2"]',
                                       'dependencies = ["iterm2", "missing-fixture-package"]'))
        before = snapshot_tree(self.root)
        self.assertIn('requirements changed', self.run_command(command + ['--list'], code=1).stderr)
        self.assertEqual(snapshot_tree(self.root), before)
        self.assertIn('could not prepare the SDK', self.run_command(command + ['--setup'], code=1).stderr)
        shutil.rmtree(cache)
        self.assertIn('--setup', self.run_command(command + ['--list'], code=1).stderr)
        self.assertFalse(cache.exists())
        self.env['UV_CACHE_DIR'] = str(self.xdg / 'new empty cache')
        self.assertIn('--setup', self.run_command(command + ['--list'], code=1).stderr)
        self.assertFalse((self.xdg / 'new empty cache').exists())


class FakeColor:
    def from_dict(self, values):
        self.values = dict(values)


class ProfileConnection:
    def __init__(self):
        self.writes = []
        self.fail = self.ignore = self.rollback_fail = None

    async def async_connect(self, callback, *, retry):
        assert retry is False
        self.incoming = asyncio.Queue()
        self.requests = self.delivered = 0
        self.closed = False
        try:
            return await callback(self)
        finally:
            self.closed = True

    def run_until_complete(self, callback, *, retry):
        async def dispatching(connection):
            self.receiver = asyncio.create_task(self.receive())
            try:
                return await callback(connection)
            finally:
                self.receiver.cancel()

        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        return self.loop.run_until_complete(self.async_connect(dispatching, retry=retry))

    async def exchange(self, value):
        self.requests += 1
        response = asyncio.get_running_loop().create_future()
        self.incoming.put_nowait((response, value))
        return await response

    async def receive(self):
        while True:
            response, value = await self.incoming.get()
            if not response.done():
                response.set_result(value)
                self.delivered += 1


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
        return await connection.exchange(
            [profile for profile in connection.items if guids is None or profile.guid in guids]
        )

    @staticmethod
    async def async_get_default(connection):
        return await connection.exchange(connection.items[0])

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
            await self.connection.exchange(None)
        return set_color


class ItermProfiles(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.themes = self.xdg / 'data/dotfiles/themes'
        self.connection = ProfileConnection()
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
        mock_sdk = SimpleNamespace(Profile=FakeProfile, Color=FakeColor, Connection=lambda: self.connection)
        state = patch.dict(sys.modules, iterm2=mock_sdk)
        state.start()
        self.addCleanup(state.stop)

    @contextmanager
    def prepared_sdk(self):
        with patch.dict(os.environ, {**self.env, 'DOTFILES_ITERM_ENVIRONMENT': str(self.work)}, clear=True), \
                patch.object(profiles, 'sdk_environment', return_value=self.work), \
                patch.object(profiles, 'find_spec',
                             return_value=SimpleNamespace(origin=str(self.work / 'iterm2/__init__.py'))):
            yield

    def invoke(self, **options):
        args = dict(profile=[], guid=[], all=False, list=False, dry_run=False)
        args.update(options)
        with redirect_stdout(self.output), redirect_stderr(self.output):
            profiles.run_sdk(self.connection, lambda connection: profiles.process(
                connection, argparse.Namespace(**args), self.themes, 'curl'
            ))

    def invoke_cli(self, *args):
        handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGHUP, signal.SIGTERM)}
        try:
            with self.prepared_sdk(), patch.object(sys, 'platform', 'darwin'), \
                    patch.object(sys, 'argv', ['apply-iterm2-colors', *args]), \
                    patch.object(profiles.subprocess, 'run',
                                 return_value=SimpleNamespace(returncode=0)) as pgrep, \
                    redirect_stdout(self.output), redirect_stderr(self.output):
                result = profiles.main()
            pgrep.assert_called_once_with(ITERM_PGREP, stdin=subprocess.DEVNULL,
                                          stdout=subprocess.DEVNULL, timeout=5)
            return result
        finally:
            for sig, handler in handlers.items():
                signal.signal(sig, handler)

    def assert_connection_closed(self):
        self.assertTrue(self.connection.closed)
        self.assertTrue(self.connection.receiver.done())
        self.assertFalse(asyncio.all_tasks(self.connection.loop))
        self.assertTrue(self.connection.loop.is_closed())
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0, 0))

    def test_sdk_runner_delivers_profile_rpc_replies_and_closes(self):
        async def read(connection):
            return await asyncio.wait_for(FakeProfile.async_get(connection, None), timeout=0.02)

        with self.assertRaises(asyncio.TimeoutError):
            asyncio.run(self.connection.async_connect(read, retry=False))
        self.assertEqual((self.connection.requests, self.connection.delivered), (1, 0))
        self.assertEqual(self.connection.incoming.qsize(), 1)
        self.assertTrue(self.connection.closed)

        with self.acquire as download:
            self.assertEqual(self.invoke_cli('--list'), 0, self.output.getvalue())
        self.assertIn("'Default'", self.output.getvalue())
        self.assertEqual((self.connection.requests, self.connection.delivered), (2, 2))
        self.assertTrue(self.connection.incoming.empty())
        self.assert_connection_closed()
        download.assert_not_called()

    def test_connection_deadline_interrupts_async_and_sync_waits(self):
        async def stalled_connect(_callback, *, retry):
            self.assertFalse(retry)
            try:
                if synchronous:
                    time.sleep(2)
                await asyncio.Future()
            finally:
                closed.append(True)

        for synchronous in (False, True):
            with self.subTest(synchronous=synchronous), patch.object(profiles, 'SDK_TIMEOUT', 0.1), \
                    patch.object(self.connection, 'async_connect', side_effect=stalled_connect):
                closed = []
                start = time.monotonic()
                self.assertEqual(self.invoke_cli('--list'), 1)
                self.assertLess(time.monotonic() - start, 1.5)
                self.assertIn('iTerm2 connection or local process check timed out', self.output.getvalue())
                self.assertEqual(closed, [True])
                self.assertFalse(asyncio.all_tasks(self.connection.loop))
                self.assertTrue(self.connection.loop.is_closed())
                self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0, 0))

    def test_profile_timeout_and_default_profile_fallback(self):
        wait_for = asyncio.wait_for

        async def short_wait(operation, timeout):
            self.assertEqual(timeout, 8)
            return await wait_for(operation, 0.02)

        async def missing_reply(*_args):
            await asyncio.Future()

        with patch.object(asyncio, 'wait_for', side_effect=short_wait):
            with patch.object(FakeProfile, 'async_get_default', side_effect=missing_reply):
                self.assertEqual(self.invoke_cli('--list'), 0, self.output.getvalue())
                self.assertIn('The default profile could not be determined', self.output.getvalue())
                self.assertIn("'Default'", self.output.getvalue())
                self.assert_connection_closed()
            with patch.object(FakeProfile, 'async_get', side_effect=missing_reply):
                self.assertEqual(self.invoke_cli('--list'), 1)
                self.assertIn('iTerm2 profile API timed out', self.output.getvalue())
                self.assert_connection_closed()

    def test_deadline_and_signals_allow_recovery_on_open_connection(self):
        exchange = self.connection.exchange
        original = self.parent.data.copy()

        for sig, code in ((None, 1), (signal.SIGINT, 130), (signal.SIGHUP, 129), (signal.SIGTERM, 143)):
            async def interrupt_write(value):
                self.assertFalse(self.connection.closed)
                if value is None and len(self.connection.writes) == 1:
                    if sig is not None:
                        signal.raise_signal(sig)
                    await asyncio.Future()
                return await exchange(value)

            self.connection.writes.clear()
            self.output.seek(0)
            self.output.truncate()
            with self.subTest(sig=sig), self.acquire, \
                    patch.object(profiles, 'SDK_TIMEOUT', 0.2 if sig is None else 5), \
                    patch.object(self.connection, 'exchange', side_effect=interrupt_write):
                self.assertEqual(self.invoke_cli('--guid', self.parent.guid), code, self.output.getvalue())
                self.assertEqual(len(self.connection.writes), 2)
                self.assertEqual(self.parent.data, original)
                self.assertIn('Color recovery attempted for 1 fields; 0 could not be verified',
                              self.output.getvalue())
                if sig is None:
                    self.assertIn('iTerm2 connection or local process check timed out', self.output.getvalue())
                self.assert_connection_closed()

    def test_deadline_during_recovery_allows_remaining_restore_and_readback(self):
        exchange = self.connection.exchange
        original = self.parent.data.copy()
        self.connection.fail = ('guid-1', 'Ansi 10 Color')

        async def interrupt_restore(value):
            # Two setters succeeded and the third failed. Interrupt the
            # first restore while a second changed field still needs repair.
            if value is None and len(self.connection.writes) == 4:
                signal.raise_signal(signal.SIGALRM)
            return await exchange(value)

        with self.acquire, patch.object(self.connection, 'exchange', side_effect=interrupt_restore):
            self.assertEqual(self.invoke_cli('--guid', 'guid-1'), 1, self.output.getvalue())
        self.assertEqual(len(self.connection.writes), 5)
        self.assertEqual(self.parent.data, original)
        self.assertIn('Color recovery attempted for 3 fields; 0 could not be verified',
                      self.output.getvalue())
        self.assertIn('injected write failure', self.output.getvalue())
        self.assertIn('iTerm2 connection or local process check timed out', self.output.getvalue())
        self.assert_connection_closed()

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
        self.assertFalse(self.themes.exists())

    def test_light_dark_configuration_requires_boolean_or_exact_binary_integer(self):
        unverified = 'cannot verify light/dark configuration'
        split = 'separate light/dark colors'
        for value, reason in (
            (False, None), (True, split), (0, None), (1, split),
            (-1, unverified), (2, unverified), (0.0, unverified), (1.0, unverified),
            ('false', unverified), ('true', unverified), ('0', unverified), ('1', unverified),
            ('', unverified), (None, unverified), ([], unverified), ({}, unverified),
            (type('IntegerSubclass', (int,), {})(0), unverified),
        ):
            with self.subTest(value=value, value_type=type(value)):
                self.parent.data[profiles.SPLIT_COLORS] = value
                self.assertEqual(profiles.exclusion(self.parent), reason)
        self.assertEqual(profiles.exclusion(self.unknown), unverified)

    def test_cli_selects_integer_light_dark_profiles(self):
        split, first, second = self.connection.items = [
            FakeProfile(self.connection, f'fixture-{label}', f'Profile {label}',
                        **{profiles.SPLIT_COLORS: value})
            for label, value in (('A', 1), ('B', 0), ('C', 0))
        ]
        originals = [profile.all_properties for profile in self.connection.items]
        with self.acquire as fetch:
            self.assertEqual(self.invoke_cli('--list'), 0, self.output.getvalue())
            self.assertIn("'fixture-A' 'Profile A' (separate light/dark colors)", self.output.getvalue())
            for profile in (first, second):
                self.assertIn(f'{profile.guid!r} {profile.name!r} (ordinary saved profile)',
                              self.output.getvalue())
            for args, selected in (
                (['--all'], (first, second)),
                (['--profile', first.name], (first,)),
                (['--guid', first.guid], (first,)),
                (['--profile', first.name, '--profile', second.name], (first, second)),
            ):
                with self.subTest(args=args):
                    self.output = io.StringIO()
                    self.assertEqual(self.invoke_cli(*args, '--dry-run'), 0, self.output.getvalue())
                    self.assertEqual(
                        [line for line in self.output.getvalue().splitlines() if line.startswith('Would apply')],
                        [f'Would apply colors to {profile.name!r} ({profile.guid!r})' for profile in selected],
                    )
            self.output = io.StringIO()
            self.assertEqual(self.invoke_cli('--profile', split.name), 1)
            self.assertIn(f'{split.name!r} is excluded: separate light/dark colors', self.output.getvalue())
            fetch.assert_not_called()
            self.assertFalse(self.connection.writes)

            self.assertEqual(self.invoke_cli('--all'), 0, self.output.getvalue())
            fetch.assert_called_once()
        self.assertEqual({guid for guid, _ in self.connection.writes}, {first.guid, second.guid})
        self.assertEqual(split.all_properties, originals[0])
        for profile, original in zip((first, second), originals[1:]):
            self.assertEqual(profile.all_properties, {**original, **preset()})
            self.assertIs(type(profile.data[profiles.SPLIT_COLORS]), int)

    def test_cli_rechecks_light_dark_configuration_before_writing(self):
        self.parent.data[profiles.SPLIT_COLORS] = 0
        original = self.parent.all_properties
        get_profiles = FakeProfile.async_get
        for value in (1, '0'):
            with self.subTest(value=value), self.acquire as fetch:
                current = FakeProfile(self.connection, self.parent.guid, self.parent.name,
                                      **{profiles.SPLIT_COLORS: value})

                async def get(connection, guids):
                    if guids == [current.guid]:
                        return await connection.exchange([current])
                    return await get_profiles(connection, guids)

                self.output = io.StringIO()
                with patch.object(FakeProfile, 'async_get', side_effect=get) as query:
                    self.assertEqual(self.invoke_cli('--guid', self.parent.guid), 1)
                query.assert_awaited_with(self.connection, [self.parent.guid])
                fetch.assert_called_once()
                self.assertIn(f'profile {self.parent.guid!r} is no longer an eligible saved profile',
                              self.output.getvalue())
                self.assertFalse(self.connection.writes)
                self.assertEqual(self.parent.all_properties, original)

    def test_cli_excludes_read_only_managed_and_session_profiles_and_rejects_duplicate_guids(self):
        for properties in ({'Read Only': True}, {'Managed Profile': True}, {}):
            guid = 'excluded'
            excluded = FakeProfile(self.connection, guid, 'Excluded', **properties)
            if not properties:
                excluded.session_id = 'session'
            with self.subTest(properties=properties), self.acquire as fetch:
                self.connection.items.append(excluded)
                try:
                    self.assertEqual(self.invoke_cli('--guid', guid), 1)
                    self.assertEqual(self.invoke_cli('--all', '--dry-run'), 0)
                finally:
                    self.connection.items.pop()
                fetch.assert_not_called()
                self.assertNotIn("Would apply colors to 'Excluded'", self.output.getvalue())
        self.connection.items.append(FakeProfile(self.connection, self.parent.guid, 'Duplicate'))
        self.assertEqual(self.invoke_cli('--list'), 1)
        self.assertIn('ambiguous saved profile GUIDs', self.output.getvalue())
        self.assertFalse(self.connection.writes)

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

    def test_help_setup_and_nonlocal_sessions_do_not_check_processes(self):
        with patch.object(profiles.subprocess, 'run') as command, patch.object(profiles, 'sdk') as sdk, \
                patch.object(profiles.signal, 'signal'):
            with patch.object(sys, 'argv', ['apply-iterm2-colors', '--help']), redirect_stdout(self.output):
                with self.assertRaises(SystemExit) as error:
                    profiles.main()
                self.assertEqual(error.exception.code, 0)
            with patch.object(sys, 'argv', ['apply-iterm2-colors']), redirect_stdout(self.output):
                self.assertEqual(profiles.main(), 0)
                self.assertIn('usage:', self.output.getvalue())
            for args in (['--list', '--all'], ['--all', '--profile', 'Default'], ['--dry-run']):
                with self.subTest(args=args), patch.object(sys, 'argv', ['apply-iterm2-colors', *args]), \
                        redirect_stderr(self.output), self.assertRaises(SystemExit) as error:
                    profiles.main()
                self.assertEqual(error.exception.code, 2)
            for platform, overrides in (('darwin', {'SSH_TTY': '/dev/ttys001'}), ('linux', {})):
                with self.subTest(platform=platform), \
                        patch.object(sys, 'argv', ['apply-iterm2-colors', '--list']), \
                        patch.object(sys, 'platform', platform), \
                        patch.dict(os.environ, {**self.env, **overrides}, clear=True), \
                        redirect_stderr(io.StringIO()) as error:
                    self.assertEqual(profiles.main(), 1)
                    self.assertIn('requires a local macOS session', error.getvalue())
            sdk.assert_not_called()
            with patch.object(sys, 'argv', ['apply-iterm2-colors', '--setup']), \
                    patch.object(sys, 'platform', 'darwin'), self.prepared_sdk(), redirect_stdout(self.output):
                self.assertEqual(profiles.main(), 0)
                self.assertIn('SDK environment is ready', self.output.getvalue())
            command.assert_not_called()

    def test_process_check_failure_does_not_connect(self):
        sdk = sys.modules['iterm2']
        for outcome, expected in (
            (SimpleNamespace(returncode=1), 'a running local iTerm2 instance could not be verified'),
            (subprocess.TimeoutExpired(ITERM_PGREP, 5), 'iTerm2 connection or local process check timed out'),
        ):
            with self.subTest(expected=expected), patch.object(sdk, 'Connection', create=True) as connect, \
                    patch.object(sys, 'platform', 'darwin'), patch.object(profiles.signal, 'signal'), \
                    patch.object(sys, 'argv', ['apply-iterm2-colors', '--list']), self.prepared_sdk(), \
                    patch.object(profiles.subprocess, 'run', side_effect=[outcome]) as command, \
                    redirect_stderr(io.StringIO()) as error:
                self.assertEqual(profiles.main(), 1)
                self.assertIn(expected, error.getvalue())
                command.assert_called_once_with(ITERM_PGREP, stdin=subprocess.DEVNULL,
                                                stdout=subprocess.DEVNULL, timeout=5)
                connect.assert_not_called()

    def test_direct_profile_commands_require_prepared_environment_before_sdk_import(self):
        with patch.object(sys, 'platform', 'darwin'), patch.object(profiles, 'sdk') as sdk, \
                patch.object(profiles.subprocess, 'run') as command:
            for hint in ({}, {'DOTFILES_ITERM_ENVIRONMENT': str(self.root)}):
                for args in (['--list'], ['--profile', 'Default', '--dry-run'], ['--guid', 'guid-1']):
                    with self.subTest(args=args, hint=hint), patch.dict(os.environ, {**self.env, **hint}, clear=True), \
                            patch.object(sys, 'argv', ['iterm2_apply_colors.py', *args]), \
                            redirect_stderr(io.StringIO()) as error:
                        self.assertEqual(profiles.main(), 1)
                        self.assertIn('--setup', error.getvalue())
                        self.assertIn('Color Presets', error.getvalue())
            sdk.assert_not_called()
            command.assert_not_called()

    def test_sdk_permission_and_connection_errors_have_separate_diagnostics(self):
        denied = RuntimeError('fixture denied')
        denied.status_code = 401
        forbidden = RuntimeError('fixture forbidden')
        forbidden.response = SimpleNamespace(status_code=403)
        auth_denied = type('AuthenticationException', (RuntimeError,), {})('fixture auth denied')
        for fault, expected in (
            (denied, 'Python API permission was denied'),
            (forbidden, 'Python API permission was denied'),
            (auth_denied, 'Python API permission was denied'),
            (TimeoutError(), 'connection or local process check timed out'),
            (ConnectionRefusedError(), 'Could not connect to the local iTerm2 Python API'),
        ):
            with self.subTest(expected=expected), \
                    patch.object(self.connection, 'async_connect', side_effect=fault):
                self.output.seek(0)
                self.output.truncate()
                self.assertEqual(self.invoke_cli('--list'), 1)
                self.assertIn(expected, self.output.getvalue())
                self.assertNotIn('--setup', self.output.getvalue())
                self.assertTrue(self.connection.loop.is_closed())
        with patch.dict(sys.modules, iterm2=None), self.assertRaisesRegex(
            assets.Unsupported, 'SDK import failed.*--setup'
        ):
            profiles.sdk(self.work)

    def test_prepared_sdk_evidence_rejects_missing_or_replaced_base_python(self):
        environment = self.work / 'uv environment'
        environment.mkdir()
        (environment / 'pyvenv.cfg').write_text('include-system-site-packages = false\n')
        base = self.work / 'base-python'
        base.write_text('first installation')
        script = ROOT / 'zsh/runtime/commands/iterm2_apply_colors.py'
        with patch.object(sys, 'prefix', str(environment)), \
                patch.object(sys, '_base_executable', str(base)), patch.object(profiles, 'sdk'):
            profiles.sdk_environment(script, self.work, setup=True)
            self.assertEqual(profiles.sdk_environment(script, self.work), environment)
            base.unlink()
            with self.assertRaises(FileNotFoundError):
                profiles.sdk_environment(script, self.work)
            replacement = self.work / 'new-python'
            replacement.write_text('second installation')
            replacement.replace(base)
            with self.assertRaisesRegex(assets.Unsupported, 'requirements changed.*--setup'):
                profiles.sdk_environment(script, self.work)

    def test_cli_uses_xdg_for_apply_and_dry_run(self):
        preset_path = self.themes / assets.ITERM_PRESET_PATH

        def invoke(*arguments):
            with patch.dict(self.env, ZSHDATADIR=str(self.work)):
                self.assertEqual(self.invoke_cli(*arguments), 0, self.output.getvalue())

        with patch.object(assets, 'download', return_value=plistlib.dumps(preset())) as download:
            for arguments in (['--list'], ['--profile', 'Default', '--dry-run'],
                              ['--guid', 'guid-1', '--dry-run'], ['--all', '--dry-run']):
                invoke(*arguments)
            self.assertFalse(self.connection.writes)
            self.assertFalse(preset_path.exists())
            download.assert_not_called()
            invoke('--profile', 'Default')
            self.assertEqual({guid for guid, _ in self.connection.writes}, {'guid-1'})
            self.connection.writes.clear()
            invoke('--all')
            self.assertEqual({guid for guid, _ in self.connection.writes}, {'guid-2'})
            self.connection.writes.clear()
            invoke('--guid', 'guid-1', '--guid', 'guid-2')
            self.assertFalse(self.connection.writes)
            self.assertEqual(set(assets.iterm_colors(preset_path.read_bytes())), set(preset()))
            download.assert_called_once()
        self.assertEqual(list(self.work.iterdir()), [])
