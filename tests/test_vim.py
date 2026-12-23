import os
import pty
import re
import select
import signal
import sys
import time

from support import IsolatedTest, ROOT


PLATFORM_ASSERTIONS = '''
call assert_equal(['linux32', 'linux64', 'macos', 'synology', 'unix', 'win32', 'win64'],
      \\ sort(keys(g:local_platform)))
call assert_equal([0, 0, 0, 0, 0, 0, 1], sort(values(g:local_platform)))
call assert_equal(g:local_platform, g:dotvim_platform)
'''

INFOCMP_ARGS = ('-1', '-x', 'xterm-direct')
DIRECT_COLORS = '0x1000000'


class VimRegression(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.vim = self.require_command('vim')
        self.run_installer('vim', '--force')
        if sys.platform == 'darwin':
            (self.bin / 'sw_vers').symlink_to('/usr/bin/sw_vers')
        self.local = self.home / '.vimrc.local'
        self.local.write_text('''\
let g:local_profile_seen = 'local'
let g:local_platform = copy(g:dotvim_platform)
let g:dotvim_auto_install_plugins = 0
''')
        self.mock_command('git', '''\
printf '%s\\n' "$@" >> "$HOME/git-calls"
exit 99
''')

    def run_vim(self, commands, *, vimrc=None, terminal=False, observe=None):
        fixture = self.fixtures / 'assertions.vim'
        fixture.write_text(commands + '''
if !empty(v:errors)
  call writefile(v:errors, $ASSERTIONS)
  cquit
endif
qall!
''')
        error_file = self.fixtures / 'errors'
        trace = self.fixtures / 'vim-log'
        error_file.unlink(missing_ok=True)
        trace.unlink(missing_ok=True)
        self.env['ASSERTIONS'] = str(error_file)
        try:
            args = [
                self.vim, '-N', '-es', '-i', 'NONE', '-n', '-U', 'NONE',
                '-u', str(vimrc or self.home / '.vimrc'), f'-V1{trace}', '-S', str(fixture),
            ]
            if terminal:
                args[2] = '-X'
                self.run_vim_pty(args, observe=observe)
            else:
                self.run_command(args)
        except AssertionError as error:
            diagnostics = '\n'.join(
                path.read_text(errors='replace') for path in (error_file, trace) if path.exists()
            )
            self.fail(f'{error}\n{diagnostics}')
        self.assertFalse((self.home / 'git-calls').exists(), 'Vim invoked Git during offline startup')

    def run_vim_pty(self, args, *, observe=None):
        pid, master = pty.fork()
        if pid == 0:
            os.chdir(self.work)
            env = dict(self.env, FIXTURE_PANE_TTY=os.ttyname(0), FIXTURE_VIM_PID=str(os.getpid()))
            os.execve(self.vim, args, env)
        status = None
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                done, result = os.waitpid(pid, os.WNOHANG)
                if done:
                    status = result
                    break
                if observe is not None:
                    observe(deadline)
                if select.select([master], [], [], 0.03)[0]:
                    try:
                        os.read(master, 4096)
                    except OSError:
                        pass
        finally:
            os.close(master)
            if status is None:
                os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
        self.assertIsNotNone(status, 'Vim exit unavailable: PTY timed out after 5 seconds')
        self.assertEqual(status, 0,
                         f'Vim exit={os.waitstatus_to_exitcode(status)}, PTY timed out=False')

    def test_terminal_rgb_default_and_local_precedence(self):
        local = self.local.read_text()
        fixture = """
if exists('+termguicolors')
    call assert_equal(str2nr($EXPECTED_RGB), &termguicolors)
endif
"""
        for term, vte, color, ssh, expected in (
            ('xterm-256color', '', '', '', 0),
            ('xterm-256color', '7600', 'truecolor', '', 1),
            ('xterm-256color', '7600', 'truecolor', '/dev/fixture', 0),
            ('dumb', '7600', 'truecolor', '', 0),
            ('linux', '7600', 'truecolor', '', 0),
        ):
            with self.subTest(term=term, vte=vte, ssh=ssh):
                self.env.update(TERM=term, VTE_VERSION=vte, COLORTERM=color, SSH_TTY=ssh,
                                EXPECTED_RGB=str(expected))
                self.run_vim(fixture, terminal=True)
        self.env.update(TERM='xterm-256color', SSH_TTY='', EXPECTED_RGB='0')
        self.local.write_text(local + """if exists('+termguicolors')
    call assert_equal(1, &termguicolors)
    set notermguicolors
endif
""")
        self.run_vim(fixture, terminal=True)
        self.assertIn('set notermguicolors', self.local.read_text())

    def test_tmux_rgb_requires_all_clients_in_the_current_pane_session(self):
        self.mock_command('tmux', r'''
: > "$FIXTURE_EVIDENCE/tmux-entry"
[[ $# == 14 && $1 == -N && $2 == -S && $3 == /fixture/socket &&
   $4 == display-message && $5 == -p && $6 == -t && $7 == %14 &&
   $8 == '#{pid}|#{session_id}|#{pane_id}|#{window_linked}|#{pane_tty}' &&
   $9 == ';' && ${10} == list-clients && ${11} == -t && ${12} == '$9' &&
   ${13} == -F && ${14} == '#{session_id}|#{client_termname}|#{client_termfeatures}' ]] || exit 1
printf '123|$9|%%14|%s|%s\n' "$LINKED" "${REPORTED_PANE_TTY:-$FIXTURE_PANE_TTY}"
printf '%s' "$CLIENTS"
: > "$FIXTURE_EVIDENCE/tmux-done"
''')
        # The macOS sandbox can deny exec of system ps. This fixture uses the
        # Vim child's own PTY, independently of the tty claimed by tmux.
        self.mock_command('ps', r'''
printf '%s\0' "$@" > "$FIXTURE_EVIDENCE/ps-entry"
[[ $# == 4 && $1 == -p && $2 == "$FIXTURE_VIM_PID" && $3 == -o && $4 == tty= &&
   $FIXTURE_PANE_TTY == /dev/* ]] || exit 1
printf '%s\n' "${FIXTURE_PANE_TTY#/dev/}"
: > "$FIXTURE_EVIDENCE/ps-done"
''')
        self.env.update(TERM='tmux-256color', TMUX='/fixture/socket,123,9', TMUX_PANE='%14')
        rgb = '$9|xterm-256color|RGB\n'
        # A fresh tmux or ps fixture can miss the probe deadline before entry.
        # Validate each executable once with evidence separate from the PTYs.
        preflight = self.fixtures / 'tmux-preflight'
        preflight.mkdir()
        tty = '/dev/dotfiles-fixture-preflight'
        pid = str(os.getpid())
        self.env.update(FIXTURE_EVIDENCE=str(preflight), FIXTURE_PANE_TTY=tty, FIXTURE_VIM_PID=pid,
                        CLIENTS=rgb, LINKED='0', REPORTED_PANE_TTY='')
        for argv, stdout in (
            (['tmux', '-N', '-S', '/fixture/socket', 'display-message', '-p', '-t', '%14',
              '#{pid}|#{session_id}|#{pane_id}|#{window_linked}|#{pane_tty}', ';', 'list-clients',
              '-t', '$9', '-F', '#{session_id}|#{client_termname}|#{client_termfeatures}'],
             f'123|$9|%14|0|{tty}\n{rgb}'),
            (['ps', '-p', pid, '-o', 'tty='], 'dotfiles-fixture-preflight\n'),
        ):
            result = self.run_command(argv)
            self.assertEqual(result.stdout, stdout, argv)
            self.assertEqual(result.stderr, '', argv)
            self.assertTrue((preflight / f'{argv[0]}-done').is_file(), argv)
        del self.env['FIXTURE_PANE_TTY'], self.env['FIXTURE_VIM_PID']

        for scenario, clients, linked, ssh, reported_tty, expected in (
            ('all-rgb', '$9|xterm-256color|RGB,mouse\n', '0', '', '', 1),
            ('mixed-clients', rgb + '$9|xterm-256color|mouse\n', '0', '', '', 0),
            ('foreign-session', '$8|xterm-256color|RGB\n', '0', '', '', 0),
            ('nested-terminal', '$9|tmux-256color|RGB\n', '0', '', '', 0),
            ('missing-rgb', '$9|xterm-256color|\n', '0', '', '', 0),
            ('no-clients', '', '0', '', '', 0),
            ('linked-pane', rgb, '1', '', '', 0),
            ('ssh', rgb, '0', '/dev/fixture', '', 0),
            ('tty-mismatch', rgb, '0', '', '/dev/dotfiles-fixture-mismatch', 0),
        ):
            with self.subTest(scenario=scenario):
                evidence = self.fixtures / scenario
                evidence.mkdir()
                self.env.update(CLIENTS=clients, LINKED=linked, SSH_TTY=ssh,
                                REPORTED_PANE_TTY=reported_tty)
                try:
                    self._run_rgb_vim(evidence, expected)
                except AssertionError as error:
                    self.fail(f'{error}\n{scenario}: fixture markers={sorted(p.name for p in evidence.iterdir())}')
                if not self._rgb_supported(evidence):
                    continue
                probes = (('tmux', not ssh), ('ps', bool(clients) and linked == '0' and not ssh))
                for probe, required in probes:
                    entry = evidence / f'{probe}-entry'
                    self.assertEqual(entry.is_file(), required, f'{scenario}: {probe} entry')
                    self.assertEqual((evidence / f'{probe}-done').is_file(), required,
                                     f'{scenario}: {probe} output incomplete, '
                                     f'entry={entry.read_bytes() if entry.is_file() else None!r}')
                self._report_rgb(evidence, 'supported')

    def _run_rgb_vim(self, evidence, expected, *, assertions='', observe=None):
        self.env.update(FIXTURE_EVIDENCE=str(evidence), EXPECTED_RGB=str(expected))
        self.run_vim('''
if exists('+termguicolors') && has('job')
''' + assertions + '''
    call assert_equal(str2nr($EXPECTED_RGB), &termguicolors)
    call writefile(['supported'], $FIXTURE_EVIDENCE . '/vim-support')
''' + ('''
    if empty(v:errors)
        call writefile(['ready'], $FIXTURE_EVIDENCE . '/pre-quit')
        let probe_result = $FIXTURE_EVIDENCE . '/pre-quit-result'
        while !filereadable(probe_result)
            sleep 10m
        endwhile
        call assert_equal(['exited'], readfile(probe_result), 'Pre-quit fixture observation')
    endif
''' if observe is not None else '') + '''
else
    call writefile(['unsupported'], $FIXTURE_EVIDENCE . '/vim-support')
endif
''', terminal=True, observe=observe)

    def _report_rgb(self, evidence, support):
        if support == 'unsupported' or os.environ.get('DOTFILES_TEST_REPORT_RGB') == '1':
            print(f'Vim RGB {self.id()} {evidence.name}: {support}', file=sys.stderr)

    def _rgb_supported(self, evidence):
        try:
            support = (evidence / 'vim-support').read_text()
        except FileNotFoundError:
            self.fail(f'{evidence.name}: Missing Vim feature marker')
        if support == 'unsupported\n':
            self._report_rgb(evidence, 'unsupported')
            return False
        self.assertEqual(support, 'supported\n', f'{evidence.name}: Invalid Vim feature marker')
        return True

    def _prepare_direct_terminfo(self):
        tic = self.require_command('tic')
        source = self.fixtures / 'direct.terminfo'
        compiled = self.fixtures / 'terminfo'
        source.write_text('xterm-direct|Dotfiles terminal fixture,\n\tuse=xterm-256color,\n')
        compiled.mkdir()
        self.run_command([tic, '-o', str(compiled), str(source)])
        infocmp = self.mock_command('infocmp', r'''
printf '%s\0' "$0" "$$" "$FIXTURE_COLORS" "$@" > "$FIXTURE_EVIDENCE/entry"
[[ $# == 3 && $1 == -1 && $2 == -x && $3 == xterm-direct ]] || exit 1

stall() {
    exec 3< "$FIXTURE_EVIDENCE/release"
    printf '%s\n' "$FIXTURE_STALL" > "$FIXTURE_EVIDENCE/stalled"
    # Cleanup can release this read. Its own deadline also bounds an orphan.
    read -r -t 15 <&3 || :
    : > "$FIXTURE_EVIDENCE/stall-returned"
}

if [[ $FIXTURE_STALL == before-output ]]; then
    stall
    exit 1
fi
printf 'xterm-direct|fixture,\n\tcolors#%s,\n\tsetaf=fixture,\n\tsetab=fixture,\n' "$FIXTURE_COLORS"
: > "$FIXTURE_EVIDENCE/output-complete"
if [[ $FIXTURE_STALL == after-output ]]; then
    stall
    exit 1
fi
''')
        self.env.update(TERM='xterm-direct', TERMINFO=str(compiled))
        evidence = self._terminfo_evidence('preflight', DIRECT_COLORS)
        try:
            result = self.run_command(['infocmp', *INFOCMP_ARGS])
            self.assertEqual(result.stderr, '')
            self.assertEqual(result.stdout, 'xterm-direct|fixture,\n'
                             f'\tcolors#{DIRECT_COLORS},\n\tsetaf=fixture,\n\tsetab=fixture,\n')
            self._assert_terminfo_evidence(evidence, DIRECT_COLORS, '', infocmp)
        except AssertionError as error:
            self.fail(f'{error}\n{self._terminfo_diagnostics(evidence, DIRECT_COLORS, None)}')
        return infocmp

    def _terminfo_evidence(self, scenario, colors, stall=''):
        evidence = self.fixtures / scenario
        evidence.mkdir()
        self.env.update(FIXTURE_EVIDENCE=str(evidence), FIXTURE_COLORS=colors, FIXTURE_STALL=stall)
        return evidence

    def _terminfo_entry(self, evidence):
        try:
            fields = (evidence / 'entry').read_bytes().split(b'\0')
        except FileNotFoundError:
            return []
        # Drop the terminator only when the last field was written in full.
        return [os.fsdecode(field) for field in fields[:-1]]

    def _terminfo_diagnostics(self, evidence, colors, expected, stall=''):
        try:
            entry = self._terminfo_entry(evidence)
            required = ['entry']
            if stall != 'before-output':
                required.append('output-complete')
            if stall:
                required.append('stalled')
            if expected is not None:
                required.append('vim-support')
            missing = [marker for marker in required if not (evidence / marker).exists()]
            detail = (f'fixture entered={bool(entry)}, executable/PID/capability/argv={entry!r}, '
                      f'output completed={(evidence / "output-complete").is_file()}, '
                      f'missing markers={missing}')
            if stall:
                stage = evidence / 'stalled'
                observation = evidence / 'pre-quit-result'
                detail += (f', stall stage={stage.read_text().strip() if stage.is_file() else "missing"}, '
                           f'pre-quit observation={observation.read_text().strip() if observation.is_file() else "missing"}')
        except OSError as error:
            detail = f'could not read fixture evidence: {error}'
        return f'{evidence.name}: expected colors#{colors}, RGB={expected}; {detail}'

    def _assert_terminfo_evidence(self, evidence, colors, stall, infocmp):
        entry = self._terminfo_entry(evidence)
        self.assertGreaterEqual(len(entry), 3, 'Missing or incomplete fixture entry')
        self.assertEqual(entry[0], str(infocmp))
        self.assertEqual(entry[2:], [colors, *INFOCMP_ARGS])
        self.assertEqual((evidence / 'output-complete').is_file(), stall != 'before-output')
        if stall:
            self.assertTrue((evidence / 'stalled').is_file(), 'Missing stall stage marker')
            self.assertEqual((evidence / 'stalled').read_text(), stall + '\n')
            self.assertFalse((evidence / 'stall-returned').exists(), 'Fixture returned from its stall')

    def _wait_for_terminfo_exit(self, evidence, *, pty_deadline=None, after_release=False):
        entry = self._terminfo_entry(evidence)
        if after_release and len(entry) < 2:
            return
        self.assertGreaterEqual(len(entry), 2, 'Missing fixture PID')
        self.assertRegex(entry[1], r'^[1-9][0-9]*\Z', 'Invalid fixture PID')
        pid = int(entry[1])
        self.assertGreater(pid, 1, 'Invalid fixture PID')
        stage = 'after FIFO release' if after_release else 'after Vim exit'
        deadline = time.monotonic() + 1
        if pty_deadline is not None:
            stage = 'before Vim exit'
            deadline = min(deadline, pty_deadline)
        while True:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            except (OSError, OverflowError) as error:
                self.fail(f'{evidence.name}: cannot observe fixture PID {pid} {stage}: {error}')
            if time.monotonic() >= deadline:
                self.fail(f'{evidence.name}: fixture PID {pid} still alive {stage}')
            time.sleep(0.02)

    def _observe_terminfo_before_quit(self, evidence, colors, stall, infocmp, pty_deadline):
        # Vim waits for the reply while continuing to service job events.
        reply = evidence / 'pre-quit-result'
        if reply.exists() or not (evidence / 'pre-quit').is_file():
            return
        try:
            self._assert_terminfo_evidence(evidence, colors, stall, infocmp)
            self._wait_for_terminfo_exit(evidence, pty_deadline=pty_deadline)
            result = 'exited'
        except (AssertionError, OSError, ValueError) as error:
            result = str(error).replace('\n', ' ')
        pending = reply.with_suffix('.tmp')
        pending.write_text(result + '\n')
        pending.replace(reply)

    def _release_terminfo_stall(self, evidence, release, writer):
        # A private FIFO can release a surviving fixture without signaling a recycled PID.
        release.unlink()
        os.write(writer, b'\n')
        self._wait_for_terminfo_exit(evidence, after_release=True)

    def _run_direct_terminfo(self, infocmp, scenario, colors, expected, *, stall=''):
        evidence = self._terminfo_evidence(scenario, colors, stall)
        observe = None
        if stall:
            release = evidence / 'release'
            os.mkfifo(release)
            writer = os.open(release, os.O_RDWR | os.O_NONBLOCK)
            self.addCleanup(os.close, writer)
            self.addCleanup(self._release_terminfo_stall, evidence, release, writer)

            def observe(deadline):
                self._observe_terminfo_before_quit(evidence, colors, stall, infocmp, deadline)

        vim_exited = False
        try:
            self._run_rgb_vim(evidence, expected, observe=observe,
                              assertions="    call assert_equal('xterm-direct', &term)\n")
            vim_exited = True
            if self._rgb_supported(evidence):
                self._assert_terminfo_evidence(evidence, colors, stall, infocmp)
                if stall:
                    reply = evidence / 'pre-quit-result'
                    self.assertTrue(reply.is_file(), 'Missing pre-quit fixture observation')
                    self.assertEqual(reply.read_text(), 'exited\n')
                    self._wait_for_terminfo_exit(evidence)
                self._report_rgb(evidence, 'supported')
        except AssertionError as error:
            status = '\nVim exit=0, PTY timed out=False' if vim_exited else ''
            self.fail(f'{error}{status}\n{self._terminfo_diagnostics(evidence, colors, expected, stall)}')

    def test_direct_terminfo_rgb_capabilities(self):
        infocmp = self._prepare_direct_terminfo()
        self._run_direct_terminfo(infocmp, 'direct-color', DIRECT_COLORS, 1)
        self._run_direct_terminfo(infocmp, '256-color', '256', 0)

    def test_direct_terminfo_timeout_before_output(self):
        infocmp = self._prepare_direct_terminfo()
        self._run_direct_terminfo(infocmp, 'before-output', DIRECT_COLORS, 0, stall='before-output')

    def test_direct_terminfo_timeout_after_output(self):
        infocmp = self._prepare_direct_terminfo()
        self._run_direct_terminfo(infocmp, 'after-output', DIRECT_COLORS, 0, stall='after-output')

    def test_local_files_and_missing_coc_after_force(self):
        user_files = {
            self.local: self.local.read_text(),
            self.home / '.vim/coc-settings.json': '{"owned_by_me":true}\n',
            self.home / '.vim/coc.vim': '" User Coc mappings\n',
        }
        for directory in ('bundle', 'cache', 'UltiSnips', 'black', 'session', 'undo', 'swap', 'backup'):
            user_files[self.home / '.vim_data' / directory / 'user-file'] = 'user data\n'
        user_files[self.home / '.vim_data/viminfo'] = '# User viminfo\n'
        for path, contents in user_files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents)
        self.run_installer('vim', '--force')
        self.run_vim(PLATFORM_ASSERTIONS + '''
call assert_equal('local', g:local_profile_seen)
call assert_equal(expand('~/.vim/dotvim'), g:dotvim_root)
call assert_equal(0, g:dotvim_coc_enabled)
call assert_equal(2, exists(':ClangFormat'))
call assert_equal(expand('~/.vim_data/session'), $SESSIONPATH)
''')
        for path, contents in user_files.items():
            self.assertEqual(path.read_text(), contents, path)

    def test_mocha_uses_vim_capability_and_preserves_local_themes(self):
        self.use_dein_fixture()
        colors = self.home / '.vim/colors'
        colors.mkdir(parents=True, exist_ok=True)
        for name in ('molokai', 'catppuccin_mocha', 'fixture_local'):
            (colors / f'{name}.vim').write_text(f"let g:colors_name = '{name}'\n")
        airline = self.home / '.vim/autoload/airline/themes'
        airline.mkdir(parents=True)
        (airline / 'catppuccin_mocha.vim').write_text('" fixture airline theme\n')
        self.env['TERM'] = 'xterm-256color'
        local = self.local.read_text()
        self.run_vim("""
call assert_equal('molokai', g:colors_name)
call assert_equal('solarized', g:airline_theme)
""")
        self.local.write_text(local + "if exists('+termguicolors') | set termguicolors | endif\n")
        self.run_vim("""
if exists('+termguicolors')
    call assert_equal('catppuccin_mocha', g:colors_name)
    call assert_equal('catppuccin_mocha', g:airline_theme)
    call assert_true(index(g:fixture_bundles, 'catppuccin/vim') >= 0)
endif
""")
        for failure in ('call MissingThemeFixture()', "throw 'fixture theme exception'"):
            with self.subTest(scheme=failure):
                (colors / 'catppuccin_mocha.vim').write_text(
                    "let g:colors_name = 'broken'\nhi DotfilesPartialTheme ctermfg=1\n" + failure + '\n')
                self.run_vim("""
call assert_equal('molokai', g:colors_name)
call assert_equal('solarized', g:airline_theme)
call assert_equal('', synIDattr(hlID('DotfilesPartialTheme'), 'fg', 'cterm'))
""")
        (colors / 'catppuccin_mocha.vim').write_text("let g:colors_name = 'catppuccin_mocha'\n")
        for failure in ('call MissingThemeFixture()', "throw 'fixture airline exception'"):
            with self.subTest(airline=failure):
                (airline / 'catppuccin_mocha.vim').write_text(failure + '\n')
                self.run_vim("""
if exists('+termguicolors')
    call assert_equal('catppuccin_mocha', g:colors_name)
endif
call assert_equal('solarized', g:airline_theme)
""")
        with self.local.open('a') as config:
            config.write("colorscheme fixture_local\nlet g:airline_theme = 'local-airline'\n")
        self.run_vim("""
call assert_equal('fixture_local', g:colors_name)
call assert_equal('local-airline', g:airline_theme)
""")

    def test_theme_loading_leaves_vim_interrupt_uncaught(self):
        self.local.write_text(self.local.read_text() + 'let g:colors_name = "fixture_local"\n')
        colors = self.home / '.vim/colors'
        airline = self.home / '.vim/autoload/airline/themes'
        colors.mkdir(parents=True, exist_ok=True)
        airline.mkdir(parents=True)
        (colors / 'fixture_local.vim').write_text('let g:colors_name = "fixture_local"\n')
        for theme in (colors / 'catppuccin_mocha.vim', airline / 'catppuccin_mocha.vim'):
            with self.subTest(theme=theme.parent.name):
                theme.write_text("call system('kill -INT ' . getpid())\nsleep 50m\n")
                self.env['INTERRUPT_SCHEME'] = '1' if theme.parent == colors else ''
                self.run_vim("""
if exists('+termguicolors')
    set termguicolors
    unlet g:airline_theme
    if !empty($INTERRUPT_SCHEME)
        unlet g:colors_name
    else
        let g:colors_name = 'catppuccin_mocha'
    endif
    try
        execute 'source ' . fnameescape(g:dotvim_root . '/config/appearance.vim')
        call assert_report('theme loading swallowed an interrupt')
    catch /^Vim:Interrupt$/
    endtry
endif
""")
                theme.unlink()

    def test_checkout_vimrc_loads_the_checkout_runtime(self):
        loader = self.work / 'checkout vimrc'
        loader.symlink_to(ROOT / 'vim/.vimrc')
        self.env['EXPECTED_RUNTIME'] = str(ROOT / 'vim/runtime')
        self.run_vim(PLATFORM_ASSERTIONS + '''
call assert_equal($EXPECTED_RUNTIME, g:dotvim_root)
call assert_equal('local', g:local_profile_seen)
if executable('sw_vers')
  call assert_equal(1, g:dotvim_platform.macos)
endif
call assert_equal(2, exists(':ClangFormat'))
call assert_equal('g@', dotvim#format#start_operator())
''', vimrc=loader)

    def use_dein_fixture(self):
        autoload = self.home / '.vim_data/bundle/dein.vim/autoload'
        autoload.mkdir(parents=True)
        (autoload / 'dein.vim').write_text('''
function! dein#begin(path, files)
  let g:fixture_bundles = []
  return 0
endfunction
function! dein#add(repo, options)
  call add(g:fixture_bundles, a:repo)
endfunction
function! dein#end()
  let g:fixture_dein_loaded = 1
endfunction
function! dein#check_install()
  call assert_report('unexpected Dein install check')
  return 0
endfunction
function! dein#install()
  call assert_report('unexpected Dein install')
  return 0
endfunction
function! dein#update()
  call assert_report('unexpected Dein update')
endfunction
''')

    def test_available_plugin_manager_loads_without_fetching_plugins(self):
        self.use_dein_fixture()
        self.run_vim('''
call assert_equal(1, g:fixture_dein_loaded)
call assert_true(index(g:fixture_bundles, 'xolox/vim-session') >= 0)
call assert_true(index(g:fixture_bundles, 'neoclide/coc.nvim') < 0)
call assert_equal(2, exists(':DotVimInstall'))
''')

    def use_platform_fixtures(self):
        paths = self.home / '.vim/dotvim/config/paths.vim'
        source = paths.read_text()
        self.env['PLATFORM_FIXTURES'] = str(self.fixtures)
        for probe, replacement in (
            ("has('win32')", "($FIXTURE_PLATFORM =~# '^win')"),
            ("has('win64')", "($FIXTURE_PLATFORM ==# 'win64')"),
            ("has('mac')", "($FIXTURE_PLATFORM ==# 'macos' || $FIXTURE_PLATFORM =~# '^win')"),
            ("has('macunix')", '0'),
            ("has('gui_macvim')", '0'),
            ("'/proc'", "$PLATFORM_FIXTURES . '/proc'"),
            ("'/etc/synouser.conf'", "$PLATFORM_FIXTURES . '/synouser.conf'"),
            ("'/lib*/ld-linux*64.so.2'", "$PLATFORM_FIXTURES . '/lib*/ld-linux*64.so.2'"),
            ("'/lib*/ld-linux*.so.2'", "$PLATFORM_FIXTURES . '/lib*/ld-linux*.so.2'"),
        ):
            self.assertIn(probe, source)
            source = source.replace(probe, replacement)
        # Redirect the removed probe too when running against the old runtime.
        source = source.replace("'/etc/rpi-issue'", "$PLATFORM_FIXTURES . '/rpi-issue'")
        paths.write_text(source)
        (self.fixtures / 'proc').mkdir()
        (self.fixtures / 'lib').mkdir()

    def test_platform_selection_ignores_legacy_rpi_marker(self):
        self.use_platform_fixtures()
        self.use_dein_fixture()
        loader32 = self.fixtures / 'lib/ld-linux.so.2'
        loader64 = self.fixtures / 'lib/ld-linux-x86-64.so.2'
        dsm = self.fixtures / 'synouser.conf'
        rpi = self.fixtures / 'rpi-issue'
        cases = [
            ('unix', ()),
            ('linux32', (loader32,)),
            ('linux64', (loader32, loader64)),
            ('synology', (loader32, loader64, dsm)),
            ('macos', (loader32, loader64, dsm)),
            ('win32', (loader32, loader64, dsm)),
            ('win64', (loader32, loader64, dsm)),
        ]
        for platform, markers in cases:
            for marker in (loader32, loader64, dsm):
                marker.unlink(missing_ok=True)
            for marker in markers:
                marker.touch()
            for legacy_marker in (False, True):
                with self.subTest(platform=platform, legacy_marker=legacy_marker):
                    if legacy_marker:
                        rpi.touch()
                    else:
                        rpi.unlink(missing_ok=True)
                    self.env['FIXTURE_PLATFORM'] = platform
                    self.run_vim(PLATFORM_ASSERTIONS + '''
call assert_equal([$FIXTURE_PLATFORM], keys(filter(copy(g:dotvim_platform), 'v:val == 1')))
call assert_equal(1, g:fixture_dein_loaded)
call assert_equal(v:version >= 700 && $FIXTURE_PLATFORM !=# 'synology',
      \\ index(g:fixture_bundles, 'psf/black') >= 0)
call assert_equal(v:version >= 704 && $FIXTURE_PLATFORM !=# 'synology',
      \\ index(g:fixture_bundles, 'SirVer/ultisnips') >= 0)
call assert_equal($FIXTURE_PLATFORM !=# 'synology',
      \\ index(g:fixture_bundles, 'Shougo/vimproc.vim') >= 0)
call assert_true(index(g:fixture_bundles, 'honza/vim-snippets') >= 0)
call assert_match('MakeTagsAndCscope()', maparg('<leader>tg', 'n'))
call assert_match('CleaningTagsAndCscope()', maparg('<leader>te', 'n'))
''')

    def test_black_and_ultisnips_vim_version_boundaries(self):
        self.use_platform_fixtures()
        self.use_dein_fixture()
        self.env['FIXTURE_PLATFORM'] = ''
        (self.fixtures / 'rpi-issue').touch()
        plugins = self.home / '.vim/dotvim/config/plugins.vim'
        source = plugins.read_text()
        # Supply a version only to the conditions for these two declarations.
        for repo in ('psf/black', 'SirVer/ultisnips'):
            condition = rf"(if )v:version([^\n]*\n\s*call s:add\('{repo}'\))"
            source, count = re.subn(condition, r"\g<1>str2nr($VIM_FIXTURE_VERSION)\2", source)
            self.assertEqual(count, 1, repo)
        plugins.write_text(source)
        dsm = self.fixtures / 'synouser.conf'
        for synology in (False, True):
            if synology:
                dsm.touch()
            for version, black, ultisnips in (
                (699, 0, 0), (700, 1, 0), (703, 1, 0), (704, 1, 1),
            ):
                with self.subTest(synology=synology, version=version):
                    self.env['VIM_FIXTURE_VERSION'] = str(version)
                    self.run_vim(f'''
call assert_equal({int(synology)}, g:dotvim_platform.synology)
call assert_equal({0 if synology else black}, index(g:fixture_bundles, 'psf/black') >= 0)
call assert_equal({0 if synology else ultisnips}, index(g:fixture_bundles, 'SirVer/ultisnips') >= 0)
''')

    def test_disabling_plugins_skips_dein_and_declarations(self):
        self.use_dein_fixture()
        with self.local.open('a') as local:
            local.write('let g:dotvim_disable_plugins = 1\n')
        self.run_vim('''
call assert_false(exists('g:fixture_bundles'))
call assert_false(exists('g:fixture_dein_loaded'))
call assert_equal(0, exists(':DotVimInstall'))
call assert_equal(0, g:dotvim_coc_enabled)
''')

    def test_formatter_selects_profile_and_project_config_and_survives_failure(self):
        self.mock_command('clang-format', '''
if [[ $1 == --version ]]; then
    printf 'clang-format version 21.1.0\\n'
    exit
fi
printf '%s\\n' "$@" > "$HOME/format-args"
cat >/dev/null
if [[ -f "$HOME/formatter-fails" ]]; then
    printf 'formatter failure\\n' >&2
    exit 7
fi
printf 'int main() { return 0; }\\n'
''')
        self.run_vim('''
execute 'edit ' . fnameescape(getcwd() . '/demo file.cpp')
call setline(1, 'int main(){return 0;}')
ClangFormat
call assert_equal('int main() { return 0; }', getline(1))
let arguments = readfile(expand('~/format-args'))
call assert_match('^-style={', arguments[0])
call assert_match('demo file.cpp$', arguments[1])
call assert_true(has_key(g:clang_format_configs, 'v21.0'))
call writefile(['BasedOnStyle: LLVM'], getcwd() . '/.clang-format')
ClangFormat
call assert_equal('-style=file', readfile(expand('~/format-args'))[0])
call writefile([], expand('~/formatter-fails'))
call setline(1, 'externally edited')
try
  ClangFormat
  call assert_report('expected formatter exit 7')
catch /clang-format: exit 7/
  call assert_equal('externally edited', getline(1))
endtry
''')

    def test_session_restores_its_buffer_and_directory(self):
        fixture = self.work / 'session input'
        fixture.write_text('session contents\n')
        self.run_vim('''
let current = getcwd()
execute 'edit ' . fnameescape(current . '/session input')
execute 'mksession! ' . fnameescape($SESSIONPATH . '/restore.vim')
enew
cd ~
let session = $SESSIONPATH . '/restore.vim'
if readfile(session)[0] =~# '^vim9script'
  call dotvim#session#source(readfile(session), session)
else
  execute 'source ' . fnameescape(session)
endif
call assert_equal(current . '/session input', expand('%:p'))
call assert_equal(current, getcwd())
call assert_equal('session contents', getline(1))
call assert_equal(session, v:this_session)
''')

    def test_vim9_session_errors_restore_caller_state(self):
        version = self.run_command([self.vim, '--version']).stdout.splitlines()[0]
        major = re.search(r'Vi IMproved (\d+)\.', version)
        if not major or int(major[1]) < 9:
            self.skipTest('Vim9 session fixtures require Vim 9')
        self.run_vim('''
let original = $SESSIONPATH . '/original.vim'
let v:this_session = original
let g:SessionLoad = 17
let attempted = $SESSIONPATH . '/attempt.vim'
let body = ['vim9script', 'v:this_session = expand("<sfile>:p")',
      \\ 'g:SessionLoad = 1', 'throw "fixture stop"']
try
  call dotvim#session#source(body, attempted)
  call assert_report('expected the session fixture exception')
catch /fixture stop/
endtry
call assert_equal(original, v:this_session)
call assert_equal(17, g:SessionLoad)
call assert_false(filereadable(attempted))
''')
