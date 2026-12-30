"""Private tmux servers and xterm PTYs for runtime regressions."""

import codecs
import fcntl
import os
from pathlib import Path
import pty
import re
import select
import signal
import stat
import struct
import subprocess
import tempfile
import termios
import time

from support import IsolatedTest, check_cancel


class Client:
    """Track cursor movement and text in tmux's xterm redraws."""

    escape = re.compile(r'\x1b(?:\[[0-?]*[ -/]*[@-~]|\].*?(?:\a|\x1b\\)|[()][a-zA-Z0-9]|[=>78M])', re.S)

    def __init__(self, case, width, features=(), *, session=None):
        self.master, slave = pty.openpty()
        self.decoder = codecs.getincrementaldecoder('utf-8')('replace')
        self.pending = ''
        self.raw = ''
        self.x = self.y = 0
        self.rows = 51
        self.on_status = None
        try:
            self.resize(width)
            self.proc = subprocess.Popen(
                [*case.invocation, *features, 'attach-session', '-t', session or case.session],
                stdin=slave, stdout=slave, stderr=slave, cwd=case.work, env=case.env,
                start_new_session=True)
        except BaseException:
            os.close(self.master)
            raise
        finally:
            os.close(slave)
        case.addCleanup(self.close, case)

    def close(self, case):
        if self.master is None:
            return
        os.close(self.master)
        self.master = None
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=3)
            case.cleanup_error(f'PTY client {self.proc.pid} required forced shutdown')

    def resize(self, width):
        self.width = width
        self.lines = [[' '] * width for _ in range(self.rows)]
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack('HHHH', self.rows, width, 0, 0))
        if hasattr(self, 'proc'):
            self.proc.send_signal(signal.SIGWINCH)

    def write(self, data):
        os.write(self.master, data.encode())

    def read(self, delay=0.02):
        check_cancel()
        if select.select([self.master], [], [], delay)[0]:
            data = os.read(self.master, 65536)
            if not data:
                raise RuntimeError(f'PTY closed: {self.raw[-300:]!r}')
            self.pending += self.decoder.decode(data)
            self.raw += data.decode(errors='replace')
            i = 0
            while i < len(self.pending):
                c = self.pending[i]
                if c == '\x1b':
                    match = self.escape.match(self.pending, i)
                    if not match:
                        break
                    was_status = self.y == self.rows - 1
                    self.control(match[0])
                    # Inspect each completed status redraw even when PTY reads
                    # split a frame or combine several updates.
                    if was_status and self.y != self.rows - 1 and self.on_status:
                        self.on_status(''.join(self.lines[-1]))
                    i = match.end()
                    continue
                if c == '\r':
                    self.x = 0
                elif c == '\n':
                    self.y = min(self.rows - 1, self.y + 1)
                elif c == '\b':
                    self.x = max(0, self.x - 1)
                elif c >= ' ' and self.x < self.width:
                    self.lines[self.y][self.x] = c
                    self.x += 1
                i += 1
            self.pending = self.pending[i:]
        return ''.join(self.lines[-1])

    def control(self, seq):
        if not seq.startswith('\x1b[') or seq[2] in '?=>':
            return
        op = seq[-1]
        args = [int(n or 1) for n in seq[2:-1].split(';') if n.isdigit() or not n]
        n = args[0] if args else 1
        if op in 'Hf':
            self.y, self.x = n - 1, (args + [1])[1] - 1
        elif op == 'G':
            self.x = n - 1
        elif op == 'd':
            self.y = n - 1
        elif op in 'AB':
            self.y = min(self.rows - 1, max(0, self.y + (n if op == 'B' else -n)))
        elif op in 'CD':
            self.x = max(0, self.x + (n if op == 'C' else -n))
        elif op in 'KX':
            row = self.lines[self.y]
            end = self.width if op == 'K' else min(self.width, self.x + n)
            row[self.x:end] = [' '] * (end - self.x)
        elif op == 'J':
            for y in range(0 if n == 2 else self.y, self.rows):
                self.lines[y] = [' '] * self.width


class TmuxTest(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.tmux = self.require_command('tmux')
        self.session = 'dotfiles'
        self.marker = self.fixtures / 'synoinfo.conf'
        self.system_lookup = self.bin / 'system-infocmp'
        self.mock_command('whoami', 'echo wonmin82')

    def configure(self, platform, *, standard=True, system=True, original=False):
        self.simulate_platform('Darwin' if platform == 'mac' else 'Linux', distro=platform)
        installed = self.home / '.tmux.conf'
        installed.unlink(missing_ok=True)
        self.run_installer(platform)
        self.assert_file_matches(installed, 'common/.tmux.conf')
        if original:
            self.add_command('uname')
            return installed
        self.marker.unlink(missing_ok=True)
        if platform == 'synology':
            self.marker.touch()
        for name, available in [('infocmp', standard), (self.system_lookup.name, system)]:
            (self.bin / name).unlink(missing_ok=True)
            if available is not None:
                self.mock_command(name, '[[ $1 == tmux-256color ]]' if available else 'exit 1')
        config = self.fixtures / 'tested.conf'
        config.write_text(installed.read_text().replace('/etc/synoinfo.conf', str(self.marker))
                          .replace('/usr/bin/infocmp', str(self.system_lookup)))
        return config

    def start(self, config, *, pane_command=('/bin/sh',), width=181, malformed=False, timer=False):
        directory = Path(tempfile.mkdtemp(dir='/tmp', prefix='df-tmux-'))
        original = directory.lstat()
        socket = directory / 'socket'
        owner = directory.name
        self.invocation = invocation = [self.tmux, '-S', str(socket)]
        record = self.root / owner
        record.write_text(f'{socket}\nowner={owner}\n')
        settings = directory / 'owner.conf'
        settings.write_text(f'set -s exit-empty off\nset -g @dotfiles-test-owner {owner}\n' +
                            ('set -g window-status-current-format "#I:#W#F~%S~"\n' if timer else ''))
        identity = None
        stopped = False

        def identify():
            info = socket.lstat()
            self.assertTrue(stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid())
            result = self.run_command(invocation + ['display-message', '-p', '#{@dotfiles-test-owner} #{pid}'],
                                      timeout=4, cleanup=True)
            token, pid = result.stdout.split()
            self.assertEqual(token, owner)
            self.assertGreater(int(pid), 1)
            return int(pid), info

        def stop():
            nonlocal stopped
            if stopped:
                return
            stopped = True
            try:
                self.assertTrue(os.path.samestat(original, directory.lstat()))
                self.assertIsNotNone(identity)
                pid, info = identify()
                self.assertEqual(pid, identity[0])
                self.assertTrue(os.path.samestat(info, identity[1]))
                self.run_command(invocation + ['kill-server'], timeout=4, cleanup=True)
                deadline = time.monotonic() + 4
                while True:
                    try:
                        os.kill(pid, 0)
                    except ProcessLookupError:
                        break
                    self.assertLess(time.monotonic(), deadline, f'tmux PID {pid} did not exit')
                    time.sleep(0.05)
                if socket.exists():
                    self.assertTrue(os.path.samestat(info, socket.lstat()))
                    socket.unlink()
                settings.unlink()
                directory.rmdir()
            except Exception as error:
                self.cleanup_error(f'tmux cleanup unconfirmed at {socket}: {error}')

        self.addCleanup(stop)
        self.stop = stop
        self.socket = socket
        self.owner = owner
        self.run_command(invocation + ['-f', str(settings), '-f', str(config), 'new-session',
                                       '-d', '-s', self.session, *pane_command], timeout=5, cleanup=True)
        identity = identify()
        with record.open('a') as stream:
            stream.write(f'pid={identity[0]}\ninode={identity[1].st_ino}\n')
        self.version = self.field('version')
        self.assertEqual(self.run_command([self.tmux, '-V']).stdout.strip(), f'tmux {self.version}')
        self.assertRegex(self.version, r'^(?:3\.(?:2[a-z]|[3-9]|[1-9]\d+)|[4-9]\.)')
        self.client = Client(self, width)
        self.first_status = self.until(self.client.read, lambda line: bool(line.strip()))
        if not malformed:
            self.assertEqual(self.field('pane_in_mode'), '0', self.client.raw)
            self.assertNotRegex(self.query('capture-pane', '-p') + self.client.raw,
                                'syntax error|unknown (command|option)|invalid option|bad key|no such')
        return self.query

    def launch(self, platform, **kwargs):
        return self.start(self.configure(platform, original=True), **kwargs)

    def query(self, *args):
        return self.run_command(self.invocation + list(args), timeout=5).stdout.strip()

    def field(self, name, pane=None):
        target = ['-t', pane] if pane else []
        return self.query('display-message', '-p', *target, '#{' + name + '}')

    def until(self, observe, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while True:
            check_cancel()
            value = observe()
            if predicate(value):
                return value
            if time.monotonic() >= deadline:
                self.fail(f'Timed out waiting for {predicate}, last observation {value!r}')
            time.sleep(0.02)

    def expect(self, name, expected, pane=None):
        self.until(lambda: self.field(name, pane), lambda value: value == str(expected))

    def reload(self, config):
        result = self.run_command([*self.invocation, 'source-file', str(config)])
        self.assertEqual(result.stderr + result.stdout, '')

    def check_monitor(self, active, generation):
        self.assertEqual(self.query('show-options', '-sv', '@dotfiles-monitor-active'), active)
        self.assertEqual(self.query('show-options', '-sqv', '@dotfiles-monitor-id'),
                         '' if generation is None else str(generation))

    def check_term(self, expected):
        self.assertEqual(self.query('show-options', '-gv', 'default-terminal'), expected)
        window = self.query('new-window', '-dP', '-F', '#{window_id}', '/bin/sh', '-c',
                            'echo "$TERM" > "$TMPDIR/term"; exec /bin/sh')
        report = self.tmp / 'term'
        self.until(lambda: report.exists() and report.read_text().strip(), bool)
        self.assertEqual(report.read_text().strip(), expected)
        self.query('kill-window', '-t', window)
        report.unlink()
