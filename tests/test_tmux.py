import re
import shlex
import sys
import time

from tmux_support import Client, TmuxTest


class TmuxRegression(TmuxTest):
    def test_startup_and_reload_errors(self):
        broken = self.fixtures / 'broken.conf'
        broken.write_text('if-shell true {\n')
        self.start(broken, malformed=True)
        self.expect('pane_mode', 'view-mode')
        self.until(self.client.read, lambda _: 'syntax error' in self.client.raw)
        self.assertIn(str(broken), self.client.raw)
        self.assertEqual(self.field('@dotfiles-test-owner'), self.owner)
        self.client.close(self)
        self.stop()
        self.assertFalse(self.socket.exists())
        self.launch('ubuntu')
        result = self.run_command([*self.invocation, 'source-file', str(broken)], code=1)
        self.assertIn('syntax error', result.stdout + result.stderr)
        self.assertIn(str(broken), result.stdout + result.stderr)

    def test_installed_config(self):
        q = self.launch('mac' if sys.platform == 'darwin' else 'ubuntu')
        print(f'Isolated tmux server {self.version} ({self.tmux})', flush=True)
        self.assertEqual(q('show-options', '-sv', 'escape-time'), '10')
        self.assertEqual(q('show-options', '-gv', 'status-interval'), '2')
        self.assert_title_options(q)
        lookup = self.run_command(['infocmp', 'tmux-256color'], code=None)
        supported = lookup.returncode == 0
        if sys.platform == 'darwin':
            system = self.run_command(['/usr/bin/infocmp', 'tmux-256color'], code=None)
            supported = supported and system.returncode == 0
        self.check_term('tmux-256color' if supported else 'screen-256color')

    def test_term_and_platform_options(self):
        for platform in ('ubuntu', 'mac', 'synology'):
            conditions = [(True, True), (False, True), (None, True)]
            if platform == 'mac':
                conditions += [(True, False), (True, None)]
            for standard, system in conditions:
                with self.subTest(platform=platform, standard=standard, system=system):
                    config = self.configure(platform, standard=standard, system=system)
                    q = self.start(config)
                    for stage in range(3):
                        with self.subTest(load=stage):
                            if stage:
                                self.reload(config)
                            self.assert_title_options(q)
                            self.check_term('tmux-256color' if standard and system else 'screen-256color')
                            if self.version.startswith('3.2'):
                                self.assertNotIn('allow-passthrough', q('show-options', '-gw'))
                            else:
                                self.assertEqual(q('show-options', '-gwv', 'allow-passthrough'),
                                                 'on' if platform == 'mac' else 'off')
                    self.client.close(self)
                    self.stop()

    def assert_title_options(self, query):
        for key, value in [('automatic-rename', 'on'), ('allow-rename', 'off'),
                           ('pane-border-status', 'top'), ('pane-border-format', '#{pane_title}')]:
            self.assertEqual(query('show-options', '-gwv', key), value)
        self.assertEqual(query('show-options', '-gv', 'set-titles'), 'on')
        self.assertEqual(query('show-options', '-gv', 'set-titles-string'), '#S:#I:#W')


class Status(TmuxTest):
    clock = r'\| [1-9]:[0-5]\d [AP]M\||\|1[012]:[0-5]\d [AP]M\|'

    def setUp(self):
        super().setUp()
        self.session = 'primal-zone'
        self.tools = self.root / 'tools'
        self.tools.mkdir()
        self.log = self.tmp / 'calls'
        self.log.touch()
        self.data = self.tmp / 'data'
        self.data.write_text('METRIC_A\n')
        self.tool = self.tools / 'tmux-mem-cpu-load'
        self.env['PATH'] = f'{self.tools}:{self.bin}'

    def monitor(self, body='cat "$TMPDIR/data"'):
        self.mock_command(self.tool.name, 'echo "$*" >> "$TMPDIR/calls"\n' + body).replace(self.tool)

    def gated_monitor(self):
        self.monitor("""for ((i=0; i<400; i++)); do
    if [[ ! -e $TMPDIR/hold ]]; then
        cat "$TMPDIR/data"
        exit
    fi
    sleep .05
done
exit 1""")
        return self.tmp / 'hold'

    def calls(self):
        lines = self.log.read_text().splitlines()
        for line in lines:
            self.assertEqual(line, '--interval 2 --averages-count 0')
        return len(lines)

    def check_line(self, line, metric=None):
        self.assertEqual(len(re.findall(self.clock, line)), 1, line)
        self.assertRegex(line, r'\d+:[^| ]+\*')
        self.assertNotRegex(line, r"<['\"]|not ready|ERROR|\|\|")
        right = re.split(r' {2,}(?=\|)', line)[-1]
        expected = '' if metric is None else r'\|' + re.escape(metric)
        self.assertRegex(right, '^' + expected + '(?:' + self.clock + ')$')
        self.assertEqual(line.count('METRIC_'), (metric or '').count('METRIC_'))

    def screen(self, metric=None, client=None):
        # A queued pre-resize frame can still contain the old clock.
        line = self.until((client or self.client).read,
                          lambda s: re.search(f'(?:{self.clock})$', s) and (metric is None or metric in s))
        self.check_line(line, metric)
        return line

    def refreshes(self, initial, *, no_starts=None, metric=None, cycles=2):
        # A seconds field on the current window changes on actual redraws.
        # No commands, input, forced refreshes or resizes during observation.
        previous = re.search(r'~(\d\d)~', initial)[1]
        for _ in range(cycles):
            started = time.monotonic()

            def changed(line):
                nonlocal previous
                self.check_line(line, metric)
                if no_starts is not None:
                    self.assertEqual(self.calls(), no_starts)
                tick = re.search(r'~(\d\d)~', line)
                if not tick or tick[1] == previous:
                    return False
                previous = tick[1]
                return time.monotonic() - started >= 1.5

            self.until(self.client.read, changed, timeout=6)

    def fixed_time(self):
        fmt = self.query('show-options', '-gv', 'status-right')
        self.assertEqual(fmt.count('%l:%M %p'), 1)
        code = """import datetime, sys
for hour in (7, 19):
    print(datetime.datetime(2025, 1, 1, hour, 15).strftime(sys.argv[1]).lstrip())
"""
        run = self.run_command(['env', 'LC_ALL=C', sys.executable, '-B', '-c', code,
                                re.search('%l:%M %p', fmt)[0]])
        self.assertEqual(run.stdout.splitlines(), ['7:15 AM', '7:15 PM'])

    def test_platforms_and_clock(self):
        for platform in ('mac', 'ubuntu', 'synology'):
            with self.subTest(platform=platform):
                self.log.write_text('')
                self.monitor()
                config = self.configure(platform)
                q = self.start(config, timer=True)
                self.assertEqual(q('show-options', '-gv', 'status-interval'), '2')
                self.check_term('tmux-256color')
                if platform == 'synology':
                    self.assertNotIn(self.tool.name, q('show-options', '-gv', 'status-right'))
                    self.refreshes(self.screen(), no_starts=0)
                else:
                    self.screen('METRIC_A')
                    self.assertGreater(self.calls(), 0)
                    for stage in (1, 2):
                        self.reload(config)
                        q('rename-window', f'load{stage}')
                        line = self.until(self.client.read, lambda s: f'load{stage}*' in s)
                        self.check_line(line, 'METRIC_A')
                self.fixed_time()
                self.client.close(self)
                self.stop()
                self.tool.unlink()
                self.log.write_text('')
                self.start(config)
                for stage in range(3):
                    if stage:
                        self.reload(config)
                    self.assertNotIn(self.tool.name, q('show-options', '-gv', 'status-right'))
                    self.fixed_time()
                    self.screen()
                    self.assertEqual(self.calls(), 0)
                self.client.close(self)
                self.stop()

    def test_unknown_platform(self):
        self.monitor()
        config = self.configure('ubuntu')
        for body in (None, 'exit 1', 'echo Linux; exit 1', 'echo Darwin; exit 1', 'echo', 'echo FreeBSD'):
            with self.subTest(uname=body):
                if body is None:
                    (self.bin / 'uname').unlink()
                else:
                    self.mock_command('uname', body)
                q = self.start(config)
                root = q('list-keys', '-T', 'root')
                for key in ('C-M-Left', 'C-M-Right', 'C-M-Up', 'C-M-Down', 'C-S-Left', 'C-S-Right'):
                    self.assertRegex(root, rf'root\s+{key}\s+(?:select-pane|previous-window|next-window)')
                self.assertNotRegex(root, r'root\s+(?:M-[hjkl]|M-(?:Left|Right|Up|Down)|S-(?:Left|Right))\s')
                self.assertNotIn('allow-passthrough on', q('show-options', '-gw'))
                self.check_term('screen-256color')
                self.assertNotIn(self.tool.name, q('show-options', '-gv', 'status-right'))
                self.screen()
                self.assertEqual(self.calls(), 0)
                self.client.close(self)
                self.stop()

    def test_platform_recovery(self):
        self.monitor()
        for platform in ('synology', 'mac'):
            with self.subTest(platform=platform):
                config = self.configure(platform)
                uname = self.bin / 'uname'
                saved = self.tmp / 'saved-uname'
                q = self.start(config, timer=True)
                metric = 'METRIC_A' if platform == 'mac' else None
                self.screen(metric)
                root = q('list-keys', '-T', 'root')
                options = q('show-options', '-gw')
                self.check_term('tmux-256color')
                q('bind-key', '-n', 'C-S-Up', 'display-message', 'private')
                private_keys = q('list-keys', '-T', 'root')
                uname.rename(saved)
                self.reload(config)
                self.assertEqual(q('list-keys', '-T', 'root'), private_keys)
                self.check_term('screen-256color')
                self.assertIn('private', q('list-keys', '-T', 'root', 'C-S-Up'))
                self.assertNotIn(self.tool.name, q('show-options', '-gv', 'status-right'))
                line = self.until(self.client.read, lambda s: 'METRIC_A' not in s)
                self.check_line(line)
                count = self.calls()
                if platform == 'synology':
                    self.assertTrue(self.marker.is_file())
                    self.assertEqual(count, 0)
                    self.refreshes(line, no_starts=0)
                    q('unbind-key', '-n', 'C-S-Up')
                saved.rename(uname)
                self.reload(config)
                self.assertEqual(q('list-keys', '-T', 'root'), root)
                self.assertEqual(q('show-options', '-gw'), options)
                self.check_term('tmux-256color')
                self.screen(metric)
                if metric:
                    self.assertGreater(self.calls(), count)
                else:
                    self.assertEqual(self.calls(), 0)
                self.client.close(self)
                self.stop()

    def test_monitor_empty_and_failure(self):
        for platform in ('mac', 'ubuntu'):
            for body in ('exit 0', 'echo "   "', 'exit 1', 'echo ERROR; sleep 3; exit 1'):
                with self.subTest(platform=platform, body=body):
                    self.log.write_text('')
                    self.monitor('trap \'touch "$TMPDIR/done"\' EXIT\n' + body)
                    config = self.configure(platform)
                    self.start(config, timer=True)
                    first = self.screen()
                    self.until(self.calls, bool)
                    self.refreshes(first)
                    self.assertTrue((self.tmp / 'done').exists())
                    self.assertNotIn('ERROR', self.client.raw)
                    self.tool.unlink()
                    self.reload(config)
                    self.assertNotIn(self.tool.name, self.query('show-options', '-gv', 'status-right'))
                    self.screen()
                    self.client.close(self)
                    self.stop()
                    (self.tmp / 'done').unlink()

    def test_pending_first_result(self):
        hold = self.gated_monitor()
        hold.touch()
        self.start(self.configure('ubuntu'), timer=True)
        self.addCleanup(hold.unlink, missing_ok=True)
        self.until(self.calls, bool)
        self.check_line(self.first_status)
        self.refreshes(self.first_status)
        hold.unlink()
        self.screen('METRIC_A')
        self.data.write_text('LONG' * 100 + '\n')
        line = self.until(self.client.read, lambda s: 'METRIC_A' not in s, timeout=8)
        self.check_line(line, ('LONG' * 12)[:47])

    def start_monitor(self, local=None):
        hold = self.gated_monitor()
        self.env['DOTFILES_TMUX_STATUS_PATH'] = 'private'
        config = self.configure('ubuntu')
        q = self.start(config, timer=True)
        self.addCleanup(hold.unlink, missing_ok=True)
        self.check_monitor('on', 1)
        q('set-environment', '-t', self.session, 'PATH', self.env['PATH'])
        if local is None:
            return hold, lambda: self.reload(config)

        installed = self.home / '.tmux.conf'
        installed.write_bytes(config.read_bytes())
        first = self.field('session_id')
        other = q('new-session', '-dP', '-s', 'other', '-F', '#{session_id}', '/bin/sh')
        self.assertNotEqual(first, other)
        self.assertEqual(q('show-options', '-qvt', first, 'status-right'), '')
        q('set-environment', '-t', other, 'PATH', self.env['PATH'])
        q('set-option', '-t', other, 'status-right', local)
        client = Client(self, 181, session=other)
        self.until(client.read, lambda s: s.endswith(local))
        clients = [f'{self.client.proc.pid} {first}', f'{client.proc.pid} {other}']
        self.assertCountEqual(q('list-clients', '-F', '#{client_pid} #{session_id}').splitlines(), clients)
        serial = 0

        def reload_other():
            nonlocal serial
            serial += 1
            # Record the initiating session and completion in the same queue
            # as Prefix+r. Loading the file restores the original binding.
            q('bind-key', 'r', 'source-file', str(installed), '\\;',
              'set-option', '-sF', '@completed', '#{session_id}:' + str(serial))
            path = q('show-environment', '-g', 'PATH')
            client.write('\001r')
            self.until(lambda: q('show-options', '-sqv', '@completed'),
                       lambda value: value == f'{other}:{serial}')
            q('rename-window', '-t', other + ':', f'loaded{serial}')
            line = self.until(client.read, lambda s: f'loaded{serial}*' in s)
            self.assertTrue(line.endswith(local), line)
            self.assertEqual(q('show-environment', '-g', 'PATH'), path)
            self.assertEqual(q('show-options', '-vt', other, 'status-right'), local)
            self.assertCountEqual(q('list-clients', '-F', '#{client_pid} #{session_id}').splitlines(), clients)
            for session in (first, other):
                self.assertEqual(q('show-environment', '-t', session, 'PATH'), 'PATH=' + self.env['PATH'])

        return hold, reload_other

    def stable_reload(self, reload_config, metric):
        q = self.query
        previous = q('show-options', '-gv', 'status-right')
        generation = q('show-options', '-sv', '@dotfiles-monitor-id')
        self.client.on_status = lambda line: self.check_line(line, metric)
        reload_config()
        self.refreshes(self.screen(metric), metric=metric, cycles=1)
        self.check_monitor('on', generation)
        self.assertEqual(q('show-options', '-gv', 'status-right'), previous)

    def test_other_session_stable_reload(self):
        hold, reload_other = self.start_monitor('B_ONLY')
        self.screen('METRIC_A')
        count = self.calls()
        hold.touch()
        for _ in range(2):
            self.stable_reload(reload_other, 'METRIC_A')
        self.assertGreater(self.calls(), count)
        hold.unlink()

    def test_other_session_recovery(self):
        self.check_global_path_and_cache('B_ONLY tmux-mem-cpu-load')

    def test_global_path_and_cache(self):
        self.check_global_path_and_cache()

    def check_global_path_and_cache(self, local=None):
        hold, reload_config = self.start_monitor(local)
        q = self.query
        path = self.env['PATH']
        self.screen('METRIC_A')
        generation = int(q('show-options', '-sv', '@dotfiles-monitor-id'))
        count = self.calls()
        self.assertGreater(count, 0)
        self.assertEqual(q('show-environment', '-g', 'DOTFILES_TMUX_STATUS_PATH'),
                         'DOTFILES_TMUX_STATUS_PATH=private')
        self.assertEqual(q('show-environment', '-g', 'PATH'), f'PATH={path}')
        q('set-environment', '-g', 'PATH', str(self.bin))
        reload_config()
        self.assertEqual(q('show-environment', '-g', 'PATH'), f'PATH={self.bin}')
        self.assertEqual(q('show-environment', '-t', self.session, 'PATH'), f'PATH={path}')
        self.assertTrue(self.tool.is_file())
        self.assertFalse((self.bin / self.tool.name).exists())
        self.assertNotIn(self.tool.name, q('show-options', '-gv', 'status-right'))
        line = self.until(self.client.read, lambda s: 'METRIC_A' not in s, timeout=1.5)
        self.check_line(line)
        self.refreshes(line, no_starts=count)
        self.check_monitor('off', generation)
        if local is not None:
            disabled = q('show-options', '-gv', 'status-right')
            self.client.on_status = self.check_line
            reload_config()
            self.assertEqual(q('show-options', '-gv', 'status-right'), disabled)
            self.refreshes(self.screen(), no_starts=count)
            self.check_monitor('off', generation)
        hold.touch()
        self.data.write_text('METRIC_B\n')
        frames = []
        released = False

        def validate(line):
            metric = 'METRIC_B' if released and 'METRIC_B' in line else None
            self.check_line(line, metric)
            frames.append(line)

        self.client.on_status = validate
        q('set-environment', '-g', 'PATH', path)
        reload_config()
        self.check_monitor('on', generation + 1)
        # tmux can defer redraws and status jobs while PTY output is pending.
        self.until(self.client.read, lambda _: bool(frames) and self.calls() > count)
        self.refreshes(frames[0])
        released = True
        hold.unlink()
        self.until(self.client.read, lambda _: 'METRIC_B' in frames[-1])
        self.assertEqual(q('show-environment', '-t', self.session, 'PATH'), f'PATH={path}')

        # A reload with no availability change must keep the usable result.
        hold.touch()
        self.stable_reload(reload_config, 'METRIC_B')
        hold.unlink()

    def test_hidden_monitor(self):
        self.monitor()
        self.start(self.configure('mac'), width=79, timer=True)
        self.refreshes(self.screen(), no_starts=0)
        self.check_monitor('on', 1)
        self.client.resize(181)
        self.screen('METRIC_A')
        self.assertGreater(self.calls(), 0)
        self.client.resize(79)
        narrow = self.screen()
        self.refreshes(narrow, no_starts=self.calls())
        self.check_monitor('on', 1)

    def check_width(self, client, width, monitor):
        line = self.screen('METRIC_A' if monitor and width >= 120 else None, client)
        self.assertEqual('primal-zone' in line, width >= 120)
        self.assertEqual('primal' in line, width >= 80)
        self.assertEqual(bool(re.search(r'\|\d+x\d+\|', line)), width >= 120)
        self.assertEqual('wonmin82' in line, width >= 160)
        self.assertIn('1:1|', line)

    def test_width_policy(self):
        for monitor in (False, True):
            with self.subTest(monitor=monitor):
                if monitor:
                    self.monitor()
                self.start(self.configure('ubuntu'))
                self.until(self.client.read, lambda s: s.startswith('|primal-zone 1:1|181x49|wonmin82|'))
                widths = [79, 80, 99, 100, 119, 120, 159, 160, 181]
                for width in widths + widths[-2::-1]:
                    with self.subTest(width=width):
                        self.client.resize(width)
                        self.check_width(self.client, width, monitor)
                self.client.close(self)
                self.stop()

    def test_concurrent_clients(self):
        self.monitor()
        self.start(self.configure('ubuntu'))
        small = Client(self, 80)
        for width in (181, 79, 181):
            if width != self.client.width:
                self.client.resize(width)
            self.check_width(self.client, width, True)
            self.check_width(small, 80, True)

    def test_crowded_window_list(self):
        self.session = 'long' * 40
        self.data.write_text('LONG' * 100)
        self.monitor()
        q = self.start(self.configure('ubuntu'), width=80)
        for _ in range(10):
            q('new-window', '-d')
        q('select-window', '-t', ':6')
        q('rename-window', 'CURRENT')
        line = self.until(self.client.read, lambda s: '6:CURRENT*' in s)
        self.assertEqual(len(re.findall(self.clock, line)), 1)
        self.assertRegex(line, r'>\| ?\d+:\d\d [AP]M\|$')
        self.assertEqual(self.calls(), 0)


class TitlesAndColor(TmuxTest):
    def test_vim_rgb_follows_native_tmux_clients(self):
        vim = self.require_command('vim')
        self.run_installer('vim')
        self.add_command('tmux')
        self.env['TERM'] = 'xterm-256color'
        (self.home / '.vimrc.local').write_text('let g:dotvim_auto_install_plugins = 0\n')
        # Create the usual Vim runtime directories before starting a detached
        # Vim so a first-run hit-enter prompt cannot consume terminal input.
        vimrc = str(self.home / '.vimrc')
        self.run_command([vim, '-N', '-es', '-i', 'NONE', '-n', '-U', 'NONE', '-u', vimrc, '+qall!'])
        query = self.launch('ubuntu', pane_command=('/bin/sh',))
        self.client.close(self)
        report = self.fixtures / 'vim-rgb'
        script = self.fixtures / 'check.vim'
        self.env['FIXTURE_REPORT'] = str(report)
        query('set-environment', '-t', 'dotfiles', 'FIXTURE_REPORT', str(report))
        # Publish only after Vim has closed the report.
        script.write_text("call writefile([exists('+termguicolors') && &termguicolors ? 'yes' : 'no'],"
                          " $FIXTURE_REPORT . '.tmp')\n"
                          "call rename($FIXTURE_REPORT . '.tmp', $FIXTURE_REPORT)\nqall!\n")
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
        Client(self, 181, ('-T', 'RGB'))
        self.until(lambda: query('list-clients', '-F', '#{client_termfeatures}'), lambda s: 'RGB' in s)
        version_info = self.run_command([vim, '--version']).stdout
        expected = 'yes' if '+termguicolors' in version_info and '+job' in version_info else 'no'
        verify(expected)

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
