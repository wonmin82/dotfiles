import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import Mock, patch

import run_suite
import support
from run_suite import main, run, verdict
from support import IsolatedTest, ROOT


TMUX_MODULES = ('test_tmux', 'test_tmux_input')


class RunnerPolicy(unittest.TestCase):
    def test_required_tmux_groups(self):
        for system in ('Darwin', 'Linux'):
            def check():
                required, _ = run_suite.ci_groups(system)
                for module in TMUX_MODULES:
                    self.assertIn(module, required)

            with self.subTest(system=system):
                check()
                for missing in TMUX_MODULES:
                    partial = tuple(m for m in run_suite.RUNTIME_GROUPS if m != missing)
                    with patch.object(run_suite, 'RUNTIME_GROUPS', partial), self.assertRaises(AssertionError):
                        check()

    def test_iterm_sdk_cases_are_mandatory_only_on_macos(self):
        mac_required, mac_allowed = run_suite.ci_groups('Darwin')
        linux_required, linux_allowed = run_suite.ci_groups('Linux')
        for name in ('test_uv_sdk_setup_and_guarded_offline_reuse', 'test_uv_sdk_setup_with_user_preference'):
            case = f'test_themes.ItermScriptEnvironment.{name}'
            self.assertIn(case, mac_required)
            self.assertNotIn(case, mac_allowed)
            self.assertNotIn(case, linux_required)
            self.assertIn(case, linux_allowed)

    def test_only_verified_native_shell_pid_can_differ(self):
        from benchmark_zsh import comparable_trace

        def hook(*args):
            return [['/bin/mise', '/bin/mise', 'hook-env', *args, '-s', 'zsh']]

        trace = hook('--shell-pid', '123')
        self.assertEqual(comparable_trace(trace, '123', expect_pid=True),
                         comparable_trace(hook('--shell-pid', '234'), '234', expect_pid=True))
        self.assertEqual(trace, hook('--shell-pid', '123'))
        self.assertEqual(comparable_trace(hook(), '', expect_pid=False), hook())
        for raw, pid in ((trace, '456'), (trace, ''), (hook(), '123'),
                         (hook('--shell-pid'), '123'), (hook('--shell-pid', '123', '--shell-pid', '123'), '123')):
            with self.assertRaises(ValueError):
                comparable_trace(raw, pid, expect_pid=True)

    def test_mise_trace_accepts_only_the_two_guarded_queries(self):
        from benchmark_zsh import comparable_trace

        listing = ['/bin/mise', '/bin/mise', 'ls', '--current', '--installed', '--json']
        generation = ['/bin/mise', '/bin/mise', 'completion', 'zsh']
        parser = ['/bin/python3', 'python3', '-I', '-S', '-c', 'parse']
        marker = ['-- changed precmd']
        baseline = [listing, parser, marker, generation]
        expected = comparable_trace(baseline, '', expect_pid=False, baseline=True, mise='/bin/mise')
        query, _, _, script = expected
        self.assertEqual(query, [*listing[:2], '--dry-run', *listing[2:]])
        self.assertEqual(script, [*generation[:2], '--dry-run', *generation[2:]])
        for wrong in (listing, listing + ['--dry-run'], query[:3] + query[2:],
                      query[:-1], ['/other/mise', *query[1:]]):
            self.assertNotEqual(expected, [wrong, parser, marker, script])
        for wrong in ([parser, query, marker, script], [query, marker, parser, script],
                      [*expected, listing], [*expected, script], expected[:-1],
                      [query, parser, marker, generation]):
            self.assertNotEqual(expected, comparable_trace(wrong, '', expect_pid=False, mise='/bin/mise'))

    def test_package_trace_requires_identical_targets_and_parser_code(self):
        from benchmark_zsh import comparable_trace

        def compare(rows, baseline=False):
            return comparable_trace(rows, '', expect_pid=False, baseline=baseline,
                                    parser='/bin/python3', uv_bin=Path('/tools/bin'))

        parser = ['/bin/python3', '/bin/python3', '-I', '-S', '-c', 'parse']
        uv = ['/tools/bin/uv', 'uv', 'generate-shell-completion', 'zsh']
        uvx = ['/tools/bin/uvx', 'uvx', '--generate-shell-completion', 'zsh']
        old = [parser, uv, uvx]
        expected = [[*parser[:4], '-B', *parser[4:]], [uv[0], uv[0], *uv[2:]], [uvx[0], uvx[0], *uvx[2:]]]
        self.assertEqual(compare(old, baseline=True), expected)
        self.assertEqual(compare(expected, baseline=True), expected)
        self.assertEqual(compare(expected), expected)
        self.assertNotEqual(compare(old), expected)
        for row in (['/other/uv', *uv[1:]], [*uv, '--extra'], [*uv[:-1], 'bash'],
                    ['/other/python3', *parser[1:]], [*parser, 'extra']):
            self.assertEqual(compare([row], baseline=True), [row])
        for changed in ([expected[0][:-1] + ['different'], *expected[1:]],
                        [expected[0], expected[2], expected[1]], [*expected, uv], expected[:-1]):
            self.assertNotEqual(compare(changed), expected)

    def test_ci_requires_a_success_for_each_named_native_case(self):
        class Fixture(unittest.TestCase):
            def test_pass(self):
                pass

            @unittest.skip('native binary unavailable')
            def test_skip(self):
                pass

            @unittest.expectedFailure
            def test_expected_failure(self):
                self.fail()

            def test_failure(self):
                self.fail()

        passing = Fixture('test_pass')
        group = passing.id().rsplit('.', 1)[0]
        self.assertEqual(run(unittest.TestSuite([passing]), required_groups=(group,),
                             required_tests=(passing.id(),), stream=io.StringIO()), 0)
        for method in ('test_missing', 'test_skip', 'test_expected_failure', 'test_failure'):
            with self.subTest(method=method):
                passing = Fixture('test_pass')
                selected = [passing]
                if hasattr(Fixture, method):
                    selected.append(Fixture(method))
                required = f'{group}.{method}'
                output = io.StringIO()
                self.assertEqual(run(unittest.TestSuite(selected), required_groups=(group,),
                                     required_tests=(required,), allowed_skips=(required,),
                                     stream=output), 1)
                self.assertIn(f'Missing passing required test: {required}', output.getvalue())
        counts = dict(started={passing.id()}, passed={passing.id()}, failures=set(),
                      errors=set(), skips=set(), expected=set(), unexpected=set())
        output = io.StringIO()
        self.assertEqual(verdict(counts, 2, (group,), (), output,
                                 required_tests=(passing.id(), f'{group}.test_not_run')), 1)
        self.assertIn('test_not_run (not run)', output.getvalue())

    def test_allowed_and_unexpected_skip_and_missing_group(self):
        class Fixture(unittest.TestCase):
            def test_pass(self):
                pass

            @unittest.skip('fixture skip')
            def test_skip(self):
                pass

        def suite():
            return unittest.defaultTestLoader.loadTestsFromTestCase(Fixture)

        required = Fixture('test_pass').id().rsplit('.', 1)[0]
        optional = Fixture('test_skip').id()
        self.assertEqual(run(suite(), stream=io.StringIO()), 0)
        self.assertEqual(run(suite(), required_groups=(required,), allowed_skips={optional}, stream=io.StringIO()), 0)
        output = io.StringIO()
        self.assertEqual(run(suite(), required_groups=(required, 'missing'), stream=output), 1)
        self.assertIn('Missing passing required test group: missing', output.getvalue())
        self.assertIn(f'Required test skipped: {optional}', output.getvalue())
        self.assertIn('Mandatory CI coverage: failed', output.getvalue())

    def test_subtests_count_per_case_and_empty_suite_fails(self):
        class Fixture(unittest.TestCase):
            def test_pass(self):
                pass

            def test_failed(self):
                for value in (1, 2):
                    with self.subTest(value=value):
                        self.assertEqual(value, 3)

            def test_error(self):
                raise RuntimeError('fixture error')

        suite = unittest.defaultTestLoader.loadTestsFromTestCase(Fixture)
        output = io.StringIO()
        self.assertEqual(run(suite, stream=output), 1)
        self.assertIn('Ran: 3 | Passed: 1 | Failed: 1 | Errors: 1 | Skipped: 0', output.getvalue())
        self.assertEqual(run(unittest.TestSuite(), required_groups=('missing',), stream=io.StringIO()), 1)

    def test_nonapplicable_cases_do_not_supply_another_group(self):
        class Fixture(unittest.TestCase):
            def test_pass(self):
                pass

        case = Fixture('test_pass')
        self.assertEqual(run(unittest.TestSuite([case]), required_groups=('missing',), allowed_skips={case.id()},
                             stream=io.StringIO()), 1)


class ExecutionTrace(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.zsh = shutil.which('zsh', path=os.defpath)
        if not self.zsh:
            self.skipTest('zsh unavailable')
        self.log = self.work / 'execve'

    def host_trace(self, tracer):
        if not tracer:
            print('No host strace, checking Zsh executions only', file=sys.stderr)
            return []
        options = [tracer, '-f', '-qq', '-e', 'execve', '-s', '4096', '-o', str(self.log)]
        self.log.unlink(missing_ok=True)
        probe = self.run_command([*options, self.zsh, '-dfc', ':'], code=None)
        if probe.returncode and re.search(
                r'\bPTRACE_TRACEME(?:, [^\n)]*)?\)?: (?:Operation not permitted|Permission denied)$',
                probe.stderr, re.MULTILINE):
            print('Host ptrace denied, checking Zsh executions only', file=sys.stderr)
            return []
        self.assertEqual(probe.returncode, 0, probe.stderr)
        self.assertIn(f'execve("{self.zsh}",', self.log.read_text())
        return options

    def test_host_strace_preflight(self):
        tracer = self.mock_command('strace', r'''
if [[ -n ${DENY-} ]]; then
    echo "$DENY" >&2
    exit 1
fi
printf 'execve("%s", ...) = 0\n' "$9" > "$8"
shift 8
exec "$@"
''')
        for tool, error, diagnostic in (
            (str(tracer), '', ''),
            (None, '', 'No host strace'),
            (str(tracer), 'strace: ptrace(PTRACE_TRACEME, ...): Operation not permitted', 'Host ptrace denied'),
        ):
            with self.subTest(tool=tool, error=error), redirect_stderr(io.StringIO()) as messages:
                self.env['DENY'] = error
                options = self.host_trace(tool)
                self.assertEqual(bool(options), not diagnostic)
                self.assertIn(diagnostic, messages.getvalue())
                result = self.run_command([*options, self.zsh, '-dfc', 'print control'])
                self.assertEqual(result.stdout, 'control\n')
        for error in ('strace: invalid option', 'strace: open: Permission denied'):
            self.env['DENY'] = error
            with self.assertRaisesRegex(AssertionError, error):
                self.host_trace(str(tracer))

    def test_real_shell_rejects_extra_and_disguised_commands(self):
        from benchmark_zsh import TRACE, comparable_trace, record_commands, work_counts

        true = '/bin/true' if Path('/bin/true').exists() else '/usr/bin/true'
        other = Path(true).with_name('false')
        self.assertTrue(other.is_file())
        # Independent markers survive the runtime queries' stderr redirection.
        self.mise = self.mock_command('mise', 'echo invoked >&8')
        alternate = self.mock_command(self.work / 'mise', 'echo alternate >&8')
        self.env.update(OTHER=str(alternate.parent), ABSOLUTE_MISE=str(self.mise))
        self.mise_log = self.home / 'calls'
        self.mise_log.touch()
        recorded = record_commands(self, list(self.bin.iterdir()))
        tracer = shutil.which('strace', path=os.defpath) if sys.platform.startswith('linux') else None
        options = self.host_trace(tracer)
        if options:
            print('Checking shell calls against host strace execve records', file=sys.stderr)

        def collect(command, *, baseline=False, mise=str(self.mise), invoked=0, scoped=None):
            script = "exec 8>&2\nPS4='+ %N:%i> '\n" + TRACE + """
print -r -- '-- changed precmd' >/dev/null
""" + command + """
print -r -- '-- directory transition' >/dev/null
print -rl -- completed precmd chpwd
"""
            self.log.unlink(missing_ok=True)
            result = self.run_command([*options, self.zsh, '-dfc', script])
            self.assertEqual(result.stderr.splitlines().count('invoked'), invoked)
            self.assertEqual(result.stderr.splitlines().count('alternate'), int(scoped is not None))
            if options:
                calls = self.log.read_text()
                self.assertIn(f'execve("{self.zsh}",', calls)
                # Exclude the shell and recorder handoffs to saved fixture files.
                observed = [(exe, json.loads(args)) for exe, args in
                            re.findall(r'execve\("([^"]+)", (\[.*?\]),', calls)
                            if exe != self.zsh and not exe.startswith(f'{self.fixtures}/exec-')]
                if scoped is not None:
                    self.assertEqual(observed, [(str(alternate), ['mise', *scoped.split()])], calls)
            raw = work_counts(self, result, recorded)
            rows = raw['argv']
            self.assertEqual(rows[0], ["print -r -- '-- changed precmd'"])
            self.assertEqual(rows[-1], ["print -r -- '-- directory transition'"])
            if options:
                self.assertEqual(observed, [(row[0], row[1:]) for row in rows[1:-1]], calls)
            return comparable_trace(rows, raw['pid'], baseline=baseline, expect_pid=False, mise=mise)

        control = collect(':', baseline=True)
        self.assertEqual(control, collect(':'))
        for command, expected in (
            (true, [true, true]),
            ('/bin/sh -c :', ['/bin/sh', '/bin/sh', '-c', ':']),
            ('command date +%s >/dev/null', [str(self.bin / 'date'), 'date', '+%s']),
        ):
            with self.subTest(command=command):
                candidate = collect(command)
                self.assertEqual(candidate[1:-1], [expected])
                self.assertNotEqual(control, candidate)
        path = str(self.mise)
        args = 'ls --current --installed --json'
        braced = 'cmd=mise; command "${cmd}"'
        for query in ('--version', args, 'completion zsh'):
            guarded = query if query == '--version' else f'--dry-run {query}'
            with self.subTest(query=query):
                command = f'command mise {query}'
                bare = collect(command, invoked=1)
                self.assertEqual(bare[1:-1], [[path, 'mise', *query.split()]])
                self.assertNotEqual(control, bare)
                self.assertEqual(bare, collect(f'if ! {command}; then exit 71; fi', invoked=1))
                self.assertEqual(bare, collect(f'{braced} {query}', invoked=1))
                with self.assertRaisesRegex(ValueError, 'command-local PATH'):
                    collect(f'PATH=$OTHER command mise {guarded}', scoped=guarded)
                if query != '--version':
                    reference = collect(command, baseline=True, invoked=1)
                    self.assertNotEqual(reference, bare)
                    self.assertEqual(reference, collect(f'command mise --dry-run {query}', invoked=1))
                    for source in ('cmd=mise; command "$cmd"', braced):
                        self.assertEqual(reference, collect(f'{source} {query}', baseline=True, invoked=1))
                    self.assertEqual(reference, collect(f'{braced} {guarded}', invoked=1))
            with self.subTest(query=query, path='alternate'), self.assertRaisesRegex(ValueError, 'command-local PATH'):
                collect('cmd=mise; PATH=$OTHER command "${cmd}" ' + guarded, scoped=guarded)
        for command in ('a=1 PATH=$OTHER b=2 command mise --version',
                        'PATH=$OTHER ARGV0=mise command mise --version',
                        'cmd=mise; if ! PATH=$OTHER command "${cmd}" --version; then exit 71; fi',
                        'cmd=mise; if ! a=1 PATH=$OTHER b=2 command "${cmd}" --version; then exit 71; fi',
                        'if ! PATH=$OTHER command mise --version; then exit 71; fi'):
            with self.subTest(command=command), self.assertRaisesRegex(ValueError, 'command-local PATH'):
                collect(command, scoped='--version')
        absolute = collect('PATH=$OTHER command "$ABSOLUTE_MISE" --version', invoked=1)
        self.assertEqual(absolute[1:-1], [[path, path, '--version']])
        for prefix in ('', 'PATH=$OTHER '):
            command = 'cmd=$ABSOLUTE_MISE; ' + prefix + 'command "${cmd}" --version'
            self.assertEqual(absolute, collect(command, invoked=1))
        spaced = self.work / 'mise with spaces'
        spaced.symlink_to(self.mise)
        self.env['SPACED'] = str(spaced)
        with self.subTest(path=spaced):
            masked = collect('ARGV0=mise command "${SPACED}" "two words"', invoked=1)
            self.assertEqual(masked[1:-1], [[str(spaced), 'mise', 'two words']])
        argument = collect('command mise example PATH=ignored', invoked=1)
        self.assertEqual(argument[1:-1], [[path, 'mise', 'example', 'PATH=ignored']])
        self.assertEqual(control, collect("print -r -- 'mise' 'ARGV0=/bin/true' '!' >/dev/null"))
        strings = "cmd=mise; print -r -- '${cmd}' 'mise' 'ARGV0=/bin/true' 'PATH=ignored' >/dev/null"
        self.assertEqual(control, collect(strings))
        with self.subTest(arguments='literal assignments'):
            literal = collect(braced + " example 'PATH=ignored' 'ARGV0=ignored'", invoked=1)
            self.assertEqual(literal[1:-1], [[path, 'mise', 'example', 'PATH=ignored', 'ARGV0=ignored']])
        self.assertEqual(collect(f'{path} --version', invoked=1)[1:-1], [[path, path, '--version']])
        self.assertEqual(control, collect('mise() { :; }; mise --version; print mise ARGV0=ignored >/dev/null'))
        nested = collect('mise() { command mise "$@"; }; mise "two words" ARGV0=arg', invoked=1)
        self.assertEqual(nested[1:-1], [[path, 'mise', 'two words', 'ARGV0=arg']])
        repeated = collect('command mise --version; command mise completion zsh; command mise --version', invoked=3)
        probe = [path, 'mise', '--version']
        self.assertEqual(repeated[1:-1], [probe, [path, 'mise', 'completion', 'zsh'], probe])
        for operand in ('$cmd', '"$cmd"', '${cmd}', '"${cmd}"'):
            with self.subTest(operand=operand):
                candidate = collect(f'cmd=mise; command {operand} --version', invoked=1)
                self.assertEqual(candidate[1:-1], [probe])
                self.assertNotEqual(control, candidate)
        for command in ('cmd=mise; if ! command "${cmd}" --version; then exit 71; fi',
                        'cmd=mise; if ! command -- "${cmd}" --version; then exit 71; fi',
                        'operand=mise; command "${operand}" --version',
                        'if ! command -- mise --version; then exit 71; fi',
                        'mise() { command mise "$@"; }; mise --version'):
            with self.subTest(command=command):
                self.assertEqual(collect(command, invoked=1)[1:-1], [probe])

        # Exercise the actual nested query and activation shapes with a distinct argv[0].
        setup = f'exe=mise; REPLY=$ABSOLUTE_MISE; set -- {args}; '
        query = 'REPLY=$(ARGV0=$exe command "$REPLY" "$@" </dev/null 2>/dev/null)'
        reference = collect(setup + query, baseline=True, invoked=1)
        self.assertEqual(reference[1:-1], [[path, 'mise', '--dry-run', *args.split()]])
        self.assertEqual(reference, collect(setup + query.replace('"$@"', '--dry-run "$@"'), invoked=1))
        activation = collect(setup + '''
typeset -A _dotfiles_mise=(exe mise)
shims=1
if ! code=$(MISE_ACTIVATE_SHIMS=$shims ARGV0=$_dotfiles_mise[exe] command "$REPLY" activate zsh 2>/dev/null); then
    exit 72
fi''', invoked=1)
        self.assertEqual(activation[1:-1], [[path, 'mise', 'activate', 'zsh']])
        with self.assertRaisesRegex(ValueError, 'Unresolved external target'):
            collect('path=(); command mise --version')
        with self.assertRaisesRegex(ValueError, 'Unresolved external target'):
            collect('cmd=mise; ARGV0=mise command "${cmd:-other}" --version', invoked=1)
        for assignments in ('', 'a=1 b=2 '):
            prefix = f'{assignments}ARGV0={true} command'
            reference = collect(f'{prefix} {true} {args}', baseline=True, mise=true)
            self.assertEqual(reference, collect(f'{prefix} {true} --dry-run {args}', mise=true))
            changed = collect(f'{prefix} {other} --dry-run {args}', mise=true)
            self.assertEqual(changed[1][1:], reference[1][1:])
            self.assertEqual(changed[1][0], str(other))
            self.assertNotEqual(reference, changed)
            conditional = f'if ! {prefix} {other} --dry-run {args}; then :; else exit 73; fi'
            self.assertEqual(collect(conditional, mise=true), changed)
            variable = prefix + ' "${cmd}"'
            self.assertEqual(collect(f'cmd={true}; {variable} {args}', baseline=True, mise=true), reference)
            self.assertEqual(collect(f'cmd={other}; {variable} --dry-run {args}', mise=true), changed)


class Timing(unittest.TestCase):
    def test_serial_segments_and_fixture_order(self):
        events = []
        class A(unittest.TestCase):
            __module__ = 'test_a'

            @classmethod
            def setUpClass(cls):
                events.append(cls.__module__)

            def setUp(self):
                events.append('setup')
                self.addCleanup(events.append, 'cleanup')

            def tearDown(self):
                events.append('teardown')

            def test_one(self):
                events.append('body')

            test_two = test_three = test_one

        class B(A):
            __module__ = 'test_b'

        suite = unittest.TestSuite([A('test_one'), A('test_two'), B('test_one'), A('test_three')])
        output = io.StringIO()
        with patch.object(run_suite, 'clock', side_effect=[1, 2, 3, 5, 8, 9, 12, 15]), redirect_stderr(output):
            result, _ = run_suite.execute(suite, 1, io.StringIO(), detailed=True)
        sequence = ['setup', 'body', 'teardown', 'cleanup']
        self.assertEqual(events, ['test_a', *sequence, *sequence, 'test_b', *sequence, 'test_a', *sequence])
        self.assertEqual(output.getvalue().count('[START] test_a'), 2)
        span, samples, partial = result.stats['test_a']
        self.assertEqual((span, sum(samples.values()), partial), (7, 6, False))
        self.assertEqual(result.stats['test_b'][0], 1)

    def test_only_paired_tests_are_timed(self):
        class Cases(unittest.TestCase):
            def setUp(self):
                if self._testMethodName == 'test_setup':
                    raise RuntimeError
                if self._testMethodName == 'test_cleanup':
                    self.addCleanup(int, 'bad')

            def test_pass(self):
                pass

            test_setup = test_cleanup = test_pass
            test_skip = unittest.skip('skip')(test_pass)
            test_unexpected = unittest.expectedFailure(lambda self: None)

            def test_failure(self):
                self.fail()

            @unittest.expectedFailure
            def test_expected(self):
                self.fail()

            def test_sub(self):
                with self.subTest():
                    self.fail()

        class Blocked(unittest.TestCase):
            @classmethod
            def setUpClass(cls):
                raise RuntimeError

            def test_blocked(self):
                pass

        suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(Cases), Blocked('test_blocked')])
        with patch.object(run_suite, 'clock', side_effect=range(16)):
            result, _ = run_suite.execute(suite, 1, io.StringIO())
        self.assertEqual(result.timing, dict.fromkeys(result.started, 1))
        self.assertEqual(len(result.timing), 8)
        self.assertEqual(len(result.errors), 3)
        result.startTest(Blocked('test_blocked'))
        self.assertEqual(len(result.timing), 8)

    def test_optional_timing_is_independent(self):
        bad = [True, '1', -1, float('nan'), float('inf'), 10 ** 400]
        mixed = dict(zip(map(str, range(len(bad))), bad), zero=0, valid=1.5)
        errors = []
        with patch.object(support, 'cleanup_errors', errors), redirect_stderr(io.StringIO()) as output:
            for payload in ({}, {'timing': []}, {'timing': None}, {'timing': {}}):
                self.assertEqual(run_suite.worker_samples(payload, {'case'}, 'test_x'), ({}, True))
            self.assertEqual(run_suite.worker_samples({'timing': dict(mixed, unexpected=1)}, set(mixed), 'test_x'),
                             ({'zero': 0, 'valid': 1.5}, True))
        self.assertEqual(output.getvalue().count('test_x timing incomplete'), 5)
        self.assertFalse(errors)

    def test_rank_raw_samples_across_workers(self):
        for count in (0, 1, 10, 11, 15):
            stats = {name: (3, {}, False) for name in ('b', 'a')}
            for index in reversed(range(count)):
                stats['ab'[index % 2]][1][f'case{index:02}'] = 0 if index != 10 else 0.0001
            with redirect_stderr(io.StringIO()) as output:
                run_suite.report_times(stats, 4, True)
            table, ranking = output.getvalue().split('Slowest tests (top 10)')
            self.assertLess(table.index('\na '), table.index('\nb '))
            expected = (['case10'] if count > 10 else []) + [f'case{i:02}' for i in range(count)]
            self.assertEqual(re.findall(r'case\d+', ranking), expected[:10])
            self.assertIn('0.000s' if count else 'N/A', ranking)
            self.assertIn('Suite wall time: 4.000s', ranking)

    def test_worker_collection_and_progress(self):
        case = 'mod.C.test'
        payload = dict(ids=[case], exit_code=0, cleanup_confirmed=True, outcome='COMPLETE',
                       counts={key: [case] if key in ('started', 'passed') else [] for key in run_suite.OUTCOMES})
        def launch(args, **kwargs):
            kwargs['stdout'].write(b'only once\n')
            Path(args[-1]).with_suffix('.result').write_text(json.dumps(payload))
            def poll():
                self.assertIn('[START] mod', output.getvalue())
                return 0
            return Mock(poll=poll)

        with tempfile.TemporaryDirectory() as root:
            for broken in (False, True):
                if broken:
                    payload['ids'] = []
                stats, errors = {}, []
                output = io.StringIO()
                output.buffer = io.BytesIO()
                with patch.object(run_suite, 'clock', side_effect=[2, 8]), redirect_stderr(output), \
                        patch.object(subprocess, 'Popen', side_effect=launch), patch.object(support, 'wait_group_exit'), \
                        patch.object(support, 'cleanup_errors', errors), patch.object(tempfile, 'tempdir', root):
                    counts = run_suite.parallel({'mod': [case]}, 2, 2, stats)
                self.assertEqual(bool(errors), broken)
                self.assertEqual(bool(counts['passed']), not broken)
                self.assertEqual(stats, {'mod': (6, {}, True)})
                self.assertEqual(output.buffer.getvalue(), b'only once\n')
                self.assertIn('[END] mod  6.000s', output.getvalue())

    def test_log_tail_bounds_and_budget(self):
        with tempfile.TemporaryDirectory() as root, redirect_stderr(io.StringIO()) as output:
            output.buffer = io.BytesIO()
            path = Path(root) / 'worker.log'
            deadline = time.monotonic() + 60
            run_suite.log_tail(path, deadline)
            path.write_bytes(b'old\n' * 100 + b'last\n' * 10)
            run_suite.log_tail(path, 0)
            run_suite.log_tail(path, deadline)
            self.assertEqual(output.buffer.getvalue(), b'last\n' * 10)
            path.write_bytes(b'x' * 5000)
            run_suite.log_tail(path, deadline)
            self.assertEqual(len(output.buffer.getvalue()), 4146)

    def test_cancellation_diagnostics_do_not_block_cleanup(self):
        closed = io.BytesIO()
        closed.close()
        broken = Mock()
        broken.buffer.closed = False
        broken.write.side_effect = broken.buffer.writelines.side_effect = OSError('unavailable')
        with tempfile.TemporaryDirectory() as root:
            log = Path(root) / 'worker.log'
            log.write_bytes(b'tail')
            for stream in (io.StringIO(), Mock(buffer=closed), broken):
                with self.subTest(stream=stream), redirect_stderr(stream):
                    run_suite.log_tail(log, time.monotonic() + 60)
            with redirect_stderr(Mock(buffer=io.BytesIO())), patch.object(Path, 'open', side_effect=PermissionError):
                run_suite.log_tail(log, time.monotonic() + 60)

        proc = Mock()
        proc.poll.side_effect = [None, 143]

        def launch(args, **kwargs):
            support.cancel_signal = 15
            run_suite.write_json(Path(args[-1]).with_suffix('.result'), dict(
                ids=['mod.C.test'], counts={key: [] for key in run_suite.OUTCOMES},
                outcome='CANCELLED', exit_code=143, cleanup_confirmed=True, timing={}))
            return proc

        with patch.multiple(support, cancel_signal=0, cancel_path=None, cancel_deadline=None, cleanup_errors=[]), \
                patch.object(subprocess, 'Popen', side_effect=launch), redirect_stderr(broken), \
                patch.object(support, 'wait_group_exit') as cleanup, patch.object(time, 'sleep'):
            run_suite.parallel({'mod': ['mod.C.test']}, 2, 2, {})
            cleanup.assert_called_once()
            self.assertEqual(support.cleanup_errors, [])
            self.assertEqual(run_suite.completion(0), dict(outcome='CANCELLED', exit_code=143, cleanup_confirmed=True))


class ParallelRunner(IsolatedTest):
    def setUp(self):
        super().setUp()
        for name in ('run_suite.py', 'support.py'):
            shutil.copy2(ROOT / 'tests' / name, self.work)
        self.env['DOTFILES_TEST_RESULT'] = str(self.work / 'completion.json')
        self.env['DOTFILES_TEST_CANCEL'] = str(self.work / 'cancel')

    def start_runner(self, *args):
        paths = (self.work / 'cancel', self.work / 'completion.json')
        for path in paths:
            path.unlink(missing_ok=True)
        return self.start_command([sys.executable, '-B', str(self.work / 'run_suite.py'), *args],
                                  runner_paths=paths)

    def suite(self, *args, code=0):
        proc = self.start_runner(*args)
        out, err = self.wait_command(proc, 30)
        self.assertEqual(proc.returncode, code, out + err)
        return err

    def fixture(self, module, source):
        (self.work / f'test_{module}.py').write_text(textwrap.dedent(source))

    def test_global_mise_gate_requires_the_exact_discovered_method(self):
        self.fixture('zsh', """
            import unittest
            class MiseGlobal(unittest.TestCase):
                def test_native_upgrade(self):
                    pass
                test_native_macos_upgrade = test_native_upgrade
        """)
        ordinary = self.suite('--mise-global')
        self.assertIn('Mandatory CI coverage: passed', ordinary)
        self.assertIn('Suite wall time:', ordinary)
        self.assertNotIn('Slowest tests', ordinary)
        self.assertNotIn('[START]', ordinary)
        self.fixture('zsh', """
            import unittest
            class MiseGlobal(unittest.TestCase):
                def test_other(self):
                    pass
        """)
        name = 'test_native_macos_upgrade' if sys.platform == 'darwin' else 'test_native_upgrade'
        self.assertIn(name, self.suite('--mise-global', code=1))

    def test_fixture_skip_and_subtest_results_match(self):
        self.fixture('import_skip', '''
            import unittest
            raise unittest.SkipTest('unavailable module import')
        ''')
        self.fixture('module_skip', '''
            import unittest
            def setUpModule():
                raise unittest.SkipTest('unavailable module fixture')
            class Tests(unittest.TestCase):
                def test_unreachable(self):
                    self.fail('module fixture should stop this')
        ''')
        self.fixture('cases', '''
            import unittest
            class Cases(unittest.TestCase):
                def test_pass(self):
                    pass
                @unittest.expectedFailure
                def test_expected(self):
                    self.fail('expected')
                @unittest.expectedFailure
                def test_unexpected(self):
                    pass
                def test_subtest(self):
                    for value in range(2):
                        with self.subTest(value=value):
                            self.fail('subtest')
            class FixtureError(unittest.TestCase):
                @classmethod
                def tearDownClass(cls):
                    raise RuntimeError('fixture')
                def test_pass(self):
                    pass
        ''')
        summaries = []
        for workers in (1, 4):
            stderr = self.suite('--parallel', str(workers), '--verbose', code=1)
            self.assertEqual(stderr.count('Slowest tests (top 10)'), 1)
            self.assertLess(stderr.index('Suite wall time:'), stderr.index('Discovered:'))
            ranking = stderr.split('Slowest tests (top 10)')[1]
            self.assertNotIn('ModuleSkipped', ranking)
            self.assertNotIn('test_unreachable', ranking)
            self.assertEqual(ranking.count('test_subtest'), 1)
            summaries.extend(line for line in stderr.splitlines() if line.startswith('Discovered:'))
        self.assertEqual(len(summaries), 2)
        self.assertEqual(*summaries)
        self.assertIn('Discovered: 7 | Ran: 6 | Passed: 2 | Failed: 2 | Errors: 1 | Skipped: 2', summaries[0])
        self.assertIn('Expected failures: 1 | Unexpected successes: 1', summaries[0])

    def test_native_module_selection_and_worker_bound(self):
        probe = '''
            import os
            import time
            import unittest
            def observe(event):
                with open('events', 'a') as log:
                    log.write(f'{event} {os.getpid()} {__name__}\\n')
            class NativeInstallers(unittest.TestCase):
                def test_selected(self):
                    observe('start')
                    from pathlib import Path
                    deadline = time.monotonic() + 5
                    while Path('events').read_text().count('start ') < 2:
                        self.assertLess(time.monotonic(), deadline, 'only one worker started')
                        time.sleep(0.02)
                    time.sleep(0.1)
                    observe('stop')
        '''
        self.fixture('platforms', textwrap.dedent(probe) + textwrap.dedent('''
            class Portable(unittest.TestCase):
                def test_not_selected(self):
                    self.fail('native mode must not run the entire module')
        '''))
        for module in run_suite.RUNTIME_GROUPS:
            self.fixture(module.removeprefix('test_'), probe)

        def check():
            events = self.work / 'events'
            events.unlink(missing_ok=True)
            self.suite('--native', '--parallel', '2')
            active = set()
            high = 0
            started = []
            for event in events.read_text().splitlines():
                action, pid, module = event.split()
                if action == 'start':
                    started.append(module)
                    active.add(pid)
                    high = max(high, len(active))
                else:
                    active.remove(pid)
            self.assertEqual(high, 2)
            self.assertEqual(active, set())
            for module in TMUX_MODULES:
                self.assertEqual(started.count(module), 1, module)

        check()
        runner = self.work / 'run_suite.py'
        original = runner.read_text()
        for missing in TMUX_MODULES:
            with self.subTest(missing=missing):
                omit = f'RUNTIME_GROUPS = tuple(m for m in RUNTIME_GROUPS if m != {missing!r})'
                runner.write_text(original.replace('    sys.exit(main())', f'    {omit}\n    sys.exit(main())'))
                with self.assertRaisesRegex(AssertionError, missing):
                    check()

    def test_worker_crash_cannot_pass(self):
        self.fixture('crash', '''
            import os
            from pathlib import Path
            import unittest
            class Cases(unittest.TestCase):
                def test_crash(self):
                    Path('crashed-worker').write_text(str(os.getpid()))
                    os._exit(7)
        ''')
        proc = self.start_runner('--parallel', '2')
        with patch.object(support, 'cleanup_errors', []) as errors:
            with self.assertRaisesRegex(RuntimeError, 'Runner did not confirm its worker cleanup'):
                self.wait_command(proc, 30)
            self.assertEqual(proc.returncode, 1)
            _, stderr = proc.communicate(timeout=1)
            self.assertIn('test_crash: worker exit 7', stderr)
            result = json.loads((self.work / 'completion.json').read_text())
            self.assertEqual(result, {'outcome': 'ERROR', 'exit_code': 1, 'cleanup_confirmed': False})
            self.assertTrue(self.cleanup_failed)
            self.stop_command(proc)
            self.assertEqual(len(errors), 1)
        # The injected worker exits without spawning any command.
        worker = int((self.work / 'crashed-worker').read_text())
        support.wait_group_exit(worker)
        with self.assertRaises(ProcessLookupError):
            os.kill(worker, 0)
        self.cleanup_failed = False

    def test_parallel_argument_validation(self):
        for arguments in (('--parallel',), ('--parallel', '0'), ('--parallel', '1.5')):
            with self.subTest(arguments=arguments), patch.object(sys, 'argv', ['run_suite.py', *arguments]), \
                 patch('run_suite.signal.signal'), patch('run_suite.unittest.TestLoader') as loader, \
                 redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    main()
                self.assertEqual(error.exception.code, 2)
                loader.assert_not_called()

    def test_nested_runner_requires_valid_completion_after_exit(self):
        receipt = self.work / 'synthetic-result.json'
        marker = self.work / 'synthetic-cancel'
        cases = (
            ('missing', None, 0, False, True),
            ('malformed', '{', 0, True, True),
            ('non-object', '[]', 0, False, True),
            ('wrong exit code', '{"outcome":"PASSED","exit_code":0,"cleanup_confirmed":true}', 1, False, True),
            ('wrong state', '{"outcome":"PASSED","exit_code":1,"cleanup_confirmed":true}', 1, False, True),
            ('unconfirmed', '{"outcome":"ERROR","exit_code":1,"cleanup_confirmed":false}', 1, False, True),
            ('runner error with cleanup', '{"outcome":"ERROR","exit_code":1,"cleanup_confirmed":true}', 1, False, False),
        )
        for name, contents, actual, reaped, invalid in cases:
            with self.subTest(name=name), patch.object(support, 'cleanup_errors', []) as errors:
                receipt.unlink(missing_ok=True)
                if contents is not None:
                    receipt.write_text(contents)
                proc = self.start_command([sys.executable, '-B', '-c', f'raise SystemExit({actual})'],
                                          runner_paths=(marker, receipt))
                if reaped:
                    proc.communicate(timeout=5)
                if invalid:
                    with self.assertRaisesRegex(RuntimeError, 'Nested Runner PID.*synthetic-result.json'):
                        if reaped:
                            self.stop_command(proc)
                        else:
                            self.wait_command(proc, 5)
                    self.assertTrue(self.cleanup_failed)
                    self.assertEqual(len(errors), 1)
                else:
                    self.wait_command(proc, 5)
                    self.assertFalse(errors)
                self.assertEqual(proc.returncode, actual)
                self.stop_command(proc)
                self.assertEqual(len(errors), int(invalid))
                # This fixture never creates a worker or an independent session.
                support.wait_group_exit(proc.pid)
                self.cleanup_failed = False

    def test_nested_runner_timeout_preserves_timeout_with_valid_completion(self):
        marker = self.work / 'timeout-cancel'
        receipt = self.work / 'timeout-result.json'
        script = textwrap.dedent('''
            from pathlib import Path
            import sys
            import time
            end = time.monotonic() + 5
            while not Path(sys.argv[1]).exists() and time.monotonic() < end:
                time.sleep(0.01)
            if not Path(sys.argv[1]).exists():
                raise SystemExit(1)
            Path(sys.argv[2]).write_text('{"outcome":"CANCELLED","exit_code":143,"cleanup_confirmed":true}')
            raise SystemExit(143)
        ''')
        proc = self.start_command([sys.executable, '-B', '-c', script, str(marker), str(receipt)],
                                  runner_paths=(marker, receipt))
        with self.assertRaises(subprocess.TimeoutExpired):
            self.wait_command(proc, 0.1)
        self.assertEqual(proc.returncode, 143)
        self.assertFalse(self.cleanup_failed)

    def test_nested_runner_failed_stop_is_reported_once(self):
        paths = (self.work / 'cancel', self.work / 'completion.json')
        # A mock models a Runner whose cancellation marker cannot be written.
        proc = Mock(pid=123, args=['fixture'], returncode=None, group_checked=False, runner_paths=paths)
        with patch.object(support, 'cleanup_errors', []) as errors, \
             patch.object(support, 'publish_cancel', side_effect=PermissionError('marker denied')) as publish:
            with self.assertRaisesRegex(RuntimeError, 'marker denied'):
                self.stop_command(proc)
            self.stop_command(proc)
            publish.assert_called_once()
            proc.communicate.assert_not_called()
            self.assertTrue(self.cleanup_failed)
            self.assertEqual(len(errors), 1)
        self.cleanup_failed = False

    def test_nested_parallel_cancel_stops_worker_and_command_before_returning(self):
        self.fixture('cancel', '''
            import os
            from pathlib import Path
            import time
            from support import IsolatedTest
            ready = Path(__file__).with_name('ready')
            class Cases(IsolatedTest):
                def test_first(self):
                    ready.with_name('worker-pid').write_text(str(os.getpid()))
                    def clean():
                        time.sleep(3.3)
                        ready.with_name('cleaned').touch()
                    self.addCleanup(clean)
                    self.run_command(['/bin/bash', '-c', 'printf "%s\\\\n" "$$" > "$1"; exec /bin/sleep 30',
                                      'fixture', str(ready)])
                def test_second(self):
                    ready.with_name('unexpected').touch()
        ''')
        runner = self.start_runner('--parallel', '2')
        deadline = time.monotonic() + 8
        while not (self.work / 'ready').exists():
            self.assertLess(time.monotonic(), deadline, 'external command never started')
            time.sleep(0.05)
        marker = self.work / 'parent-cancel'
        support.publish_cancel(marker, 15, time.monotonic() + 16)
        with patch.multiple(support, cancel_path=marker, cancel_signal=0, cancel_deadline=None):
            with self.assertRaises(support.Cancelled):
                self.wait_command(runner, 10)
        self.assertEqual(runner.returncode, 143)
        for name in ('worker-pid', 'ready'):
            pid = int((self.work / name).read_text())
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)
        self.assertTrue((self.work / 'cleaned').exists())
        self.assertFalse((self.work / 'unexpected').exists())
        result = json.loads((self.work / 'completion.json').read_text())
        self.assertEqual(result, {'outcome': 'CANCELLED', 'exit_code': 143, 'cleanup_confirmed': True})
