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
            assert len(args) == 2 and args[0] == 'api', args
            print(json.dumps(data[args[1]]))
        '''))
        fake.chmod(0o755)
        head_repo = dict(id=10, full_name=REPO)
        pr = dict(number=7, head=dict(sha=PR_SHA, ref='topic', repo=head_repo),
                  base=dict(ref='main', repo=head_repo))
        run = dict(self.action_run(), pull_requests=[dict(number=7, head=pr['head'])])
        payload = {f'repos/{REPO}/actions/runs/4': run, f'repos/{REPO}/pulls/7': pr}
        fixture = Path(self.env['GH_FIXTURE'])
        arguments = ('ci', '--repo', REPO, '--run-id', '4', '--sha', SHA, '--pr', '7', '--pr-head-sha', PR_SHA)
        fixture.write_text(json.dumps(payload))
        job_id = self.command(*arguments)['job_id']
        self.assertEqual(self.command('wait', job_id)['outcome'], 'PASSED')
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
