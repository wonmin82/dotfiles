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
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = (
    'awk', 'bash', 'cat', 'chgrp', 'chmod', 'cmp', 'cp', 'cut', 'date', 'dirname',
    'env', 'getent', 'grep', 'head', 'id', 'infocmp', 'ln', 'mkdir', 'mkfifo',
    'mktemp', 'mv', 'ps', 'readlink', 'rm', 'rmdir', 'sed', 'sh', 'sleep', 'sort',
    'stat', 'stty', 'tail', 'touch', 'tr', 'uname', 'wc', 'which', 'whoami',
)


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
        temp = tempfile.TemporaryDirectory(prefix='dotfiles-test-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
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

    def mock_command(self, name, body):
        path = self.bin / name
        path.unlink(missing_ok=True)
        path.write_text('#!/bin/bash\nset -euo pipefail\n' + body + '\n')
        path.chmod(0o755)
        return path

    def simulate_platform(self, kernel, *, distro='linux'):
        if kernel == 'Linux':
            checkout = self.copy_checkout()
            release = self.fixtures / 'os-release'
            release.write_text(f'ID="{distro}"\n')
            marker = self.fixtures / 'synoinfo.conf'
            if distro == 'synology':
                marker.touch()
                self.mock_command('getent', 'printf "%s\\n" "user:x:1:1::/home/user:/bin/sh"')
            else:
                marker.unlink(missing_ok=True)
            original = (ROOT / 'lib/install-platform.sh').read_text()
            (checkout / 'lib/install-platform.sh').write_text(
                original.replace('/etc/os-release', shlex.quote(str(release)))
                .replace('/etc/synoinfo.conf', shlex.quote(str(marker)))
            )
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

    def run_command(self, argv, *, code=0, timeout=30):
        with self.start_command(argv) as proc:
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                stdout, stderr = proc.communicate()
                self.fail(f'{argv} timed out\nstdout:\n{stdout}\nstderr:\n{stderr}')
        result = subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)
        self.assertEqual(result.returncode, code, f'{argv}\nstdout:\n{stdout}\nstderr:\n{stderr}')
        return result

    def start_command(self, argv):
        return subprocess.Popen(
            argv, cwd=self.work, env=self.env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding='utf-8', errors='replace', start_new_session=True,
        )

    def installer_command(self, name, *args):
        return ['/bin/bash', str(self.checkout / f'install-{name}-config.sh'), *args]

    def run_installer(self, name, *args, code=0):
        return self.run_command(self.installer_command(name, *args), code=code)

    def copy_checkout(self):
        if self.checkout != ROOT:
            return self.checkout
        self.checkout = self.work / 'source checkout 저장소'
        self.checkout.mkdir()
        for path in ROOT.glob('install-*-config.sh'):
            shutil.copy2(path, self.checkout)
        for name in ('lib', 'vim', 'zsh', 'common', 'ubuntu', 'cygwin', 'synology'):
            shutil.copytree(ROOT / name, self.checkout / name)
        return self.checkout

    def assert_file_matches(self, path, relative_source):
        self.assertFalse(path.is_symlink(), path)
        self.assertEqual(path.read_bytes(), (ROOT / relative_source).read_bytes())
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)
        self.assertEqual((path.stat().st_uid, path.stat().st_gid), (os.getuid(), os.getgid()))

    def backup_runs(self):
        return sorted((self.home / '.dotfiles-backup').glob('run.*'))

    def lock(self):
        return Path(f'/tmp/.dotfiles-install-{os.geteuid()}.lock')
