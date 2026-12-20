import os
from pathlib import Path
import pty
import re
import shlex
import stat
import tempfile
import time

from support import IsolatedTest, check_cancel


class TmuxRegression(IsolatedTest):
    def launch(self, platform_name, *, has_monitor=False, terminfo=True, pane_command=('',)):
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
        self.run_command(invocation + ['-f', str(config), 'new-session', '-d', '-s', 'dotfiles', *pane_command],
                         timeout=5, cleanup=True)
        identity = identify(cleanup=True)
        with recovery.open('a') as record:
            record.write(f'pid={identity[0]}\n')
        check_cancel()
        return lambda *args: self.run_command(invocation + list(args)).stdout.strip()

    def assert_title_options(self, query, *, pane_border=True):
        self.assertEqual(query('show-options', '-gwv', 'automatic-rename'), 'on')
        self.assertEqual(query('show-options', '-gwv', 'allow-rename'), 'off')
        if pane_border:
            self.assertEqual(query('show-options', '-gwv', 'pane-border-status'), 'top')
            self.assertEqual(query('show-options', '-gwv', 'pane-border-format'), '#{pane_title}')
        self.assertEqual(query('show-options', '-gv', 'set-titles'), 'on')
        self.assertEqual(query('show-options', '-gv', 'set-titles-string'), '#S:#I:#W')

    def test_common_config_and_monitor(self):
        query = self.launch('ubuntu', has_monitor=True)
        version = re.search(r'(\d+)\.(\d+)', query('display-message', '-p', '#{version}'))
        self.assertIsNotNone(version)
        terminal = 'tmux-256color' if tuple(map(int, version.groups())) >= (3, 2) else 'screen-256color'
        self.assertEqual(query('show-options', '-gv', 'default-terminal'), terminal)
        self.assertIn('tmux-mem-cpu-load', query('show-options', '-gv', 'status-right'))
        self.assertIn('copy-mode', query('list-keys'))
        self.assert_title_options(query, pane_border=tuple(map(int, version.groups())) >= (2, 3))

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
        self.assert_title_options(query)

    def test_vim_rgb_follows_native_tmux_clients(self):
        vim = self.require_command('vim')
        tmux = self.require_command('tmux')
        self.run_installer('vim')
        self.add_command('tmux')
        self.env['TERM'] = 'xterm-256color'
        (self.home / '.vimrc.local').write_text('let g:dotvim_auto_install_plugins = 0\n')
        # Create the usual Vim runtime directories before starting a detached
        # Vim so a first-run hit-enter prompt cannot consume terminal input.
        vimrc = str(self.home / '.vimrc')
        self.run_command([vim, '-N', '-es', '-i', 'NONE', '-n', '-U', 'NONE', '-u', vimrc, '+qall!'])
        query = self.launch('ubuntu', pane_command=('/bin/sh',))
        version = re.search(r'(\d+)\.(\d+)', query('display-message', '-p', '#{version}'))
        if version is None or tuple(map(int, version.groups())) < (3, 2):
            return
        socket = (self.root / 'tmux-socket').read_text().splitlines()[0]
        report = self.fixtures / 'vim-rgb'
        script = self.fixtures / 'check.vim'
        self.env['FIXTURE_REPORT'] = str(report)
        query('set-environment', '-t', 'dotfiles', 'FIXTURE_REPORT', str(report))
        script.write_text("call writefile([exists('+termguicolors') && &termguicolors ? 'yes' : 'no'],"
                          " $FIXTURE_REPORT)\nqall!\n")
        args = [vim, '-N', '-X', '-i', 'NONE', '-n', '-U', 'NONE', '-u', vimrc, '-S', str(script)]

        def verify(expected):
            report.unlink(missing_ok=True)
            query('respawn-pane', '-k', '-t', 'dotfiles', '/bin/sh', '-c',
                  shlex.join(args) + '; /bin/sleep 30')
            deadline = time.monotonic() + 5
            while not report.exists() and time.monotonic() < deadline:
                time.sleep(0.025)
            self.assertTrue(report.exists(), query('capture-pane', '-p', '-t', 'dotfiles'))
            self.assertEqual(report.read_text().strip(), expected)

        verify('no')
        pid, master = pty.fork()
        if pid == 0:
            os.execve(tmux, [tmux, '-S', socket, '-T', 'RGB', 'attach-session', '-t', 'dotfiles'],
                      self.env)
        try:
            deadline = time.monotonic() + 5
            while not query('list-clients', '-t', 'dotfiles') and time.monotonic() < deadline:
                time.sleep(0.025)
            self.assertIn('RGB', query('list-clients', '-t', 'dotfiles', '-F', '#{client_termfeatures}'))
            version_info = self.run_command([vim, '--version']).stdout
            expected = 'yes' if '+termguicolors' in version_info and '+job' in version_info else 'no'
            verify(expected)
        finally:
            os.close(master)
            os.waitpid(pid, 0)

    def test_window_names_and_pane_titles_are_independent(self):
        query = self.launch('ubuntu', pane_command=('/bin/bash', '--noprofile', '--norc'))

        def wait_for(pane, field, expected):
            deadline = time.monotonic() + 5
            while True:
                value = query('display-message', '-p', '-t', pane, field)
                if value == expected:
                    return
                if time.monotonic() >= deadline:
                    self.assertEqual(value, expected, f'{pane} {field}')
                time.sleep(0.05)

        first = query('display-message', '-p', '-t', 'dotfiles:1.1', '#{pane_id}')
        second = query('split-window', '-d', '-P', '-F', '#{pane_id}', '-t', first, '/bin/sh')
        sleeping = query('split-window', '-dh', '-P', '-F', '#{pane_id}', '-t', first, '/bin/sleep', '30')
        # Select the pane after its process has started to trigger auto naming.
        wait_for(sleeping, '#{pane_current_command}', 'sleep')
        query('select-pane', '-t', sleeping)
        wait_for(sleeping, '#{window_name}', 'sleep')
        wait_for(first, '#{pane_current_command}', 'bash')
        query('select-pane', '-t', first)
        wait_for(first, '#{window_name}', 'bash')
        for pane, title in ((first, 'first-pane'), (second, 'second-pane')):
            # ESC k tries to rename the window. OSC 2 then sets that pane's title.
            query('send-keys', '-t', pane, '-l', rf"printf '\033kblocked\033\\\033]2;{title}\033\\'")
            query('send-keys', '-t', pane, 'Enter')
            wait_for(pane, '#{pane_title}', title)
        self.assertEqual(query('display-message', '-p', '-t', first, '#{window_name}'), 'bash')
        self.assertEqual(query('display-message', '-p', '-t', first, '#{pane_title}'), 'first-pane')
        self.assertEqual(query('display-message', '-p', '-t', second, '#{pane_title}'), 'second-pane')

        window = query('display-message', '-p', '-t', first, '#{window_id}')
        query('rename-window', '-t', window, 'manual-window')
        query('select-pane', '-t', first, '-T', 'manual-pane')
        self.assertEqual(query('display-message', '-p', '-t', first, '#{window_name}'), 'manual-window')
        self.assertEqual(query('display-message', '-p', '-t', first, '#{pane_title}'), 'manual-pane')
        self.assertEqual(query('display-message', '-p', '-t', second, '#{pane_title}'), 'second-pane')
