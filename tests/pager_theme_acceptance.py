"""Verify real delta/bat behavior and optionally time the same in-scope entry points."""

import argparse
import errno
import os
from pathlib import Path
import pty
import re
import select
import shutil
import statistics
import subprocess
import sys
import time

from support import IsolatedTest, ROOT

sys.path.insert(0, str(ROOT / 'zsh/runtime/commands'))
import theme_assets as assets


ANSI = re.compile(rb'\x1b\[(?:[0-9;]*m|0K)')
FEATURE = b'''[delta "catppuccin-mocha"]
\tdark = "true"
\tminus-style = "syntax #654321"
\tplus-style = "syntax #123456"
\tsyntax-theme = "Catppuccin Mocha"
'''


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


def exercise(fixture, args):
    fixture.setUp()
    env = fixture.env.copy()
    for key in ('GIT_CONFIG_NOSYSTEM', 'GIT_CONFIG_GLOBAL'):
        env.pop(key)
    env.update(TERM='xterm-256color', COLORTERM='truecolor', PAGER='cat',
               GIT_AUTHOR_NAME='Fixture', GIT_AUTHOR_EMAIL='fixture@example.invalid',
               GIT_COMMITTER_NAME='Fixture', GIT_COMMITTER_EMAIL='fixture@example.invalid')
    tools = {'delta': args.delta, 'bat': args.bat, 'batcat': args.bat,
             'python3': sys.executable, 'git': shutil.which('git', path=os.defpath)}
    for name, tool in tools.items():
        path = fixture.bin / name
        path.unlink(missing_ok=True)
        path.symlink_to(Path(tool).resolve(strict=True))
    home, repo = fixture.home, fixture.work
    installed = home / '.dotfiles'
    installed.mkdir()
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
    cache = home / '.zsh_data/cache'
    assets.publish(cache / assets.DELTA_FEATURE_PATH, FEATURE)

    def run(argv, data=None, **overrides):
        return subprocess.run(argv, input=data, cwd=repo, env=dict(env, **overrides),
                              capture_output=True, check=True, timeout=9).stdout

    def git(*argv, data=None, **overrides):
        return run(['git', *argv], data, **overrides)

    source = repo / 'lines.py'
    git('init')
    source.write_text(''.join(f'print({line})\n' for line in range(30)))
    git('add', 'lines.py')
    git('commit', '-m', 'First fixture')
    source.write_text(source.read_text().replace('print(1)\n', 'print("staged")\n')
                      .replace('print(27)\n', 'print("unstaged")\n'))

    for command, marker in ((['diff'], b'staged'), (['show', 'HEAD'], b'First fixture'),
                            (['log', '-p', '-1'], b'First fixture')):
        result = tty_run(['git', '--paginate', *command], repo, env)
        assert marker in ANSI.sub(b'', result), (command, result[:200])
    pager_cache = cache / 'themes/delta-pager.capability'
    assert b'true' in pager_cache.read_bytes(), 'real pager did not support the candidate'

    # Test the real managed filter on Git's diff, then exercise Git's consumer.
    diff = git('diff', '--no-color')
    processed = run(['/bin/sh', str(helper), 'delta', '--color-only'], diff)
    assert b'\x1b[' in processed and ANSI.sub(b'', processed) == diff
    assert b'true' in (cache / 'themes/delta-filter.capability').read_bytes()
    git('add', '-p', data=b'y\nn\n')
    index = git('show', ':lines.py')
    assert b'print("staged")' in index and b'print("unstaged")' not in index
    assert b'print("unstaged")' in git('diff', '--no-color')

    odd = repo / "-file with 'quote'\nand space.py"
    odd.write_text('print("fixture")\n')
    bat_args = ['--color=always', '--style=numbers', '--paging=never', '--line-range=:300', '--', str(odd)]
    manual = run(['bat', '--theme=Catppuccin Mocha', *bat_args])
    for mode in ('bat', 'batcat', 'bat-preview'):
        assert run(['/bin/sh', str(helper), mode, *bat_args]) == manual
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
    print('Native delta pager, exact color-only output, Git staging, bat/batcat and preview verified')

    if args.benchmark:
        print('Medians in milliseconds over 15 invocations per condition')
        for label, command, data, observation in (
            ('delta pager', ['delta'], diff, 'delta-pager'),
            ('bat', ['bat', *bat_args], None, 'bat'),
            ('fzf preview command', ['bat-preview', *bat_args], None, 'bat'),
        ):
            elapsed = {name: [] for name in ('original', 'first', 'repeat')}
            observation_file = cache / 'themes' / (observation + '.capability')
            direct = [*command] if command[0] != 'bat-preview' else ['bat', *command[1:]]
            for _ in range(15):
                observation_file.unlink(missing_ok=True)
                steps = (('original', direct), ('first', ['/bin/sh', str(helper), *command]),
                         ('repeat', ['/bin/sh', str(helper), *command]))
                for key, argv in steps:
                    start = time.monotonic_ns()
                    run(argv, data)
                    elapsed[key].append((time.monotonic_ns() - start) / 1e6)
            print(label + '  ' + '  '.join(f'{key}={statistics.median(values):.2f}'
                                           for key, values in elapsed.items()))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--delta', required=True)
    parser.add_argument('--bat', required=True)
    parser.add_argument('--benchmark', action='store_true')
    options = parser.parse_args()
    fixture = IsolatedTest()
    try:
        exercise(fixture, options)
    finally:
        if not fixture.doCleanups():
            raise RuntimeError('pager fixture cleanup failed')
