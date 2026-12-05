import os
from pathlib import Path
import re
import stat
import tempfile
import time

from support import IsolatedTest, check_cancel


class TmuxRegression(IsolatedTest):
    def launch(self, platform_name, *, has_monitor=False, terminfo=True):
        tmux = self.require_command('tmux')
        kernel = 'Darwin' if platform_name == 'mac' else 'Linux'
        self.simulate_platform(kernel, distro=platform_name)
        if has_monitor:
            self.mock_command('tmux-mem-cpu-load', "printf 'monitored\\n'")
        if not terminfo:
            self.mock_command('infocmp', 'exit 1')
        elif platform_name != 'mac':
            self.mock_command('infocmp', '[[ $1 == tmux-256color ]]')
        self.run_installer(platform_name)
        socket_dir = Path(tempfile.mkdtemp(dir='/tmp', prefix='df-tmux-'))
        directory_info = socket_dir.lstat()
        socket = socket_dir / 'socket'
        owner = socket_dir.name
        invocation = [tmux, '-S', str(socket)]
        starting = False
        identity = None

        def identify(*, cleanup=False):
            info = socket.lstat()
            self.assertTrue(stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid())
            query = self.run_command(invocation + ['display-message', '-p', '#{@dotfiles-test-owner} #{pid}'],
                                     timeout=4, cleanup=cleanup)
            token, pid = query.stdout.split()
            self.assertEqual(token, owner)
            self.assertGreater(int(pid), 1)
            return int(pid), info

        def stop_server():
            try:
                self.assertTrue(os.path.samestat(directory_info, socket_dir.lstat()))
                if starting:
                    pid, info = identify(cleanup=True)
                    if identity is not None:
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
                    try:
                        remaining = socket.lstat()
                    except FileNotFoundError:
                        pass
                    else:
                        self.assertTrue(os.path.samestat(info, remaining))
                        socket.unlink()
                socket_dir.rmdir()
            except Exception as error:
                self.cleanup_error(f'tmux cleanup unconfirmed at {socket}: {error}')

        self.addCleanup(stop_server)
        recovery = self.root / 'tmux-socket'
        recovery.write_text(f'{socket}\nowner={owner}\n')
        config = self.fixtures / 'tmux.conf'
        settings = f'set -s exit-empty off\nset -g @dotfiles-test-owner {owner}\n'
        config.write_bytes(settings.encode() + (self.home / '.tmux.conf').read_bytes())
        check_cancel()
        starting = True
        # Finish the bounded startup handshake so cleanup can confirm ownership.
        self.run_command(invocation + ['-f', str(config), 'new-session', '-d', '-s', 'dotfiles', ''],
                         timeout=5, cleanup=True)
        identity = identify(cleanup=True)
        with recovery.open('a') as record:
            record.write(f'pid={identity[0]}\n')
        check_cancel()
        return lambda *args: self.run_command(invocation + list(args)).stdout.strip()

    def test_common_config_and_monitor(self):
        query = self.launch('ubuntu', has_monitor=True)
        version = re.search(r'(\d+)\.(\d+)', query('display-message', '-p', '#{version}'))
        self.assertIsNotNone(version)
        terminal = 'tmux-256color' if tuple(map(int, version.groups())) >= (3, 2) else 'screen-256color'
        self.assertEqual(query('show-options', '-gv', 'default-terminal'), terminal)
        self.assertIn('tmux-mem-cpu-load', query('show-options', '-gv', 'status-right'))
        self.assertIn('copy-mode', query('list-keys'))

    def test_common_fallbacks_and_macos_passthrough(self):
        query = self.launch('mac', terminfo=False)
        self.assertEqual(query('show-options', '-gv', 'default-terminal'), 'screen-256color')
        self.assertNotIn('tmux-mem-cpu-load', query('show-options', '-gv', 'status-right'))
        version = re.search(r'(\d+)\.(\d+)', query('display-message', '-p', '#{version}'))
        if version and tuple(map(int, version.groups())) >= (3, 3):
            self.assertEqual(query('show-options', '-gwv', 'allow-passthrough'), 'on')

    def test_synology_term_and_key_bindings(self):
        query = self.launch('synology')
        self.assertEqual(query('show-options', '-gv', 'default-terminal'), 'screen-256color')
        self.assertIn('select-pane', query('list-keys'))
        self.assertNotIn('tmux-mem-cpu-load', query('show-options', '-gv', 'status-right'))
