import re
import subprocess
import tempfile

from support import IsolatedTest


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
        socket_dir = tempfile.TemporaryDirectory(dir='/tmp', prefix='df-tmux-')
        self.addCleanup(socket_dir.cleanup)
        socket = f'{socket_dir.name}/socket'
        invocation = [tmux, '-S', socket, '-f', str(self.home / '.tmux.conf')]
        self.run_command(invocation + ['new-session', '-d', '-s', 'dotfiles', 'sleep 60'])

        def stop_server():
            subprocess.run(invocation + ['kill-server'], env=self.env, cwd=self.work,
                           capture_output=True, timeout=10)

        self.addCleanup(stop_server)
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
