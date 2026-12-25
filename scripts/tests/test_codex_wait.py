import errno
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from unittest.mock import Mock, patch

SCRIPT = Path(__file__).resolve().parents[1] / 'codex_wait.py'
SPEC = importlib.util.spec_from_file_location('codex_wait', SCRIPT)
watch = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(watch)
SHA = 'a' * 40
PR_SHA = 'b' * 40
REPO = 'example/dotfiles'


class WatcherTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='dotfiles-watch-test-'))
        self.jobs = self.root / 'work' / 'codex-watch'
        self.simulated_cleanup_failures = set()
        self.addCleanup(self.finish_jobs)
        self.env = {key: value for key, value in os.environ.items() if not key.upper().startswith('GIT_')}
        home = self.root / 'fake-home'
        home.mkdir()
        self.env.update(HOME=str(home), USERPROFILE=str(home), XDG_CONFIG_HOME=str(home),
                        GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
        self.git('init', '-q')
        (self.root / '.gitignore').write_text('/work/codex-watch/\n')
        (self.root / 'tests').mkdir()
        self.runner = self.root / 'tests' / 'run.sh'
        self.runner.write_text('exec "$PYTHON_FOR_FIXTURE" -B tests/fixture.py\n')
        self.fixture = self.root / 'tests' / 'fixture.py'
        self.env['PYTHON_FOR_FIXTURE'] = sys.executable

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root, env=self.env,
                                       stderr=subprocess.PIPE, timeout=10)

    def fixture_commit(self, source='finish("PASSED", 0)'):
        common = '''
            import json
            import os
            from pathlib import Path
            import sys
            import time
            job = Path(os.environ['DOTFILES_TEST_RESULT']).parent

            def finish(outcome, code, cleanup=True):
                (job / 'runner-result.json').write_text(json.dumps({
                    'outcome': outcome, 'exit_code': code, 'cleanup_confirmed': cleanup
                }))
                sys.exit(code)
        '''
        self.fixture.write_text(textwrap.dedent(common) + '\n' + textwrap.dedent(source))
        self.git('add', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.com', 'commit', '-qm', 'fixture')

    def command(self, *args, code=0):
        proc = subprocess.run([sys.executable, '-B', str(SCRIPT), *args], cwd=self.root, env=self.env,
                              capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return json.loads(proc.stdout) if proc.stdout else None

    def observe(self, command, job, *args, code=0):
        with patch.object(watch, 'locations', return_value=(self.root, job.parent)), \
                redirect_stdout(io.StringIO()) as output:
            self.assertEqual(watch.main([command, job.name, *args]), code, output.getvalue())
        return json.loads(output.getvalue())

    def finish_jobs(self, timeout=12):
        jobs = [job for job in self.jobs.iterdir() if watch.JOB_ID.fullmatch(job.name)] if self.jobs.exists() else []
        deadline = time.monotonic() + timeout
        try:
            for job in jobs:
                if watch.terminal_result(job) is None:
                    watch.cancel(job)
            while jobs:
                pending = []
                for job in jobs:
                    with watch.lease(job) as worker_released:
                        result = watch.terminal_result(job)
                        if not worker_released or result is None:
                            pending.append(job)
                            continue
                        simulated = (job.name in self.simulated_cleanup_failures
                                     and (job / 'fixture-exiting').is_file())
                        if not result['cleanup_confirmed'] and not simulated:
                            raise RuntimeError(f'{job.name} did not confirm cleanup')
                        request_path = job / 'request.json'
                        if result['cleanup_confirmed'] and request_path.exists():
                            active = watch.reservation(self.jobs, watch.request_for(job))
                            try:
                                if active.samefile(request_path):
                                    pending.append(job)
                            except FileNotFoundError:
                                pass
                jobs = pending
                if jobs:
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f'Worker shutdown unconfirmed for {[job.name for job in jobs]}')
                    time.sleep(0.05)
        except (watch.JobError, OSError, RuntimeError, ValueError) as error:
            self.fail(f'Fixture cleanup failed; preserved {self.root}: {error}')
        shutil.rmtree(self.root)

    def start(self, *args):
        record = self.command('local', *args)
        self.assertRegex(record['job_id'], watch.JOB_ID)
        return record['job_id']

    def reserved_local_job(self):
        store = Path(tempfile.mkdtemp(dir=self.root))
        job = store / ('1' * 32)
        job.mkdir()
        request = dict(kind='local', root=str(self.root), fingerprint='fixture', timeout=60,
                       mode=None, parallel=None, verbose=False)
        watch.atomic_json(job / 'request.json', dict(request, job_id=job.name))
        (job / 'output.log').touch()
        active = watch.reservation(store, request)
        os.link(job / 'request.json', active)
        return job, request, active

    def fault_lease_close(self, job, *, publish=None):
        real_open = Path.open

        def open_path(path, *args, **kwargs):
            stream = real_open(path, *args, **kwargs)
            if path != job / 'output.log':
                return stream

            def close():
                stream.close()
                if publish is not None:
                    publish()
                raise OSError(errno.EIO, 'Lease close failed')

            wrapped = Mock(wraps=stream)
            wrapped.close.side_effect = close
            return wrapped

        return patch.object(Path, 'open', open_path)

    def test_runner_stop_failures_preserve_reservation(self):
        cases = (
            ('ERROR', 'terminate', PermissionError('terminate denied'), None),
            ('ERROR', 'kill', PermissionError('kill denied'), None),
            ('CANCELLED', 'kill', PermissionError('kill denied'), None),
            ('TIMED_OUT', 'wait', subprocess.TimeoutExpired('forced Runner exit', 2), None),
            ('TIMED_OUT', 'wait', None, -9),
            ('ERROR', 'poll', RuntimeError('cannot confirm exit'), None),
        )
        for boundary, operation, fault, exit_code in cases:
            with self.subTest(boundary=boundary, operation=operation, fault=fault):
                job, request, active = self.reserved_local_job()
                proc = Mock(pid=123, returncode=None)
                proc.poll.return_value = None
                if operation == 'poll':
                    proc.poll.side_effect = [None, fault]
                if operation in ('kill', 'terminate'):
                    getattr(proc, operation).side_effect = fault

                def wait(timeout):
                    if timeout == watch.RUNNER_GRACE:
                        raise subprocess.TimeoutExpired('Runner grace', timeout)
                    if fault is not None:
                        raise fault
                    proc.returncode = exit_code
                    return exit_code

                proc.wait.side_effect = wait
                trigger = OSError('monitor failed') if boundary == 'ERROR' else boundary
                with patch.object(watch, 'fingerprint', return_value='fixture'), \
                     patch.object(watch, 'stopped', side_effect=[None, None, trigger]), \
                     patch.object(watch.subprocess, 'Popen', return_value=proc) as spawn:
                    watch.worker(job)
                    record = watch.terminal_result(job)
                    self.assertEqual(record['outcome'], 'ERROR')
                    self.assertEqual(record['original_outcome'], boundary)
                    self.assertFalse(record['cleanup_confirmed'])
                    self.assertEqual(record['exit_code'], exit_code)
                    self.assertEqual(record['runner_pid'], proc.pid)
                    if fault is not None:
                        self.assertIn(str(fault), record['detail'])
                    if boundary == 'ERROR':
                        self.assertIn('monitor failed', record['detail'])
                    self.assertTrue(active.samefile(job / 'request.json'))
                    retry = watch.launch(job.parent, request)
                    self.assertTrue(retry['reused'])
                    self.assertFalse(retry['accepted'])
                    self.assertEqual(retry['job_id'], job.name)
                    spawn.assert_called_once()

    def test_runner_start_failure_releases_reservation(self):
        job, _, active = self.reserved_local_job()
        with patch.object(watch, 'fingerprint', return_value='fixture'), \
             patch.object(watch.subprocess, 'Popen', side_effect=OSError('cannot start Runner')):
            watch.worker(job)
        record = watch.terminal_result(job)
        self.assertEqual(record['outcome'], 'ERROR')
        self.assertIn('cannot start Runner', record['detail'])
        self.assertTrue(record['cleanup_confirmed'])
        self.assertFalse(active.exists())

    def test_runner_error_can_release_reservation_with_valid_cleanup_evidence(self):
        job, _, active = self.reserved_local_job()
        proc = Mock(pid=123, returncode=None)
        proc.poll.return_value = None

        def finish(timeout):
            proc.returncode = 1
            watch.atomic_json(job / 'runner-result.json', watch.result('ERROR', exit_code=1))
            return proc.returncode

        proc.wait.side_effect = finish
        with patch.object(watch, 'fingerprint', return_value='fixture'), \
             patch.object(watch, 'stopped', side_effect=[None, None, OSError('monitor failed')]), \
             patch.object(watch.subprocess, 'Popen', return_value=proc):
            watch.worker(job)
        record = watch.terminal_result(job)
        self.assertEqual(record['outcome'], 'ERROR')
        self.assertEqual(record['exit_code'], 1)
        self.assertIn('monitor failed', record['detail'])
        self.assertTrue(record['cleanup_confirmed'])
        self.assertFalse(active.exists())

    @unittest.skipUnless(sys.platform in ('linux', 'darwin'), 'native local jobs require Linux or macOS')
    def test_wait_cancel_reuse_and_conflicting_inputs(self):
        self.fixture_commit('''
            (job / 'child-ready').touch()
            while not (job / 'runner-cancel').exists():
                time.sleep(0.02)
            (job / 'child-cleaned').touch()
            finish('CANCELLED', 143)
        ''')
        with ThreadPoolExecutor(max_workers=2) as launches:
            first, second = list(launches.map(lambda _: self.command('local', '--quick'), range(2)))
        job_id = first['job_id']
        self.assertEqual(second['job_id'], job_id)
        self.assertEqual({first['reused'], second['reused']}, {False, True})
        self.assertIn(job_id, self.command('local', '--ci', code=1)['detail'])
        expired = self.command('wait', job_id, '--timeout', '0.05', code=1)
        self.assertTrue(expired['wait_expired'])
        self.assertFalse(expired['cancel_requested'])
        ready = self.jobs / job_id / 'child-ready'
        deadline = time.monotonic() + 5
        while not ready.exists():
            self.assertLess(time.monotonic(), deadline, 'fixture runner did not start')
            time.sleep(0.02)
        (self.root / 'untracked').touch()
        self.assertIn(job_id, self.command('local', '--quick', code=1)['detail'])
        self.assertEqual(self.command('status', job_id)['outcome'], 'RUNNING')
        self.assertTrue(self.command('cancel', job_id)['cancel_requested'])
        final = self.command('wait', job_id, code=1)
        self.assertEqual(final['outcome'], 'CANCELLED')
        self.assertEqual(final['exit_code'], 143)
        self.assertTrue(final['cleanup_confirmed'])
        self.assertGreater(final['elapsed_seconds'], 0)
        self.assertTrue((self.jobs / job_id / 'child-cleaned').is_file())
        deadline = time.monotonic() + 3
        while list((self.jobs / 'active').iterdir()):
            self.assertLess(time.monotonic(), deadline, 'worker did not release its reservation')
            time.sleep(0.02)

    @unittest.skipUnless(sys.platform in ('linux', 'darwin'), 'native local jobs require Linux or macOS')
    def test_timeout_and_unconfirmed_cleanup(self):
        self.fixture_commit('''
            while not (job / 'runner-cancel').exists():
                time.sleep(0.02)
            (job / 'fixture-exiting').touch()
            finish('ERROR', 1, cleanup=False)
        ''')
        job_id = self.start('--timeout', '2')
        finished = self.command('wait', job_id, code=1)
        self.assertEqual(finished['outcome'], 'ERROR')
        self.assertEqual(finished['original_outcome'], 'TIMED_OUT')
        self.assertEqual(finished['exit_code'], 1)
        self.assertFalse(finished['cleanup_confirmed'])
        self.assertGreater(finished['elapsed_seconds'], 0)
        self.assertEqual(len(list((self.jobs / 'active').iterdir())), 1)
        self.simulated_cleanup_failures.add(job_id)

    @unittest.skipUnless(sys.platform in ('linux', 'darwin'), 'native local jobs require Linux or macOS')
    def test_success_becomes_stale_and_corrupt_results_fail(self):
        self.fixture_commit()
        job_id = self.start()
        final = self.command('wait', job_id)
        self.assertEqual(final['outcome'], 'PASSED')
        self.assertGreater(final['elapsed_seconds'], 0)
        self.assertRegex(final['started_at'], r'^\d{4}-\d\d-\d\dT.*Z$')
        self.assertRegex(final['finished_at'], r'^\d{4}-\d\d-\d\dT.*Z$')
        self.runner.chmod(self.runner.stat().st_mode | stat.S_IXUSR)
        self.assertEqual(self.command('status', job_id, code=1)['outcome'], 'STALE')
        result_path = self.jobs / job_id / 'result.json'
        original = json.loads(result_path.read_text())
        self.assertEqual(original['outcome'], 'PASSED')
        try:
            result_path.write_text('{"outcome":"PASSED"}')
            self.assertEqual(self.command('status', job_id, code=1)['outcome'], 'ERROR')
        finally:
            watch.atomic_json(result_path, original)

    @unittest.skipUnless(sys.platform in ('linux', 'darwin'), 'native local jobs require Linux or macOS')
    def test_running_record_without_worker_lease_cannot_claim_cleanup(self):
        self.fixture_commit()
        job = self.jobs / ('1' * 32)
        job.mkdir(parents=True)
        request = {'job_id': job.name, 'kind': 'local', 'root': str(self.root)}
        watch.atomic_json(job / 'request.json', request)
        watch.atomic_json(job / 'state.json', {'job_id': job.name, 'outcome': 'RUNNING'})
        (job / 'output.log').touch()
        active = watch.reservation(self.jobs, request)
        os.link(job / 'request.json', active)
        inspection = self.command('status', job.name, code=1)
        self.assertIn('unconfirmed', inspection['detail'])
        self.assertEqual(self.command('cancel', job.name, code=1)['outcome'], 'ERROR')
        self.assertTrue(active.is_file())
        self.assertFalse((job / 'cancel').exists())
        # This job was created by the test without spawning any worker.
        watch.atomic_json(job / 'result.json', watch.result('ERROR', job_id=job.name))
        active.unlink()

    def test_wait_keeps_its_deadline_when_the_lease_cannot_be_observed(self):
        job, _, active = self.reserved_local_job()
        watch.atomic_json(job / 'state.json', dict(job_id=job.name, outcome='RUNNING'))
        error = watch.LeaseUnavailable('Cannot acquire worker lease: Operation not permitted')
        for after_first_poll in ('unavailable', 'contended', 'published'):
            with self.subTest(after_first_poll=after_first_poll):
                @contextmanager
                def probe(_job, *, observer=False):
                    if after_first_poll == 'contended' and clock.sleep.called:
                        yield False
                    else:
                        raise error

                def sleep(seconds):
                    elapsed[0] += seconds
                    if after_first_poll == 'published':
                        watch.atomic_json(job / 'result.json', watch.result('PASSED', exit_code=0, job_id=job.name))

                elapsed = [0]
                clock = Mock(monotonic=lambda: elapsed[0])
                clock.sleep.side_effect = sleep
                with patch.object(watch, 'lease', probe), patch.object(watch, 'time', clock), \
                        patch.object(watch, 'fingerprint', return_value='fixture') as verify:
                    reply = self.observe('wait', job, '--timeout', '0.25',
                                         code=int(after_first_poll != 'published'))
                delays = [call.args[0] for call in clock.sleep.call_args_list]
                if after_first_poll == 'published':
                    self.assertEqual(reply['outcome'], 'PASSED')
                    self.assertEqual(delays, [watch.INTERVAL])
                    self.assertNotIn('wait_expired', reply)
                    verify.assert_called_once_with(str(self.root), 0.25)
                    (job / 'result.json').unlink()
                else:
                    self.assertEqual(reply['outcome'], 'RUNNING' if after_first_poll == 'contended' else 'UNCONFIRMED')
                    self.assertTrue(reply['wait_expired'])
                    self.assertEqual(delays[:2], [watch.INTERVAL, watch.INTERVAL])
                    self.assertEqual(len(delays), 3)
                    self.assertAlmostEqual(sum(delays), 0.25)
                    verify.assert_not_called()
                self.assertTrue(active.samefile(job / 'request.json'))
                self.assertFalse((job / 'cancel').exists())
                self.assertIsNone(watch.terminal_result(job))

    def test_result_published_during_any_lease_observation_is_revalidated(self):
        job, _, _ = self.reserved_local_job()
        path = job / 'result.json'
        for observation in (True, False, watch.LeaseUnavailable('lease unavailable')):
            for evidence, expected in (('valid', 'PASSED'), ('stale', 'STALE'), ('invalid', 'ERROR'),
                                       ('corrupt', 'ERROR')):
                with self.subTest(observation=observation, evidence=evidence):
                    @contextmanager
                    def probe(_job, *, observer=False):
                        if evidence == 'corrupt':
                            path.write_text('{')
                        else:
                            code = 1 if evidence == 'invalid' else 0
                            watch.atomic_json(path, watch.result('PASSED', exit_code=code, job_id=job.name))
                        if isinstance(observation, watch.LeaseUnavailable):
                            raise observation
                        yield observation

                    fingerprint = 'changed' if evidence == 'stale' else 'fixture'
                    with patch.object(watch, 'lease', probe), patch.object(watch, 'fingerprint', return_value=fingerprint):
                        reply = self.observe('status', job, code=int(expected != 'PASSED'))
                    self.assertEqual(reply['outcome'], expected)
                    path.unlink()
        watch.atomic_json(path, watch.result('PASSED', exit_code=0, job_id=job.name))
        with patch.object(watch, 'lease') as probe, patch.object(watch, 'fingerprint', return_value='fixture'):
            self.assertEqual(self.observe('status', job)['outcome'], 'PASSED')
        probe.assert_not_called()

    def test_observer_close_error_preserves_bounded_wait_and_terminal_precedence(self):
        job, _, active = self.reserved_local_job()
        watch.atomic_json(job / 'state.json', dict(job_id=job.name, outcome='RUNNING'))
        path = job / 'result.json'
        record = watch.result('PASSED', exit_code=0, job_id=job.name)
        with self.fault_lease_close(job):
            reply = self.observe('status', job, code=1)
            self.assertEqual(reply['outcome'], 'UNCONFIRMED')
            self.assertIn('Cannot close worker lease probe', reply['detail'])
            self.assertNotIn('cleanup_confirmed', reply)
            reply = self.observe('cancel', job, code=1)
            self.assertFalse(reply['accepted'])
            for publishes in (False, True):
                with self.subTest(publishes=publishes):
                    elapsed = 0

                    def sleep(delay):
                        nonlocal elapsed
                        elapsed += delay
                        if publishes and elapsed >= 2 * watch.INTERVAL:
                            watch.atomic_json(path, record)

                    clock = Mock(monotonic=lambda: elapsed, sleep=sleep)
                    with patch.object(watch, 'time', clock), patch.object(watch, 'fingerprint', return_value='fixture'):
                        reply = self.observe('wait', job, '--timeout', '0.25', code=int(not publishes))
                    if publishes:
                        self.assertEqual(reply['outcome'], 'PASSED')
                        self.assertNotIn('wait_expired', reply)
                        self.assertEqual(elapsed, 2 * watch.INTERVAL)
                        path.unlink()
                    else:
                        self.assertEqual(reply['outcome'], 'UNCONFIRMED')
                        self.assertTrue(reply['wait_expired'])
                        self.assertEqual(elapsed, 0.25)
                        self.assertFalse(path.exists())
        for terminal, expected in ((record, 'PASSED'), (dict(record, exit_code=1), 'ERROR')):
            with self.subTest(expected=expected):
                with self.fault_lease_close(job, publish=lambda: watch.atomic_json(path, terminal)), \
                        patch.object(watch, 'fingerprint', return_value='fixture'):
                    reply = self.observe('status', job, code=int(expected != 'PASSED'))
                self.assertEqual(reply['outcome'], expected)
                if expected == 'ERROR':
                    self.assertIn('Invalid success evidence', reply['detail'])
                path.unlink()
        self.assertTrue(active.samefile(job / 'request.json'))
        self.assertFalse((job / 'cancel').exists())

    def test_lease_close_error_keeps_body_errors_and_worker_reservation(self):
        job, _, active = self.reserved_local_job()
        body_error = OSError(errno.EIO, 'Body failed')
        with self.assertRaisesRegex(OSError, 'Body failed') as failed, watch.lease(job, observer=True):
            raise body_error
        self.assertIs(failed.exception, body_error)
        with self.fault_lease_close(job):
            with self.assertRaisesRegex(OSError, 'Lease close failed') as failed, watch.lease(job, observer=True):
                raise body_error
            self.assertIs(failed.exception.__context__, body_error)
        with self.fault_lease_close(job), patch.object(watch, 'local_job', return_value=watch.result('PASSED', exit_code=0)):
            with self.assertRaisesRegex(OSError, 'Lease close failed'):
                watch.worker(job)
        self.assertTrue(active.samefile(job / 'request.json'))
        self.assertEqual(watch.terminal_result(job)['outcome'], 'PASSED')

    def test_unavailable_lease_preserves_ownership_and_blocks_cancellation_and_reuse(self):
        job, request, active = self.reserved_local_job()
        state = dict(job_id=job.name, outcome='RUNNING')
        watch.atomic_json(job / 'state.json', state)
        clock = Mock()
        clock.monotonic.side_effect = (0, 0, 0.05, 0, 0, 0.05)
        with patch.object(watch, 'lease', side_effect=watch.LeaseUnavailable('Operation not permitted')), \
                patch.object(watch, 'READY_TIMEOUT', 0.05), patch.object(watch, 'time', clock), \
                patch.object(watch.subprocess, 'Popen') as spawn, patch.object(watch, 'local_job') as run:
            reply = self.observe('status', job, code=1)
            self.assertEqual(reply['outcome'], 'UNCONFIRMED')
            self.assertIn('Operation not permitted', reply['detail'])
            self.assertNotIn('cleanup_confirmed', reply)
            reply = self.observe('cancel', job, code=1)
            self.assertEqual(reply['outcome'], 'UNCONFIRMED')
            self.assertFalse(reply['accepted'])
            self.assertIn('No cancellation marker was written', reply['detail'])
            for reply in (watch.launch(job.parent, request), watch.readiness(job, proc=Mock(poll=lambda: None))):
                self.assertEqual(reply['outcome'], 'UNCONFIRMED')
                self.assertFalse(reply['accepted'])
                self.assertEqual(reply['job_id'], job.name)
                self.assertEqual(reply['log'], str(job / 'output.log'))
            with self.assertRaisesRegex(watch.JobError, f'Active job conflict: {job.name}'):
                watch.launch(job.parent, dict(request, mode='--quick'))
            with self.assertRaisesRegex(watch.JobError, 'Operation not permitted'):
                watch.worker(job)
        self.assertEqual([call.args[0] for call in clock.sleep.call_args_list], [0.05, 0.05])
        run.assert_not_called()
        spawn.assert_not_called()
        self.assertTrue(active.samefile(job / 'request.json'))
        self.assertEqual(set(job.parent.iterdir()), {active.parent, job})
        self.assertEqual(watch.read_json(job / 'state.json'), state)
        self.assertFalse((job / 'cancel').exists())
        self.assertIsNone(watch.terminal_result(job))

    def test_readiness_expiry_without_state_preserves_the_reservation(self):
        job, _, active = self.reserved_local_job()
        clock = Mock()
        clock.monotonic.side_effect = (0, 0, watch.READY_TIMEOUT)
        with patch.object(watch, 'time', clock):
            reply = watch.readiness(job, proc=Mock(poll=lambda: None))
        self.assertFalse(reply['accepted'])
        self.assertEqual(reply['outcome'], 'ERROR')
        self.assertEqual(reply['job_id'], job.name)
        self.assertEqual(reply['log'], str(job / 'output.log'))
        self.assertEqual(self.observe('status', job, code=1)['outcome'], 'ERROR')
        with watch.lease(job) as acquired:
            self.assertIs(acquired, True)
            reply = self.observe('wait', job, code=1)
            self.assertEqual(reply['outcome'], 'ERROR')
            self.assertNotIn('wait_expired', reply)
            self.assertEqual(self.observe('cancel', job, code=1)['outcome'], 'ERROR')
            watch.atomic_json(job / 'state.json', dict(job_id=job.name, outcome='RUNNING'))
            self.assertEqual(self.observe('status', job)['outcome'], 'RUNNING')
            watch.atomic_json(job / 'result.json', watch.result('FAILED', exit_code=1, job_id=job.name))
            self.assertEqual(self.observe('wait', job, code=1)['outcome'], 'FAILED')
        self.assertTrue(active.samefile(job / 'request.json'))
        self.assertFalse((job / 'cancel').exists())

    def test_readiness_retries_unavailable_observation_and_accepts_published_result(self):
        job, _, active = self.reserved_local_job()
        watch.atomic_json(job / 'state.json', dict(job_id=job.name, outcome='RUNNING'))
        for outcome, code in (('PASSED', 0), ('FAILED', 1)):
            with self.subTest(outcome=outcome):
                path = job / 'result.json'
                clock = Mock(monotonic=lambda: 0)
                clock.sleep.side_effect = lambda _: watch.atomic_json(
                    path, watch.result(outcome, exit_code=code, job_id=job.name))
                with patch.object(watch, 'lease', side_effect=watch.LeaseUnavailable('Operation not permitted')) as probe, \
                        patch.object(watch, 'time', clock), patch.object(watch, 'fingerprint', return_value='fixture') as verify:
                    reply = watch.readiness(job, proc=Mock(poll=lambda: None))
                probe.assert_called_once_with(job, observer=True)
                clock.sleep.assert_called_once_with(watch.INTERVAL)
                self.assertEqual(reply['outcome'], outcome)
                self.assertTrue(reply['accepted'])
                if outcome == 'PASSED':
                    verify.assert_called_once_with(str(self.root), watch.READY_TIMEOUT)
                else:
                    verify.assert_not_called()
                path.unlink()
        self.assertTrue(active.samefile(job / 'request.json'))
        self.assertFalse((job / 'cancel').exists())

    def test_readiness_revalidates_local_success_for_start_and_reuse(self):
        job, request, _ = self.reserved_local_job()
        path = job / 'result.json'
        record = watch.result('PASSED', exit_code=0, job_id=job.name)
        watch.atomic_json(path, record)
        for reused in (False, True):
            for fingerprint, expected in (('fixture', 'PASSED'), ('changed', 'STALE')):
                with self.subTest(reused=reused, fingerprint=fingerprint):
                    with patch.object(watch, 'fingerprint', return_value=fingerprint) as verify:
                        reply = watch.launch(job.parent, request) if reused else watch.readiness(job)
                    verify.assert_called_once()
                    self.assertEqual(reply['outcome'], expected)
                    self.assertEqual(reply['accepted'], not reused or expected == 'PASSED')
        clock = Mock(monotonic=Mock(side_effect=(0, watch.READY_TIMEOUT)))
        with patch.object(watch, 'time', clock), patch.object(watch.subprocess, 'Popen') as spawn:
            reply = watch.readiness(job)
        spawn.assert_not_called()
        self.assertEqual(reply['outcome'], 'ERROR')
        self.assertIn('Fingerprint deadline expired', reply['detail'])
        self.assertTrue(reply['accepted'])
        self.assertEqual(watch.terminal_result(job), record)

        watch.atomic_json(path, dict(record, exit_code=1))
        with self.assertRaisesRegex(watch.JobError, 'Invalid success evidence'):
            watch.readiness(job)

    def test_unavailable_lease_never_masks_bad_state_or_unrelated_errors(self):
        job, _, _ = self.reserved_local_job()
        with patch.object(watch, 'lease', side_effect=watch.LeaseUnavailable('probe failed')):
            for state in (None, {}, dict(job_id=job.name, outcome='FAILED')):
                with self.subTest(state=state):
                    if state is not None:
                        watch.atomic_json(job / 'state.json', state)
                    reply = self.observe('wait', job, code=1)
                    self.assertEqual(reply['outcome'], 'ERROR')
                    self.assertNotIn('wait_expired', reply)
        with patch.object(watch, 'lease', side_effect=RuntimeError('unexpected error')):
            with self.assertRaisesRegex(RuntimeError, 'unexpected error'):
                self.observe('wait', job)

    def test_lease_open_failure_and_invalid_storage_have_distinct_outcomes(self):
        job, _, _ = self.reserved_local_job()
        log = job / 'output.log'
        watch.atomic_json(job / 'state.json', dict(job_id=job.name, outcome='RUNNING'))
        real_open = Path.open

        def open_path(path, *args, **kwargs):
            if path == log:
                raise PermissionError(errno.EACCES, 'Permission denied', str(path))
            return real_open(path, *args, **kwargs)

        with patch.object(Path, 'open', open_path):
            reply = self.observe('status', job, code=1)
            self.assertEqual(reply['outcome'], 'UNCONFIRMED')
            self.assertIn('Cannot open worker lease', reply['detail'])
        if os.name != 'nt':
            with patch.object(os, 'getuid', return_value=log.stat().st_uid + 1):
                with self.assertRaisesRegex(watch.JobError, 'owned by the current user'), watch.lease(job):
                    self.fail('Wrong owner was accepted')
            log.chmod(0o622)
            self.assertEqual(self.observe('status', job, code=1)['outcome'], 'ERROR')
        log.unlink()
        self.assertEqual(self.observe('status', job, code=1)['outcome'], 'ERROR')
        log.mkdir()
        self.assertEqual(self.observe('status', job, code=1)['outcome'], 'ERROR')
        if os.name != 'nt':
            log.rmdir()
            log.symlink_to(job / 'state.json')
            self.assertEqual(self.observe('status', job, code=1)['outcome'], 'ERROR')

    @unittest.skipIf(os.name == 'nt', 'requires POSIX flock')
    def test_posix_lease_classifies_only_would_block_as_contention(self):
        job, _, _ = self.reserved_local_job()
        watch.atomic_json(job / 'state.json', dict(job_id=job.name, outcome='RUNNING'))
        with watch.lease(job) as acquired:
            self.assertIs(acquired, True)
            self.assertEqual(self.observe('status', job)['outcome'], 'RUNNING')
        for code in {errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES, errno.EPERM, errno.ENOLCK}:
            with self.subTest(errno=code), patch('fcntl.flock', side_effect=OSError(code, os.strerror(code))):
                contended = code == errno.EWOULDBLOCK
                reply = self.observe('status', job, code=int(not contended))
                self.assertEqual(reply['outcome'], 'RUNNING' if contended else 'UNCONFIRMED')

    def test_simulated_windows_lease_classifies_only_lock_eacces_as_contention(self):
        job, _, _ = self.reserved_local_job()
        crt = Mock(LK_NBLCK=2)
        with patch.dict(sys.modules, msvcrt=crt), patch.object(os, 'name', 'nt'):
            with watch.lease(job) as acquired:
                self.assertIs(acquired, True)
            for code in {errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES, errno.EPERM, errno.ENOLCK}:
                with self.subTest(errno=code):
                    crt.locking.side_effect = OSError(code, os.strerror(code))
                    if code == errno.EACCES:
                        with watch.lease(job) as acquired:
                            self.assertIs(acquired, False)
                    else:
                        with self.assertRaisesRegex(watch.LeaseUnavailable, 'Cannot acquire'), watch.lease(job):
                            self.fail('A lock error was accepted')
            crt.locking.reset_mock(side_effect=True)
            stream = Mock()
            with patch.object(Path, 'open', return_value=stream):
                stream.seek.side_effect = OSError(errno.EACCES, 'Seek denied')
                with self.assertRaisesRegex(watch.LeaseUnavailable, 'Cannot position'), watch.lease(job):
                    self.fail('A seek error was accepted')
                crt.locking.assert_not_called()
                stream.seek.side_effect = None
                stream.close.side_effect = OSError(errno.EACCES, 'Close denied')
                with self.assertRaisesRegex(watch.LeaseUnavailable, 'Cannot close'), watch.lease(job, observer=True):
                    pass
                with self.assertRaisesRegex(OSError, 'Close denied'), watch.lease(job) as acquired:
                    self.assertIs(acquired, True)

    def test_cleanup_retains_job_while_worker_holds_lease(self):
        job = self.jobs / ('1' * 32)
        job.mkdir(parents=True)
        (job / 'output.log').touch()
        watch.atomic_json(job / 'result.json', watch.result('FAILED', exit_code=1, job_id=job.name))
        with watch.lease(job) as acquired:
            self.assertTrue(acquired)
            with self.assertRaisesRegex(AssertionError, 'Fixture cleanup failed; preserved'):
                self.finish_jobs(timeout=0.01)
            self.assertTrue(job.is_dir())

    @unittest.skipUnless(sys.platform in ('linux', 'darwin'), 'native local jobs require Linux or macOS')
    def test_missing_or_inconsistent_runner_completion(self):
        for fixture in ("sys.exit(0)", """
            (job / 'runner-result.json').write_text(json.dumps({
                'outcome': 'PASSED', 'exit_code': 0, 'cleanup_confirmed': True
            }))
            sys.exit(2)
        """):
            with self.subTest(fixture=fixture), tempfile.TemporaryDirectory(dir=self.root) as folder:
                job = Path(folder)
                self.fixture_commit(fixture)
                with patch.dict(os.environ, {'PYTHON_FOR_FIXTURE': sys.executable}):
                    request = {'root': str(self.root), 'fingerprint': watch.fingerprint(self.root),
                               'mode': None, 'parallel': None, 'verbose': False}
                    outcome = watch.local_job(job, request, time.monotonic() + 15)
                self.assertEqual(outcome['outcome'], 'ERROR')
                self.assertIn(outcome['exit_code'], (0, 2))
                self.assertFalse(outcome['cleanup_confirmed'])

    @unittest.skipUnless(sys.platform in ('linux', 'darwin'), 'POSIX filesystem fixtures')
    def test_fingerprint_handles_names_links_removals_and_special_files(self):
        self.fixture_commit()
        previous = watch.fingerprint(self.root)
        odd = self.root / 'space and\nnewline'
        odd.write_text('payload')
        self.assertNotEqual(watch.fingerprint(self.root), previous)
        odd.unlink()
        self.assertEqual(watch.fingerprint(self.root), previous)
        odd.symlink_to('../outside')
        symlink = watch.fingerprint(self.root)
        odd.unlink()
        odd.symlink_to('../different-outside')
        self.assertNotEqual(watch.fingerprint(self.root), symlink)
        odd.unlink()
        self.runner.unlink()
        self.assertNotEqual(watch.fingerprint(self.root), previous)
        os.mkfifo(self.runner)
        with self.assertRaisesRegex(watch.JobError, 'Unsupported worktree input type'):
            watch.fingerprint(self.root)

    def test_windows_rejects_local_before_registration_and_cli_input_errors(self):
        with patch.object(watch.sys, 'platform', 'win32'), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                watch.main(['local'])
        self.assertEqual(error.exception.code, 2)
        self.assertFalse(self.jobs.exists())
        self.command('wait', '../outside', code=2)
        self.command('local', '--timeout', 'nan', code=2)
        self.command('ci', '--repo', REPO, '--run-id', '4', '--sha', SHA, '--pr', '7', code=2)

    @unittest.skipIf(os.name == 'nt', 'fake executable script uses a POSIX shebang')
    def test_detached_ci_worker_remote_outcomes_and_revalidation(self):
        self.fixture_commit()
        bin_dir = self.root / 'fake-bin'
        bin_dir.mkdir()
        self.env['PATH'] = os.pathsep.join((str(bin_dir), self.env['PATH']))
        self.env['GH_FIXTURE'] = str(self.root / 'gh-fixture.json')
        fake = bin_dir / 'gh'
        fake.write_text(f'#!{sys.executable}\n' + textwrap.dedent('''
            import json
            import os
            from pathlib import Path
            import sys
            args = sys.argv[1:]
            data = json.loads(Path(os.environ['GH_FIXTURE']).read_text())
            assert os.environ['GH_PROMPT_DISABLED'] == '1'
            assert args[0] == 'api', args
            if args[2:] == ['--include']:
                assert args[1].endswith('/jobs?per_page=100')
                print('HTTP/2 200 OK')
                print()
            else:
                assert len(args) == 2, args
            print(json.dumps(data[args[1]]))
        '''))
        fake.chmod(0o755)
        head_repo = dict(id=10, full_name=REPO)
        pr = dict(number=7, head=dict(sha=PR_SHA, ref='topic', repo=head_repo),
                  base=dict(ref='main', repo=head_repo))
        run = dict(self.action_run(), pull_requests=[dict(number=7, head=pr['head'])])
        payload = {f'repos/{REPO}/actions/runs/4': run, f'repos/{REPO}/pulls/7': pr}
        payload[f'repos/{REPO}/actions/runs/4/attempts/1/jobs?per_page=100'] = dict(
            total_count=1, jobs=[self.runner_job(runner_id=1, runner_name='test', conclusion='success',
                                               steps=[dict(status='completed', conclusion='success', number=1,
                                                           started_at='2026-01-01T00:00:00Z')])])
        fixture = Path(self.env['GH_FIXTURE'])
        arguments = ('ci', '--repo', REPO, '--run-id', '4', '--sha', SHA, '--pr', '7', '--pr-head-sha', PR_SHA)
        fixture.write_text(json.dumps(payload))
        job_id = self.command(*arguments)['job_id']
        completed = self.command('wait', job_id)
        self.assertEqual(completed['outcome'], 'PASSED')
        self.assertNotIn('assignment', completed)
        self.assertEqual(Path(completed['log']).read_text().count('assignment=ASSIGNED'), 1)
        run['run_attempt'] = 2
        fixture.write_text(json.dumps(payload))
        self.assertEqual(self.command('status', job_id, code=1)['outcome'], 'STALE')
        for conclusion, expected in (('failure', 'FAILED'), ('cancelled', 'CANCELLED')):
            run['conclusion'] = conclusion
            fixture.write_text(json.dumps(payload))
            started = self.command(*arguments)
            final = self.command('wait', started['job_id'], code=1)
            self.assertEqual(final['outcome'], expected)
            self.assertEqual(final['remote_conclusion'], conclusion)
        run['conclusion'], run['status'] = '', 'in_progress'
        fixture.write_text(json.dumps(payload))
        job_id = self.command(*arguments)['job_id']
        self.command('cancel', job_id)
        final = self.command('wait', job_id, code=1)
        self.assertEqual(final['outcome'], 'CANCELLED')
        self.assertNotIn('remote_conclusion', final)
        pr['head']['sha'] = 'c' * 40
        fixture.write_text(json.dumps(payload))
        self.assertEqual(self.command(*arguments, code=1)['outcome'], 'STALE')

    def action_run(self, **overrides):
        return dict(dict(repository={'id': 10, 'full_name': REPO}, id=4, run_attempt=1, head_sha=SHA,
                         event='pull_request', workflow_id=8, name='Installer tests', path=watch.WORKFLOW,
                         status='completed', conclusion='success',
                         html_url=f'https://github.com/{REPO}/actions/runs/4'), **overrides)

    def test_readiness_revalidates_pinned_ci_success(self):
        job = self.root / ('1' * 32)
        job.mkdir()
        (job / 'output.log').touch()
        request = dict(kind='ci', repo=REPO, run_id=4, attempt=1, sha=SHA, pr=7, pr_head_sha=PR_SHA,
                       job_id=job.name, basis=dict(attempt=1, workflow=8, workflow_name='Installer tests',
                                                  event='pull_request', pr_source=[REPO, 'topic']))
        watch.atomic_json(job / 'request.json', request)
        watch.atomic_json(job / 'result.json', watch.result('PASSED', remote_conclusion='success', job_id=job.name))
        head_repo = dict(id=10, full_name=REPO)
        linked_head = dict(sha=PR_SHA, ref='topic', repo=head_repo)
        for run_fields, head_sha, expected in (({}, PR_SHA, 'PASSED'),
                                               ({'run_attempt': 2}, PR_SHA, 'STALE'),
                                               ({'head_sha': PR_SHA}, PR_SHA, 'STALE'),
                                               ({'workflow_id': 9}, PR_SHA, 'STALE'),
                                               ({'pull_requests': [dict(number=8, head=linked_head)]}, PR_SHA, 'STALE'),
                                               ({}, SHA, 'STALE'),
                                               ({'conclusion': 'failure'}, PR_SHA, 'STALE')):
            with self.subTest(run_fields=run_fields, head_sha=head_sha):
                run = self.action_run(pull_requests=[dict(number=7, head=linked_head)])
                run.update(run_fields)
                pr = dict(number=7, head=dict(linked_head, sha=head_sha), base=dict(ref='main', repo=head_repo))
                snapshots = {f'repos/{REPO}/actions/runs/4': run, f'repos/{REPO}/pulls/7': pr}

                def query(_command, endpoint, *, timeout):
                    self.assertEqual(timeout, watch.READY_TIMEOUT)
                    return snapshots[endpoint]

                with patch.object(watch, 'time', Mock(monotonic=lambda: 42)), patch.object(watch, 'gh', side_effect=query):
                    reply = watch.readiness(job)
                self.assertTrue(reply['accepted'])
                self.assertEqual(reply['outcome'], expected)

    def test_ci_uses_coherent_rest_snapshots_through_completion(self):
        request = dict(repo=REPO, run_id=4, attempt=1, sha=SHA)
        snapshots = [
            watch.RetryLookup('temporary outage'),
            self.action_run(status='in_progress'),
            self.action_run(status='in_progress', conclusion=None),
            self.action_run(conclusion=None),
            self.action_run(),
        ]
        with patch.object(watch, 'POLL_INTERVAL', 0), patch.object(watch, 'gh', side_effect=snapshots) as query:
            record = watch.ci_job(self.root, request, time.monotonic() + 5)
        self.assertEqual(record['outcome'], 'PASSED')
        self.assertEqual(query.call_count, len(snapshots))
        self.assertTrue(all(call.args == ('api', f'repos/{REPO}/actions/runs/4')
                            for call in query.call_args_list))
        with patch.object(watch, 'gh', return_value=self.action_run(conclusion='failure')):
            self.assertEqual(watch.checked_result(dict(request, kind='ci'), record)['outcome'], 'STALE')

    def test_gh_lookup_errors_are_distinct(self):
        for message, error in (('HTTP 401: Bad credentials', watch.JobError),
                               ('HTTP 502: Bad Gateway', watch.RetryLookup)):
            with patch.object(watch.subprocess, 'run') as run:
                run.return_value = subprocess.CompletedProcess([], 1, '', message)
                with self.assertRaisesRegex(error, message):
                    watch.gh('run', 'view', '4')

    def runner_job(self, **fields):
        return dict(dict(id=11, name='Tests (macOS ARM64)', labels=['macos-26'], run_id=4,
                         run_attempt=1, head_sha=SHA, runner_id=0, runner_name='', steps=[],
                         status='completed', conclusion='cancelled'), **fields)

    def diagnostic(self, jobs, assigned=(), **run):
        output = io.StringIO()
        run.setdefault('conclusion', 'failure')
        with redirect_stdout(output):
            watch.report_jobs(self.action_run(**run), jobs, {}, set(assigned), None)
        return output.getvalue().splitlines()[1]

    def test_assignment_requires_complete_consistent_evidence(self):
        job = self.runner_job()
        line = self.diagnostic([job], conclusion='failure')
        self.assertIn('assignment=UNASSIGNED conclusion=cancelled cause=UNKNOWN', line)
        self.assertIn('review=', line)
        self.assertIn('state=UNKNOWN', self.diagnostic([job], conclusion='success'))
        for key, invalid in dict(runner_id=[None, False, '0', -1, 1], runner_name=[None, False, 'host'],
                                 steps=[None, {}, False, [None]], run_attempt=[True, 2], id=[True, 0],
                                 head_sha=[PR_SHA], labels=[['macos-15']], run_id=[5]).items():
            for value in invalid + ['missing']:
                bad = dict(job, **{key: value})
                if value == 'missing':
                    del bad[key]
                with self.subTest(key=key, value=value):
                    line = self.diagnostic([bad])
                    self.assertIn('state=UNKNOWN', line)
                    self.assertNotIn('review=', line)
        for jobs in ([], [job, job], [self.runner_job(status='queued', conclusion=None)]):
            self.assertIn('state=UNKNOWN', self.diagnostic(jobs))
        self.assertIn('state=UNKNOWN', self.diagnostic([job], ['macOS ARM64']))
        self.assertIn('state=UNKNOWN', self.diagnostic([job], run_attempt=2))

    def test_assignment_and_execution_are_distinct(self):
        step = dict(number=7, status='completed', started_at='2026-01-01T00:01:00Z', conclusion='cancelled')
        job = self.runner_job(runner_id=9, runner_name='host', created_at='2026-01-01T00:00:00Z',
                              started_at=step['started_at'], completed_at='2026-01-01T00:26:00Z')
        for steps in ([], [dict(step, conclusion='skipped')]):
            self.assertIn('state=UNKNOWN assignment=ASSIGNED', self.diagnostic([dict(job, steps=steps)]))
        for conclusion, state in [('cancelled', 'EXECUTION_CANCELLED'), ('timed_out', 'EXECUTION_TIMEOUT'),
                                  ('success', 'RUNNING'), ('failure', 'RUNNING')]:
            line = self.diagnostic([dict(job, steps=[dict(step, conclusion=conclusion)], conclusion=conclusion)])
            self.assertIn('state=' + state, line)
            self.assertIn('wait_s=60.0 execution_s=1500.0', line)
            self.assertNotIn('review=', line)

    def simulate_watch(self, transition, finish, *, error=None, deadline=2700):
        clock = Mock()
        now = 0
        polls, queries = [], []

        def sleep(seconds):
            nonlocal now
            now += seconds

        clock.sleep = sleep
        clock.monotonic = lambda: now

        def lookup(command, path, *args, timeout):
            self.assertEqual(command, 'api')
            base = f'repos/{REPO}/actions/runs/4'
            done = now >= finish
            status = 'queued' if now < transition else 'in_progress'
            if path == base:
                polls.append(now)
                return self.action_run(status='completed' if done else status,
                                       conclusion='success' if done else None)
            self.assertEqual(path, base + '/attempts/1/jobs?per_page=100')
            self.assertEqual(args, ('--include',))
            queries.append(now)
            if error:
                raise error
            job = self.runner_job(status=status, conclusion=None)
            if now >= transition or done:
                job.update(runner_id=8, runner_name='host')
            if now > transition:
                job['steps'] = [dict(number=1, status='in_progress', conclusion=None,
                                     started_at='2026-01-01T00:01:00Z')]
            if done:
                job.update(status='completed', conclusion='success')
                for step in job['steps']:
                    step.update(status='completed', conclusion='success')
            jobs = [job]
            if now > transition:
                jobs.append(dict(job, id=12, name='Tests (Ubuntu)', labels=['ubuntu-26.04']))
            return dict(total_count=len(jobs), jobs=jobs)

        request = dict(repo=REPO, run_id=4, attempt=1, sha=SHA)
        log = io.StringIO()
        with patch.object(watch, 'time', clock), patch.object(watch, 'gh', side_effect=lookup), redirect_stdout(log):
            record = watch.ci_job(self.root, request, deadline)
        self.assertEqual(record, watch.result('PASSED', remote_conclusion='success'))
        self.assertEqual(polls, list(range(0, finish + 1, 15)))
        return queries, log.getvalue()

    def test_poll_schedule_assignment_and_terminal_exceptions(self):
        for transition, finish in ((300, 900), (600, 1500), (315, 405)):
            queries, log = self.simulate_watch(transition, finish)
            self.assertEqual(queries, [*range(0, transition, 60), transition, transition + 60, finish])
            for state in ('QUEUED', 'ASSIGNED', 'RUNNING'):
                self.assertIn('state=' + state, log)
        self.assertEqual(self.simulate_watch(0, 0, deadline=5)[0], [])
        (self.root / 'cancel').touch()
        with patch.object(watch, 'gh') as query:
            self.assertEqual(watch.ci_job(self.root, {}, 0)['outcome'], 'CANCELLED')
            query.assert_not_called()

    def test_optional_lookup_failures_and_rate_limit(self):
        for error in (watch.JobError('HTTP 403'), watch.JobError('HTTP 404'), watch.RetryLookup('HTTP 502'),
                      OSError('secret'), ValueError('secret')):
            queries, log = self.simulate_watch(90, 120, error=error)
            self.assertEqual(queries, [0, 60, 90, 120])
            self.assertEqual(log.count('state=UNKNOWN'), 4)
            self.assertNotIn('secret', log)
        response = subprocess.CompletedProcess([], 1, 'HTTP/2 429 Too Many Requests\nRetry-After: 120\n\n{}', '')
        with patch.object(watch.subprocess, 'run', return_value=response):
            with self.assertRaises(watch.RetryLookup) as caught:
                watch.attempt_jobs(self.action_run())
        self.assertEqual(self.simulate_watch(30, 150, error=caught.exception)[0], [0, 120])
        for payload in (dict(total_count=2, jobs=[{}]), dict(total_count=True, jobs=[{}]), {}):
            with patch.object(watch, 'gh', return_value=payload), self.assertRaises((ValueError, KeyError)):
                watch.attempt_jobs(self.action_run())

    def test_fixed_first_attempt_denominators(self):
        from statistics import median
        # Newest first. Ignore the retry and freeze before excluding any observations.
        rows = [self.runner_job(id=i, run_id=i, runner_id=8, runner_name='host',
                                steps=[dict(number=1, started_at='2026-01-01T00:00:08Z',
                                            status='completed', conclusion='success')],
                                conclusion='success', created_at='2026-01-01T00:00:00Z',
                                started_at='2026-01-01T00:00:07Z') for i in range(21, 0, -1)]
        rows[0].update(conclusion='timed_out')
        rows[1].update(started_at='2025-12-31T23:59:00Z')
        rows[2].update(started_at=None)
        rows[3].update(steps=[], conclusion='cancelled', started_at=rows[3]['created_at'])
        rows[18].update(runner_id=0, runner_name='', steps=[], conclusion='cancelled',
                        started_at=rows[18]['created_at'])
        rows[19].update(runner_id=None)
        rows.insert(0, dict(rows[0], run_attempt=2))
        cohort = [row for row in rows if row['run_attempt'] == 1][:20]
        lines = [self.diagnostic([row], id=row['run_id']) for row in cohort]
        assigned = [line for line in lines if 'assignment=ASSIGNED' in line]
        valid = len(assigned) + sum('UNASSIGNED_CANCELLED' in line for line in lines)
        self.assertEqual((len(assigned), valid, len(lines) - valid), (18, 19, 1))
        self.assertEqual(round(100 * len(assigned) / valid, 1), 94.7)
        waits = [float(line.split('wait_s=')[1].split()[0]) for line in lines if 'wait_s=' in line]
        self.assertEqual((len(waits), median(waits)), (15, 7))
        reversed_end = dict(cohort[4], completed_at='2026-01-01T00:00:02Z')
        self.assertNotIn('wait_s=', self.diagnostic([reversed_end], id=reversed_end['run_id']))
        self.assertEqual(sum('evidence=runner-and-step-' in line for line in lines), 17)
        self.assertEqual(sum('EXECUTION_TIMEOUT' in line for line in lines), 1)
        # Independently verified intentional and superseded cancellations stay excluded.
        excluded = {cohort[3]['run_id'], cohort[18]['run_id']}
        eligible = [line for row, line in zip(cohort, lines) if row['run_id'] not in excluded]
        self.assertEqual(sum('assignment=ASSIGNED' in line for line in eligible), 17)
        self.assertEqual(sum('UNASSIGNED_CANCELLED' in line for line in eligible), 0)

    def test_copied_ubuntu_job_even_with_new_attempt_and_id(self):
        run = self.action_run(run_attempt=2, run_started_at='2026-12-25T07:12:33Z')
        job = self.runner_job(run_attempt=2, name='Tests (Ubuntu)', labels=['ubuntu-26.04'],
                              created_at='2026-12-25T07:12:36Z', started_at='2026-12-25T06:51:43Z',
                              completed_at='2026-12-25T07:06:13Z', conclusion='success', runner_id=7,
                              runner_name='host', steps=[dict(number=1, status='completed', conclusion='success',
                                                              started_at='2026-12-25T06:51:44Z')])
        with redirect_stdout(io.StringIO()) as output:
            watch.report_jobs(run, [job], {}, set(), None)
        self.assertIn('state=UNKNOWN', output.getvalue().splitlines()[0])
        self.assertNotIn('execution_s=', output.getvalue())

    def test_execution_evidence_survives_lookup_errors_and_stays_job_local(self):
        step = dict(number=7, status='in_progress', started_at='2026-01-01T00:01:00Z', conclusion=None)
        active = self.action_run(status='in_progress', conclusion=None)
        queued = self.runner_job(status='queued', conclusion=None)
        running = dict(queued, status='in_progress', runner_id=1, runner_name='host', steps=[step])
        ubuntu = dict(running, id=22, name='Tests (Ubuntu)', labels=['ubuntu-26.04'])
        skipped = dict(step, status='completed', conclusion='skipped')
        for fields, blocks in [
                ({}, True), (dict(steps=[]), True), (dict(runner_name=None), True),
                (dict(runner_id=None), True), (dict(runner_name=None, steps=[{}, step]), True),
                (dict(id=12), False), (dict(run_attempt=2), False), (dict(head_sha=PR_SHA), False),
                (dict(labels=['macos-15']), False), (dict(runner_name=None, steps=[skipped]), False),
                (dict(runner_name=None, steps=[dict(step, started_at=None, status='pending')]), False),
                (dict(runner_name=None, steps=[dict(step, started_at=None, status='queued')]), False),
                (queued, False)]:
            with self.subTest(fields=fields):
                previous, assigned = {}, set()
                with redirect_stdout(io.StringIO()):
                    watch.report_jobs(active, [queued], previous, assigned, None)
                    watch.report_jobs(active, [dict(running, **fields), ubuntu], previous, assigned, None)
                    watch.report_jobs(active, [], previous, assigned, 'lookup-failed')
                if any(fields.get(key, True) is None for key in ('runner_name', 'runner_id')):
                    self.assertEqual(assigned, {'Ubuntu'})
                with redirect_stdout(io.StringIO()) as output:
                    watch.report_jobs(self.action_run(conclusion='failure'), [self.runner_job()],
                                      previous.copy(), assigned.copy(), None)
                line = output.getvalue().splitlines()[-1]
                for marker in ('UNASSIGNED_CANCELLED', 'assignment=UNASSIGNED', 'review='):
                    self.assertEqual(marker in line, not blocks, line)
                if blocks:
                    self.assertIn('state=UNKNOWN', line)
                    self.assertIn('conclusion=cancelled', line)
                with redirect_stdout(io.StringIO()) as output:
                    watch.report_jobs(active, [running], previous, assigned, None)
                self.assertIn('state=RUNNING assignment=ASSIGNED', output.getvalue())

        # A failed workflow can contain a cancelled job with contradictory evidence.
        snapshots = [active, dict(total_count=1, jobs=[dict(running, runner_name=None)]),
                     self.action_run(conclusion='failure'), dict(total_count=1, jobs=[self.runner_job()])]
        with patch.object(watch, 'gh', side_effect=snapshots), patch.object(watch, 'POLL_INTERVAL', 0), \
                redirect_stdout(io.StringIO()) as output:
            result = watch.ci_job(self.root, dict(repo=REPO, run_id=4, attempt=1, sha=SHA), time.monotonic() + 60)
        self.assertEqual(result, watch.result('FAILED', remote_conclusion='failure'))
        self.assertNotIn('review=', output.getvalue())
        self.assertIn('conflicting-prior-evidence', output.getvalue())

    def test_timeout_precedence_and_remote_results(self):
        step = dict(number=7, name='Run tests and enforce required coverage groups',
                    started_at='2026-01-01T00:01:00Z', status='completed', conclusion='timed_out')
        job = self.runner_job(runner_id=9, runner_name='host')
        for remote, source, verdict in [('timed_out', 'job', 'FAILED'), ('cancelled', 'step', 'CANCELLED'),
                                        ('failure', 'step', 'FAILED'), ('success', 'step', 'PASSED')]:
            with self.subTest(remote=remote):
                steps = [dict(step, number=2, conclusion='cancelled'), step,
                         dict(step, number=8, conclusion='success')]
                payload = dict(total_count=1, jobs=[dict(job, conclusion=remote, steps=steps)])
                with patch.object(watch, 'gh', side_effect=[self.action_run(conclusion=remote), payload]), \
                        redirect_stdout(io.StringIO()) as output:
                    result = watch.ci_job(self.root, dict(repo=REPO, run_id=4, attempt=1, sha=SHA), time.monotonic() + 60)
                self.assertEqual(result, watch.result(verdict, remote_conclusion=remote))
                line = output.getvalue().splitlines()[-1]
                self.assertIn('conclusion=' + remote, line)
                self.assertEqual(line.count('timeout_source=' + source), 1)
                self.assertIn('runner-and-step-7 stage=main-tests', line)
                self.assertEqual(line.count('EXECUTION_TIMEOUT'), int(remote != 'success'))
                if remote == 'success':
                    self.assertIn('state=RUNNING', line)
        line = self.diagnostic([dict(job, conclusion='timed_out', steps=[dict(step, conclusion='cancelled')])])
        self.assertIn('timeout_source=job', line)
        for bad in [dict(step, started_at=None), dict(step, conclusion='skipped')]:
            self.assertNotIn('timeout_source=', self.diagnostic([dict(job, steps=[bad])]))

    def test_diagnostic_stages(self):
        for name, stage in [('Set up job', 'setup'), ('Run actions/checkout@new-revision', 'checkout'),
                            ('Prepare Ubuntu validation tools', 'setup'), ('Prepare macOS validation tools', 'setup'),
                            ('Verify global mise maintenance in a disposable Linux account', 'mise-global'),
                            ('Verify global mise maintenance in a disposable macOS account', 'mise-global'),
                            ('Run tests and enforce required coverage groups', 'main-tests'),
                            ('Verify the production installer lock on hosted macOS', 'production-lock'),
                            ('Run verification watcher tests', 'watcher-tests'), ('private name', 'other')]:
            step = dict(name=name, number=3, status='completed', conclusion='cancelled', started_at='2026-01-01T00:01:00Z')
            line = self.diagnostic([self.runner_job(runner_id=1, runner_name='host', steps=[step])])
            with self.subTest(name=name):
                self.assertIn('stage=' + stage, line)
                self.assertNotIn(name, line)

    def test_job_times_require_ordered_boundaries(self):
        early, middle, late = ('2026-01-01T00:' + m + ':00Z' for m in ('00', '02', '05'))
        step = dict(number=7, status='completed', conclusion='success', started_at=middle)
        job = self.runner_job(runner_id=1, runner_name='host', steps=[step])
        for created, start, end, wait, duration in [
                (early, middle, late, 120, 180), (middle, early, late, None, None),
                (early, late, middle, None, None), (late, middle, early, None, None),
                (early, None, late, None, None), (early, 'bad', late, None, None),
                (early, early, late, 0, 300), (False, middle, late, None, 180),
                (early, middle, None, 120, None)]:
            with self.subTest(created=created, start=start, end=end):
                row = dict(job, created_at=created, started_at=start, completed_at=end)
                if end is None:
                    row.update(status='in_progress', conclusion=None)
                    line = self.diagnostic([row], status='in_progress', conclusion=None)
                else:
                    line = self.diagnostic([row])
                self.assertIn('assignment=ASSIGNED', line)
                self.assertIn('runner-and-step-7', line)
                for key, value in [('wait_s', wait), ('execution_s', duration)]:
                    self.assertEqual([word for word in line.split() if word.startswith(key + '=')],
                                     [] if value is None else [f'{key}={value:.1f}'])
