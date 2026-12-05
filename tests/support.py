"""Isolated homes and a small, explicit PATH for installer and runtime tests."""

import hashlib
import os
from pathlib import Path
import shlex
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = (
    'awk', 'bash', 'cat', 'chgrp', 'chmod', 'cmp', 'cp', 'cut', 'date', 'dirname',
    'env', 'find', 'getent', 'grep', 'head', 'id', 'infocmp', 'ln', 'mkdir', 'mkfifo',
    'mktemp', 'mv', 'ps', 'readlink', 'rm', 'rmdir', 'sed', 'sh', 'sleep', 'sort',
    'stat', 'stty', 'tail', 'touch', 'tr', 'uname', 'wc', 'which', 'whoami',
)


cancel_signal = 0
cancel_path = None
cleanup_errors = []


class Cancelled(Exception):
    pass


def request_cancel(signum, _frame):
    global cancel_signal
    cancel_signal = cancel_signal or signum


def cancellation():
    if not cancel_signal and cancel_path is not None:
        try:
            value = cancel_path.read_text().strip()
        except FileNotFoundError:
            pass
        else:
            if value in ('2', '15'):
                request_cancel(int(value), None)
    return cancel_signal


def check_cancel():
    if cancellation():
        raise Cancelled('test execution cancelled')


def snapshot_tree(root):
    result = {}
    for path in sorted(root.rglob('*')):
        info = path.lstat()
        payload = None
        if path.is_symlink():
            payload = os.readlink(path)
        elif path.is_file():
            payload = hashlib.sha256(path.read_bytes()).hexdigest()
        result[path.relative_to(root)] = (
            info.st_mode, info.st_uid, info.st_gid, info.st_mtime_ns, info.st_ino, payload,
        )
    return result


class IsolatedTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='dotfiles-test-')).resolve()
        self.cleanup_failed = False
        self.addCleanup(self.remove_test_directory)
        self.home = self.root / 'home 공간'
        self.bin = self.root / 'bin'
        self.work = self.root / 'work'
        self.fixtures = self.root / 'fixtures'
        self.xdg = self.root / 'xdg'
        self.tmp = self.root / 'tmp'
        for directory in (self.home, self.bin, self.work, self.fixtures, self.xdg, self.tmp):
            directory.mkdir()
        self.env = {
            'HOME': str(self.home),
            'PATH': str(self.bin),
            'TMPDIR': str(self.tmp),
            'XDG_CACHE_HOME': str(self.xdg / 'cache'),
            'XDG_DATA_HOME': str(self.xdg / 'data'),
            'XDG_STATE_HOME': str(self.xdg / 'state'),
            'LANG': 'C',
            'TERM': 'xterm-256color',
            'SHELL': '/bin/sh',
            'GIT_CONFIG_NOSYSTEM': '1',
            'GIT_CONFIG_GLOBAL': '/dev/null',
        }
        for tool in TOOLS:
            real = shutil.which(tool, path=os.defpath)
            if real:
                (self.bin / tool).symlink_to(real)
        for tool in ('sudo', 'chsh', 'curl', 'wget', 'git', 'ssh'):
            self.mock_command(tool, "printf '%s\\n' 'Unexpected external operation' >&2\nexit 99")
        self.checkout = ROOT
        self.platform_facts = None

    def mock_command(self, name, body):
        path = self.bin / name
        path.unlink(missing_ok=True)
        path.write_text('#!/bin/bash\nset -euo pipefail\n' + body + '\n')
        path.chmod(0o755)
        return path

    def simulate_platform(self, kernel, *, distro='linux'):
        self.platform_facts = (kernel, distro)
        if distro == 'synology':
            self.mock_command('getent', 'printf "%s\\n" "user:x:1:1::/home/user:/bin/sh"')
        real = shutil.which('uname', path=os.defpath)
        self.mock_command('uname', f"""
if [[ $# == 0 || ${{1-}} == -s ]]; then
    printf '%s\\n' {shlex.quote(kernel)}
else
    exec {shlex.quote(real)} "$@"
fi
""")

    def require_command(self, name):
        real = shutil.which(name)
        if not real:
            self.skipTest(f'{name} is unavailable on this host')
        return real

    def add_command(self, name):
        destination = self.bin / name
        destination.unlink(missing_ok=True)
        destination.symlink_to(self.require_command(name))
        return destination

    def cleanup_error(self, message):
        self.cleanup_failed = True
        message = f'{message}. Recovery directory: {self.root}'
        cleanup_errors.append(message)
        raise RuntimeError(message)

    def remove_test_directory(self):
        if self.cleanup_failed:
            return
        if self.lock().exists() or self.lock().is_symlink():
            self.cleanup_error(f'Installer left its test lock at {self.lock()}')
        try:
            shutil.rmtree(self.root)
        except OSError as error:
            self.cleanup_error(str(error))

    def signal_command(self, proc, signum):
        # An unreaped child reserves its PID, even if it has already exited.
        if proc.returncode is None:
            try:
                os.killpg(proc.pid, signum)
            except ProcessLookupError:
                pass

    def stop_command(self, proc):
        if proc.returncode is not None:
            return
        try:
            self.signal_command(proc, signal.SIGTERM)
            proc.communicate(timeout=3)
            end = time.monotonic() + 1
            while True:
                try:
                    os.killpg(proc.pid, 0)
                except ProcessLookupError:
                    break
                if time.monotonic() >= end:
                    self.cleanup_error(f'Command group {proc.pid} did not exit: {proc.args}')
                time.sleep(0.05)
        except subprocess.TimeoutExpired:
            try:
                self.signal_command(proc, signal.SIGKILL)
                proc.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            finally:
                self.cleanup_error(f'Graceful shutdown unconfirmed for PID {proc.pid}: {proc.args}')
        except OSError as error:
            self.cleanup_error(f'Could not stop PID {proc.pid} ({proc.args}): {error}')

    def wait_command(self, proc, timeout, *, cleanup=False):
        deadline = time.monotonic() + timeout
        try:
            while True:
                if not cleanup:
                    check_cancel()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(proc.args, timeout)
                try:
                    return proc.communicate(timeout=min(0.1, remaining))
                except subprocess.TimeoutExpired:
                    continue
        except (Cancelled, subprocess.TimeoutExpired):
            self.stop_command(proc)
            raise

    def run_command(self, argv, *, code=0, timeout=30, cleanup=False, stdout=subprocess.PIPE):
        proc = self.start_command(argv, stdout=stdout, cleanup=cleanup)
        out, err = self.wait_command(proc, timeout, cleanup=cleanup)
        result = subprocess.CompletedProcess(argv, proc.returncode, out, err)
        if code is not None:
            self.assertEqual(result.returncode, code, f'{argv}\nstdout:\n{out}\nstderr:\n{err}')
        return result

    def start_command(self, argv, *, stdout=subprocess.PIPE, cleanup=False):
        if not cleanup:
            check_cancel()
        proc = subprocess.Popen(
            argv, cwd=self.work, env=self.env, stdin=subprocess.DEVNULL,
            stdout=stdout, stderr=subprocess.PIPE, text=True,
            encoding='utf-8', errors='replace', start_new_session=True,
        )
        self.addCleanup(self.stop_command, proc)
        return proc

    def installer_command(self, name, *args):
        script = self.checkout / f'install-{name}-config.sh'
        # Substitute the lock resolver and, when requested, platform facts.
        fixture = """
source "$1"
fixture_lock=$2 fixture_kernel=$3 fixture_variant=$4
shift 4
installation_lock_path() { printf '%s\\n' "$fixture_lock"; }
if [[ -n $fixture_kernel ]]; then
    platform_facts() { printf '%s %s\\n' "$fixture_kernel" "$fixture_variant"; }
fi
main "$@"
"""
        return ['/bin/bash', '-c', fixture, script.name, str(script), str(self.lock()),
                *(self.platform_facts or ('', '')), *args]

    def run_installer(self, name, *args, code=0):
        return self.run_command(self.installer_command(name, *args), code=code)

    def copy_checkout(self):
        if self.checkout != ROOT:
            return self.checkout
        self.checkout = self.work / 'source checkout 저장소'
        self.checkout.mkdir()
        for path in ROOT.glob('install-*-config.sh'):
            shutil.copy2(path, self.checkout)
        for name in ('lib', 'manifests', 'vim', 'zsh', 'common', 'ubuntu', 'cygwin', 'synology'):
            shutil.copytree(ROOT / name, self.checkout / name)
        return self.checkout

    def assert_file_matches(self, path, relative_source, *, mode=0o644):
        self.assertFalse(path.is_symlink(), path)
        self.assertEqual(path.read_bytes(), (ROOT / relative_source).read_bytes())
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode)
        self.assertEqual((path.stat().st_uid, path.stat().st_gid), (os.getuid(), os.getgid()))

    def backup_runs(self):
        return sorted((self.home / '.dotfiles-backup').glob('run.*'))

    def lock(self):
        return self.root / 'install.lock'
