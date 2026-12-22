import io
import json
import os
import shutil
import subprocess
import sys
import textwrap
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import Mock, patch

import support
from run_suite import main, run, verdict
from support import IsolatedTest, ROOT


class RunnerPolicy(unittest.TestCase):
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
    def test_real_shell_rejects_extra_and_disguised_commands(self):
        from benchmark_zsh import TRACE, comparable_trace, record_commands, work_counts

        zsh = shutil.which('zsh', path=os.defpath)
        if not zsh:
            self.skipTest('zsh unavailable')
        self.mise = Path('/bin/true' if Path('/bin/true').exists() else '/usr/bin/true')
        other = self.mise.with_name('false')
        self.assertTrue(other.is_file())
        self.mise_log = self.home / 'calls'
        self.mise_log.touch()
        recorded = record_commands(self, list(self.bin.iterdir()))
        tracer = shutil.which('strace', path=os.defpath) if sys.platform.startswith('linux') else None

        def collect(command, *, baseline=False):
            script = "PS4='+ %N:%i> '\n" + TRACE + """
print -r -- '-- changed precmd' >/dev/null
""" + command + """
print -r -- '-- directory transition' >/dev/null
print -rl -- completed precmd chpwd
"""
            args = [zsh, '-dfc', script]
            log = self.work / 'execve'
            if tracer:
                args = [tracer, '-f', '-qq', '-e', 'execve', '-s', '4096', '-o', str(log), *args]
            result = self.run_command(args)
            counts = work_counts(self, result, recorded)
            raw = counts['argv']
            self.assertEqual(raw[0], ["print -r -- '-- changed precmd'"])
            self.assertEqual(raw[-1], ["print -r -- '-- directory transition'"])
            if tracer:
                calls = log.read_text()
                for row in raw[1:-1]:
                    self.assertIn(f'execve("{row[0]}", {json.dumps(row[1:])},', calls)
            return comparable_trace(raw, counts['pid'], baseline=baseline, expect_pid=False,
                                    mise=str(self.mise))

        control = collect(':', baseline=True)
        self.assertEqual(control, collect(':'))
        for command, expected in (
            (str(self.mise), [str(self.mise), str(self.mise)]),
            ('/bin/sh -c :', ['/bin/sh', '/bin/sh', '-c', ':']),
            ('command date +%s >/dev/null', [str(self.bin / 'date'), 'date', '+%s']),
        ):
            with self.subTest(command=command):
                candidate = collect(command)
                self.assertEqual(candidate[1:-1], [expected])
                self.assertNotEqual(control, candidate)
        args = 'ls --current --installed --json'
        prefix = f'ARGV0={self.mise} command'
        reference = collect(f'{prefix} {self.mise} {args}', baseline=True)
        self.assertEqual(reference, collect(f'{prefix} {self.mise} --dry-run {args}'))
        changed = collect(f'{prefix} {other} --dry-run {args}')
        self.assertEqual(changed[1][1:], reference[1][1:])
        self.assertEqual(changed[1][0], str(other))
        self.assertNotEqual(reference, changed)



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
        self.assertIn('Mandatory CI coverage: passed', self.suite('--mise-global'))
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
            stderr = self.suite('--parallel', str(workers), code=1)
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
                    log.write(f'{event} {os.getpid()}\\n')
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
        for module in ('vim', 'zsh', 'tmux', 'themes'):
            self.fixture(module, probe)
        self.suite('--native', '--parallel', '2')
        active = set()
        high = 0
        for event in (self.work / 'events').read_text().splitlines():
            action, pid = event.split()
            if action == 'start':
                active.add(pid)
                high = max(high, len(active))
            else:
                active.remove(pid)
        self.assertEqual(high, 2)
        self.assertEqual(active, set())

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
