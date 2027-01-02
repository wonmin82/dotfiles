"""Run selected unittest cases and enforce mandatory CI coverage."""

import argparse
from collections import defaultdict
from contextlib import suppress
import json
import math
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

import support

QUICK_GROUPS = ('test_cli', 'test_install_engine', 'test_manifests', 'test_backup', 'test_safety', 'test_app_configs')
RUNTIME_GROUPS = ('test_vim', 'test_zsh', 'test_zsh_completion', 'test_packages', 'test_tmux', 'test_tmux_input', 'test_themes')
NATIVE = 'test_platforms.NativeInstallers.test_'
NATIVE_MISE_CLEAN = 'test_zsh.ZshRegression.test_mise_native_clean_preview_preserves_due_removals'
NATIVE_MISE_GLOBAL = 'test_zsh.MiseGlobal.test_native_upgrade'
NATIVE_MISE_MAC = 'test_zsh.MiseGlobal.test_native_macos_upgrade'
MISE_REGRESSIONS = (
    'test_run_suite.ExecutionTrace.test_real_shell_rejects_extra_and_disguised_commands',
    'test_zsh.ZshRegression.test_mise_real_binary_acceptance',
    'test_zsh.ZshRegression.test_mise_native_startup_and_protected_queries',
    'test_zsh.ZshRegression.test_mise_native_bare_listing_consumes_receipt',
    'test_zsh.ZshRegression.test_mise_native_bare_completion_consumes_receipt',
    'test_zsh.ZshRegression.test_mise_native_tab_boundary',
    'test_zsh.ZshRegression.test_mise_unsupported_dry_run_keeps_activation',
    'test_zsh.ZshRegression.test_clean_mise_preserves_hook_state_and_native_status',
    'test_zsh.ZshRegression.test_clean_mise_rejects_old_replaced_or_unverified_executable',
    'test_zsh.ZshRegression.test_clean_mise_help_absence_late_install_and_name_ownership',
    'test_zsh.ZshRegression.test_mise_absent_or_noninteractive_adds_nothing',
    'test_zsh.ZshRegression.test_mise_prompts_start_no_processes_and_deactivation_cleans_up',
    'test_zsh.ZshRegression.test_mise_automatic_repair_waits_for_new_native_evidence_in_a_pty',
    'test_zsh.ZshRegression.test_mise_reactivation_repairs_the_next_interactive_dispatch',
    'test_zsh.ZshRegression.test_mise_global_admission',
    'test_zsh.ZshRegression.test_mise_global_account_records_and_platform_cache',
    'test_zsh.ZshRegression.test_mise_json_parser_must_be_independent',
    'test_zsh.ZshRegression.test_mise_own_completion_is_generated_on_first_use',
    'test_zsh.ZshRegression.test_mise_global_cli_and_verification',
    'test_zsh.ZshRegression.test_mise_global_order_and_failures',
    'test_zsh.ZshRegression.test_mise_global_refuses_unsafe_launch_and_root',
    'test_zsh.ZshRegression.test_mise_global_keeps_dispatch_state',
    'test_zsh.ZshRegression.test_mise_homebrew_replacement',
    'test_themes.ThemeAssets.test_theme_python_path_order_and_failures',
    'test_themes.ThemeAssets.test_theme_batch_results_and_private_channel',
    'test_zsh.ZshRegression.test_theme_maintenance_preserves_required_failures_and_interruption',
    'test_zsh.ZshRegression.test_mc_refresh_uses_identical_helper_arguments_for_both_commands',
)
OUTCOMES = ('started', 'passed', 'failures', 'errors', 'skips', 'expected', 'unexpected')


clock = time.monotonic
DISCOVERY_SKIP = 'unittest.loader.ModuleSkipped.'


def progress(event, module, duration=None, incomplete=False):
    elapsed = '' if duration is None else f'  {duration:.3f}s'
    suffix = ' incomplete' if incomplete else ''
    with suppress(OSError, ValueError, AttributeError):
        print(f'[{event}] {module}{elapsed}{suffix}', file=sys.stderr, flush=True)


def worker_samples(payload, started, module):
    raw = payload.get('timing')
    valid = {}
    if isinstance(raw, dict):
        for case, value in raw.items():
            # read_counts already checked started against the selected IDs.
            if case in started and type(value) in (float, int) and 0 <= value <= sys.float_info.max:
                valid[case] = float(value)
    incomplete = not isinstance(raw, dict) or valid.keys() != started or len(valid) != len(raw)
    if incomplete:
        with suppress(OSError, ValueError, AttributeError):
            print(f'Warning: {module} timing incomplete', file=sys.stderr)
    return valid, incomplete


def report_times(stats, elapsed, parallel):
    if stats is not None:
        mode, label = ('parallel', 'Worker wall') if parallel else ('serial', 'Serial span')
        print(f'\nModule durations ({mode})\n{"Module":32} {label:>12} {"Test sum":>12}', file=sys.stderr)
        samples = []
        for module, (duration, tests, partial) in sorted(stats.items(), key=lambda item: (-item[1][0], item[0])):
            total = sum(tests.values())
            seconds = f'{total:.3f}s' if tests and math.isfinite(total) else 'N/A'
            suffix = ' incomplete' if partial or not math.isfinite(total) else ''
            print(f'{module:32} {duration:11.3f}s {seconds:>12}{suffix}', file=sys.stderr)
            samples.extend(tests.items())
        if not stats:
            print('N/A', file=sys.stderr)
        print('\nSlowest tests (top 10)', file=sys.stderr)
        for case, duration in sorted(samples, key=lambda item: (-item[1], item[0]))[:10]:
            print(f'{duration:8.3f}s  {case}', file=sys.stderr)
        if not samples:
            print('N/A', file=sys.stderr)
    print(f'Suite wall time: {elapsed:.3f}s', file=sys.stderr)


def log_tail(log, deadline):
    if deadline - time.monotonic() <= support.COMPLETION_MARGIN:
        return
    with suppress(OSError, ValueError, AttributeError):
        stream = getattr(sys.stderr, 'buffer', None)
        if stream is None or stream.closed:
            return
        with log.open('rb') as output:
            output.seek(max(0, os.fstat(output.fileno()).st_size - 4096))
            tail = output.read(4096).splitlines(keepends=True)[-10:]
        stream.writelines(tail)
        stream.flush()


class SuiteResult(unittest.TextTestResult):
    def __init__(self, *args, detailed=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.started = set()
        self.passed = set()
        self.detailed = detailed
        self.timing = {}
        self.stats = {}
        self.active = self.module = self.last_stop = None

    @property
    def shouldStop(self):
        return self._stop or bool(support.cancellation()) or bool(support.cleanup_errors)

    @shouldStop.setter
    def shouldStop(self, value):
        self._stop = value

    def startTest(self, test):
        case = test.id()
        self.started.add(case)
        if case.startswith(DISCOVERY_SKIP):
            self.close_span()
        else:
            module = type(test).__module__
            if self.detailed and module != self.module:
                self.close_span()
                progress('START', module)
                self.module = module
            self.active = (case, clock())
            if self.detailed and self.last_stop is None:
                self.span_start = self.active[1]
        super().startTest(test)

    def stopTest(self, test):
        super().stopTest(test)
        if self.active and self.active[0] == test.id():
            case, start = self.active
            self.last_stop = clock()
            self.timing[case] = self.last_stop - start
            self.active = None

    def close_span(self):
        if self.module is None:
            return
        duration = (self.last_stop if self.last_stop is not None else clock()) - self.span_start
        partial = self.active is not None or bool(support.cancellation())
        progress('END', self.module, duration, partial)
        total, tests, missing = self.stats.get(self.module, (0, {}, False))
        tests.update(self.timing)
        self.timing.clear()
        self.stats[self.module] = (total + duration, tests, partial or missing)
        self.module = self.last_stop = self.active = None

    def addSuccess(self, test):
        self.passed.add(test.id())
        super().addSuccess(test)

    def counts(self):
        def ids(events):
            return {getattr(test, 'test_case', test).id() for test, _ in events}

        return dict(started=self.started, passed=self.passed,
                    failures=ids(self.failures), errors=ids(self.errors), skips=ids(self.skipped),
                    expected=ids(self.expectedFailures),
                    unexpected={test.id() for test in self.unexpectedSuccesses})


def execute(suite, verbosity, stream=None, *, detailed=False):
    def create_result(*args, **kwargs):
        return SuiteResult(*args, detailed=detailed, **kwargs)

    runner = unittest.TextTestRunner(verbosity=verbosity, resultclass=create_result, stream=stream)
    result = runner.run(suite)
    result.close_span()
    return result, runner.stream


def verdict(counts, discovered, required_groups, allowed_skips, stream, *, required_tests=()):
    errors = counts['errors']
    failures = (counts['failures'] | counts['unexpected']) - errors
    skips = counts['skips']
    passed = counts['passed']
    print(f"Discovered: {discovered} | Ran: {len(counts['started'])} | Passed: {len(passed)} | "
          f"Failed: {len(failures)} | Errors: {len(errors)} | Skipped: {len(skips - errors - failures)} | "
          f"Expected failures: {len(counts['expected'])} | Unexpected successes: {len(counts['unexpected'])}",
          file=stream)
    problems = []
    for group in required_groups:
        if not any(case == group or case.startswith(group + '.') for case in passed):
            problems.append(f'Missing passing required test group: {group}')
    for case in sorted(set(required_tests) - passed):
        reason = next((key for key in ('errors', 'failures', 'skips', 'expected', 'unexpected')
                       if case in counts[key]), 'not run' if case not in counts['started'] else 'no success')
        problems.append(f'Missing passing required test: {case} ({reason})')
    if required_groups or required_tests:
        problems.extend(f'Required test skipped: {case}' for case in sorted(skips - set(allowed_skips)))
        for problem in problems:
            print(problem, file=stream)
        print('Mandatory CI coverage: ' + ('failed' if problems or errors or failures else 'passed'), file=stream)
    if not passed:
        print('No tests passed.', file=stream)
    return 0 if passed and not (errors or failures or problems) else 1


def run(suite, *, verbosity=1, required_groups=(), allowed_skips=(), stream=None, required_tests=()):
    discovered = suite.countTestCases()
    result, stream = execute(suite, verbosity, stream)
    counts = result.counts()
    return verdict(counts, discovered, required_groups, allowed_skips, stream, required_tests=required_tests)


def ci_groups(system):
    required = QUICK_GROUPS + RUNTIME_GROUPS + ('test_platforms.PlatformEntryPoints', 'test_run_suite')
    mac = {NATIVE + 'macos_system_bash',
           'test_themes.ItermScriptEnvironment.test_uv_sdk_setup_and_guarded_offline_reuse',
           'test_themes.ItermScriptEnvironment.test_uv_sdk_setup_with_user_preference'}
    ubuntu = {NATIVE + 'ubuntu_user', NATIVE + 'ubuntu_system_in_disposable_container'}
    optional = {NATIVE + 'synology_tools', NATIVE_MISE_GLOBAL, NATIVE_MISE_MAC}
    if system == 'Darwin':
        return required + tuple(sorted(mac)), optional | ubuntu
    if system == 'Linux':
        # Ubuntu CI pins mise 2026.12.7. The cleanup contract starts at 2026.12.14
        # and its native preview case is mandatory in the macOS job.
        return required + tuple(sorted(ubuntu)), optional | mac | {NATIVE_MISE_CLEAN}
    raise ValueError(f'Unsupported CI platform: {system}')


def cases(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from cases(test)
        else:
            yield test


def write_json(path, data):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data), encoding='utf-8')
    temporary.replace(path)


def module_worker(request):
    support.cancel_path = request.parent / 'cancel'
    data = json.loads(request.read_text())
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromNames(data['ids'])
    if loader.errors or [test.id() for test in cases(suite)] != data['ids']:
        raise ValueError(f'Worker could not load requested tests: {loader.errors}')
    worker, _ = execute(suite, data['verbosity'])
    counts = worker.counts()
    result = completion(0)
    if result['outcome'] == 'PASSED':
        result['outcome'] = 'COMPLETE'
    write_json(request.with_suffix('.result'), {
        'ids': data['ids'], 'counts': {key: sorted(value) for key, value in counts.items()},
        'timing': worker.timing, **result,
    })
    return result['exit_code']


def read_counts(payload, ids):
    if payload['ids'] != ids or set(payload['counts']) != set(OUTCOMES):
        raise ValueError('wrong selected cases or result fields')
    counts = {}
    for key, items in payload['counts'].items():
        if not isinstance(items, list) or any(not isinstance(item, str) for item in items):
            raise ValueError(f'invalid {key} list')
        counts[key] = set(items)
        if len(counts[key]) != len(items):
            raise ValueError(f'duplicate {key} result')
    selected = set(ids)
    started = counts['started']
    if not started <= selected:
        raise ValueError('unexpected started case')
    for key in ('passed', 'expected', 'unexpected'):
        if counts[key] & set.union(*(counts[other] for other in OUTCOMES[1:] if other != key)):
            raise ValueError(f'conflicting {key} result')
    blocked = set()
    for key in OUTCOMES[1:]:
        for case in counts[key] - started:
            fixture, separator, scope = case.partition(' (')
            if (key not in ('skips', 'errors') or not separator or not scope.endswith(')')
                    or fixture not in ('setUpClass', 'setUpModule', 'tearDownClass', 'tearDownModule')):
                raise ValueError(f'unexpected {key} result: {case}')
            affected = {name for name in ids if name.startswith(scope[:-1] + '.')}
            if not affected:
                raise ValueError(f'unknown fixture scope: {case}')
            if fixture.startswith('setUp'):
                blocked.update(affected - started)
    if (started - set.union(*(counts[key] for key in OUTCOMES[1:]))
            or (payload['outcome'] == 'COMPLETE' and selected - started - blocked)):
        raise ValueError('missing case results')
    return counts


def parallel(groups, limit, verbosity, stats):
    directory = Path(tempfile.mkdtemp(prefix='dotfiles-modules-'))
    counts = {key: set() for key in OUTCOMES}
    pending = iter(enumerate(groups.items()))
    active = {}
    tailed = set()
    exhausted = False
    deadline = None

    def stop_workers(signum):
        until = support.cleanup_deadline()
        support.publish_cancel(directory / 'cancel', signum, until)
        return until

    try:
        while active or not exhausted:
            cancelled = support.cancellation()
            if (cancelled or support.cleanup_errors) and deadline is None:
                deadline = stop_workers(cancelled or signal.SIGTERM)
                exhausted = True
            while not exhausted and len(active) < limit and not support.cancellation():
                item = next(pending, None)
                if item is None:
                    exhausted = True
                    break
                index, (module, ids) = item
                request = directory / f'{index}.json'
                write_json(request, {'ids': ids, 'verbosity': verbosity})
                log = request.with_suffix('.log')
                with log.open('wb') as output:
                    launched = clock()
                    proc = subprocess.Popen(
                        [sys.executable, '-B', __file__, '_module', str(request)],
                        stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                        start_new_session=True,
                    )
                active[proc] = (module, ids, request, log, launched)
                if stats is not None:
                    progress('START', module)
            for proc, (module, ids, request, log, launched) in list(active.items()):
                code = proc.poll()
                if code is None:
                    if (deadline is not None and proc not in tailed
                            and deadline - time.monotonic() <= support.COMPLETION_MARGIN + 1):
                        tailed.add(proc)
                        if stats is not None:
                            progress('INCOMPLETE', module, clock() - launched, True)
                        log_tail(log, deadline)
                    continue
                elapsed = clock() - launched
                del active[proc]
                if stats is not None:
                    progress('END', module, elapsed, deadline is not None)
                    stats[module] = (elapsed, {}, True)
                if deadline is None:
                    print(f'\n=== {module} ===', file=sys.stderr, flush=True)
                    with log.open('rb') as output:
                        shutil.copyfileobj(output, sys.stderr.buffer)
                        sys.stderr.buffer.flush()
                elif proc not in tailed:
                    log_tail(log, deadline)
                try:
                    probe_timeout = 1 if deadline is None else max(0, min(1, deadline - time.monotonic()))
                    support.wait_group_exit(proc.pid, timeout=probe_timeout)
                    payload = json.loads(request.with_suffix('.result').read_text())
                    expected = ((code == 0 and payload['outcome'] == 'COMPLETE')
                                or (deadline is not None and code in (130, 143)
                                    and payload['outcome'] == 'CANCELLED'))
                    if not expected or payload['exit_code'] != code or payload['cleanup_confirmed'] is not True:
                        raise ValueError('inconsistent completion or unconfirmed cleanup')
                    validated = read_counts(payload, ids)
                    for key, values in validated.items():
                        counts[key].update(values)
                except (OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
                    support.cleanup_errors.append(f'{module}: worker exit {code}, {error}')
                    continue
                if stats is not None:
                    tests, partial = worker_samples(payload, validated['started'], module)
                    stats[module] = (elapsed, tests, partial or code != 0)
            if active:
                if deadline is not None and time.monotonic() >= deadline:
                    raise RuntimeError('Module cleanup grace period expired')
                time.sleep(0.05)
    finally:
        if active and deadline is None:
            try:
                deadline = stop_workers(signal.SIGTERM)
            except OSError:
                deadline = time.monotonic()
        forced = []
        for proc, (module, _, _, log, launched) in active.items():
            try:
                proc.wait(timeout=max(0, deadline - time.monotonic()))
                if stats is not None and deadline - time.monotonic() > support.COMPLETION_MARGIN:
                    progress('END', module, clock() - launched, True)
                    if proc not in tailed:
                        log_tail(log, deadline)
            except subprocess.TimeoutExpired:
                proc.kill()
                forced.append(proc)
            support.cleanup_errors.append(f'{module}: worker PID {proc.pid}, cleanup unconfirmed')
        reap_deadline = time.monotonic() + 2
        for proc in forced:
            try:
                proc.wait(timeout=max(0, reap_deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                pass
        if support.cleanup_errors:
            print(f'Module logs and results retained in {directory}', file=sys.stderr)
        else:
            shutil.rmtree(directory)
    return counts


def completion(code, *, error=False):
    cancelled = support.cancellation()
    cleanup = not support.cleanup_errors
    if not cleanup or error:
        outcome, code = 'ERROR', 1
    elif cancelled:
        outcome, code = 'CANCELLED', 128 + cancelled
    else:
        outcome = 'FAILED' if code else 'PASSED'
    return {'outcome': outcome, 'exit_code': code, 'cleanup_confirmed': cleanup}


def positive_int(value):
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError('expected a positive integer')
    return number


def main():
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, support.request_cancel)
    if len(sys.argv) == 3 and sys.argv[1] == '_module':
        return module_worker(Path(sys.argv[2]))

    parser = argparse.ArgumentParser(prog='tests/run.sh', allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--quick', action='store_true', help='run portable tests')
    modes.add_argument('--native', action='store_true', help='run native installer and runtime tests')
    modes.add_argument('--mise-global', action='store_true', help='require isolated native mise acceptance')
    modes.add_argument('--ci', action='store_true', help='enforce mandatory coverage')
    parser.add_argument('--verbose', action='store_true')
    default_workers = 1
    if platform.system() == 'Darwin' and platform.machine() == 'arm64':
        default_workers = min(4, os.cpu_count() or 1)
    parser.add_argument('--parallel', type=positive_int, default=default_workers, metavar='N',
                        help=f'limit module workers to N (default: {default_workers})')
    args = parser.parse_args()

    marker = os.environ.get('DOTFILES_TEST_CANCEL')
    if marker:
        support.cancel_path = Path(marker)
    loader = unittest.TestLoader()
    code = 1
    error = False
    global_case = NATIVE_MISE_MAC if platform.system() == 'Darwin' else NATIVE_MISE_GLOBAL
    try:
        if args.mise_global:
            suite = loader.loadTestsFromNames([global_case])
        elif args.quick:
            suite = loader.loadTestsFromNames(QUICK_GROUPS + ('test_run_suite',))
        elif args.native:
            suite = loader.loadTestsFromNames(('test_platforms.NativeInstallers',) + RUNTIME_GROUPS)
        else:
            suite = loader.discover('.')
        if loader.errors:
            raise ValueError('\n'.join(loader.errors))
        groups = defaultdict(list)
        discovery_skips = []
        selected = set()
        for test in cases(suite):
            case = test.id()
            if case in selected:
                raise ValueError(f'Duplicate test ID: {case}')
            selected.add(case)
            if case.startswith(DISCOVERY_SKIP):
                discovery_skips.append(test)
            else:
                groups[type(test).__module__].append(case)
        system = platform.system()
        required, allowed = ci_groups(system) if args.ci else ((), ())
        required_tests = (global_case,) if args.mise_global else ()
        if args.ci:
            required_tests = MISE_REGRESSIONS + ((NATIVE_MISE_CLEAN,) if system == 'Darwin' else ())
        missing = set(required_tests) - selected
        if missing:
            raise ValueError('Required tests not discovered: ' + ', '.join(sorted(missing)))
        verbosity = 2 if args.verbose else 1
        slots = int(bool(selected)) if args.parallel == 1 else min(args.parallel, len(groups))
        print(f'Worker slots: {slots} (configured limit: {args.parallel})', file=sys.stderr, flush=True)
        detailed = args.ci or args.verbose
        start = clock()
        if args.parallel == 1:
            serial, _ = execute(suite, verbosity, detailed=detailed)
            counts = serial.counts()
            stats = serial.stats if detailed else None
        else:
            stats = {} if detailed else None
            counts = parallel(groups, args.parallel, verbosity, stats)
            if discovery_skips and not support.cancellation():
                discovered, _ = execute(unittest.TestSuite(discovery_skips), verbosity)
                for key, values in discovered.counts().items():
                    counts[key].update(values)
        with suppress(OSError, ValueError, AttributeError):
            report_times(stats, clock() - start, args.parallel != 1)
        code = verdict(counts, len(selected), required, allowed, sys.stderr, required_tests=required_tests)
    except (OSError, RuntimeError, ValueError) as failure:
        print(f'Runner error: {failure}', file=sys.stderr)
        error = True
    for message in support.cleanup_errors:
        print(f'Cleanup unconfirmed: {message}', file=sys.stderr)
    result = completion(code, error=error)
    if os.environ.get('DOTFILES_TEST_RESULT'):
        write_json(Path(os.environ['DOTFILES_TEST_RESULT']), result)
    return result['exit_code']


if __name__ == '__main__':
    sys.exit(main())
