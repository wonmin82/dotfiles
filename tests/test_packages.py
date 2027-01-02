"""Issue #81. Exercise only disposable package stores and manager doubles."""

import json
import os
import shlex
import shutil
import sys
import time

from support import ROOT, snapshot_tree
from test_zsh import ZshFixture


class Packages(ZshFixture):
    def setUp(self):
        super().setUp()
        for key in ('XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME'):
            self.env.pop(key)
        self.env.update(UV_TOOL_BIN_DIR=str(self.home / 'tool bin'),
                        UV_PYTHON='project', VIRTUAL_ENV=str(self.work), CONDA_PREFIX=str(self.work))
        self.package_lock = self.home / '.local/state/dotfiles/update-tools.lock'
        self.calls = self.home / 'calls'
        self.uv = self.home / '.local/bin/uv'
        self.bun = self.home / '.bun/bin/bun'
        self.uv_bin = self.home / 'tool bin'
        self.bun_bin = self.home / '.local/share/bun/bin'
        self.global_dir = self.home / '.local/share/bun/install/global'
        self.tools = self.home / '.local/share/uv/tools'
        self.account = self.mock_command('getent', f'''
[[ $* == "passwd $EUID" && -z ${{HOME-}} ]]
printf 'fixture:x:%s:1::%s:/bin/zsh\\n' "$EUID" {shlex.quote(str(self.home))}
''')
        self.redirect_fixture_paths('runtime/environment/trust.zsh', (('/usr/bin/getent', str(self.account)),))
        self.write_executable(self.uv.parent / 'python3', f'exec {shlex.quote(sys.executable)} "$@"')
        self.start = '''
source "$HOME/.zshenv"
path=("$HOME/.bun/bin" "$HOME/.local/bin" $path)
_SYSENV_OS=linux _SYSENV_DIST=''
source "$ZDOTDIR/runtime/commands/maintenance.zsh"
umask 027
'''

    @staticmethod
    def write_executable(path, code):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('#!/bin/bash\nset -eu\n' + code + '\n')
        path.chmod(0o755)

    def manager(self, path):
        self.write_executable(path, r'''
lock=$HOME/.local/state/dotfiles/update-tools.lock
printf '%s %s\n' "${0##*/}" "$*" >> "$HOME/calls"
[[ $PWD == / && -d $lock && $PATH == /usr/bin:/bin && $(umask) == 0027 ]]
[[ -z ${VIRTUAL_ENV+x}${UV_PYTHON+x}${CONDA_PREFIX+x} ]]
case "${0##*/}:${MODE-}" in
    uv:partial) exit 7 ;;
    bun:partial-bun) exit 9 ;;
    uv:break) echo script > "$UV_TOOL_BIN_DIR/alien" ;;
    uv:replace) target=${TEST_BUN:-$HOME/.bun/bin/bun}; mv "$target" "$HOME/old"; cp "$HOME/old" "$target" ;;
    uv:lock) mv "$lock" "$HOME/old-lock"; mkdir "$lock" ;;
    uv:residue) touch "$lock/residue" ;;
    uv:term) kill -TERM "$PPID"; sleep 0.05; [[ -d $lock ]] ;;
    bun:move|bun:remove)
        store=$HOME/.local/share/bun/install/global
        echo '{"name":"other"}' > "$store/node_modules/other/package.json"
        rm "$HOME/.local/share/bun/bin/ffs"
        if [[ $MODE == move ]]; then
            echo '{"dependencies":{"other":"1","new":"1"}}' > "$store/package.json"
            mkdir "$store/node_modules/new"
            cp "$store/node_modules/other/bin.js" "$store/node_modules/new/bin.js"
            echo '{"name":"new","bin":{"ffs":"bin.js"}}' > "$store/node_modules/new/package.json"
            ln -s "$store/node_modules/new/bin.js" "$HOME/.local/share/bun/bin/ffs"
        fi ;;
    uv:wait) while [[ ! -e $HOME/release ]]; do sleep 0.05; done ;;

esac
''')

    def uv_package(self):
        self.manager(self.uv)
        self.uv_bin.mkdir(exist_ok=True)
        self.receipt = self.tools / 'ffsubsync/uv-receipt.toml'
        entries = []
        for name in ('ffsubsync', 'ffs', 'subsync'):
            target = self.receipt.parent / 'bin' / name
            self.write_executable(target, 'exit 91')
            (self.uv_bin / name).symlink_to(target)
            entries.append(f'{{name="{name}", install-path="{self.uv_bin / name}", from="ffsubsync"}}')
        self.receipt.write_text('[tool]\nrequirements = [{name="ffsubsync"}]\nentrypoints = [' + ','.join(entries) + ']\n')

    def bun_package(self):
        self.manager(self.bun)
        self.bun_bin.mkdir(parents=True)
        target = self.global_dir / 'node_modules/other/bin.js'
        self.write_executable(target, 'exit 92')
        (target.parent / 'package.json').write_text(json.dumps({'name': 'other', 'version': '1.0.0', 'bin': {'ffs': 'bin.js'}}))
        (self.global_dir / 'package.json').write_text(json.dumps({'dependencies': {'other': '1'}}))
        (self.bun_bin / 'ffs').symlink_to(target)

    def invoke(self, script, code=0):
        flags = '-dfic' if 'TEST_MISE_ROOT' in self.env else '-dfc'
        return self.startup_shell(self.start + script, code=code, flags=flags)

    def check(self, mode, expected, calls, code, args=''):
        self.env['MODE'] = mode
        self.calls.unlink(missing_ok=True)
        result = self.invoke(f'''
before="$PWD|$PATH|$(umask)"
update-tools {args}
ret=$?
[[ "$PWD|$PATH|$(umask)" == "$before" && $UV_PYTHON == project ]] || exit 95
exit $ret
''', code)
        self.assertEqual(result.stdout.splitlines(), expected, result.stderr)
        lines = self.calls.read_text().splitlines() if self.calls.exists() else []
        commands = {'uv': 'uv tool upgrade --all --no-python-downloads',
                    'bun': 'bun update --global --no-env-file'}
        self.assertEqual(lines, [commands[name] for name in calls])
        self.assertEqual(self.package_lock.exists(), mode in ('lock', 'residue'))
        return result

    def test_usage_absence_and_empty(self):
        """Issue #81 / T09, T14–T15. No manager or lock for help and absence."""
        for command in ('show-package-status', 'update-tools'):
            self.invoke(command + ' --help')
            self.invoke(command + ' --latest', 2)
            self.invoke(command + ' uv bun', 2)
        self.check('', ['uv: SKIP', 'bun: SKIP'], [], 0)
        for name in ('uv', 'bun'):
            result = self.check('', [f'{name}: FAIL'], [], 1, name)
            self.assertIn('not installed', result.stderr)
        self.assertFalse(self.package_lock.parent.exists())
        self.manager(self.uv)
        self.check('', ['uv: EMPTY', 'bun: SKIP'], [], 0)
        self.assertFalse(self.tools.exists())
        self.manager(self.bun)
        self.global_dir.mkdir(parents=True)
        self.check('', ['bun: EMPTY'], [], 0, 'bun')
        self.assertEqual(list(self.global_dir.iterdir()), [])
        manifest = self.global_dir / 'package.json'
        for text, code in (('{}', 0), ('{"dependencies":{}}', 0), ('', 1), ('{"dependencies":false}', 1)):
            manifest.write_text(text)
            self.check('', ['bun: FAIL' if code else 'bun: EMPTY'], [], code, 'bun')
        self.bun_bin.mkdir()
        (self.bun_bin / 'orphan').symlink_to(self.global_dir / 'node_modules/gone')
        self.check('', ['bun: FAIL'], [], 1, 'bun')

    def test_update_interlocks_and_postchecks(self):
        """Issue #81 / T08, T14–T17. All nonempty outcomes in section 6."""
        self.uv_package()
        self.bun_package()
        self.env['BUN_INSTALL_BIN'] = 'relative'
        self.check('', ['uv: NOT RUN', 'bun: FAIL'], [], 1)
        self.check('', ['uv: OK'], ['uv'], 0, 'uv')
        del self.env['BUN_INSTALL_BIN']
        for mode, uv, bun, calls, code in (
                ('', 'OK', 'OK', ['uv', 'bun'], 0),
                ('partial', 'FAIL', 'NOT RUN', ['uv'], 7),
                ('partial-bun', 'OK', 'FAIL', ['uv', 'bun'], 9),
                ('term', 'FAIL', 'NOT RUN', ['uv'], 143),
                ('replace', 'OK', 'FAIL', ['uv'], 1),
                ('break', 'FAIL', 'NOT RUN', ['uv'], 1),
                ('residue', 'OK', 'NOT RUN', ['uv'], 1),
                ('lock', 'OK', 'NOT RUN', ['uv'], 1)):
            with self.subTest(mode=mode):
                if mode == 'residue':
                    for args, expected in (('uv', ['uv: OK']), ('', ['uv: OK', 'bun: NOT RUN'])):
                        self.check(mode, expected, ['uv'], 1, args)
                        (self.package_lock / 'residue').unlink()
                        self.package_lock.rmdir()
                    continue
                result = self.check(mode, [f'uv: {uv}', f'bun: {bun}'], calls, code)
                if mode == 'break':
                    self.assertIn('partially', result.stderr)
                    (self.uv_bin / 'alien').unlink()
        self.assertTrue((self.home / 'old-lock').exists())

    def test_uv_native_lock_and_changing_receipt(self):
        """Issue #81 / T12–T16. Separate uv's advisory file from trusted metadata."""
        self.uv_package()
        self.bun_package()
        advisory = self.tools / '.lock'
        advisory.touch()
        advisory.chmod(0o666)
        self.check('', ['uv: OK'], ['uv'], 0, 'uv')
        advisory.write_text('unexpected contents')
        self.check('', ['uv: FAIL'], [], 1, 'uv')
        advisory.unlink()
        advisory.symlink_to(self.receipt)
        self.check('', ['uv: FAIL'], [], 1, 'uv')
        advisory.unlink()
        self.env['UV_CONFIG_FILE'] = str(self.home / 'missing')
        self.check('', ['uv: FAIL', 'bun: NOT RUN'], [], 1)
        self.check('', ['bun: OK'], ['bun'], 0, 'bun')
        del self.env['UV_CONFIG_FILE']
        # Replace the file while the parser still has the old one open.
        self.write_executable(self.uv.parent / 'python3', f'''
if [[ $5 == receipt ]]; then
    receipt=$HOME/.local/share/uv/tools/ffsubsync/uv-receipt.toml
    cp "$receipt" "$HOME/new"
    mv "$HOME/new" "$receipt"
fi
exec {shlex.quote(sys.executable)} "$@"
''')
        status = self.invoke('show-package-status').stdout
        self.assertRegex(status, r'uv resolution=.*inventory=unknown')
        self.assertRegex(status, r'bun resolution=.*inventory=installed')
        self.check('', ['uv: FAIL', 'bun: NOT RUN'], [], 1)

    def test_command_removal_and_owner_change(self):
        """Issue #81 / T08. A valid new link can still displace a previous owner."""
        self.bun_package()
        self.check('move', ['bun: FAIL'], ['bun'], 1, 'bun')
        self.assertIn('new/ffs', self.invoke('show-package-status').stdout)
        shutil.rmtree(self.global_dir)
        (self.bun_bin / 'ffs').unlink()
        self.bun_bin.rmdir()
        self.bun_package()
        self.check('remove', ['bun: OK'], ['bun'], 0, 'bun')

    def test_shared_lock_and_custom_paths(self):
        """Issue #81 / T16–T17. All three forms contend across shell settings."""
        self.uv_package()
        self.bun_package()
        self.env['MODE'] = 'wait'
        proc = self.start_command([self.zsh, '-dfc', self.start + 'update-tools uv'])
        try:
            deadline = time.monotonic() + 5
            while proc.poll() is None and not self.calls.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(self.calls.exists())
            self.env.update(ZSHDATADIR=str(self.work), XDG_STATE_HOME=str(self.work))
            for args in ('', ' uv', ' bun'):
                self.invoke('update-tools' + args, 1)
                self.assertTrue(self.package_lock.is_dir())
            self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        finally:
            (self.home / 'release').touch()
            self.wait_command(proc, 10)
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(self.package_lock.exists())
        self.package_lock.parent.rename(self.home / 'renamed')
        self.package_lock.parent.symlink_to(self.home / 'renamed')
        self.invoke('update-tools', 1)
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)

    def test_project_paths_and_overrides(self):
        """Issue #81 / T17. Reject project, relative, linked and unexported targets."""
        self.uv_package()
        project = self.home / 'project'
        project.mkdir()
        (project / '.git').mkdir()
        for name in ('git', 'node', 'python3'):
            self.write_executable(project / 'bin' / name, 'echo unexpected >> "$HOME/calls"')
        (self.home / 'redirect').symlink_to(self.uv_bin)
        before = snapshot_tree(project)
        for directory in (project / 'bin', self.home / 'redirect', 'relative'):
            self.env['UV_TOOL_BIN_DIR'] = str(directory)
            self.check('', ['uv: FAIL'], [], 1, 'uv')
        del self.env['UV_TOOL_BIN_DIR']
        self.invoke('UV_TOOL_BIN_DIR="$HOME/tool bin"; update-tools uv', 1)
        self.assertFalse(self.calls.exists())
        self.env['UV_TOOL_BIN_DIR'] = str(self.uv_bin)
        self.invoke('cd "$HOME/project"; path=("$PWD/bin" $path); chpwd() { exit 92 }; update-tools uv')
        self.assertEqual(snapshot_tree(project), before)
        self.assertEqual(self.calls.read_text().splitlines(), ['uv tool upgrade --all --no-python-downloads'])

    def test_read_only_status_and_conflicts(self):
        """Issue #81 / T08, T12–T13. Count packages separately and preserve both providers."""
        self.uv_package()
        self.bun_package()
        self.env['UV_INDEX_URL'] = 'https://secret:token@example.invalid/'
        before = snapshot_tree(self.root)
        result = self.invoke('alias uv="echo secret"; show-package-status')
        self.assertEqual(before, snapshot_tree(self.root))
        for name in ('brew', 'mise', 'uv', 'bun', 'npm', 'pip'):
            self.assertIn(name + ' resolution=', result.stdout)
        for expected in ('packages=1 commands=3', 'ffsubsync/ffs', 'conflict=ffs', 'uv resolution=alias'):
            self.assertIn(expected, result.stdout, result.stderr)
        self.assertNotIn('secret', result.stdout + result.stderr)
        (self.uv_bin / 'mine').touch()
        self.check('', ['uv: FAIL'], [], 1, 'uv')
        (self.uv_bin / 'mine').unlink()
        self.receipt.write_text(self.receipt.read_text().replace(str(self.uv_bin), '/outside'))
        self.check('', ['uv: FAIL', 'bun: NOT RUN'], [], 1)
        (self.uv.parent / 'python3').unlink()
        self.check('', ['uv: FAIL'], [], 1, 'uv')
        self.assertIn('inventory=unknown', self.invoke('show-package-status').stdout)
        if shutil.which('jq'):
            self.write_executable(self.uv.parent / 'jq', f'exec {shlex.quote(shutil.which("jq"))} "$@"')
            self.check('', ['bun: OK'], ['bun'], 0, 'bun')

    def test_lazy_bun_and_dynamic_queries(self):
        """Issue #81 / T10–T11. Autosuggestion capture cannot consume the loader."""
        self.write_executable(self.bun, r'''
[[ $SHELL == zsh && $MISE_AUTO_INSTALL == false && $MISE_OFFLINE == true ]]
echo "$*" >> "$HOME/calls"
if [[ $* == "completions zsh" ]]; then
    printf '%s\n' '#compdef bun' '_bun() { bun getcompletes; }' 'compdef _bun bun'
fi
''')
        for shell in (None, '/bin/sh', '/bin/bash'):
            if shell is None:
                self.env.pop('SHELL', None)
            else:
                self.env['SHELL'] = shell
            self.calls.unlink(missing_ok=True)
            self.startup_shell(self.start + '''
typeset -A _comps
compdef() { _comps[$2]=$1 }
source "$ZDOTDIR/runtime/integrations/bun.zsh"
for capture in 1 0 1 0; do
    comppostfuncs=()
    (( ! capture )) || comppostfuncs=(_zsh_autosuggest_capture_postcompletion)
    [[ ${_comps[bun]-} == __dotfiles_bun_complete ]] || exit 81
    __dotfiles_bun_complete
done
print '# changed' >> "$HOME/.bun/bin/bun"
__dotfiles_bun_complete
(( ! $+_comps[bun] ))
''', flags='-dfic')
            self.assertEqual(self.calls.read_text().splitlines(),
                             ['completions zsh', 'getcompletes', 'getcompletes'])

    def test_pip_override_and_bun_path(self):
        """Issue #81 / T04, T07. Preserve explicit settings and user PATH removal."""
        pip = self.home / '.config/pip/pip.conf'
        script = '''
source "$ZDOTDIR/runtime/environment/variables.zsh"
print -r -- "${PIP_CONFIG_FILE-unset}"
dir=$HOME/.local/share/bun/bin
(( ${path[(Ie)$dir]} == $#path )) || exit 91
path=("${(@)path:#$dir}")
source "$HOME/.zshenv"
(( ! ${path[(Ie)$dir]} ))
'''
        self.assertEqual(self.invoke(script).stdout, 'unset\n')
        pip.parent.mkdir()
        pip.write_bytes((ROOT / 'common/.config/pip/pip.conf').read_bytes())
        self.assertEqual(self.invoke(script).stdout, f'{pip}\n')
        pip.chmod(0)
        self.assertEqual(self.invoke(script).stdout, 'unset\n')
        pip.chmod(0o600)
        self.env['XDG_CONFIG_HOME'] = str(self.home / 'custom')
        self.assertEqual(self.invoke(script).stdout, 'unset\n')
        for value in ('', '/dev/null', '/custom'):
            self.env['PIP_CONFIG_FILE'] = value
            self.assertEqual(self.invoke(script).stdout, value + '\n')

    def test_names_and_automatic_dispatch(self):
        """Issue #81 / T09, T11, T18. Never execute a global Bun lookalike."""
        for name in ('mise', 'brew', 'uv', 'uvx', 'bun', 'jq', 'python3'):
            self.write_executable(self.bun_bin / name, 'echo unexpected >> "$HOME/calls"')
        self.isolate_startup()
        result = self.startup_shell('''
source "$HOME/.zshenv"
path=("$HOME/.local/share/bun/bin" $path)
function update-tools() { print mine }
alias show-package-status="print user"
source "$ZDOTDIR/.zshrc" || exit 91
for hook in $precmd_functions; do "$hook"; done
update-packages || exit 92
update-tools
print -r -- "$aliases[show-package-status]"
''', flags='-dfic')
        self.assertEqual(result.stdout.splitlines()[-2:], ['mine', 'print user'])
        self.assertIn('Homebrew is unavailable', result.stderr)
        self.assertFalse(self.calls.exists())

    def test_completion_failures_preserve_user_definitions(self):
        """Issue #81 / T11. Failed generation cannot remove a user mapping."""
        for output in ('#compdef bunx\n_bun() { :; }', '#compdef bun\n_bun() {',
                       '#compdef bun\n_bun() { _bun "$@"; }',
                       '#compdef bun\n_bun() { __dotfiles_bun_complete "$@"; }',
                       '#compdef bun\n: # missing', '#compdef bun\n__dotfiles_bun_complete'):
            self.write_executable(self.bun, 'echo gen >> "$HOME/calls"\nprintf "%s\\n" ' + shlex.quote(output))
            self.calls.unlink(missing_ok=True)
            self.startup_shell(self.start + '''
typeset -A _comps
compdef() { _comps[$2]=$1 }
source "$ZDOTDIR/runtime/integrations/bun.zsh"
__dotfiles_bun_complete
(( ! $+_comps[bun] )) || exit 82
_comps[bun]=mine
__dotfiles_bun_complete
[[ $_comps[bun] == mine ]]
''', flags='-dfic')
            self.assertEqual(self.calls.read_text(), 'gen\n')

    def test_uv_receipt_requirements_and_cache(self):
        """PR82-R01/R07. Never let an invalid receipt reach a real upgrade."""
        self.uv_package()
        self.bun_package()
        interpreter = self.receipt.parent / 'bin/python'
        interpreter.symlink_to(sys.executable)
        original = self.receipt.read_text()
        for requirements in ('', 'requirements=[]', 'requirements="ffsubsync"',
                             'requirements=[{name="ffsubsync-extra"}]', 'requirements=[{}]',
                             'requirements=[{name="ffsubsync"}, {name=2}]'):
            with self.subTest(requirements=requirements):
                self.receipt.write_text(original.replace(original.splitlines()[1], requirements))
                before = snapshot_tree(self.tools), snapshot_tree(self.uv_bin)
                self.check('', ['uv: FAIL', 'bun: NOT RUN'], [], 1)
                self.check('', ['uv: FAIL'], [], 1, 'uv')
                report = self.invoke('show-package-status').stdout
                self.assertRegex(report, 'uv resolution=.*inventory=unknown')
                self.assertRegex(report, 'bun resolution=.*inventory=installed')
                self.assertEqual(before, (snapshot_tree(self.tools), snapshot_tree(self.uv_bin)))
        self.receipt.write_text(original.replace('name="ffsubsync"}]', 'name="FFSUBSYNC"}, {name="extra"}]'))
        self.check('', ['uv: OK'], ['uv'], 0, 'uv')
        config = self.home / '.config/uv/uv.toml'
        config.write_text('cache-dir = "~/my uv"\n')
        self.check('', ['uv: FAIL', 'bun: NOT RUN'], [], 1)
        self.assertFalse((self.home / 'my uv').exists())
        self.env['UV_CACHE_DIR'] = str(self.home / 'safe cache')
        self.check('', ['uv: OK', 'bun: OK'], ['uv', 'bun'], 0)

    def test_bun_cache_hardlinks(self):
        """PR82-R04. Require the corresponding cache file, not just two links."""
        self.bun_package()
        self.check('', ['bun: OK'], ['bun'], 0, 'bun')
        installed = self.global_dir / 'node_modules/other'
        cache = self.home / '.cache/bun/other@1.0.0'
        cache.mkdir(parents=True)
        for name in ('package.json', 'bin.js'):
            source, cached = installed / name, cache / name
            os.link(source, cached)
            self.assertTrue(source.samefile(cached))
            self.assertEqual(source.stat().st_nlink, 2)
        self.assertRegex(self.invoke('show-package-status').stdout, 'bun resolution=.*inventory=installed')
        self.check('', ['bun: OK'], ['bun'], 0, 'bun')
        cache.chmod(0o777)
        self.check('', ['bun: FAIL'], [], 1, 'bun')
        cache.chmod(0o755)
        (cache / 'bin.js').rename(self.home / 'unrelated')
        self.check('', ['bun: FAIL'], [], 1, 'bun')
        (self.home / 'unrelated').rename(cache / 'bin.js')
        cache = cache.rename(cache.parent / '@T@abc125@@@1')
        self.check('', ['bun: FAIL'], [], 1, 'bun')
        (self.global_dir / 'package.json').write_text(json.dumps({'dependencies': {'other': 'file:other.tgz'}}))
        self.check('', ['bun: OK'], ['bun'], 0, 'bun')
        for leaf in ('@T@sha512-' + 'a1' * 16 + '@@@1', '@T@abc125@@@1'):
            cache = cache.rename(cache.parent / leaf)
            for name in ('package.json', 'bin.js'):
                self.assertTrue((installed / name).samefile(cache / name))
                self.assertEqual((installed / name).stat().st_nlink, 2)
            self.assertRegex(self.invoke('show-package-status').stdout,
                             'bun resolution=.*inventory=installed packages=1 commands=1')
            self.check('', ['bun: OK'], ['bun'], 0, 'bun')
        for bad in ('@T@sha512-' + 'a' * 31 + '@@@1', '@T@sha512-' + 'g' * 32 + '@@@1', '@T@unknown'):
            cache = cache.rename(cache.parent / bad)
            result = self.check('', ['bun: FAIL'], [], 1, 'bun')
            self.assertIn('archive cache', result.stderr)
        cache = cache.rename(cache.parent / ('@T@sha512-' + 'a1' * 16 + '@@@1'))
        for name in ('package.json', 'bin.js'):
            cached = cache / name
            os.link(cached, self.home / 'third')
            self.check('', ['bun: FAIL'], [], 1, 'bun')
            (self.home / 'third').unlink()
            cached.rename(self.home / 'unrelated')
            shutil.copy2(installed / name, cached)
            self.assertFalse(cached.samefile(installed / name))
            self.check('', ['bun: FAIL'], [], 1, 'bun')
            (self.home / 'unrelated').replace(cached)
        os.link(self.global_dir / 'package.json', cache / 'manifest')
        self.check('', ['bun: FAIL'], [], 1, 'bun')

    def test_empty_shared_bin(self):
        """PR82-R11. Shared empty bins do not authorize overlapping writes."""
        self.manager(self.uv)
        self.manager(self.bun)
        self.uv_bin.mkdir()
        self.env['BUN_INSTALL_BIN'] = str(self.uv_bin)
        self.check('', ['uv: EMPTY', 'bun: EMPTY'], [], 0)
        self.assertFalse(self.tools.exists())
        self.assertFalse(self.global_dir.exists())
        self.uv_bin.chmod(0o777)
        self.check('', ['uv: FAIL', 'bun: FAIL'], [], 1)
        self.uv_bin.chmod(0o755)
        orphan = self.uv_bin / 'orphan'
        orphan.symlink_to(self.global_dir / 'node_modules/missing')
        self.check('', ['uv: EMPTY', 'bun: FAIL'], [], 1)
        orphan.unlink()
        self.uv_package()
        self.check('', ['uv: NOT RUN', 'bun: FAIL'], [], 1)

    def test_cli_resolution_and_mixed_bin_diagnostics(self):
        """PR82-R09. Report the actual active file for each competing command."""
        self.uv_package()
        self.bun_package()
        aliases = self.home / 'aliases'
        aliases.mkdir()
        (aliases / 'ffs').symlink_to(self.uv_bin / 'ffs')
        (aliases / 'subsync').symlink_to('gone')
        self.env.update(ALIASES=str(aliases), BUN_LINKS=str(self.bun_bin))
        before = snapshot_tree(self.root)
        for first, second, active in (('UV_TOOL_BIN_DIR', 'BUN_LINKS', '~/tool bin/ffs'),
                                      ('BUN_LINKS', 'UV_TOOL_BIN_DIR', '~/.local/share/bun/bin/ffs')):
            report = self.invoke(f'path=("${first}" "${second}" "$ALIASES" $path); show-package-status').stdout
            self.assertIn(f'ffs active={active}', report)
            self.assertIn('shadowed=', report)
            self.assertIn('dangling=~/aliases/subsync', report)
            self.assertIn('conflict=ffs', report)
        report = self.invoke('path=("$ALIASES" "$UV_TOOL_BIN_DIR" "${(@)path:#$BUN_LINKS}"); show-package-status').stdout
        self.assertIn('alias=~/tool bin/ffs', report)
        self.assertIn('off-PATH=~/.local/share/bun/bin/ffs', report)
        report = self.invoke('alias ffs="echo private"; show-package-status').stdout
        self.assertIn('ffs active=alias', report)
        self.assertNotIn('private', report)
        self.assertEqual(before, snapshot_tree(self.root))
        self.assertFalse(self.calls.exists())
        (self.uv_bin / 'mine').touch()
        before = snapshot_tree(self.root)
        report = self.invoke('show-package-status').stdout
        self.assertEqual(before, snapshot_tree(self.root))
        for output in (report, self.check('', ['uv: FAIL'], [], 1, 'uv').stderr):
            self.assertIn('~/tool bin/mine', output)
            self.assertIn('mixed bin', output)
        (self.uv_bin / 'mine').rename(self.uv_bin / 'token=private\n')
        self.assertNotIn('private', self.invoke('show-package-status').stdout)
        self.assertNotIn('private', self.check('', ['uv: FAIL'], [], 1, 'uv').stderr)

    def test_custom_bun_links_are_never_automatic_providers(self):
        """PR82-R02. Resolve custom Bun links without changing manual lookup."""
        custom = self.home / 'mybin'
        custom.mkdir()
        package = self.home / 'my-global/node_modules/dpm-demo'
        self.write_executable(package / 'cli.js', 'echo unsafe >> "$HOME/calls"')
        (package / 'package.json').write_text('{"name":"dpm-demo"}')
        (self.home / '.bunfig.toml').write_text('[install]\nglobalDir="~/my-global"\nglobalBinDir="~/mybin"\n')
        names = ('brew', 'mise', 'uv', 'uvx', 'bun', 'jq', 'python3')
        for name in names:
            (custom / name).symlink_to('../my-global/node_modules/dpm-demo/cli.js')
        (self.uv.parent / 'python3').unlink()
        self.isolate_startup()

        def verify():
            self.startup_shell('''
source "$HOME/.zshenv"
path=("$HOME/mybin" $path)
source "$ZDOTDIR/.zshrc" || exit 90
for hook in $precmd_functions; do "$hook"; done
update-packages || exit 91
for name in brew mise uv uvx bun jq python3; do
    [[ $commands[$name] == "$HOME/mybin/$name" ]] || exit 92
    ! __dotfiles_auto_tool "$name" || exit 93
done
''', flags='-dfic')
            self.assertFalse(self.calls.exists())

        verify()
        # bun link registers the package directory itself as a symlink.
        package.rename(self.home / 'example')
        package.symlink_to('../../example')
        verify()
        variant = self.home / 'my-global/Node_Modules/dpm-demo/cli.js'
        if self.case_alias(package.parent, 'PR82-R18 dispatch'):
            self.assertTrue(variant.samefile(package / 'cli.js'))
            for name in names:
                (custom / name).unlink()
                (custom / name).symlink_to('../my-global/Node_Modules/dpm-demo/cli.js')
            verify()
        else:
            self.write_executable(variant, 'exit 97')
            self.assertFalse(variant.samefile(package / 'cli.js'))
            (custom / 'control').symlink_to(variant)
            self.invoke('path=("$HOME/mybin"); __dotfiles_auto_tool control && [[ $REPLY == "$HOME/mybin/control" ]]')
            # Reproduce the same-identity case on a case-sensitive volume too.
            aliases = self.home / 'aliases'
            (aliases / 'modules').mkdir(parents=True)
            (aliases / 'modules/sample').symlink_to('../../example')
            for entry in ('node_modules', 'Node_Modules'):
                (aliases / entry).symlink_to('modules')
            self.assertTrue((aliases / 'node_modules').samefile(aliases / 'Node_Modules'))
            (custom / 'relay').symlink_to('../aliases/Node_Modules/sample/cli.js')
            self.invoke('path=("$HOME/mybin"); ! __dotfiles_auto_tool relay')
        spelling = 'Node_Modules' if variant.samefile(package / 'cli.js') else 'node_modules'
        (custom / 'hop').symlink_to(f'../my-global/{spelling}/dpm-demo/cli.js')
        (custom / 'parent').symlink_to(f'../my-global/{spelling}/dpm-demo')
        for name in names:
            (custom / name).unlink()
            (custom / name).symlink_to('hop')
        verify()
        for name in names:
            (custom / name).unlink()
            (custom / name).symlink_to('parent/cli.js')
        verify()
        for name in names:
            self.write_executable(self.home / 'wrappers' / name, 'exit 0')
        self.invoke('''
path=("$HOME/mybin" "$HOME/wrappers" $path)
for name in brew mise uv uvx bun jq python3; do
    __dotfiles_auto_tool "$name" && [[ $REPLY == "$HOME/wrappers/$name" ]] || exit 94
done
''')
        self.assertFalse(self.calls.exists())
        self.invoke("""
path=("$HOME/mybin" "$HOME/wrappers")
source "$ZDOTDIR/runtime/terminal/colors.zsh"
unfunction __dotfiles_bun_package
! __dotfiles_auto_tool uv && ! __dotfiles_theme_tool python3
""")
        self.assertFalse(self.calls.exists())

    def mise_install(self, name):
        root = self.home / '.local/share/mise/installs' / name / '1.0'
        (root / 'bin').mkdir(parents=True)
        metadata = {name: [dict(version='1.0', install_path=str(root), active=True,
                                installed=True, requested_version='1.0')]}
        self.write_executable(self.home / 'test-mise/mise',
                              'echo ' + shlex.quote(json.dumps(metadata)))
        self.env['TEST_MISE_ROOT'] = str(root)
        self.start += r'''
source "$ZDOTDIR/runtime/integrations/mise.zsh"
path=("$TEST_MISE_ROOT/bin" "$HOME/.cargo/bin" $path)
[[ -z ${WITH_SHIMS-} ]] || path+=("$HOME/.local/share/mise/shims")
_dotfiles_mise[exe]=$HOME/test-mise/mise
__dotfiles_mise_discover || exit 75
__dotfiles_mise_identity "$_dotfiles_mise[exe]" || exit 76
id=$REPLY
__dotfiles_mise_signature base
_dotfiles_mise[good]=$REPLY$'\0'$id
chpwd() { exit 96 }
'''
        return root

    def test_mise_bun_after_uv(self):
        '''PR82-R05. Keep the live discovery signature even with shims on PATH.'''
        self.uv_package()
        self.bun_package()
        target = self.mise_install('bun') / 'bin/bun'
        self.bun.rename(target)
        self.env['TEST_BUN'] = str(target)
        self.check('', ['uv: OK', 'bun: OK'], ['uv', 'bun'], 0)
        self.env['WITH_SHIMS'] = 'yes'
        self.check('', ['uv: OK', 'bun: OK'], ['uv', 'bun'], 0)
        self.check('replace', ['uv: OK', 'bun: FAIL'], ['uv'], 1)
        self.check('lock', ['uv: OK', 'bun: NOT RUN'], ['uv'], 1)

    def test_xdg_uv_generated_destination(self):
        '''PR82-R06. Only uv's verified data sibling spelling is equivalent.'''
        self.uv_package()
        self.uv.rename(self.mise_install('uv') / 'bin/uv')
        parser = self.home / '.cargo/bin/python3'
        parser.parent.mkdir(parents=True, exist_ok=True)
        (self.uv.parent / 'python3').rename(parser)
        self.env.pop('UV_TOOL_BIN_DIR')
        self.env.pop('XDG_BIN_HOME', None)
        data = self.home / '.local/share'
        self.env['XDG_DATA_HOME'] = str(data)
        for link in self.uv_bin.iterdir():
            link.rename(self.uv.parent / link.name)
        receipt = self.receipt.read_text().replace(str(self.uv_bin), f'{data}/../bin')
        self.receipt.write_text(receipt)
        self.check('', ['uv: OK'], ['uv'], 0, 'uv')
        self.receipt.write_text(receipt.replace('share/../bin', 'share/uv/../../bin'))
        self.check('', ['uv: FAIL'], [], 1, 'uv')
        self.receipt.write_text(receipt)
        (self.uv.parent / 'mine').touch()
        self.check('', ['uv: FAIL'], [], 1, 'uv')

    def test_mise_node_npm_link(self):
        '''PR82-R13. The Node version is not the npm version.'''
        root = self.mise_install('node')
        self.write_executable(root / 'bin/node', 'exit 94')
        cli = 'lib/node_modules/npm/bin/npm-cli.js'
        self.write_executable(root / cli, 'echo npm >> "$HOME/calls"')
        npm = root / 'bin/npm'
        npm.symlink_to('../' + cli)
        self.assertRegex(self.invoke('show-package-status').stdout,
                         'npm resolution=.*provider=mise version=unknown')
        self.assertNotRegex(self.invoke('path+=("$HOME"); show-package-status').stdout,
                            'npm resolution=.*provider=mise')
        npm.unlink()
        npm.symlink_to(root.parent / '2.0' / cli)
        self.assertNotRegex(self.invoke('show-package-status').stdout, 'npm resolution=.*provider=mise')
        self.write_executable(npm.readlink(), 'echo npm >> "$HOME/calls"')
        self.assertNotRegex(self.invoke('show-package-status').stdout, 'npm resolution=.*provider=mise')
        self.assertFalse(self.calls.exists())

    def test_requirement_syntax(self):
        """PR82-R01. Check syntax for all requirements without evaluating markers."""
        self.uv_package()
        self.bun_package()
        (self.receipt.parent / 'bin/python').symlink_to(sys.executable)
        source = self.receipt.read_text()
        good = """{name="FFSUBSYNC", extras=["localtest"], specifier="==1.0", marker="python_full_version >= '3'"}"""
        extra = """{name="extra_tool", specifier=">=1.0,<2", marker="python_full_version < '2'"}"""
        valid = source.replace('{name="ffsubsync"}', good + ', ' + extra)
        self.receipt.write_text(valid)
        self.check('', ['uv: OK'], ['uv'], 0, 'uv')
        for old, bad in (('==1.0', 'unparseable'), ("python_full_version >= '3'", 'not a marker'),
                         ('>=1.0,<2', '==broken'), ("python_full_version < '2'", 'not a marker')):
            with self.subTest(old=old):
                self.receipt.write_text(valid.replace(old, bad))
                before = snapshot_tree(self.tools), snapshot_tree(self.uv_bin)
                self.check('', ['uv: FAIL', 'bun: NOT RUN'], [], 1)
                self.check('', ['uv: FAIL'], [], 1, 'uv')
                report = self.invoke('show-package-status').stdout
                self.assertRegex(report, 'uv resolution=.*inventory=unknown')
                self.assertRegex(report, 'bun resolution=.*inventory=installed')
                self.assertEqual(before, (snapshot_tree(self.tools), snapshot_tree(self.uv_bin)))

    def test_uv_temporary_cache(self):
        """PR82-R14. A fixed cache override cannot make no-cache safe."""
        self.uv_package()
        self.bun_package()
        config = self.home / '.config/uv/uv.toml'
        for override in (False, True):
            if override:
                self.env['UV_CACHE_DIR'] = str(self.home / 'fixed')
            for value in ('', 'false', 'true', '"true"', '1'):
                with self.subTest(value=value, override=override):
                    config.write_text('no-cache = ' + value if value else '')
                    report = self.invoke('show-package-status').stdout
                    if value in ('', 'false'):
                        expected = '~/fixed' if override else '~/.cache/uv'
                        self.assertIn('cache=' + expected, report)
                        self.check('', ['uv: OK'], ['uv'], 0, 'uv')
                    else:
                        self.assertRegex(report, 'uv resolution=.*cache=unknown')
                        self.check('', ['uv: FAIL', 'bun: NOT RUN'], [], 1)
                        self.check('', ['uv: FAIL'], [], 1, 'uv')
            self.check('', ['bun: OK'], ['bun'], 0, 'bun')

    def test_bun_dependency_identity(self):
        """PR82-R15. Verify the declared package before claiming its links."""
        self.uv_package()
        self.bun_package()
        manifest = self.global_dir / 'package.json'
        installed = self.global_dir / 'node_modules/other'
        meta = installed / 'package.json'
        cache = self.home / '.cache/bun'
        for parser in ('python3', 'jq'):
            if parser == 'jq':
                if not shutil.which('jq'):
                    continue
                (self.uv.parent / 'python3').unlink()
                self.write_executable(self.uv.parent / 'jq', f'exec {shlex.quote(shutil.which("jq"))} "$@"')
            for linked in (False, True):
                for request, package, ok in (
                        ('1', 'other', True), ('1', 'unrelated', False), ('1', None, False),
                        ('npm:actual@^1', 'actual', True), ('npm:@team/real@1.0.0', '@team/real', True),
                        ('npm:actual@1', 'other', False), ('npm:actual@', 'actual', False),
                        ('npm:actual@^1..', 'actual', False), ('npm:actual@~1+', 'actual', False),
                        ('npm:https://secret.invalid', 'other', False)):
                    with self.subTest(parser=parser, linked=linked, package=package, ok=ok):
                        manifest.write_text(json.dumps({'dependencies': {'other': request}}))
                        data = {'version': '1.0.0', 'bin': {'ffs': 'bin.js'}}
                        if package:
                            data['name'] = package
                        meta.write_text(json.dumps(data))
                        dest = cache / ((package or 'other') + '@1.0.0')
                        if linked:
                            dest.mkdir(parents=True, exist_ok=True)
                            for name in ('package.json', 'bin.js'):
                                os.link(installed / name, dest / name)
                        try:
                            before = snapshot_tree(self.global_dir), snapshot_tree(self.bun_bin)
                            report = self.invoke('show-package-status').stdout
                            self.assertNotIn('secret', report)
                            if ok:
                                self.assertIn('other/ffs', report)
                                self.check('', ['bun: OK'], ['bun'], 0, 'bun')
                            else:
                                self.assertNotIn('other/ffs', report)
                                result = self.check('', ['bun: FAIL'], [], 1, 'bun')
                                self.assertNotIn('secret', result.stderr)
                                if parser == 'python3':
                                    self.check('', ['uv: NOT RUN', 'bun: FAIL'], [], 1)
                            self.assertEqual(before, (snapshot_tree(self.global_dir), snapshot_tree(self.bun_bin)))
                        finally:
                            if linked:
                                for name in ('package.json', 'bin.js'):
                                    (dest / name).unlink()

    def test_registered_links_and_equivalent_bins(self):
        """PR82-R09. Distinguish directory aliases from independent command links."""
        self.uv_package()
        self.bun_package()
        (self.home / 'same').symlink_to(self.uv_bin)
        (self.home / 'different').mkdir()
        (self.home / 'different/ffs').symlink_to(self.uv_bin / 'ffs')
        before = snapshot_tree(self.root)
        for entry in ('$UV_TOOL_BIN_DIR/', '$HOME/same', '$HOME/different'):
            with self.subTest(entry=entry):
                report = self.invoke(f'path=("{entry}" $path); show-package-status').stdout
                self.assertIn('ffsubsync/ffs active=', report)
                self.assertEqual('off-PATH=~/tool bin/ffs' in report, entry == '$HOME/different')
        self.assertEqual(before, snapshot_tree(self.root))
        self.assertFalse(self.calls.exists())
        for manager, folder in (('uv', self.uv_bin), ('bun', self.bun_bin)):
            with self.subTest(manager=manager):
                target = (folder / 'ffs').resolve()
                target.rename(self.home / 'detached')
                try:
                    before = snapshot_tree(self.root)
                    report = self.invoke('show-package-status').stdout
                    self.assertEqual(before, snapshot_tree(self.root))
                    self.assertIn('ffsubsync/subsync', report)
                    result = self.check('', [manager + ': FAIL'], [], 1, manager)
                    for output in (report, result.stderr):
                        self.assertIn(f'dangling=~/{folder.relative_to(self.home)}/ffs', output)
                finally:
                    (self.home / 'detached').rename(target)

        for name in ('ffs', 'subsync'):
            (self.uv_bin / name).resolve().unlink()
        report = self.invoke('show-package-status').stdout
        for name in ('ffs', 'subsync'):
            self.assertIn('dangling=~/tool bin/' + name, report)

    def test_npm_userconfig_selection(self):
        """PR82-R17. Never query npm or display user configuration contents."""
        self.write_executable(self.uv.parent / 'npm', 'echo npm >> "$HOME/calls"')
        (self.home / 'lower').write_text('secret')
        for lower, upper, expected in (
                (None, None, '~/.npmrc (missing)'), ('lower', None, '~/lower (present)'),
                (None, 'upper', '~/upper (missing)'), ('lower', 'lower', '~/lower (present)'),
                ('lower', 'upper', 'unknown (unknown)')):
            for key, value in (('npm_config_userconfig', lower), ('NPM_CONFIG_USERCONFIG', upper)):
                self.env.pop(key, None)
                if value:
                    self.env[key] = str(self.home / value)
            before = snapshot_tree(self.root)
            report = self.invoke('show-package-status').stdout
            row = next(row for row in report.splitlines() if row.startswith('npm '))
            self.assertIn('settings=' + expected, row)
            self.assertNotIn('secret', report)
            self.assertEqual(before, snapshot_tree(self.root))
            self.assertFalse(self.calls.exists())

    def test_destination_identity(self):
        """PR82-R19. Protect manager roots, children and parents without creating them."""
        self.uv_package()
        self.bun_package()
        shared = self.case_alias(self.uv_bin, 'PR82-R19 destinations')
        for root in (self.uv_bin, self.tools, self.bun_bin, self.global_dir):
            own = root in (self.uv_bin, self.tools)
            expected = ['uv: FAIL', 'bun: NOT RUN'] if own else ['uv: NOT RUN', 'bun: FAIL']
            variant = root.with_name(root.name.upper())
            if not shared:
                variant.mkdir()
            self.assertEqual(variant.samefile(root), shared)
            for location in (root, variant, variant / 'not created' / 'child'):
                with self.subTest(root=root.name, target=location.name):
                    self.env['UV_CACHE_DIR'] = str(location)
                    if shared or location == root:
                        self.check('', expected, [], 1)
                    else:
                        self.check('', ['uv: OK', 'bun: OK'], ['uv', 'bun'], 0)
                    if location == root:
                        self.check('', ['uv: FAIL'] if own else ['uv: OK'],
                                   [] if own else ['uv'], int(own), 'uv')
                    self.assertFalse((variant / 'not created').exists())
        if shared:
            self.env['UV_CACHE_DIR'] = str(self.tools.parent.with_name('UV') / 'tools' / 'child')
            self.check('', ['uv: FAIL', 'bun: NOT RUN'], [], 1)
            (self.home / 'Work').mkdir()
            self.env['UV_CACHE_DIR'] = str(self.home / 'work/project cache')
            self.invoke('cd "$HOME/Work" && update-tools uv', 1)
            self.assertFalse(self.calls.exists())
        for parent, expected in ((self.tools.parent, ['uv: FAIL', 'bun: NOT RUN']),
                                 (self.global_dir.parent, ['uv: NOT RUN', 'bun: FAIL'])):
            self.env['UV_CACHE_DIR'] = str(parent)
            self.check('', expected, [], 1)
        self.env['UV_CACHE_DIR'] = str(self.tools.with_name('tools sibling'))
        self.check('', ['uv: OK', 'bun: OK'], ['uv', 'bun'], 0)
        for manager, key, other in (('uv', 'UV_CACHE_DIR', self.tools), ('bun', 'BUN_INSTALL_CACHE_DIR', self.bun_bin)):
            self.env[key] = str(other / 'missing')
            self.check('', [manager + ': FAIL'], [], 1, manager)
            self.assertFalse((other / 'missing').exists())
        self.env.pop('BUN_INSTALL_CACHE_DIR')
        parent = self.home / 'shared parent'
        parent.mkdir()
        self.env['UV_CACHE_DIR'] = str(parent / 'future')
        other = parent.with_name('SHARED PARENT') if shared else parent
        self.env['BUN_INSTALL_CACHE_DIR'] = str(other / 'future' / 'child')
        self.check('', ['uv: NOT RUN', 'bun: FAIL'], [], 1)
        self.assertFalse((parent / 'future').exists())

    def test_optional_uv_receipt_fields(self):
        """PR82-R20. Match an offline wheel receipt with unrelated constraints."""
        self.uv_package()
        self.bun_package()
        (self.receipt.parent / 'bin/python').symlink_to(sys.executable)
        original = self.receipt.read_text()
        for extra in ('', 'python = "/usr/bin/python3"', 'python = "cpython@3.13"', '''constraints = [{name="lib-example", specifier="==1.0"}]
overrides = [{name="new-example", marker="python_full_version < '2'", specifier="==2.0"}]
python = "3.13"'''):
            self.receipt.write_text(original + extra)
            self.check('', ['uv: OK'], ['uv'], 0, 'uv')
        for extra in ('constraints = [{name="other", specifier="broken"}]',
                      'overrides = [{name="other", marker="not a marker"}]',
                      'python = []', 'python = ""', 'python = "not a selector"',
                      'python = "3.999.999"', 'python = "/project/../python3"',
                      'constraints = {}', 'overrides = ["other"]', 'constraints = [{}]',
                      'overrides = [{name="other", extras=false}]'):
            with self.subTest(extra=extra):
                self.receipt.write_text(original + extra)
                before = snapshot_tree(self.tools), snapshot_tree(self.uv_bin)
                report = self.invoke('show-package-status').stdout
                self.assertRegex(report, 'uv resolution=.*inventory=unknown')
                self.assertRegex(report, 'bun resolution=.*inventory=installed')
                self.check('', ['uv: FAIL'], [], 1, 'uv')
                self.check('', ['uv: FAIL', 'bun: NOT RUN'], [], 1)
                self.assertEqual(before, (snapshot_tree(self.tools), snapshot_tree(self.uv_bin)))

    def test_shared_bun_runtime_prefix(self):
        """PR82-R21. A shared runtime prefix is independent of the global package bin."""
        self.uv_package()
        self.bun_package()
        shutil.copyfile(ROOT / 'common/.bunfig.toml', self.home / '.bunfig.toml')
        self.write_executable(self.uv.parent / 'mise', 'echo mise >> "$HOME/calls"')
        for prefix in (None, self.home / '.local'):
            if prefix:
                self.env['BUN_INSTALL'] = str(prefix)
            self.calls.unlink(missing_ok=True)
            self.invoke('''
for tool in uv mise python3; do
    __dotfiles_auto_tool "$tool" && [[ $REPLY == "$HOME/.local/bin/$tool" ]] || exit 97
done
''')
            before = snapshot_tree(self.root)
            report = self.invoke('show-package-status').stdout
            self.assertRegex(report, 'mise resolution=.*provider=standalone')
            self.assertRegex(report, 'uv resolution=.*inventory=installed')
            self.assertEqual(snapshot_tree(self.root), before)
            self.check('', ['uv: OK'], ['uv'], 0, 'uv')
        self.bun_bin.joinpath('middle').symlink_to(self.uv)
        (self.home / 'relay').symlink_to(self.bun_bin / 'middle')
        self.invoke('path=("$HOME"); ! __dotfiles_auto_tool relay')
        self.env['BUN_INSTALL_BIN'] = str(self.uv.parent)
        self.invoke('path=("$HOME/.local/bin"); ! __dotfiles_auto_tool python3')
        self.check('', ['bun: FAIL'], [], 1, 'bun')
        self.env.pop('BUN_INSTALL_BIN')
        self.write_executable(self.bun_bin / 'uv', 'echo bad >> "$HOME/calls"')
        self.invoke('path=("$HOME/.local/share/bun/bin" $path); __dotfiles_auto_tool uv && [[ $REPLY == "$HOME/.local/bin/uv" ]]')
        self.check('', ['bun: FAIL'], [], 1, 'bun')

    def test_bun_json_consistency(self):
        """PR82-R22. Feed each isolated parser identical bytes, including duplicate keys."""
        self.uv_package()
        self.bun_package()
        manifest = self.global_dir / 'package.json'
        meta = self.global_dir / 'node_modules/other/package.json'
        valid = '{"dependencies":{"other":"1"}}'
        package = '{"name":"other","version":"1.0.0","bin":{"ffs":"bin.js"}}'
        cases = [(valid, package, True),
                 (valid, '{"bin":{"ffs":"bin.js"},"version":"1.0.0","name":"other"}', True),
                 (valid, package[:-1], False),
                 ('{"a":{"x":1},"b":{"x":2},' + valid[1:], package, True),
                 (valid, '{"name":"wrong",' + package[1:], False),
                 (valid, '{"bin":{"bad":"wrong"},' + package[1:], False),
                 (valid, package.replace('"ffs":', r'"f\u0066s":"wrong","ffs":'), False),
                 ('{"dependencies":{"other":"npm:unrelated@1","other":"1"}}', package, False),
                 ('{"nested":[{"x":1,"x":2}],' + valid[1:], package, False),
                 (valid.replace('"1"', r'"1\u0085"'), package, False),
                 (valid.replace('"1"', r'"1\u200b"'), package, False),
                 (valid + ' {}', package, False)]
        for key in ('devDependencies', 'optionalDependencies', 'peerDependencies'):
            for value in ('{}', 'null', 'false', '[]', '"secret"', '{"secret":"1"}'):
                cases.append(('{"' + key + '":' + value + ',' + valid[1:], package, value == '{}'))
        trace = self.fixtures / 'parser'
        python = self.uv.parent / 'python3'
        for parser, binary in (('python3', sys.executable), ('jq', shutil.which('jq'))):
            if not binary:
                print('PR82-R22: jq unavailable', flush=True)
                continue
            python.unlink(missing_ok=True)
            self.write_executable(self.uv.parent / parser,
                                  f'echo {parser} >> {shlex.quote(str(trace))}\nexec {shlex.quote(binary)} "$@"')
            for index, (data, installed, valid_pair) in enumerate(cases):
                with self.subTest(parser=parser, case=index):
                    manifest.write_bytes(data.encode())
                    meta.write_bytes(installed.encode())
                    self.calls.unlink(missing_ok=True)
                    trace.unlink(missing_ok=True)
                    before = snapshot_tree(self.home)
                    report = self.invoke('show-package-status').stdout
                    self.assertEqual(snapshot_tree(self.home), before)
                    self.assertEqual(set(trace.read_text().splitlines()), {parser})
                    self.assertNotIn('secret', report)
                    if valid_pair:
                        self.assertRegex(report, 'bun resolution=.*inventory=installed packages=1 commands=1')
                        self.check('', ['bun: OK'], ['bun'], 0, 'bun')
                    else:
                        self.assertRegex(report, 'bun resolution=.*inventory=unknown')
                        result = self.check('', ['bun: FAIL'], [], 1, 'bun')
                        self.assertNotIn('secret', result.stderr)
                        if parser == 'python3':
                            self.assertRegex(report, 'uv resolution=.*inventory=installed')
                            self.check('', ['uv: NOT RUN', 'bun: FAIL'], [], 1)
                    self.assertEqual(manifest.read_bytes(), data.encode())
                    self.assertEqual(meta.read_bytes(), installed.encode())
                    self.assertTrue((self.bun_bin / 'ffs').samefile(meta.parent / 'bin.js'))
            print(f'PR82-R22: exercised {parser} with {len(cases)} records', flush=True)
