import re

from tmux_support import TmuxTest


class Navigation(TmuxTest):
    def test_directions(self):
        for platform in ('mac', 'ubuntu', 'synology'):
            with self.subTest(platform=platform):
                self.start(self.configure(platform))
                self.directions(platform == 'mac')
                self.client.close(self)
                self.stop()

    def directions(self, mac):
        q = self.query
        root = q('list-keys', '-T', 'root')
        if mac:
            self.assertRegex(root, r'root\s+M-Left\s+send-keys M-b')
            self.assertRegex(root, r'root\s+M-Right\s+send-keys M-f')
            self.assertNotRegex(root, r'root\s+(?:M-[hjkl]|M-(?:Up|Down)|S-(?:Left|Right)|C-S-(?:Up|Down))\s')
        for _ in range(2):
            q('new-window', '-d')
        windows = q('list-windows', '-F', '#{window_id}').splitlines()
        self.assertEqual(len(windows), 3)
        for arrow, code, index, command in [('Left', 'D', 0, 'previous'), ('Right', 'C', 2, 'next')]:
            for modifier, number in [('C-S', 6)] + ([] if mac else [('S', 2)]):
                with self.subTest(key=f'{modifier}-{arrow}'):
                    self.assertRegex(root, rf'root\s+{modifier}-{arrow}\s+{command}-window')
                    q('select-window', '-t', windows[1])
                    self.client.write(f'\033[1;{number}{code}')
                    self.expect('window_id', windows[index])

        for horizontal, directions in [(True, [('Left', 'D', 'h'), ('Right', 'C', 'l')]),
                                       (False, [('Up', 'A', 'k'), ('Down', 'B', 'j')])]:
            window = windows[int(horizontal)]
            q('select-window', '-t', window)
            for _ in range(2):
                q('split-window', '-h' if horizontal else '-v', '/bin/sh')
            pos = 'pane_left' if horizontal else 'pane_top'
            records = q('list-panes', '-F', '#{' + pos + '} #{pane_id}').splitlines()
            panes = [p for _, p in sorted((int(x), p) for x, p in map(str.split, records))]
            self.assertEqual(len(panes), 3)
            for index, (arrow, code, letter) in zip((0, 2), directions):
                keys = [(f'C-M-{arrow}', f'\033[1;7{code}')]
                if not mac:
                    keys += [(f'M-{arrow}', f'\033[1;3{code}'), (f'M-{letter}', '\033' + letter)]
                for name, data in keys:
                    with self.subTest(key=name):
                        self.assertRegex(root, rf'root\s+{name}\s+select-pane -{arrow[0]}')
                        q('select-pane', '-t', panes[1])
                        self.client.write(data)
                        self.expect('pane_id', panes[index])
                q('select-pane', '-t', panes[index])
                self.client.write(keys[0][1])
                self.expect('pane_id', panes[2 - index])
                self.assertEqual(self.field('window_id'), window)

    def test_word_movement_escape_and_prefix(self):
        q = self.start(self.configure('mac'))
        q('split-window', '-dh')
        first = self.field('pane_id')
        q('respawn-pane', '-k', '/bin/sh', '-c', 'stty raw -echo; cat > "$TMPDIR/keys"')
        keys = self.tmp / 'keys'
        self.until(keys.exists, bool)
        expected = ''
        for data, result in [('\033', '\033'), ('x', 'x'), ('\033[1;3D', '\033b'),
                             ('\033[1;3C', '\033f'), ('\001\001', '\001')]:
            self.client.write(data)
            expected += result
            self.until(keys.read_text, lambda value: value == expected)
            self.assertEqual(self.field('pane_id'), first)
        for state in ('off', 'on'):
            self.client.write('\001m')
            self.until(lambda: q('show-options', '-gv', 'mouse'), lambda v: v == state)
        prefix = q('list-keys', '-T', 'prefix')
        for key, command in [('h', 'select-pane -L'), ('j', 'select-pane -D'), ('k', 'select-pane -U'),
                             ('l', 'select-pane -R'), ('r', 'source-file'), ('c', 'new-window'),
                             ('s', 'split-window'), ('v', 'split-window'), ('J', 'resize-pane -D 5')]:
            self.assertRegex(prefix, rf'prefix\s+{key}\s+{command}')


class Wheel(TmuxTest):
    def setUp(self):
        super().setUp()
        self.start(self.configure('ubuntu'), pane_command=('/bin/sh', '-c',
                                                          'stty raw -echo; cat > "$TMPDIR/typed"'))
        self.a = self.field('pane_id')
        self.typed = ''
        self.b = self.query('split-window', '-dhP', '-F', '#{pane_id}', '/bin/sh')
        self.half = int(self.field('pane_height', self.b)) // 2
        self.x = int(self.field('pane_left', self.b)) + 3

    def prepare(self, history=150, flags=''):
        q = self.query
        q('select-pane', '-t', self.a)
        if self.field('pane_in_mode', self.b) != '0':
            q('send-keys', '-t', self.b, '-X', 'cancel')
        q('clear-history', '-t', self.b)
        lines = int(self.field('pane_height', self.b)) - 1 + history
        output = self.tmp / 'events'
        output.unlink(missing_ok=True)
        script = (f'for ((i=0;i<{lines};i++)); do echo line; done; '
                  f'printf "{flags}"; stty raw -echo; cat > "$TMPDIR/events"')
        q('respawn-pane', '-kt', self.b, '/bin/bash', '-c', script)
        self.until(output.exists, bool)
        self.expect('history_size', history, self.b)
        return output

    def wheel(self, up, *, ctrl=False, focus=True):
        button = (80 if ctrl else 64) + int(not up)
        self.client.write(f'\033[<{button};{self.x};4M')
        if focus:
            self.typed += 'x'
            self.client.write('x')
            self.until((self.tmp / 'typed').read_text, lambda s: s == self.typed)
            self.assertEqual(self.field('pane_id'), self.a)

    def test_shell_history(self):
        for table in ('emacs', 'vi'):
            self.query('set-window-option', 'mode-keys', table)
            for history in (0, 1, 2, 3, 4, 150):
                with self.subTest(table=table, history=history):
                    self.prepare(history)
                    self.wheel(False)
                    self.expect('pane_in_mode', 0, self.b)
                    for up, distance in [(True, 5), (True, 10), (False, 5), (False, 0)]:
                        self.wheel(up)
                        if history and distance:
                            self.expect('scroll_position', min(history, distance), self.b)
                            if history < 5:
                                break
                        else:
                            self.expect('pane_in_mode', 0, self.b)

    def test_applications(self):
        for alternate, mouse in ((True, False), (True, True), (False, True)):
            with self.subTest(alternate=alternate, mouse=mouse):
                flags = (r'\033[?1049h' if alternate else '') + (r'\033[?1000h\033[?1006h' if mouse else '')
                output = self.prepare(0, flags)
                self.expect('mouse_any_flag', int(mouse), self.b)
                self.expect('alternate_on', int(alternate), self.b)
                events = ''
                for up in (True, True, False, False):
                    self.wheel(up)
                    self.expect('pane_in_mode', 0, self.b)
                    if mouse:
                        events += f'\033[<{64 if up else 65};3;3M'
                        self.until(output.read_text, lambda s: s == events)

    def test_selection_lists(self):
        for _ in range(4):
            self.query('new-window', '-d')
        for command in ('choose-tree', 'choose-window'):
            for up in (True, False):
                with self.subTest(command=command, up=up):
                    self.query(command, '-w', '-t', self.b)
                    self.expect('pane_mode', 'tree-mode', self.b)
                    self.assertEqual(self.field('window_zoomed_flag'), '0')
                    self.query('send-keys', '-t', self.b, 'Home', 'Down', 'Down', 'Down')

                    def preview():
                        self.client.read()
                        return '\n'.join(''.join(row) for row in self.client.lines)

                    self.until(preview, lambda s: ' 3 (sort:' in s)
                    self.wheel(up)
                    self.until(preview, lambda s: (' 2 (sort:' if up else ' 4 (sort:') in s)
                    self.assertEqual(self.field('pane_mode', self.b), 'tree-mode')
                    self.query('send-keys', '-t', self.b, 'q')

    def test_view_mode(self):
        for table in ('emacs', 'vi'):
            with self.subTest(table=table):
                self.query('set-window-option', 'mode-keys', table)
                self.query('run-shell', '-t', self.b, 'awk "BEGIN {for(i=0;i<200;i++) print i}"')
                self.expect('pane_mode', 'view-mode', self.b)
                self.query('send-keys', '-t', self.b, '-X', 'history-bottom')
                for ctrl in (False, True):
                    for up in (True, False):
                        self.wheel(up, ctrl=ctrl)
                        self.expect('scroll_position', (self.half if ctrl else 5) if up else 0, self.b)
                        self.expect('pane_mode', 'view-mode', self.b)
                self.query('send-keys', '-t', self.b, '-X', 'cancel')

    def test_bottom_and_half_pages(self):
        for table in ('emacs', 'vi'):
            self.query('set-window-option', 'mode-keys', table)
            for manual in (False, True):
                for ctrl in (False, True):
                    for selection in (False, True):
                        with self.subTest(table=table, manual=manual, ctrl=ctrl, selection=selection):
                            self.prepare()
                            if manual:
                                self.query('copy-mode', '-t', self.b)
                            step = self.half if ctrl else 5
                            for up, distance in [(True, step), (True, 2 * step), (False, step), (False, 0)]:
                                if selection and distance == 0:
                                    self.query('send-keys', '-t', self.b, '-X', 'begin-selection')
                                    self.expect('selection_active', 1, self.b)
                                self.wheel(up, ctrl=ctrl, focus=manual or not ctrl)
                                if ctrl and not manual:
                                    self.expect('pane_id', self.b)
                                if distance:
                                    self.expect('scroll_position', distance, self.b)
                            exits_with_selection = re.fullmatch(r'3\.[2-6][a-z]?', self.version)
                            if manual or not selection or exits_with_selection or self.version == '3.8a':
                                stays = manual or (selection and self.version == '3.8a')
                                self.expect('pane_in_mode', int(stays), self.b)
                            if self.field('pane_in_mode', self.b) == '1':
                                self.expect('scroll_position', 0, self.b)


class Reload(TmuxTest):
    tables = ('root', 'prefix', 'copy-mode', 'copy-mode-vi')

    def snapshot(self):
        keys = {}
        for table in self.tables:
            for line in self.query('list-keys', '-T', table).splitlines():
                key, action = line.split(f'-T {table}', 1)[1].split(None, 1)
                keys[table, key] = (line.split('-T')[0].strip(), action)
        options = {}
        for scope in ('-s', '-g', '-gw'):
            for line in self.query('show-options', scope).splitlines():
                key = line.split()[0]
                if key != '@dotfiles-test-owner':
                    options[scope, key] = line
        return keys, options

    def check_current(self):
        q = self.query
        for key, expected in [('mouse', 'on'), ('prefix', 'C-a'), ('status-interval', '2')]:
            self.assertEqual(q('show-options', '-gv', key), expected)
        self.assertEqual(q('show-options', '-sv', 'escape-time'), '10')
        self.assertEqual(q('show-options', '-gwv', 'pane-border-status'), 'top')
        self.check_term('tmux-256color')
        line = self.until(self.client.read, lambda s: re.search(r'\d:\d\d [AP]M\|$', s))
        self.assertEqual(len(re.findall(r'\d:\d\d [AP]M', line)), 1)
        self.assertNotIn('||', line)
        self.check_reloaded_wheels()
        return self.snapshot()

    def check_reloaded_wheels(self):
        q = self.query
        active = self.field('pane_id')
        target = q('split-window', '-dhP', '-F', '#{pane_id}', '/bin/sh', '-c',
                   'awk "BEGIN {for(i=0;i<100;i++) print i}"; exec /bin/sh')
        self.until(lambda: int(self.field('history_size', target)), lambda n: n >= 10)
        x = int(self.field('pane_left', target)) + 2
        for keys in ('emacs', 'vi'):
            q('set-window-option', 'mode-keys', keys)
            for button, position in [(64, 5), (64, 10), (65, 5), (65, 0)]:
                self.client.write(f'\033[<{button};{x};4M')
                if position:
                    self.expect('scroll_position', position, target)
                else:
                    self.expect('pane_in_mode', 0, target)
                self.assertEqual(self.field('pane_id'), active)
        q('set-window-option', '-u', 'mode-keys')
        q('kill-pane', '-t', target)

    def test_migration_and_rollback(self):
        for platform in ('mac', 'ubuntu', 'synology'):
            with self.subTest(platform=platform):
                config = self.configure(platform)
                self.start(config)
                baseline = self.check_current()
                self.client.close(self)
                self.stop()
                installed = self.home / '.tmux.conf'
                old = """
set -g prefix C-a
set -g mouse on
set -s escape-time 1
set -g default-terminal screen-256color
set -g status-interval 5
bind-key -n WheelUpPane if-shell -F -t = "#{mouse_any_flag}" "send-keys -M" "if -Ft= '#{pane_in_mode}' 'send-keys -M' 'select-pane -t=; copy-mode -e; send-keys -M'"
bind-key -n WheelDownPane { select-pane -t = ; send-keys -M }
bind-key -n C-WheelUpPane { select-pane -t = ; copy-mode -e ; send-keys -M }
"""
                for table in ('copy-mode', 'copy-mode-vi'):
                    for arrow in ('Up', 'Down'):
                        old += f'bind-key -T {table} C-Wheel{arrow}Pane send-keys -X halfpage-{arrow.lower()}\n'
                if platform == 'mac':
                    old += """
set -qwg allow-passthrough on
bind-key -n M-Left send-keys M-b
bind-key -n M-Right send-keys M-f
bind-key -n C-S-Left select-pane -L
bind-key -n C-S-Right select-pane -R
bind-key -n C-S-Up select-pane -U
bind-key -n C-S-Down select-pane -D
bind-key -n C-M-Left previous-window
bind-key -n C-M-Right next-window
"""
                else:
                    old += """
bind-key -n M-Left select-pane -L
bind-key -n M-Right select-pane -R
bind-key -n M-Up select-pane -U
bind-key -n M-Down select-pane -D
bind-key -n S-Left previous-window
bind-key -n S-Right next-window
bind-key -n M-h select-pane -L
bind-key -n M-j select-pane -D
bind-key -n M-k select-pane -U
bind-key -n M-l select-pane -R
"""
                installed.write_text(old)
                q = self.start(installed)
                q('set', '-g', 'prefix', 'C-x')
                q('set', '-g', 'mouse', 'off')
                q('set', '-qwg', 'allow-passthrough', 'off')
                q('unbind-key', '-T', 'copy-mode', 'WheelUpPane')
                q('bind-key', '-n', 'F12', 'display-message', 'private')
                q('bind-key', 'h', 'display-message', 'custom')
                before = self.snapshot()
                baseline[0]['root', 'F12'] = before[0]['root', 'F12']
                saved = installed.read_bytes()
                installed.write_bytes(config.read_bytes())
                for stage in (1, 2):
                    with self.subTest(reload=stage):
                        self.reload(installed)
                        self.assertEqual(self.check_current(), baseline)
                        q('send-keys', '-l', 'echo "$TERM" > "$TMPDIR/existing"')
                        q('send-keys', 'Enter')
                        report = self.tmp / 'existing'
                        self.until(lambda: report.exists() and report.read_text().strip(), bool)
                        self.assertEqual(report.read_text().strip(), 'screen-256color')
                        report.unlink()
                installed.write_bytes(saved)
                self.reload(installed)
                keys, options = self.snapshot()
                # Restore just the differences from our controlled deployment.
                restore = self.fixtures / 'restore.conf'
                commands = []
                for table, key in keys:
                    if (table, key) not in before[0]:
                        commands.append(f'unbind-key -T {table} {key}')
                for (table, key), (bind, action) in before[0].items():
                    if keys.get((table, key)) != (bind, action):
                        commands.append(f'{bind} -T {table} {key} {action}')
                for scope, key in options.keys() | before[1].keys():
                    if (scope, key) not in before[1]:
                        commands.append(f'set {scope} -u {key}')
                    elif options.get((scope, key)) != before[1][scope, key]:
                        commands.append(f'set {scope} {before[1][scope, key]}')
                restore.write_text('\n'.join(commands) + '\n')
                self.reload(restore)
                self.assertEqual(self.snapshot(), before)
                self.check_term('screen-256color')
                self.client.close(self)
                self.stop()

    def test_feature_removal_and_return(self):
        config = self.configure('ubuntu')
        self.start(config)
        absent = self.query('show-options', '-gv', 'status-right')
        self.client.close(self)
        self.stop()
        tool = self.mock_command('tmux-mem-cpu-load', 'echo METRIC')
        self.start(config)
        present = self.query('show-options', '-gv', 'status-right')
        self.assertNotEqual(absent, present)
        self.until(self.client.read, lambda s: 'METRIC' in s)
        tool.unlink()
        (self.bin / 'infocmp').unlink()
        self.reload(config)
        self.check_term('screen-256color')
        self.assertEqual(self.query('show-options', '-gv', 'status-right'), absent)
        self.until(self.client.read, lambda s: 'METRIC' not in s)
        self.mock_command('tmux-mem-cpu-load', 'echo METRIC')
        self.mock_command('infocmp', 'exit 0')
        self.reload(config)
        self.check_term('tmux-256color')
        self.assertEqual(self.query('show-options', '-gv', 'status-right'), present)
        self.until(self.client.read, lambda s: 'METRIC' in s)
