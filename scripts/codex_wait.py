#!/usr/bin/env python3
"""Run dotfiles tests or watch a pinned GitHub Actions run in a detached job."""

import argparse
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid

SCRIPT = Path(__file__).resolve()
JOB_ID = re.compile(r'[0-9a-f]{32}')
SHA = re.compile(r'[0-9a-f]{40}')
REPO = re.compile(r'[A-Za-z0-9-]+/(?!\.{1,2}$)[A-Za-z0-9_.-]+')
TERMINAL = {'PASSED', 'FAILED', 'STALE', 'CANCELLED', 'TIMED_OUT', 'ERROR'}
INTERVAL = 0.1
GH_TIMEOUT = 10
READY_TIMEOUT = 5
POLL_INTERVAL = 15
RUNNERS = {'Ubuntu': 'ubuntu-26.04', 'macOS ARM64': 'macos-26'}
DIAGNOSTIC_TIMEOUT = 3
FINGERPRINT_TIMEOUT = 10
RUNNER_GRACE = 45
WORKFLOW = '.github/workflows/test.yml'


class JobError(Exception):
    pass


class Stale(JobError):
    pass


class RetryLookup(JobError):
    pass


class CleanupUnconfirmed(JobError):
    pass


class LeaseUnavailable(JobError):
    pass


def atomic_json(path, data):
    fd, name = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, sort_keys=True)
            stream.write('\n')
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def file_type(path, expected):
    info = path.lstat()
    if (not expected(info.st_mode)
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise JobError(f'Unsafe job storage path: {path}')
    if os.name != 'nt' and (info.st_uid != os.getuid() or info.st_mode & 0o022):
        raise JobError(f'Job storage must be owned by the current user and protect writes: {path}')
    return info


def directory(path, *, create=False):
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    file_type(path, stat.S_ISDIR)
    return path


def read_json(path):
    file_type(path, stat.S_ISREG)
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise JobError(f'Expected a JSON object in {path}')
    return data


def git(root, *args, timeout=FINGERPRINT_TIMEOUT):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith('GIT_')}
    return subprocess.check_output(['git', '-C', str(root), *args], env=env, timeout=timeout,
                                   stdin=subprocess.DEVNULL, stderr=subprocess.PIPE)


def locations():
    output = git(Path.cwd(), 'rev-parse', '--show-toplevel').removesuffix(b'\n')
    if os.name == 'nt':
        output = output.removesuffix(b'\r')
    root = Path(os.fsdecode(output)).resolve()
    listing = git(root, 'worktree', 'list', '--porcelain', '-z')
    record = listing.split(b'\0', 1)[0]
    if not record.startswith(b'worktree ') or not record[9:]:
        raise JobError('Cannot identify the primary Git checkout for job storage')
    primary = Path(os.fsdecode(record[9:])).resolve(strict=True)
    work = directory(primary / 'work', create=True)
    return root, directory(work / 'codex-watch', create=True)


def job_path(store, job_id):
    if not JOB_ID.fullmatch(job_id):
        raise JobError('Invalid job ID')
    return directory(store / job_id)


def request_for(job):
    request = read_json(job / 'request.json')
    if request.get('job_id') != job.name or request.get('kind') not in ('local', 'ci'):
        raise JobError(f'Invalid request for {job.name}')
    return request


@contextmanager
def lease(job, *, observer=False):
    """Yield whether the lock was acquired, or raise if observation is unavailable."""
    path = job / 'output.log'
    file_type(path, stat.S_ISREG)
    try:
        stream = path.open('r+b', buffering=0)
    except OSError as error:
        # Missing or unsafe storage remains an integrity error if the path changed.
        if error.errno in (errno.ENOENT, errno.ENOTDIR, errno.EISDIR, errno.ELOOP):
            raise
        file_type(path, stat.S_ISREG)
        raise LeaseUnavailable(f'Cannot open worker lease: {error}') from error

    def close_lease(_exc_type, pending, _traceback):
        try:
            stream.close()
        except OSError as error:
            # Keep unrelated errors in the exception chain if closing also fails.
            if observer and (pending is None or isinstance(pending, LeaseUnavailable)):
                raise LeaseUnavailable(f'Cannot close worker lease probe: {error}') from error
            raise

    with ExitStack() as scope:
        scope.push(close_lease)
        if os.name == 'nt':
            import msvcrt
            try:
                stream.seek(2 ** 31 - 1)
            except OSError as error:
                raise LeaseUnavailable(f'Cannot position worker lease: {error}') from error
            lock, args = msvcrt.locking, (stream.fileno(), msvcrt.LK_NBLCK, 1)
            contention = errno.EACCES
        else:
            import fcntl
            lock, args = fcntl.flock, (stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            contention = errno.EWOULDBLOCK
        try:
            lock(*args)
        except OSError as error:
            if error.errno != contention:
                raise LeaseUnavailable(f'Cannot acquire worker lease: {error}') from error
            yield False
        else:
            yield True


def stamp(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def tracked_input(root_fd, raw_path, digest=None):
    parts = raw_path.split(b'/')
    if any(part.lower() in (b'', b'.', b'..', b'.git') for part in parts):
        raise JobError(f'Unsafe path in Git inventory: {raw_path!r}')
    current = os.dup(root_fd)
    try:
        for part in parts[:-1]:
            next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
            os.close(current)
            current = next_fd
        name = parts[-1]
        info = os.stat(name, dir_fd=current, follow_symlinks=False)
        if digest is None:
            return stamp(info)
        if stat.S_ISLNK(info.st_mode):
            digest.update(b'link\0' + os.readlink(name, dir_fd=current) + b'\0')
        elif stat.S_ISREG(info.st_mode):
            digest.update(f'file:{info.st_mode & 0o111}:{info.st_size}\0'.encode())
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=current)
            with os.fdopen(fd, 'rb') as stream:
                if stamp(os.fstat(stream.fileno())) != stamp(info):
                    raise Stale(f'Input changed while opening {raw_path!r}')
                for chunk in iter(lambda: stream.read(256 * 1024), b''):
                    digest.update(chunk)
                if stamp(os.fstat(stream.fileno())) != stamp(info):
                    raise Stale(f'Input changed while reading {raw_path!r}')
        else:
            raise JobError(f'Unsupported worktree input type: {raw_path!r}')
        return stamp(info)
    except FileNotFoundError:
        if digest is not None:
            digest.update(b'missing\0')
        return None
    finally:
        os.close(current)


def scan(root):
    def inventory():
        paths = git(root, 'ls-files', '-z', '--cached', '--others', '--exclude-standard')
        head = git(root, 'rev-parse', '--verify', 'HEAD').strip()
        return head, sorted(set(paths.split(b'\0')) - {b''})

    head, paths = inventory()
    gitdir = git(root, 'rev-parse', '--absolute-git-dir').removesuffix(b'\n')
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(root_fd)
        digest = hashlib.sha256()
        for identity in (os.fsencode(root), gitdir, f'{info.st_dev}:{info.st_ino}'.encode(), head):
            digest.update(identity + b'\0')
        observed = {}
        for path in paths:
            digest.update(path + b'\0')
            observed[path] = tracked_input(root_fd, path, digest)
        if inventory() != (head, paths) or any(
                tracked_input(root_fd, path) != before for path, before in observed.items()):
            raise Stale('Git inventory or worktree inputs changed while fingerprinting')
        return digest.hexdigest()
    finally:
        os.close(root_fd)


def fingerprint(root, deadline=None):
    timeout = FINGERPRINT_TIMEOUT if deadline is None else min(FINGERPRINT_TIMEOUT, deadline - time.monotonic())
    if timeout <= 0:
        raise JobError('Fingerprint deadline expired')
    argv = [sys.executable, '-B', str(SCRIPT), '_fingerprint', str(root)]
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            # The scanner's Git commands also belong to this unreaped child's group.
            if proc.returncode is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            proc.communicate(timeout=2)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise CleanupUnconfirmed(f'Could not confirm fingerprint process {proc.pid} stopped') from error
        raise
    if proc.returncode:
        raise (Stale if proc.returncode == 3 else JobError)(stderr.strip())
    value = stdout.strip()
    if not re.fullmatch(r'[0-9a-f]{64}', value):
        raise JobError('Invalid worktree fingerprint')
    return value


def gh(*args, timeout=GH_TIMEOUT):
    env = dict(os.environ, GH_PROMPT_DISABLED='1', GH_NO_UPDATE_NOTIFIER='1',
               GH_NO_EXTENSION_UPDATE_NOTIFIER='1', GH_HOST='github.com', GH_PAGER='')
    try:
        result = subprocess.run(['gh', *args], env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raise RetryLookup(f'GitHub lookup timed out: {args[0:2]}') from error
    if '--include' in args:
        headers, _, body = result.stdout.partition('\n\n')
        if re.search(r'^HTTP/[^ ]+ 429\b', headers) or 'HTTP 429' in result.stderr:
            delay = re.search(r'^Retry-After: (\d+)', headers, re.I | re.M)
            reset = re.search(r'^X-RateLimit-Reset: (\d+)', headers, re.I | re.M)
            error = RetryLookup('HTTP 429')
            # Without a usable retry boundary, suspend optional queries for this watch.
            error.delay = math.inf
            if delay or reset:
                error.delay = max(float(delay[1]) if delay else 0, float(reset[1]) - time.time() if reset else 0)
            raise error
        if not result.returncode:
            if re.search(r'^Link: .*rel="next"', headers, re.I | re.M):
                raise ValueError('Incomplete pagination')
            return json.loads(body)
    if result.returncode:
        message = result.stderr.strip() or f'gh exited {result.returncode}'
        if re.search(r'HTTP (?:429|5\d\d)|rate limit|timeout|connection|no such host|EOF', message, re.I):
            raise RetryLookup(message)
        raise JobError(f'GitHub lookup failed: {message}')
    return json.loads(result.stdout)


def ci_snapshot(request, *, job=None, deadline=None):
    def query(*args):
        if job is not None and stopped(job, deadline):
            raise InterruptedError('CI watch stopped during identity lookup')
        remaining = GH_TIMEOUT if deadline is None else deadline - time.monotonic()
        if remaining <= 0:
            raise RetryLookup('GitHub identity lookup deadline expired')
        return gh(*args, timeout=min(GH_TIMEOUT, remaining))

    repo = request['repo']
    run_id = request['run_id']
    run = query('api', f'repos/{repo}/actions/runs/{run_id}')
    url = f'https://github.com/{repo}/actions/runs/{run_id}'
    attempt = run['run_attempt']
    if (run['id'] != run_id or run['html_url'].lower() != url.lower()
            or run['repository']['full_name'].lower() != repo
            or run['head_sha'] != request['sha'] or type(attempt) is not int or attempt < 1
            or request.get('attempt', attempt) != attempt):
        raise Stale('Run repository, ID, SHA or current attempt differs from the request')
    event = run['event']
    if event not in ('push', 'pull_request'):
        raise JobError(f'Unsupported workflow event: {event}')
    workflow_id, workflow_name = run['workflow_id'], run['name']
    if (run['path'] != WORKFLOW or type(workflow_id) is not int or workflow_id < 1
            or not isinstance(workflow_name, str) or not workflow_name):
        raise Stale('Run does not identify the dotfiles test workflow')
    state, conclusion = run['status'], run['conclusion']
    if state not in ('queued', 'in_progress', 'completed', 'requested', 'waiting', 'pending'):
        raise JobError(f'Unexpected workflow status: {state!r}')
    if state == 'completed':
        if conclusion not in ('success', 'failure', 'neutral', 'cancelled', 'skipped',
                              'timed_out', 'action_required', 'stale', 'startup_failure'):
            raise RetryLookup(f'Completed workflow has no recognized conclusion: {conclusion!r}')
    elif conclusion not in (None, ''):
        raise RetryLookup(f'Active workflow reports a terminal conclusion: {conclusion!r}')
    basis = dict(attempt=attempt, workflow=workflow_id, workflow_name=workflow_name, event=event)
    if 'pr' in request:
        number = request['pr']
        pr = query('api', f'repos/{repo}/pulls/{number}')
        head = pr['head']
        head_repo = head['repo']['full_name'].lower()
        if (pr['number'] != number or pr['base']['repo']['full_name'].lower() != repo
                or pr['base']['ref'] != 'main' or head['sha'] != request['pr_head_sha']):
            raise Stale('PR base or HEAD differs from the request')
        linked = run['pull_requests']
        if linked:
            associated = any(item['number'] == number and item['head']['sha'] == head['sha']
                             and item['head']['repo']['id'] == head['repo']['id'] for item in linked)
        else:
            # The Actions API can omit pull_requests. Only use commit association
            # when the run also identifies the precise PR source repository and ref.
            associated = False
            if (run['head_repository']['full_name'].lower() == head_repo
                    and run['head_branch'] == head['ref'] and run['head_sha'] == head['sha']):
                pulls = query('api', f"repos/{repo}/commits/{head['sha']}/pulls")
                associated = any(item['number'] == number and item['head']['sha'] == head['sha']
                                 and item['base']['ref'] == 'main' for item in pulls)
        if not associated:
            raise Stale('Run association with the requested PR HEAD cannot be verified')
        basis['pr_source'] = [head_repo, head['ref']]
    if 'basis' in request and request['basis'] != basis:
        raise Stale('Workflow or PR source differs from the pinned run')
    return basis, run


def result(outcome, *, exit_code=None, cleanup=True, **details):
    return dict(outcome=outcome, exit_code=exit_code, cleanup_confirmed=cleanup, **details)


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def timing(started_at, started):
    return dict(started_at=started_at, finished_at=utc_now(),
                elapsed_seconds=time.monotonic() - started)


def terminal_result(job):
    try:
        record = read_json(job / 'result.json')
    except FileNotFoundError:
        return None
    if (record.get('job_id') != job.name or record.get('outcome') not in TERMINAL
            or 'exit_code' not in record or type(record.get('cleanup_confirmed')) is not bool
            or (not record['cleanup_confirmed'] and record['outcome'] != 'ERROR')
            or (record['exit_code'] is not None and type(record['exit_code']) is not int)):
        raise JobError(f'Invalid terminal result for {job.name}')
    if record['outcome'] == 'PASSED':
        kind = request_for(job)['kind']
        if ((kind == 'local' and record['exit_code'] != 0)
                or (kind == 'ci' and (record['exit_code'] is not None or record.get('remote_conclusion') != 'success'))):
            raise JobError(f'Invalid success evidence for {job.name}')
    return record


def checked_result(request, record, deadline=None):
    if record['outcome'] != 'PASSED':
        return record
    try:
        if request['kind'] == 'local':
            if fingerprint(request['root'], deadline) != request['fingerprint']:
                raise Stale('Worktree inputs differ from the tested inputs')
        else:
            _, run = ci_snapshot(request, deadline=deadline)
            if (run['status'], run['conclusion']) != ('completed', 'success'):
                raise Stale('Pinned run no longer reports success')
    except Stale as error:
        return dict(record, outcome='STALE', original_outcome='PASSED', detail=str(error))
    except CleanupUnconfirmed as error:
        return dict(record, outcome='ERROR', original_outcome='PASSED', cleanup_confirmed=False,
                    detail=str(error))
    except (JobError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        return dict(record, outcome='ERROR', original_outcome='PASSED', detail=str(error))
    return record


def status(job, *, revalidate=True, deadline=None):
    request = request_for(job)
    record = terminal_result(job)
    if record is not None:
        file_type(job / 'output.log', stat.S_ISREG)
        return checked_result(request, record, deadline) if revalidate else record
    unavailable = None
    try:
        with lease(job, observer=True) as available:
            pass
    except LeaseUnavailable as error:
        unavailable = str(error)
        available = None
    # The worker may have published the result during any lease observation.
    record = terminal_result(job)
    if record is not None:
        return checked_result(request, record, deadline) if revalidate else record
    if available is True:
        raise JobError(f'Worker ownership or cleanup is unconfirmed for {job.name}')
    state = read_json(job / 'state.json')
    if state != {'job_id': job.name, 'outcome': 'RUNNING'}:
        raise JobError(f'Invalid running state for {job.name}')
    if unavailable is not None:
        return dict(state, outcome='UNCONFIRMED', detail=f'Worker liveness is unconfirmed: {unavailable}')
    return dict(state, cancel_requested=(job / 'cancel').exists())


def cancel(job):
    try:
        fd = os.open(job / 'cancel', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        file_type(job / 'cancel', stat.S_ISREG)
    else:
        os.close(fd)


def stopped(job, deadline):
    try:
        file_type(job / 'cancel', stat.S_ISREG)
    except FileNotFoundError:
        pass
    else:
        return 'CANCELLED'
    if time.monotonic() >= deadline:
        return 'TIMED_OUT'
    return None


def runner_completion(path, returncode):
    data = read_json(path)
    valid = {'PASSED': (0,), 'FAILED': (1,), 'ERROR': (1,), 'CANCELLED': (130, 143)}
    if (type(data['exit_code']) is not int or data['exit_code'] != returncode
            or returncode not in valid.get(data['outcome'], ())
            or type(data['cleanup_confirmed']) is not bool):
        raise ValueError('runner completion disagrees with its process exit status')
    return data


def failed_runner(proc, completion, detail, boundary, *, force=False):
    cleanup = False
    operation = 'confirm Runner exit'
    try:
        if proc.poll() is None:
            if not force:
                operation = 'request Runner termination'
                proc.terminate()
                operation = 'wait for Runner termination'
                try:
                    proc.wait(timeout=RUNNER_GRACE)
                except subprocess.TimeoutExpired:
                    force = True
            if force:
                operation = 'force-stop Runner'
                proc.kill()
                operation = 'wait for forced Runner exit'
                proc.wait(timeout=2)
        if not force:
            operation = 'read Runner completion'
            cleanup = runner_completion(completion, proc.returncode)['cleanup_confirmed']
            if not cleanup:
                detail += '; Runner did not confirm cleanup'
    except Exception as error:
        detail += f'; could not {operation}: {error}'
    return result('ERROR', exit_code=proc.returncode, cleanup=cleanup,
                  original_outcome=boundary or 'ERROR', runner_pid=proc.pid, detail=detail)


def local_job(job, request, deadline):
    root = Path(request['root'])
    boundary = stopped(job, deadline)
    if boundary:
        return result(boundary)
    runner = root / 'tests' / 'run.sh'
    if not stat.S_ISDIR(runner.parent.lstat().st_mode) or not stat.S_ISREG(runner.lstat().st_mode):
        raise JobError('Expected tests/run.sh inside the worktree')
    try:
        current = fingerprint(root, deadline)
    except CleanupUnconfirmed:
        raise
    except (JobError, subprocess.TimeoutExpired):
        boundary = stopped(job, deadline)
        if boundary:
            return result(boundary)
        raise
    if current != request['fingerprint']:
        return result('STALE', detail='Worktree changed before the runner started')
    boundary = stopped(job, deadline)
    if boundary:
        return result(boundary)
    options = [request['mode']] if request['mode'] else []
    if request['parallel'] is not None:
        options += ['--parallel', str(request['parallel'])]
    if request['verbose']:
        options.append('--verbose')
    completion = job / 'runner-result.json'
    marker = job / 'runner-cancel'
    env = dict(os.environ, DOTFILES_TEST_RESULT=str(completion), DOTFILES_TEST_CANCEL=str(marker))
    proc = subprocess.Popen(['bash', str(runner), *options], cwd=root,
                            env=env, stdin=subprocess.DEVNULL, start_new_session=True)
    boundary = None
    try:
        while proc.poll() is None:
            boundary = stopped(job, deadline)
            if boundary:
                pending = marker.with_suffix('.tmp')
                pending.write_text('15\n', encoding='ascii')
                pending.replace(marker)
                proc.wait(timeout=RUNNER_GRACE)
                break
            time.sleep(INTERVAL)
        boundary = boundary or stopped(job, deadline)
    except subprocess.TimeoutExpired:
        return failed_runner(proc, completion, 'Runner cleanup grace period expired', boundary, force=True)
    except Exception as error:
        return failed_runner(proc, completion, f'Runner execution error: {error}', boundary)

    try:
        data = runner_completion(completion, proc.returncode)
    except Exception as error:
        return result('ERROR', exit_code=proc.returncode, cleanup=False, runner_pid=proc.pid,
                      original_outcome=boundary, detail=f'Missing or invalid runner completion: {error}')
    original = data['outcome']
    if not data['cleanup_confirmed']:
        return result('ERROR', exit_code=proc.returncode, cleanup=False, runner_pid=proc.pid,
                      original_outcome=boundary or original, runner_outcome=original,
                      detail='Runner did not confirm cleanup')
    if original == 'ERROR':
        return result('ERROR', exit_code=proc.returncode, original_outcome=boundary or original)
    outcome = boundary or original
    record = result(outcome, exit_code=proc.returncode, original_outcome=original)
    if outcome == 'PASSED':
        record = checked_result(request, record, deadline)
        if record['cleanup_confirmed']:
            boundary = stopped(job, deadline)
            if boundary:
                record.update(outcome=boundary)
    return record


def attempt_jobs(run):
    path = f"repos/{run['repository']['full_name']}/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs"
    payload = gh('api', path + '?per_page=100', '--include', timeout=DIAGNOSTIC_TIMEOUT)
    jobs = payload['jobs']
    if (not isinstance(jobs, list) or type(payload['total_count']) is not int
            or len(jobs) != payload['total_count'] or any(not isinstance(j, dict) for j in jobs)):
        raise ValueError('Incomplete jobs response')
    return jobs


def timestamp(value):
    if isinstance(value, str) and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z', value):
        try:
            return datetime.fromisoformat(value[:-1] + '+00:00')
        except ValueError:
            pass
    return None


def platform_job(run, jobs, platform, label, job_id):
    job, = [j for j in jobs if j.get('name') == f'Tests ({platform})']
    if (type(job['id']) is not int or job['id'] < 1 or job['labels'] != [label]
            or type(job['run_id']) is not int or job['run_id'] != run['id']
            or type(job['run_attempt']) is not int or job['run_attempt'] != run['run_attempt']
            or job['head_sha'] != run['head_sha']
            or job_id not in ('UNKNOWN', job['id'])
            or sum(j.get('id') == job['id'] for j in jobs) != 1):
        raise ValueError
    created, start, end = (timestamp(job.get(k)) for k in ('created_at', 'started_at', 'completed_at'))
    # A rerun can copy a prior job with a fresh ID and attempt number.
    attempt_start = timestamp(run.get('run_started_at'))
    if run['run_attempt'] > 1:
        if (not created or not attempt_start or created < attempt_start
                or (end and end < created) or (start and start < created)
                or any((timestamp(step.get('started_at')) or created) < attempt_start
                       for step in job['steps'] if isinstance(step, dict))):
            raise ValueError
    # A contradictory start invalidates both intervals, independently of assignment.
    if start and ((created and start < created) or (end and end < start)):
        start = None
    if run['conclusion'] == 'success' and job['conclusion'] not in ('success', 'skipped'):
        raise ValueError
    return job, created, start, end


def step_started(step):
    if not isinstance(step, dict):
        raise ValueError
    status, conclusion = step['status'], step['conclusion']
    if status == 'completed':
        if conclusion == 'skipped':
            return False
        if conclusion not in ('success', 'failure', 'cancelled', 'timed_out', 'neutral'):
            raise ValueError
    elif conclusion is not None:
        raise ValueError
    elif status in ('queued', 'pending') and step['started_at'] is None:
        return False
    elif status != 'in_progress':
        raise ValueError
    if not timestamp(step['started_at']) or type(step['number']) is not int or step['number'] < 1:
        raise ValueError
    return True


def runner_state(job, terminal, seen_evidence, started):
    runner, name, steps = job['runner_id'], job['runner_name'], job['steps']
    status, conclusion = job['status'], job['conclusion']
    if (type(runner) is not int or runner < 0 or not isinstance(name, str)
            or bool(runner) != bool(name) or (runner and not name.strip())
            or not isinstance(steps, list) or (not runner and steps)
            or status not in ('queued', 'in_progress', 'completed')
            or (terminal and status != 'completed')
            or (status == 'completed' and conclusion not in
                ('success', 'failure', 'cancelled', 'timed_out', 'neutral', 'skipped'))
            or (status != 'completed' and conclusion is not None)):
        raise ValueError
    if not runner:
        if seen_evidence:
            return 'UNKNOWN', 'conflicting-prior-evidence'
        if status == 'queued':
            return 'QUEUED', 'empty-runner-and-steps'
        if conclusion == 'cancelled':
            return 'UNASSIGNED_CANCELLED', 'empty-runner-and-steps'
        raise ValueError
    if not started:
        return ('UNKNOWN' if conclusion else 'ASSIGNED'), 'runner-without-step'
    if status == 'queued' or (status == 'completed' and any(s['status'] != 'completed' for s in started)):
        raise ValueError
    timeout = next((s for s in started if s['conclusion'] == 'timed_out'), None)
    stop = 'failure' if conclusion == 'failure' else 'cancelled'
    interrupted = timeout or next((s for s in started if s['conclusion'] == stop), started[-1])
    source = 'job' if conclusion == 'timed_out' else ('step' if timeout else None)
    if source and conclusion in ('timed_out', 'failure', 'cancelled'):
        state = 'EXECUTION_TIMEOUT'
    else:
        state = 'EXECUTION_CANCELLED' if conclusion == 'cancelled' else 'RUNNING'
    step_name = interrupted.get('name', '')
    stage = {
        'Set up job': 'setup',
        'Prepare Ubuntu validation tools': 'setup',
        'Prepare macOS validation tools': 'setup',
        'Verify global mise maintenance in a disposable Linux account': 'mise-global',
        'Verify global mise maintenance in a disposable macOS account': 'mise-global',
        'Run tests and enforce required coverage groups': 'main-tests',
        'Verify the production installer lock on hosted macOS': 'production-lock',
        'Run verification watcher tests': 'watcher-tests',
    }.get(step_name, 'other')
    if isinstance(step_name, str) and step_name.startswith('Run actions/checkout@'):
        stage = 'checkout'
    evidence = f"runner-and-step-{interrupted['number']} stage={stage}"
    return state, evidence + (f' timeout_source={source}' if source else '')


def report_jobs(run, jobs, previous, assigned, error):
    terminal = run['status'] == 'completed'
    for platform, label in RUNNERS.items():
        # Keep job identity and execution evidence across transient lookup failures.
        job_id, seen_step = previous.get(platform, ('UNKNOWN', False))[:2]
        conclusion = assignment = 'UNKNOWN'
        state, evidence = 'UNKNOWN', error or 'invalid-or-conflicting-data'
        times = ''
        try:
            job, created, start, end = platform_job(run, jobs, platform, label, job_id)
            job_id = job['id']
            if (type(job.get('runner_id')) is int and job['runner_id'] > 0
                    and isinstance(job.get('runner_name'), str) and job['runner_name'].strip()):
                assigned.add(platform)
                assignment = 'ASSIGNED'
            # Preserve real starts even when other steps or runner fields are malformed.
            started, invalid = [], False
            for step in job['steps']:
                try:
                    if step_started(step):
                        started.append(step)
                except (KeyError, ValueError):
                    invalid = True
            seen_step = seen_step or bool(started)
            if invalid:
                raise ValueError
            state, evidence = runner_state(job, terminal, seen_step or platform in assigned, started)
            conclusion = job['conclusion'] or 'pending'
            if state in ('QUEUED', 'UNASSIGNED_CANCELLED'):
                assignment = 'UNASSIGNED'
                until = datetime.now(timezone.utc) if state == 'QUEUED' else end
                if created and until and until >= created:
                    times = f' unassigned_s={(until - created).total_seconds():.1f}'
            elif assignment == 'ASSIGNED':
                executed = state in ('RUNNING', 'EXECUTION_CANCELLED', 'EXECUTION_TIMEOUT')
                if start and created and (start > created or (executed and start == created)):
                    times = f' wait_s={(start - created).total_seconds():.1f}'
                if executed and start and end and end >= start:
                    times += f' execution_s={(end - start).total_seconds():.1f}'
        except (ValueError, TypeError, KeyError):
            state = 'UNKNOWN'
        observation = job_id, seen_step, state, assignment, conclusion, evidence
        if not terminal and previous.get(platform) == observation:
            continue
        previous[platform] = observation
        url = f"{run['html_url']}/job/{job_id}" if isinstance(job_id, int) else 'UNKNOWN'
        review = (' review=verify-manually-see-docs/codex-watch.md'
                  if platform == 'macOS ARM64' and state == 'UNASSIGNED_CANCELLED' and terminal else '')
        cause = 'timeout' if state == 'EXECUTION_TIMEOUT' else 'UNKNOWN'
        print(f"{utc_now()} platform={platform} run={run['id']} attempt={run['run_attempt']} "
              f"job={job_id} url={url} sha={run['head_sha']} workflow={run['status']} state={state} "
              f"assignment={assignment} conclusion={conclusion} cause={cause} evidence={evidence}{times}{review}",
              flush=True)


def ci_job(job, request, deadline):
    previous, assigned = {}, set()
    last_status = None
    next_query = blocked_until = 0
    last_error = None
    while True:
        boundary = stopped(job, deadline)
        if boundary:
            return result(boundary, detail=last_error)
        try:
            _, run = ci_snapshot(request, job=job, deadline=deadline)
        except InterruptedError:
            boundary = stopped(job, deadline)
            if not boundary:
                raise
            return result(boundary)
        except RetryLookup as error:
            last_error = str(error)
            print(f'Transient GitHub lookup failure: {error}', flush=True)
            poll_end = time.monotonic() + POLL_INTERVAL
        else:
            boundary = stopped(job, deadline)
            if boundary:
                return result(boundary)
            last_error = None
            now = time.monotonic()
            poll_end = now + POLL_INTERVAL
            changed = run['status'] != last_status
            last_status = run['status']
            due = changed or (now >= next_query and len(assigned) < len(RUNNERS))
            if due and now >= blocked_until and deadline - now > GH_TIMEOUT:
                next_query = now + 60
                jobs, warning = [], None
                try:
                    jobs = attempt_jobs(run)
                except (JobError, OSError, ValueError, KeyError, TypeError, RecursionError) as error:
                    status = re.search(r'HTTP (403|404|5[0-9]{2})', str(error))
                    warning = f'http-{status[1]}' if status else 'lookup-failed'
                    if hasattr(error, 'delay'):
                        blocked_until = time.monotonic() + error.delay
                        warning = 'rate-limited'
                boundary = stopped(job, deadline)
                if boundary:
                    return result(boundary)
                report_jobs(run, jobs, previous, assigned, warning)
            elif last_status == 'completed':
                report_jobs(run, [], previous, assigned, 'lookup-deferred')
            if run['status'] == 'completed':
                conclusion = run['conclusion']
                if conclusion == 'success':
                    outcome = 'PASSED'
                elif conclusion == 'cancelled':
                    outcome = 'CANCELLED'
                else:
                    outcome = 'FAILED'
                return result(outcome, remote_conclusion=conclusion)
        end = min(deadline, poll_end)
        while time.monotonic() < end and not stopped(job, deadline):
            time.sleep(min(INTERVAL, max(0, end - time.monotonic())))


def reservation(store, request):
    active = directory(store / 'active', create=True)
    key = request['root'] if request['kind'] == 'local' else (
        f"{request['repo']}/{request['run_id']}/{request['attempt']}")
    name = hashlib.sha256(os.fsencode(key)).hexdigest()
    return active / (request['kind'] + '-' + name)


def worker(job):
    request = request_for(job)
    active = reservation(job.parent, request)
    with lease(job) as acquired:
        if acquired is not True or not active.samefile(job / 'request.json') or terminal_result(job):
            raise JobError(f'Worker cannot establish job ownership for {job.name}')
        started_at, started = utc_now(), time.monotonic()
        deadline = started + request['timeout']
        atomic_json(job / 'state.json', {'job_id': job.name, 'outcome': 'RUNNING'})
        try:
            run = local_job if request['kind'] == 'local' else ci_job
            record = run(job, request, deadline)
        except Stale as error:
            record = result('STALE', detail=str(error))
        except CleanupUnconfirmed as error:
            record = result('ERROR', cleanup=False, detail=str(error))
        except (JobError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            record = result('ERROR', detail=str(error))
        record.update(job_id=job.name, **timing(started_at, started))
        atomic_json(job / 'result.json', record)
    # Publish under the lease, but keep the reservation if closing the lease fails.
    if record['cleanup_confirmed'] and active.samefile(job / 'request.json'):
        active.unlink()


def launch(store, request):
    active = reservation(store, request)
    job = store / uuid.uuid4().hex
    directory(job, create=True)
    full = dict(request, job_id=job.name)
    atomic_json(job / 'request.json', full)
    (job / 'output.log').touch(mode=0o600, exist_ok=False)
    try:
        os.link(job / 'request.json', active)
    except FileExistsError:
        (job / 'request.json').unlink()
        (job / 'output.log').unlink()
        job.rmdir()
        existing = read_json(active)
        previous = job_path(store, existing['job_id'])
        if (not active.samefile(previous / 'request.json')
                or existing != dict(request, job_id=previous.name)):
            raise JobError(f'Active job conflict: {previous.name}')
        return readiness(previous, reused=True)
    spawn = ({'creationflags': subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
             if os.name == 'nt' else {'start_new_session': True})
    started_at, started = utc_now(), time.monotonic()
    try:
        with (job / 'output.log').open('ab') as log:
            proc = subprocess.Popen([sys.executable, '-B', str(SCRIPT), '_worker', str(job)],
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                    **spawn)
    except OSError as error:
        atomic_json(job / 'result.json', result('ERROR', detail=str(error), job_id=job.name,
                                                **timing(started_at, started)))
        if active.samefile(job / 'request.json'):
            active.unlink()
        raise JobError(f'Cannot start job {job.name}: {error}') from error
    return readiness(job, proc=proc)


def readiness(job, *, reused=False, proc=None):
    end = time.monotonic() + READY_TIMEOUT
    record = None
    while True:
        exited = proc is not None and proc.poll() is not None
        if (job / 'state.json').exists() or (job / 'result.json').exists():
            record = status(job, deadline=end)
            if record['outcome'] != 'UNCONFIRMED':
                accepted = not reused or record['outcome'] in ('RUNNING', 'PASSED')
                return dict(record, log=str(job / 'output.log'), reused=reused, accepted=accepted)
        elif exited:
            raise JobError(f'Job {job.name} exited before readiness. See {job / "output.log"}')
        remaining = end - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(INTERVAL, remaining))
    if record is None:
        record = dict(outcome='ERROR', job_id=job.name,
                      detail=f'Job {job.name} did not confirm readiness within {READY_TIMEOUT}s')
    return dict(record, log=str(job / 'output.log'), reused=reused, accepted=False)


def seconds(value):
    try:
        number = float(value)
    except ValueError:
        number = 0
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError('expected positive finite seconds')
    return number


def positive_int(value):
    if not re.fullmatch(r'[0-9]+', value) or int(value) < 1:
        raise argparse.ArgumentTypeError('expected a positive integer')
    return int(value)


def match(value, pattern, description):
    if not pattern.fullmatch(value):
        raise argparse.ArgumentTypeError(f'expected {description}')
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest='command', required=True)
    local = commands.add_parser('local', allow_abbrev=False)
    modes = local.add_mutually_exclusive_group()
    for option in ('--quick', '--native', '--ci'):
        modes.add_argument(option, dest='mode', action='store_const', const=option)
    local.add_argument('--parallel', type=positive_int)
    local.add_argument('--verbose', action='store_true')
    local.add_argument('--timeout', type=seconds, default=1800)
    ci = commands.add_parser('ci', allow_abbrev=False)
    ci.add_argument('--repo', required=True, type=lambda value: match(value, REPO, 'owner/repository').lower())
    ci.add_argument('--run-id', required=True, type=positive_int)
    ci.add_argument('--sha', required=True, type=lambda value: match(value.lower(), SHA, 'a full SHA'))
    ci.add_argument('--attempt', type=positive_int)
    ci.add_argument('--pr', type=positive_int)
    ci.add_argument('--pr-head-sha', type=lambda value: match(value.lower(), SHA, 'a full SHA'))
    ci.add_argument('--timeout', type=seconds, default=2700)
    for name in ('status', 'wait', 'cancel'):
        command = commands.add_parser(name, allow_abbrev=False)
        command.add_argument('job_id', type=lambda value: match(value, JOB_ID, 'a 32-digit hexadecimal job ID'))
        if name == 'wait':
            command.add_argument('--timeout', type=seconds, default=45)
    args = parser.parse_args(argv)
    if args.command == 'local' and sys.platform not in ('darwin', 'linux'):
        parser.error('local jobs require Linux or macOS')
    if args.command == 'ci' and bool(args.pr) != bool(args.pr_head_sha):
        parser.error('--pr and --pr-head-sha must be provided together')

    try:
        root, store = locations()
        if args.command in ('local', 'ci'):
            request = {key: value for key, value in vars(args).items() if key != 'command'}
            request['kind'] = args.command
            if args.command == 'local':
                request.update(root=str(root), fingerprint=fingerprint(root))
            else:
                request = {key: value for key, value in request.items() if value is not None}
                basis, _ = ci_snapshot(request)
                request.update(basis=basis, attempt=basis['attempt'])
            record = launch(store, request)
        else:
            job = job_path(store, args.job_id)
            if args.command == 'cancel':
                record = status(job, revalidate=False)
                if record['outcome'] == 'RUNNING':
                    cancel(job)
                    record.update(cancel_requested=True, accepted=True)
                elif record['outcome'] == 'UNCONFIRMED':
                    record.update(accepted=False, detail=record['detail'] + '. No cancellation marker was written.')
            elif args.command == 'wait':
                deadline = time.monotonic() + args.timeout
                while True:
                    record = status(job, revalidate=False)
                    if record['outcome'] in TERMINAL:
                        record = checked_result(request_for(job), record, deadline)
                        if time.monotonic() >= deadline:
                            record['wait_expired'] = True
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        record['wait_expired'] = True
                        break
                    time.sleep(min(INTERVAL, remaining))
            else:
                record = status(job)
            record['log'] = str(job / 'output.log')
    except (JobError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        record = {'outcome': 'STALE' if isinstance(error, Stale) else 'ERROR', 'detail': str(error)}
        if hasattr(args, 'job_id'):
            record['job_id'] = args.job_id
    print(json.dumps(record, sort_keys=True))
    if args.command in ('local', 'ci', 'cancel'):
        return 0 if record.get('accepted') else 1
    return int(record['outcome'] not in ('RUNNING', 'PASSED') or record.get('wait_expired', False))


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '_worker':
        path = Path(sys.argv[2])
        _, store = locations()
        if path.parent != store:
            raise JobError('Worker job is outside the primary checkout storage')
        worker(job_path(store, path.name))
    elif len(sys.argv) == 3 and sys.argv[1] == '_fingerprint':
        try:
            print(scan(Path(sys.argv[2])))
        except (JobError, OSError, subprocess.SubprocessError) as error:
            print(error, file=sys.stderr)
            sys.exit(3 if isinstance(error, Stale) else 1)
    else:
        sys.exit(main())
