import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / 'codex_wait.py'
SPEC = importlib.util.spec_from_file_location('codex_wait', SCRIPT)
watch = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(watch)
SHA = 'a' * 40
PR_SHA = 'b' * 40
REPO = 'example/dotfiles'


class WatcherTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='dotfiles-watch-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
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
        self.jobs = self.root / 'work' / 'codex-watch'
        self.addCleanup(self.finish_jobs)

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

    def finish_jobs(self):
        if not self.jobs.exists():
            return
        for job in self.jobs.iterdir():
            if watch.JOB_ID.fullmatch(job.name) and not (job / 'result.json').exists():
                watch.cancel(job)
                deadline = time.monotonic() + 12
                while not (job / 'result.json').exists() and time.monotonic() < deadline:
                    time.sleep(0.05)

    def start(self, *args):
        record = self.command('local', *args)
        self.assertRegex(record['job_id'], watch.JOB_ID)
        return record['job_id']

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
        (self.root / 'untracked').touch()
        self.assertIn(job_id, self.command('local', '--quick', code=1)['detail'])
        self.assertEqual(self.command('status', job_id)['outcome'], 'RUNNING')
        self.assertTrue(self.command('cancel', job_id)['cancel_requested'])
        final = self.command('wait', job_id, code=1)
        self.assertEqual(final['outcome'], 'CANCELLED')
        self.assertEqual(final['exit_code'], 143)
        self.assertTrue(final['cleanup_confirmed'])
        self.assertTrue((self.jobs / job_id / 'child-cleaned').is_file())
        self.assertFalse(list((self.jobs / 'active').iterdir()))

    @unittest.skipUnless(sys.platform in ('linux', 'darwin'), 'native local jobs require Linux or macOS')
    def test_timeout_and_unconfirmed_cleanup(self):
        self.fixture_commit('''
            while not (job / 'runner-cancel').exists():
                time.sleep(0.02)
            finish('ERROR', 1, cleanup=False)
        ''')
        job_id = self.start('--timeout', '2')
        finished = self.command('wait', job_id, code=1)
        self.assertEqual(finished['outcome'], 'ERROR')
        self.assertEqual(finished['original_outcome'], 'TIMED_OUT')
        self.assertEqual(finished['exit_code'], 1)
        self.assertFalse(finished['cleanup_confirmed'])
        self.assertEqual(len(list((self.jobs / 'active').iterdir())), 1)

    @unittest.skipUnless(sys.platform in ('linux', 'darwin'), 'native local jobs require Linux or macOS')
    def test_success_becomes_stale_and_corrupt_results_fail(self):
        self.fixture_commit()
        job_id = self.start()
        self.assertEqual(self.command('wait', job_id)['outcome'], 'PASSED')
        self.runner.chmod(self.runner.stat().st_mode | stat.S_IXUSR)
        self.assertEqual(self.command('status', job_id, code=1)['outcome'], 'STALE')
        result_path = self.jobs / job_id / 'result.json'
        self.assertEqual(json.loads(result_path.read_text())['outcome'], 'PASSED')
        result_path.write_text('{"outcome":"PASSED"}')
        self.assertEqual(self.command('status', job_id, code=1)['outcome'], 'ERROR')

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
        (job / 'result.json').write_text('{"outcome": "ERROR"}')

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
            if args[:2] == ['run', 'view']:
                assert args[2:6] == ['4', '--repo', 'github.com/example/dotfiles', '--json']
                reply = data['run']
            elif args[0] == 'api':
                reply = data[args[1]]
            else:
                raise AssertionError(args)
            print(json.dumps(reply))
        '''))
        fake.chmod(0o755)
        run = dict(attempt=1, conclusion='success', databaseId=4, event='pull_request', headSha=SHA,
                   status='completed', url=f'https://github.com/{REPO}/actions/runs/4',
                   workflowDatabaseId=8, workflowName='Installer tests')
        head_repo = dict(id=10, full_name=REPO)
        pr = dict(number=7, head=dict(sha=PR_SHA, ref='topic', repo=head_repo),
                  base=dict(ref='main', repo=head_repo))
        meta = dict(repository=head_repo, id=4, run_attempt=1, head_sha=SHA, event='pull_request',
                    workflow_id=8, path=watch.WORKFLOW,
                    pull_requests=[dict(number=7, head=pr['head'])])
        payload = {'run': run, f'repos/{REPO}/actions/runs/4': meta, f'repos/{REPO}/pulls/7': pr}
        fixture = Path(self.env['GH_FIXTURE'])
        arguments = ('ci', '--repo', REPO, '--run-id', '4', '--sha', SHA, '--pr', '7', '--pr-head-sha', PR_SHA)
        fixture.write_text(json.dumps(payload))
        job_id = self.command(*arguments)['job_id']
        self.assertEqual(self.command('wait', job_id)['outcome'], 'PASSED')
        run['attempt'] = meta['run_attempt'] = 2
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

    def test_gh_lookup_errors_are_distinct(self):
        for message, error in (('HTTP 401: Bad credentials', watch.JobError),
                               ('HTTP 502: Bad Gateway', watch.RetryLookup)):
            with patch.object(watch.subprocess, 'run') as run:
                run.return_value = subprocess.CompletedProcess([], 1, '', message)
                with self.assertRaisesRegex(error, message):
                    watch.gh('run', 'view', '4')
