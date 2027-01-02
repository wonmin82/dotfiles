"""Isolated homes and a small, explicit PATH for installer and runtime tests."""

import hashlib
import json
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
    'awk', 'bash', 'cat', 'chgrp', 'chmod', 'cksum', 'cmp', 'cp', 'cut', 'date', 'dirname',
    'env', 'find', 'getent', 'grep', 'head', 'id', 'infocmp', 'ln', 'mkdir', 'mkfifo',
    'mktemp', 'mv', 'ps', 'readlink', 'rm', 'rmdir', 'sed', 'sh', 'sleep', 'sort',
    'stat', 'stty', 'tail', 'touch', 'tr', 'uname', 'wc', 'which', 'whoami',
)


cancel_signal = 0
cancel_path = None
cancel_deadline = None
cleanup_errors = []
MODULE_GRACE = 35
COMPLETION_MARGIN = 4


class Cancelled(Exception):
    pass


def request_cancel(signum, _frame):
    global cancel_signal
    cancel_signal = cancel_signal or signum


def cancellation():
    global cancel_deadline
    if not cancel_signal and cancel_path is not None:
        try:
            fields = cancel_path.read_text(encoding='ascii').split()
        except FileNotFoundError:
            pass
        else:
            if fields and fields[0] in ('2', '15'):
                request_cancel(int(fields[0]), None)
                if len(fields) == 2:
                    cancel_deadline = float(fields[1])
    return cancel_signal


def cleanup_deadline():
    deadline = time.monotonic() + MODULE_GRACE
    if cancel_deadline is not None:
        deadline = min(deadline, cancel_deadline - COMPLETION_MARGIN)
    return deadline


def publish_cancel(path, signum, deadline):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(f'{int(signum)} {deadline}\n', encoding='ascii')
    temporary.replace(path)


def wait_group_exit(pgid, *, timeout=1):
    """Probe a group after reaping its leader without delivering a signal."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return
        if time.monotonic() >= deadline:
            raise RuntimeError(f'Process group {pgid} still exists after its leader exited')
        time.sleep(0.05)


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

    def case_alias(self, directory, label):
        """Probe the fixture volume, never the host OS name."""
        alternate = directory.with_name(directory.name.swapcase())
        self.assertNotEqual(directory, alternate)
        if alternate.exists():
            self.assertTrue(directory.samefile(alternate))
            print(f'{label}: case-insensitive (samefile)', flush=True)
            return True
        print(f'{label}: case-sensitive (distinct control)', flush=True)
        return False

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

    def confirm_command_exit(self, proc):
        if proc.group_checked:
            return
        proc.group_checked = True
        try:
            wait_group_exit(proc.pid)
        except (OSError, RuntimeError) as error:
            self.cleanup_error(f'Could not confirm cleanup of group {proc.pid} ({proc.args}): {error}')
        if proc.runner_paths is None:
            return
        _, result_path = proc.runner_paths
        try:
            record = json.loads(result_path.read_text(encoding='utf-8'))
            outcomes = {'PASSED': (0,), 'FAILED': (1,), 'ERROR': (1,), 'CANCELLED': (130, 143)}
            if (type(record['exit_code']) is not int or record['exit_code'] != proc.returncode
                    or proc.returncode not in outcomes.get(record['outcome'], ())):
                raise ValueError('Runner completion disagrees with its process exit status')
            if record['cleanup_confirmed'] is not True:
                raise ValueError('Runner did not confirm its worker cleanup')
        except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
            self.cleanup_error(f'Nested Runner PID {proc.pid}, result {result_path}: {error}')

    def stop_command(self, proc):
        if proc.group_checked:
            return
        if proc.returncode is None:
            try:
                grace = 3
                if proc.runner_paths is None:
                    self.signal_command(proc, signal.SIGTERM)
                else:
                    marker, _ = proc.runner_paths
                    signum = cancellation() or signal.SIGTERM
                    deadline = cleanup_deadline() - COMPLETION_MARGIN
                    publish_cancel(marker, signum, deadline)
                    grace = max(0, deadline - time.monotonic())
                proc.communicate(timeout=grace)
            except subprocess.TimeoutExpired:
                try:
                    self.signal_command(proc, signal.SIGKILL)
                    proc.communicate(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    pass
                finally:
                    if proc.runner_paths is not None:
                        proc.group_checked = True
                    self.cleanup_error(f'Graceful shutdown unconfirmed for PID {proc.pid}: {proc.args}')
            except OSError as error:
                if proc.runner_paths is not None:
                    proc.group_checked = True
                self.cleanup_error(f'Could not stop PID {proc.pid} ({proc.args}): {error}')
        self.confirm_command_exit(proc)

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
                    output = proc.communicate(timeout=min(0.1, remaining))
                except subprocess.TimeoutExpired:
                    continue
                self.confirm_command_exit(proc)
                return output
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

    def start_command(self, argv, *, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                      text=True, cleanup=False, runner_paths=None):
        if not cleanup:
            check_cancel()
        proc = subprocess.Popen(
            argv, cwd=self.work, env=self.env, stdin=stdin,
            stdout=stdout, stderr=subprocess.PIPE, text=text,
            encoding='utf-8' if text else None, errors='replace' if text else None,
            start_new_session=True,
        )
        proc.group_checked = False
        proc.runner_paths = runner_paths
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
        for name in ('lib', 'manifests', 'vim', 'zsh', 'common', 'ubuntu'):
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
