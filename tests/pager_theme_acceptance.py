"""Verify real delta/bat behavior and optionally time the same in-scope entry points."""

import argparse
from collections import Counter
import errno
import json
import os
from pathlib import Path
import platform
import pty
import re
import select
import shlex
import shutil
import statistics
import subprocess
import sys
import time
import textwrap

from support import IsolatedTest, ROOT, snapshot_tree

sys.path.insert(0, str(ROOT / 'zsh/runtime/commands'))
import theme_assets as assets


ANSI = re.compile(rb'\x1b\[(?:[0-9;]*m|0K)')
STYLES = '''blame-palette = #101020 #203040 #304050
commit-decoration-style = #334455 bold box ul
dark = true
file-decoration-style = #334455
file-style = #abc123
hunk-header-decoration-style = #456789 box ul
hunk-header-file-style = bold
hunk-header-line-number-style = bold #123456
hunk-header-style = file line-number syntax
line-numbers-left-style = #334455
line-numbers-minus-style = bold #654321
line-numbers-plus-style = bold #123456
line-numbers-right-style = #456789
line-numbers-zero-style = #567890
map-styles = bold purple => syntax #987654, bold blue => syntax #345678
minus-emph-style = bold syntax #543210
minus-style = syntax #654321
plus-emph-style = bold syntax #234567
plus-style = syntax #123456
syntax-theme = Catppuccin Mocha'''
FEATURE = ('[delta "catppuccin-mocha"]\n' + ''.join(f'\t{key} = "{value}"\n'
           for key, value in (line.split(' = ', 1) for line in STYLES.splitlines()))).encode('ascii')
SAMPLES = 15


def tty_run(argv, cwd, env):
    master, slave = pty.openpty()
    try:
        with subprocess.Popen(argv, cwd=cwd, env=env, stdout=slave, stdin=subprocess.DEVNULL,
                              stderr=subprocess.PIPE) as process:
            os.close(slave)
            slave = None
            result = bytearray()
            end = time.monotonic() + 8
            try:
                while time.monotonic() < end:
                    if not select.select([master], [], [], max(0, end - time.monotonic()))[0]:
                        break
                    try:
                        data = os.read(master, 4096)
                    except OSError as error:
                        if error.errno != errno.EIO:
                            raise
                        break
                    if not data:
                        break
                    result.extend(data)
                    if len(result) > 262144:
                        raise AssertionError('unexpected pager output size')
                _, diagnostics = process.communicate(timeout=max(0.1, end - time.monotonic()))
                assert process.returncode == 0 and not diagnostics, (argv, diagnostics)
                return bytes(result)
            finally:
                if process.poll() is None:
                    process.kill()
    finally:
        if slave is not None:
            os.close(slave)
        os.close(master)


def verify_pagers(helper, repo, env, trace, feature):
    options = assets.delta_arguments(feature)
    launcher = helper.read_bytes()
    assert launcher.count(b'\nexec "$@"\n') == 1
    # Log only the final call in the disposable launcher. Keep the native
    # executable on PATH so the planner still verifies that same binary.
    helper.write_bytes(launcher.replace(b'\nexec "$@"\n',
                       b'\nprintf "%s\\0" "$@" >> "$PAGER_ARGV"\nexec "$@"\n'))
    try:
        for command, marker in ((['diff'], b'staged'), (['show', 'HEAD'], b'First fixture'),
                                (['log', '-p', '-1'], b'First fixture')):
            git = ['/bin/bash', '-c', 'exec git "$@"', 'git', '--paginate', *command]
            trace.write_bytes(b'')
            themed = tty_run(git, repo, dict(env, PAGER_ARGV=str(trace)))
            explicit = tty_run(git, repo, dict(env, GIT_PAGER=shlex.join(['delta', *options])))
            assert trace.read_bytes().split(b'\0') == [b'delta', *map(os.fsencode, options), b'']
            plain = tty_run(git, repo, dict(env, GIT_PAGER='delta'))
            assert marker in ANSI.sub(b'', themed) and themed == explicit and themed != plain, command
    finally:
        helper.write_bytes(launcher)


def benchmark(fixture, args, helper, cache, run, cases):
    paths = ('common/pager-colors.sh', 'zsh/runtime/commands/pager_colors.py',
             'zsh/runtime/commands/theme_assets.py')
    sources = {'candidate': [(ROOT / path).read_bytes() for path in paths]}
    if args.baseline:
        git = shutil.which('git', path=os.defpath)
        sources['baseline'] = [
            subprocess.check_output([git, 'show', f'{args.baseline}:{path}'],
                                    cwd=ROOT, env=fixture.env, timeout=8)
            for path in paths
        ]
        if b'theme_data' not in sources['baseline'][1]:
            assets.publish(cache / 'themes' / assets.DELTA_FEATURE_PATH, FEATURE)
    trace = fixture.fixtures / 'probe-counts'
    instrumentation = textwrap.dedent('''

        import os as _os
        _record_path = _os.environ.get('DOTFILES_TEST_PROBES')
        if _record_path:
            with open(_record_path, 'a') as _observations:
                _observations.write('Python planner\\n')
            _native_probe = probe

            def probe(argv, **kwargs):
                with open(_record_path, 'a') as observations:
                    observations.write(Path(argv[0]).name + ' ' + argv[1] + '\\n')
                return _native_probe(argv, **kwargs)
    ''').encode()

    def install(files, extra=b''):
        for path, content in zip(paths, files):
            name = Path(path).name
            (helper.parent / name).write_bytes(content + (extra if name == 'theme_assets.py' else b''))

    print(f'{platform.platform()} / {SAMPLES} samples per condition / baseline {args.baseline or "none"}')
    print(run(['delta', '--version']).decode().strip(), '/', run(['bat', '--version']).decode().strip())
    for label, command, data, observation in cases:
        is_delta = command[0] == 'delta'
        direct = [*command] if command[0] != 'bat-preview' else ['bat', *command[1:]]
        managed = ['/bin/sh', str(helper), *command]
        mode = 'DOTFILES_DELTA_THEME_MODE' if is_delta else 'DOTFILES_BAT_THEME_MODE'
        fallback = {'GIT_CONFIG_COUNT': '0'} if is_delta else {'BAT_THEME': 'TwoDark'}
        steps = (('direct', direct, {}), ('first', managed, {}), ('repeat', managed, {}),
                 ('off', managed, {mode: 'off'}), ('fallback', managed, fallback))
        observation_file = cache / 'capabilities' / (observation + '.json')
        elapsed = {(version, key): [] for version in sources for key, _, _ in steps}
        for sample in range(SAMPLES):
            versions = list(sources.items())
            for version, files in versions if sample % 2 else reversed(versions):
                install(files)
                observation_file.unlink(missing_ok=True)
                for key, argv, overrides in steps:
                    start = time.monotonic_ns()
                    run(argv, data, **overrides)
                    elapsed[version, key].append((time.monotonic_ns() - start) / 1e6)
        for version, files in sources.items():
            install(files, instrumentation)
            observation_file.unlink(missing_ok=True)
            print(f'{label} {version}  ' + '  '.join(
                f'{key}={statistics.median(elapsed[version, key]):.2f}' for key, _, _ in steps))
            for key, argv, overrides in steps:
                trace.unlink(missing_ok=True)
                output = run(argv, data, DOTFILES_TEST_PROBES=str(trace), **overrides)
                counts = Counter(trace.read_text().splitlines()) if trace.exists() else {}
                applied = ''
                if key in ('first', 'repeat'):
                    options = (assets.delta_arguments(FEATURE, '--color-only' in command)
                               if is_delta else ['--theme=Catppuccin Mocha'])
                    rendered = run([direct[0], *options, *direct[1:]], data)
                    applied = f' theme_applied={output == rendered}'
                print(f'  {key}: {dict(counts)}{applied}')

    if args.planner_failures:
        _, direct, data, _ = cases[0]
        command = ['/bin/sh', str(helper), *direct]
        baseline = run(direct, data)
        python = fixture.bin / 'python3'
        binary = python.readlink()
        python.unlink()
        try:
            for label, body, samples in (
                ('planner immediate failure', 'exit 71', SAMPLES),
                ('planner deadline', 'sleep 17\nexit 71', 3),
            ):
                fixture.mock_command('python3', body)
                for version, files in sources.items():
                    install(files)
                    elapsed = []
                    for _ in range(samples):
                        start = time.monotonic_ns()
                        assert run(command, data, timeout=21) == baseline
                        elapsed.append((time.monotonic_ns() - start) / 1e6)
                    print(f'{label} {version} {statistics.median(elapsed):.2f} ms / {samples} samples')
        finally:
            python.unlink()
            python.symlink_to(binary)


def exercise(fixture, args):
    fixture.setUp()
    env = fixture.env.copy()
    for key in ('GIT_CONFIG_NOSYSTEM', 'GIT_CONFIG_GLOBAL'):
        env.pop(key)
    env.update(TERM='xterm-256color', COLORTERM='truecolor', PAGER='cat',
               ZSHDATADIR=str(fixture.work / 'unrelated zsh data'),
               GIT_AUTHOR_NAME='Fixture', GIT_AUTHOR_EMAIL='fixture@example.invalid',
               GIT_COMMITTER_NAME='Fixture', GIT_COMMITTER_EMAIL='fixture@example.invalid')
    tools = {'delta': args.delta, 'bat': args.bat, 'batcat': args.bat,
             'python3': sys.executable, 'git': shutil.which('git', path=os.defpath)}
    for name, tool in tools.items():
        path = fixture.bin / name
        path.unlink(missing_ok=True)
        path.symlink_to(Path(tool).resolve(strict=True))
    home, repo = fixture.home, fixture.work
    installed = home / '.local/libexec/dotfiles'
    installed.mkdir(parents=True)
    for module in ('theme_assets.py', 'pager_colors.py'):
        shutil.copyfile(ROOT / 'zsh/runtime/commands' / module, installed / module)
    helper = installed / 'pager-colors.sh'
    shutil.copyfile(ROOT / 'common/pager-colors.sh', helper)
    shutil.copyfile(ROOT / 'common/.gitconfig', home / '.gitconfig')
    personal = home / '.gitconfig.local'
    personal.write_text('[delta]\n    line-numbers = false\n')
    bat_config = home / '.config/bat/config'
    bat_config.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / 'common/.config/bat/config', bat_config)
    env['XDG_CACHE_HOME'] = str(fixture.xdg / "cache 'space' #[]")
    env['XDG_DATA_HOME'] = str(fixture.xdg / "data 'space' #[]")
    cache = Path(env['XDG_CACHE_HOME']) / 'dotfiles'
    themes = Path(env['XDG_DATA_HOME']) / 'dotfiles/themes'
    feature_path = themes / assets.DELTA_FEATURE_PATH
    assets.publish(feature_path, FEATURE)

    def run(argv, data=None, *, timeout=9, **overrides):
        return subprocess.run(argv, input=data, cwd=repo, env=dict(env, **overrides),
                              capture_output=True, check=True, timeout=timeout).stdout

    def git(*argv, data=None, **overrides):
        return run(['/bin/bash', '-c', 'exec git "$@"', 'git', *argv], data, **overrides)

    source = repo / 'lines.py'
    git('init')
    source.write_text(''.join(f'print({line})\n' for line in range(30)))
    git('add', 'lines.py')
    git('commit', '-m', 'First fixture')
    source.write_text(source.read_text().replace('print(1)\n', 'print("staged")\n')
                      .replace('print(27)\n', 'print("unstaged")\n'))

    trace = fixture.fixtures / 'pager-argv'
    verify_pagers(helper, repo, env, trace, FEATURE)
    if args.official_asset:
        feature = assets.delta_feature(str(fixture.bin / 'git'), args.official_asset.read_bytes())
        assets.publish(feature_path, feature)
        verify_pagers(helper, repo, env, trace, feature)
        print(f'Official delta asset verified with {len(assets.delta_arguments(feature))} options')
        assets.publish(feature_path, FEATURE)
    pager_cache = cache / 'capabilities/delta-pager.json'
    assert b'true' in pager_cache.read_bytes(), 'real pager did not support the candidate'

    # Check standalone rendering on the same diff before instrumenting Git's call.
    diff = git('diff', '--no-color')
    invocation = ['/bin/sh', str(helper), 'delta', '--color-only']
    explicit = ['delta', *assets.delta_arguments(FEATURE, True), '--color-only']
    processed = run(invocation, diff)
    assert b'\x1b[' in processed and ANSI.sub(b'', processed) == diff
    assert processed == run(explicit, diff)
    without_newline = diff.removesuffix(b'\n')
    for data in (diff, without_newline):
        themed = run(invocation, data)
        baseline = run(['delta', '--color-only'], data)
        # Native delta can normalize unterminated input. The helper must
        # preserve the executable's existing end-of-stream behavior.
        assert ANSI.sub(b'', themed) == ANSI.sub(b'', baseline)
        assert themed.endswith(b'\n') == baseline.endswith(b'\n')
    observation = cache / 'capabilities/delta-filter.json'
    assert json.loads(observation.read_bytes())['compatible'] is True

    # Keep Git's installed diffFilter value intact. This adapter records its
    # actual stdin, stdout and final exec while forwarding the native bytes.
    actual = helper.with_name('pager-colors-real.sh')
    helper.rename(actual)
    capture = fixture.fixtures / 'capture-filter.py'
    capture.write_text(textwrap.dedent('''
        import os, subprocess, sys
        from pathlib import Path

        records = Path(os.environ['CAPTURE_DIR'])
        data = sys.stdin.buffer.read()
        result = subprocess.run(['/bin/sh', '-x', str(Path(sys.argv[1]).with_name('pager-colors-real.sh')),
                                 *sys.argv[2:]], input=data, capture_output=True)
        with (records / 'calls').open('a') as stream:
            stream.write(' '.join(sys.argv[2:]) + '\\n')
        (records / 'input').write_bytes(data)
        (records / 'output').write_bytes(result.stdout)
        (records / 'trace').write_bytes(result.stderr)
        sys.stdout.buffer.write(result.stdout)
        sys.exit(result.returncode)
    '''))
    helper.write_text('#!/bin/sh\nexec python3 -IB "$CAPTURE_SCRIPT" "$0" "$@"\n')
    git('config', '--local', 'color.ui', 'always')
    capture_env = dict(CAPTURE_SCRIPT=str(capture), CAPTURE_DIR=str(fixture.fixtures))
    prompt = git('add', '-p', data=b'y\nn\n', **capture_env)
    assert (fixture.fixtures / 'calls').read_text() == 'delta --color-only\n'
    traced = (fixture.fixtures / 'trace').read_bytes()
    executed = [line for line in traced.splitlines() if line.startswith(b'+ exec delta ')]
    assert len(executed) == 1 and b'--syntax-theme=Catppuccin Mocha' in executed[0], traced
    actual_input = (fixture.fixtures / 'input').read_bytes()
    actual_output = (fixture.fixtures / 'output').read_bytes()
    assert actual_input.endswith(b'\n') and actual_output.endswith(b'\n')
    assert ANSI.sub(b'', actual_output) == ANSI.sub(b'', actual_input)
    assert actual_output == run(explicit, actual_input)
    assert b'48;2;18;52;86' in actual_output and b'48;2;18;52;86' in prompt
    index = git('show', ':lines.py')
    assert b'print("staged")' in index and b'print("unstaged")' not in index
    assert b'print("unstaged")' in git('diff', '--no-color')

    # Revisit the same cached filter after restoring managed line numbers.
    # It must run Git's original filter arguments on both attempts.
    personal.write_text('')
    for _ in range(2):
        git('add', '-p', data=b'q\n', **capture_env)
        assert json.loads(observation.read_bytes())['compatible'] is False
        traced = (fixture.fixtures / 'trace').read_bytes()
        assert [line for line in traced.splitlines() if line.startswith(b'+ exec delta ')] == [
            b'+ exec delta --color-only',
        ], traced
        actual_input = (fixture.fixtures / 'input').read_bytes()
        actual_output = (fixture.fixtures / 'output').read_bytes()
        assert actual_output == run(['delta', '--color-only'], actual_input)
    personal.write_text('[delta]\n    line-numbers = false\n')
    run(['/bin/sh', str(actual), 'delta', '--color-only'], diff)
    compatible = observation.read_bytes()
    assert json.loads(compatible)['compatible'] is True
    delta = fixture.bin / 'delta'
    delta.unlink()
    fixture.mock_command('delta', '[[ $* == --color-only ]] || exit 98\nexec cat')
    git('add', '-p', data=b'q\n', **capture_env)
    traced = (fixture.fixtures / 'trace').read_bytes()
    assert [line for line in traced.splitlines() if line.startswith(b'+ exec delta ')] == [
        b'+ exec delta --color-only',
    ], traced
    assert (fixture.fixtures / 'output').read_bytes() == (fixture.fixtures / 'input').read_bytes()
    assert observation.read_bytes() == compatible
    delta.unlink()
    delta.symlink_to(Path(args.delta).resolve(strict=True))
    assert (fixture.fixtures / 'calls').read_text().splitlines() == ['delta --color-only'] * 4
    helper.unlink()
    actual.rename(helper)

    odd = repo / "-file with 'quote'\nand space.py"
    odd.write_text('print("fixture")\n')
    bat_args = ['--color=always', '--style=numbers', '--paging=never', '--line-range=:300', '--', str(odd)]
    manual = run(['bat', '--theme=Catppuccin Mocha', *bat_args])
    for mode in ('bat', 'batcat', 'bat-preview'):
        assert run(['/bin/sh', str(helper), mode, *bat_args]) == manual
    theme_files = snapshot_tree(themes)
    records = cache / 'capabilities'
    observations = {'delta-pager.json', 'delta-filter.json', 'bat.json', 'batcat.json'}
    assert {path.name for path in records.iterdir()} == observations
    (records / 'bat.json').unlink()
    other_records = snapshot_tree(records)
    assert run(['/bin/sh', str(helper), 'bat-preview', *bat_args]) == manual
    regenerated = snapshot_tree(records)
    assert json.loads((records / 'bat.json').read_bytes())['compatible'] is True
    del regenerated[Path('bat.json')]
    assert regenerated == other_records and snapshot_tree(themes) == theme_files

    # Clearing the observations must leave the data intact. Recheck only the
    # next actual tool invocation and preserve original output if data is unsafe.
    for data_file in (themes / 'vivid/ls-colors', themes / assets.ITERM_PRESET_PATH,
                      home / '.atuin/themes' / assets.ATUIN_FILENAME,
                      Path(env['XDG_DATA_HOME']) / 'mc/skins' / (assets.MC_NAME + '.ini')):
        assets.publish(data_file, b'unchanged consumer data fixture\n')
    consumer_files = (snapshot_tree(themes), snapshot_tree(home / '.atuin'),
                      snapshot_tree(Path(env['XDG_DATA_HOME']) / 'mc'))
    shutil.rmtree(records)
    assert run(invocation, diff) == processed
    assert {path.name for path in records.iterdir()} == {'delta-filter.json'}
    assert consumer_files == (snapshot_tree(themes), snapshot_tree(home / '.atuin'),
                              snapshot_tree(Path(env['XDG_DATA_HOME']) / 'mc'))
    evidence = json.loads((records / 'delta-filter.json').read_bytes())
    assert evidence['compatible']
    assets.publish(feature_path, FEATURE.replace(b'#123456', b'#122233'))
    assert run(invocation, diff) != processed
    assert json.loads((records / 'delta-filter.json').read_bytes())['identity'] != evidence['identity']
    assets.publish(feature_path, FEATURE)

    default = home / '.cache/dotfiles'
    default_themes = home / '.local/share/dotfiles/themes'
    assets.publish(default_themes / assets.DELTA_FEATURE_PATH, FEATURE)
    for value in ('', 'relative'):
        assert run(invocation, diff, XDG_CACHE_HOME=value, XDG_DATA_HOME=value) == processed
        assert run(['/bin/sh', str(helper), 'bat-preview', *bat_args], XDG_CACHE_HOME=value) == manual
    alias = fixture.root / "home alias"
    alias.symlink_to(home, target_is_directory=True)
    assert run(invocation, diff, HOME=str(alias), XDG_CACHE_HOME=str(alias / '.cache'),
               XDG_DATA_HOME=str(alias / '.local/share')) == processed
    unsafe = fixture.xdg / 'unsafe'
    unsafe.mkdir()
    unsafe.chmod(0o777)
    before = snapshot_tree(default)
    assert run(invocation, diff, XDG_CACHE_HOME=str(unsafe)) == run(['delta', '--color-only'], diff)
    assert run(['/bin/sh', str(helper), 'bat-preview', *bat_args],
               XDG_CACHE_HOME=str(unsafe)) == run(['bat', *bat_args])
    assert run(invocation, diff, XDG_DATA_HOME=str(unsafe)) == run(['delta', '--color-only'], diff)
    assert run(['/bin/sh', str(helper), 'bat-preview', *bat_args], XDG_DATA_HOME=str(unsafe)) == manual
    assert snapshot_tree(default) == before and not list(unsafe.iterdir())
    assert not Path(env['ZSHDATADIR']).exists()
    plain = run(['bat', *bat_args], BAT_THEME='TwoDark')
    assert plain != manual
    assert run(['/bin/sh', str(helper), 'bat', *bat_args], BAT_THEME='TwoDark') == plain
    assert run(['/bin/sh', str(helper), 'bat', *bat_args],
               DOTFILES_BAT_THEME_MODE='off') == run(['bat', *bat_args])
    real = fixture.bin / 'delta'
    real.unlink()
    real.symlink_to(shutil.which('cat', path=os.defpath))
    assert run(['/bin/sh', str(helper), 'delta'], diff) == diff
    real.unlink()
    real.symlink_to(Path(args.delta).resolve(strict=True))
    print('Native delta pager, Git-consumed themed and fallback filters, index staging, bat/batcat and preview verified')

    if args.benchmark:
        benchmark(fixture, args, helper, cache, run, (
            ('delta pager', ['delta'], diff, 'delta-pager'),
            ('delta filter', ['delta', '--color-only'], diff, 'delta-filter'),
            ('bat', ['bat', *bat_args], None, 'bat'),
            ('batcat', ['batcat', *bat_args], None, 'batcat'),
            ('fzf preview command', ['bat-preview', *bat_args], None, 'bat'),
        ))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--delta', required=True)
    parser.add_argument('--bat', required=True)
    parser.add_argument('--official-asset', type=Path, help='Also check a separately fetched official delta asset')
    parser.add_argument('--benchmark', action='store_true')
    parser.add_argument('--baseline', help='Compare the named Git revision during the benchmark')
    parser.add_argument('--planner-failures', action='store_true',
                        help='Also measure planner failure and deadline fallback during the benchmark')
    options = parser.parse_args()
    fixture = IsolatedTest()
    try:
        exercise(fixture, options)
    finally:
        if not fixture.doCleanups():
            raise RuntimeError('pager fixture cleanup failed')
