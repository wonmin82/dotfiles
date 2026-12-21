import os
import select
import shlex
import signal
import subprocess
import sys
import textwrap
import time
import unittest
from unittest.mock import patch

import support
from support import IsolatedTest, check_cancel, snapshot_tree


class Safety(IsolatedTest):
    def test_command_and_waited_descendant_exit(self):
        self.run_command([sys.executable, '-B', '-c',
                          'import os; pid = os.fork(); os._exit(0) if pid == 0 else os.waitpid(pid, 0)'])

    def test_exited_command_with_live_descendant_fails_without_signalling(self):
        release = self.fixtures / 'release'
        script = textwrap.dedent('''
            import os
            from pathlib import Path
            import sys
            import time
            if os.fork() == 0:
                os.close(1)
                os.close(2)
                end = time.monotonic() + 8
                while time.monotonic() < end and not Path(sys.argv[1]).exists():
                    time.sleep(0.02)
                os._exit(0)
        ''')
        proc = self.start_command([sys.executable, '-B', '-c', script, str(release)])
        try:
            with patch.object(support, 'cleanup_errors', []) as errors:
                with self.assertRaisesRegex(RuntimeError, 'still exists after its leader exited'):
                    self.wait_command(proc, 5)
                self.assertEqual(proc.returncode, 0)
                self.assertTrue(errors)
                self.assertTrue(self.cleanup_failed)
        finally:
            release.touch()
            support.wait_group_exit(proc.pid, timeout=4)
        self.cleanup_failed = False

    def test_unverifiable_group_is_a_cleanup_error(self):
        with patch.object(support, 'cleanup_errors', []) as errors:
            with patch('support.os.killpg', side_effect=PermissionError('probe denied')) as probe:
                with self.assertRaisesRegex(RuntimeError, 'Could not confirm cleanup'):
                    self.run_command([sys.executable, '-B', '-c', 'pass'])
                (pgid, signum), _ = probe.call_args
                self.assertEqual(signum, 0)
                self.assertEqual(probe.call_count, 1)
            self.assertTrue(errors)
            self.assertTrue(self.cleanup_failed)
        support.wait_group_exit(pgid)
        self.cleanup_failed = False

    def test_timeout_stops_owned_group(self):
        ready = self.fixtures / 'ready-pid'
        script = textwrap.dedent('''
            import os
            from pathlib import Path
            import signal
            import sys
            child = os.fork()
            if child == 0:
                os.close(1)
                os.close(2)
                signal.pause()
                os._exit(0)
            signal.signal(signal.SIGTERM, lambda *_: None)
            Path(sys.argv[1]).write_text(str(child))
            os.waitpid(child, 0)
        ''')
        proc = self.start_command([sys.executable, '-B', '-c', script, str(ready)])
        deadline = time.monotonic() + 5
        while not ready.exists():
            self.assertLess(time.monotonic(), deadline, 'process group did not start')
            time.sleep(0.02)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.wait_command(proc, 0.1)
        self.assertTrue(proc.group_checked)
        self.assertIsNotNone(proc.returncode)
        with self.assertRaises(ProcessLookupError):
            os.kill(int(ready.read_text()), 0)

    def test_unsafe_target_types_and_parent_links(self):
        external = self.work / 'outside'
        external.mkdir()
        secret = external / 'payload'
        secret.write_text('untouched')
        before = snapshot_tree(external)
        target = self.home / '.vimrc'
        target.symlink_to(secret)
        self.assertIn('symbolic link', self.run_installer('vim', '-f', code=1).stderr)
        target.unlink()
        target.mkdir()
        self.assertIn('unsupported file type', self.run_installer('vim', code=1).stderr)
        target.rmdir()
        os.mkfifo(target)
        self.assertIn('unsupported file type', self.run_installer('vim', code=1).stderr)
        target.unlink()
        (self.home / '.vim').symlink_to(external, target_is_directory=True)
        self.assertIn('Unsafe parent', self.run_installer('vim', '-f', code=1).stderr)
        self.assertEqual(before, snapshot_tree(external))
        self.assertFalse((self.home / '.vimrc.local').exists())

    @unittest.skipIf(os.geteuid() == 0, 'root bypasses Unix directory write permission bits')
    def test_target_write_permission_is_checked_in_dry_run_and_apply(self):
        directory = self.home / '.vim'
        directory.mkdir(mode=0o500)
        self.addCleanup(directory.chmod, 0o700)
        before = snapshot_tree(self.home)
        for args in ((), ('--dry-run',)):
            self.assertIn('Insufficient permissions', self.run_installer('vim', *args, code=1).stderr)
        self.assertEqual(before, snapshot_tree(self.home))

    def test_stage_and_replacement_failures_clean_up_and_report_partial_work(self):
        self.simulate_platform('Linux', distro='synology')
        self.mock_command('mktemp', """
if [[ $1 == -d && $2 == */.dotfiles-stage.* ]]; then exit 7; fi
exec /usr/bin/mktemp "$@"
""")
        self.assertIn('Cannot stage', self.run_installer('synology', code=1).stderr)
        self.assertFalse(self.lock().exists())
        self.assertFalse(list(self.home.glob('.dotfiles-stage.*')))

        (self.bin / 'mktemp').unlink()
        (self.bin / 'mktemp').symlink_to('/usr/bin/mktemp')
        self.mock_command('cp', 'exit 7')
        self.assertIn('Cannot stage', self.run_installer('synology', code=1).stderr)
        self.assertFalse(list(self.home.glob('.dotfiles-stage.*')))
        self.assertFalse(self.lock().exists())
        (self.bin / 'cp').unlink()
        (self.bin / 'cp').symlink_to('/bin/cp')

        target = self.home / '.wgetrc'
        target.write_text('keep this original')
        self.mock_command('mv', 'exit 7')
        result = self.run_installer('synology', '-f', code=1)
        self.assertIn('Cannot replace', result.stderr)
        installed = {
            '.local/libexec/dotfiles/theme_assets.py': 'zsh/runtime/commands/theme_assets.py',
            '.local/libexec/dotfiles/pager_colors.py': 'zsh/runtime/commands/pager_colors.py',
            '.local/libexec/dotfiles/pager-colors.sh': 'common/pager-colors.sh',
            '.gitconfig.local': 'common/.gitconfig.local',
            '.gitconfig': 'common/.gitconfig',
        }
        self.assertIn(f'New: {len(installed)}\n', result.stdout)
        self.assertNotIn('[OK]', result.stdout)
        for destination, source in installed.items():
            self.assert_file_matches(self.home / destination, source)
        self.assertFalse((self.home / '.curlrc').exists())
        self.assertFalse((self.home / '.tmux.conf').exists())
        self.assertEqual(target.read_text(), 'keep this original')
        self.assertEqual((self.backup_runs()[0] / 'home/.wgetrc').read_text(), target.read_text())
        self.assertFalse(self.lock().exists())
        self.assertFalse(list(self.home.glob('.dotfiles-stage.*')))

    def test_file_edited_after_backup_is_preserved(self):
        target = self.home / '.vimrc'
        target.write_text('first content')
        self.mock_command('mktemp', f"""
if [[ $1 == -d && $2 == */.dotfiles-stage.* ]]; then
    printf 'externally edited after backup' > {shlex.quote(str(target))}
fi
exec /usr/bin/mktemp "$@"
""")
        result = self.run_installer('vim', '-f', code=1)
        self.assertIn('Target changed after planning', result.stderr)
        self.assertEqual(target.read_text(), 'externally edited after backup')
        self.assertEqual((self.backup_runs()[0] / 'home/.vimrc').read_text(), 'first content')
        self.assertFalse(self.lock().exists())
        self.assertFalse(list(self.home.rglob('.dotfiles-stage.*')))

    def test_no_clobber_when_file_appears_at_publication(self):
        target = self.home / '.vimrc.local'
        self.mock_command('ln', f"""
printf 'concurrent data' > {shlex.quote(str(target))}
exec /bin/ln "$@"
""")
        result = self.run_installer('vim', '-f', code=1)
        self.assertIn('Cannot publish new file', result.stderr)
        self.assertEqual(target.read_text(), 'concurrent data')
        self.assertFalse((self.home / '.vimrc').exists())
        self.assertFalse(list(self.home.rglob('.dotfiles-stage.*')))

    def hold_installer_in_stage(self):
        ready = self.fixtures / 'ready'
        resume = self.fixtures / 'resume'
        for fifo in (ready, resume):
            os.mkfifo(fifo)
        ready_fd = os.open(ready, os.O_RDWR | os.O_NONBLOCK)
        resume_fd = os.open(resume, os.O_RDWR | os.O_NONBLOCK)
        self.addCleanup(os.close, ready_fd)
        self.addCleanup(os.close, resume_fd)
        # Pause only on the first stage after the temp directory was returned.
        marker = shlex.quote(str(self.fixtures / 'paused'))
        self.mock_command('cp', f"""
if [[ ! -f {marker} ]]; then
    touch {marker}
    printf . > {shlex.quote(str(ready))}
    read -r _ < {shlex.quote(str(resume))}
fi
exec /bin/cp "$@"
""")
        proc = self.start_command(self.installer_command('vim'))

        deadline = time.monotonic() + 10
        while not select.select([ready_fd], [], [], 0.1)[0]:
            check_cancel()
            self.assertLess(time.monotonic(), deadline, 'installer did not reach staging')
        self.assertEqual(os.read(ready_fd, 1), b'.')
        return proc, resume_fd

    def test_same_and_overlapping_installers_share_lock(self):
        if os.geteuid() == 0:
            self.skipTest('the macOS installer requires a regular user')
        self.simulate_platform('Darwin')
        proc, resume = self.hold_installer_in_stage()
        identity = self.lock().stat().st_ino
        for name in ('vim', 'mac'):
            result = self.run_installer(name, code=1)
            self.assertIn('Cannot acquire installation lock', result.stderr)
            self.assertEqual(self.lock().stat().st_ino, identity)
        self.run_installer('mac', '--dry-run')
        os.write(resume, b'continue\n')
        stdout, stderr = self.wait_command(proc, 25)
        self.assertEqual(proc.returncode, 0, stdout + stderr)
        self.assertFalse(self.lock().exists())

    def test_sigint_and_sigterm_remove_own_stage_and_lock(self):
        for sig, expected in ((signal.SIGINT, 130), (signal.SIGTERM, 143)):
            with self.subTest(sig=sig):
                proc, _ = self.hold_installer_in_stage()
                self.signal_command(proc, sig)
                stdout, stderr = self.wait_command(proc, 10)
                self.assertEqual(proc.returncode, expected, stdout + stderr)
                self.assertFalse(self.lock().exists())
                self.assertFalse(list(self.home.rglob('.dotfiles-stage.*')))
                for filename in ('ready', 'resume', 'paused'):
                    (self.fixtures / filename).unlink()

    def test_directory_appearing_at_rename_never_contains_the_stage_file(self):
        self.simulate_platform('Linux', distro='synology')
        target = self.home / '.gitconfig'
        target.write_text('original')
        self.mock_command('mv', f"""
/bin/mv -- {shlex.quote(str(target))} {shlex.quote(str(self.work / 'external-copy'))}
mkdir {shlex.quote(str(target))}
exec /bin/mv "$@"
""")
        result = self.run_installer('synology', '--force', code=1)
        self.assertIn('Cannot replace', result.stderr)
        self.assertTrue(target.is_dir())
        self.assertEqual(list(target.iterdir()), [])
        self.assertEqual((self.backup_runs()[0] / 'home/.gitconfig').read_text(), 'original')
        self.assertFalse(self.lock().exists())
        self.assertFalse(list(self.home.glob('.dotfiles-stage.*')))
