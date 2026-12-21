"""Exercise an installed MC and a separately fetched official skin in a disposable home."""

import argparse
import errno
import fcntl
import os
from pathlib import Path
import pty
import select
import struct
import subprocess
import sys
import termios
import time

from support import IsolatedTest, ROOT


def render(tool, fixture, *args, on_display=None, **overrides):
    master, slave = pty.openpty()
    data = bytearray()
    sent_quit = False
    try:
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 24, 80, 0, 0))
        with subprocess.Popen([tool, '-u', *args], cwd=fixture.work, env=dict(fixture.env, **overrides),
                              stdin=slave, stdout=slave, stderr=slave) as process:
            os.close(slave)
            slave = None
            deadline = time.monotonic() + 8
            try:
                while time.monotonic() < deadline:
                    if not select.select([master], [], [], max(0, deadline - time.monotonic()))[0]:
                        break
                    try:
                        chunk = os.read(master, 4096)
                    except OSError as error:
                        if error.errno != errno.EIO:
                            raise
                        break
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > 131072:
                        raise RuntimeError('Unexpected MC output size')
                    if not sent_quit and b'fixture.txt' in data:
                        if on_display is not None:
                            on_display()
                        os.write(master, b'\x1b[21~')  # xterm F10
                        sent_quit = True
                assert process.wait(timeout=max(0.1, deadline - time.monotonic())) == 0 and sent_quit, data
            finally:
                if process.poll() is None:
                    process.kill()
    finally:
        if slave is not None:
            os.close(slave)
        os.close(master)
    return bytes(data)


def exercise(fixture, tool, skin):
    fixture.setUp()
    fixture.env.update(LANG='en_US.UTF-8', LC_ALL='en_US.UTF-8', TEST_SKIN=str(skin),
                       XDG_CONFIG_HOME=str(fixture.xdg / 'config space'))
    (fixture.work / 'fixture.txt').write_text('test\n')
    config = fixture.xdg / 'config space/mc/ini'
    config.parent.mkdir(parents=True)
    config.write_bytes(b'[Midnight-Commander]\nconfirm_exit=false\n')
    curl = fixture.mock_command('curl', 'cat "$TEST_SKIN"\nprintf \'\\n200\'')
    helper = ROOT / 'zsh/runtime/commands/theme_assets.py'
    inputs = [sys.executable, '-IB', str(helper), 'mc', '--tool', tool, '--curl', str(curl)]
    result = fixture.run_command(inputs)
    print(result.stdout, end='')
    assert 'managed skin activated' in result.stdout, result.stdout
    theme = fixture.xdg / 'data/mc/skins/dotfiles-catppuccin.ini'
    assert theme.read_bytes().partition(b'\n')[2] == skin.read_bytes()
    original = config.read_bytes()
    assert b'skin=dotfiles-catppuccin' in original

    def screen(*args, **overrides):
        # MC may persist setup at exit. Start each comparison with the same ini.
        config.write_bytes(original)
        return render(tool, fixture, *args, **overrides)

    automatic = screen()
    fallback = screen('-S', 'default', MC_SKIN='dotfiles-catppuccin')
    manual = screen('-S', 'dotfiles-catppuccin', MC_SKIN='default')
    environment = screen(MC_SKIN='default')
    for themed in (automatic, manual):
        assert b'\x1b[35m' in themed and '╭'.encode() in themed, themed[:2000]
    for default in (fallback, environment):
        assert '╭'.encode() not in default, default[:2000]
    assert automatic != fallback and b'fixture.txt' in fallback

    config.write_bytes(original.replace(b'skin=dotfiles-catppuccin', b'skin=default'))

    def refresh_while_running():
        before = config.read_bytes()
        diagnostics = fixture.run_command([*inputs, '--mc-explicit']).stdout
        assert 'activation deferred: MC is running' in diagnostics, diagnostics
        assert config.read_bytes() == before

    render(tool, fixture, on_display=refresh_while_running)
    print('Native MC selected the prepared skin, rendered ANSI magenta and rounded corners, '
          'respected environment and CLI overrides, and deferred activation while running.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mc', type=Path)
    parser.add_argument('skin', type=Path)
    args = parser.parse_args()
    fixture = IsolatedTest()
    try:
        exercise(fixture, str(args.mc.resolve(strict=True)), args.skin.resolve(strict=True))
    finally:
        if not fixture.doCleanups():
            raise RuntimeError('MC fixture cleanup failed')
