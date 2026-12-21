"""Exercise Atuin's actual history search and theme rendering in a disposable PTY."""

import argparse
import errno
import fcntl
import hashlib
import os
from pathlib import Path
import pty
import re
import select
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'zsh/runtime/commands'))
import theme_assets as assets


COLOR = b'38;2;12;71;131'
RESULT = b'dotfiles-render-fixture'


def search(binary, env, directory):
    pid, master = pty.fork()
    if pid == 0:
        os.chdir(directory)
        fcntl.ioctl(1, termios.TIOCSWINSZ, struct.pack('HHHH', 28, 96, 0, 0))
        os.execve(binary, [binary, 'search', '--interactive'], env)
    display = bytearray()
    deadline = time.monotonic() + 8
    cursor_reports = 0
    try:
        while time.monotonic() < deadline and len(display) < 262144:
            ready, _, _ = select.select([master], [], [], max(0, deadline - time.monotonic()))
            if not ready:
                break
            try:
                chunk = os.read(master, 4096)
            except OSError as error:
                if error.errno != errno.EIO:
                    raise
                break
            if not chunk:
                break
            display.extend(chunk)
            requested = display.count(b'\x1b[6n')
            while cursor_reports < requested:
                os.write(master, b'\x1b[1;1R')
                cursor_reports += 1
            if RESULT in re.sub(rb'\x1b\[[0-9;?]*[A-Za-z]', b'', display):
                # The application paints the interface before the history row.
                return bytes(display)
        raise AssertionError(f'Atuin did not render an actual history result: {bytes(display)[-3000:]!r}')
    finally:
        os.close(master)
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        os.waitpid(pid, 0)


def exercise(binary, file_priority=False):
    binary = str(Path(binary).resolve(strict=True))
    with tempfile.TemporaryDirectory(prefix='dotfiles-atuin-acceptance-') as temporary:
        home = Path(temporary).resolve()
        config_dir = home / 'config'
        config_dir.mkdir()
        app_home = home / 'application'
        themes_override = home / 'legacy-themes'
        db = home / 'history.db'
        env = {'HOME': str(home), 'PATH': os.defpath, 'TERM': 'xterm-256color',
               'COLORTERM': 'truecolor', 'LANG': 'C.UTF-8', 'TMPDIR': str(home),
               'XDG_CONFIG_HOME': str(home / 'xdg-config'), 'XDG_DATA_HOME': str(home / 'xdg-data'),
               'XDG_CACHE_HOME': str(home / 'xdg-cache'), 'XDG_STATE_HOME': str(home / 'xdg-state'),
               'ATUIN_DB_PATH': str(db),
               'ATUIN_HOME': str(app_home), 'ATUIN_CONFIG_DIR': str(config_dir),
               'ATUIN_THEME_DIR': str(themes_override)}

        def atuin(*args):
            return subprocess.run([binary, *args], cwd=home, env=env, check=True, timeout=8,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.strip()

        version = atuin('--version')
        family = assets.atuin_theme_family(version)
        theme_dir = app_home / 'themes' if family == 'modern' else themes_override
        source = home / 'fixture.toml'
        source.write_text('[theme]\nname = "catppuccin-mocha-mauve"\n\n[colors]\n' +
                          ''.join(f'{key} = "#0c4783"\n' for key in sorted(assets.ATUIN_CORE_COLORS)))
        curl = home / 'fixture-curl'
        curl.write_text(f'#!/bin/sh\ncat "{source}"\nprintf "\\n200"\n')
        curl.chmod(0o700)

        config = config_dir / 'config.toml'
        defaults = (f'db_path = "{db}"\nauto_sync = false\nupdate_check = false\n'
                    'inline_height = 10\nshow_help = false\n')
        settings = defaults + '[theme]\nname = "default"\n'
        config.write_text(settings)
        env['ATUIN_SESSION'] = atuin('uuid').decode()
        history = atuin('history', 'start', '--', RESULT.decode()).decode()
        atuin('history', 'end', '--exit', '0', '--', history)
        before = hashlib.sha256(db.read_bytes()).digest()

        def refresh():
            original = os.environ.copy()
            try:
                os.environ.clear()
                os.environ.update(env)
                return assets.refresh_atuin(SimpleNamespace(tool=binary, curl=str(curl)), home)
            finally:
                os.environ.clear()
                os.environ.update(original)

        status = refresh()
        theme = theme_dir / assets.ATUIN_FILENAME
        assert theme.is_file() and str(theme) in status, (version, status)
        assert config.read_text() == settings and hashlib.sha256(db.read_bytes()).digest() == before
        assert COLOR not in search(binary, env, home), 'theme applied without opt-in'
        selected = dict(env, ATUIN_THEME__NAME=assets.ATUIN_MANAGED_NAME)
        if file_priority:
            # These releases layered the file after the environment. Exercise
            # native selection with and without an explicit file value.
            assert COLOR not in search(binary, selected, home), 'historical file override lost priority'
            settings = defaults
            config.write_text(settings)
        assert COLOR in search(binary, selected, home), 'selected theme did not render its RGB color'
        base = (Path(__file__).resolve().parents[1] / 'common/.config/atuin/config.toml').read_bytes()
        config.write_bytes(base)
        assert 'managed theme activated' in refresh()
        assert config.read_bytes() == base + assets.ATUIN_SELECTION
        assert hashlib.sha256(db.read_bytes()).digest() == before
        assert COLOR in search(binary, env, home), 'automatic selection did not render RGB'
        assert 'already selected' in refresh()
        user_env = dict(env, ATUIN_THEME__NAME='default')
        assert (COLOR in search(binary, user_env, home)) == file_priority, 'native priority changed'
        settings = config.read_text()
        selected = env
        valid = theme.read_bytes()
        theme.write_text('malformed theme fixture')
        assert COLOR not in search(binary, selected, home), 'invalid theme unexpectedly rendered'
        theme.unlink()
        assert COLOR not in search(binary, selected, home), 'missing theme unexpectedly rendered'
        theme.write_bytes(valid)
        assert COLOR in search(binary, selected, home), 'restored theme did not render'
        assert config.read_text() == settings
        assert RESULT in atuin('history', 'list')
        priority = 'explicit file before env' if file_priority else 'env before explicit file'
        print(f'{version.decode()} ({family}, {priority}): automatic selection, RGB rendering and fallback verified')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary')
    parser.add_argument('--file-priority', action='store_true', help='verify historical file precedence')
    options = parser.parse_args()
    exercise(options.binary, options.file_priority)
