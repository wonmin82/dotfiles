"""Run unittest with explicit coverage requirements and per-case outcomes."""

from pathlib import Path
import platform
import sys
import unittest


class CoverageResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.outcomes = {}

    def record(self, test, outcome):
        severity = {'passed': 0, 'skipped': 1, 'failed': 2, 'errors': 3}
        case = getattr(test, 'test_case', test)
        key = case.id()
        if severity[outcome] >= severity[self.outcomes.get(key, 'passed')]:
            self.outcomes[key] = outcome

    def addSuccess(self, test):
        super().addSuccess(test)
        self.record(test, 'passed')

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.record(test, 'skipped')

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.record(test, 'failed')

    def addError(self, test, err):
        super().addError(test, err)
        self.record(test, 'errors')

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err:
            self.record(test, 'failed' if issubclass(err[0], test.failureException) else 'errors')


def discovered_ids(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from discovered_ids(test)
        else:
            yield test.id()


def mandatory_coverage(expected, discovered, outcomes, allowed_skips):
    messages = []
    for case in sorted(expected - discovered):
        messages.append(f'Missing required test: {case}')
    for case in sorted((expected | discovered) - allowed_skips):
        if outcomes.get(case) != 'passed' and case in discovered:
            messages.append(f'Required test did not pass: {case} ({outcomes.get(case, "not run")})')
    return messages


def allowed_ci_skips(system):
    native = 'test_platforms.NativeInstallers.test_'
    startup = 'test_zsh_diagnostics.NativeStartupProbe.test_'
    not_applicable = {native + 'cygwin_permissions_and_links', native + 'synology_tools'}
    if system == 'Darwin':
        return not_applicable | {native + 'ubuntu_user', native + 'ubuntu_system_in_disposable_container'}
    if system == 'Linux':
        return not_applicable | {
            native + 'macos_system_bash',
            startup + 'observed_and_predicted_startup_and_blocked_write',
            startup + 'probe_timeout_falls_back_without_running_installation',
        }
    raise ValueError(f'Unsupported CI platform: {system}')


def run(suite, *, verbosity=1, expected=None, allowed_skips=None, stream=None):
    discovered = set(discovered_ids(suite))
    runner = unittest.TextTestRunner(verbosity=verbosity, resultclass=CoverageResult, stream=stream)
    result = runner.run(suite)
    counts = {state: list(result.outcomes.values()).count(state)
              for state in ('passed', 'failed', 'errors', 'skipped')}
    runner.stream.writeln(
        f'Discovered: {len(discovered)} | Ran: {result.testsRun} | Passed: {counts["passed"]} | '
        f'Failed: {counts["failed"]} | Errors: {counts["errors"]} | Skipped: {counts["skipped"]}'
    )
    messages = []
    if expected is not None:
        messages = mandatory_coverage(expected, discovered, result.outcomes, allowed_skips or set())
        for message in messages:
            runner.stream.writeln(message)
        mandatory = discovered - (allowed_skips or set())
        if not mandatory:
            messages.append('No mandatory tests discovered.')
        runner.stream.writeln(f'Mandatory CI coverage: {"FAILED" if messages or not mandatory else "passed"} '
                              f'({len(mandatory)} applicable tests)')
    if not counts['passed']:
        runner.stream.writeln('No tests passed.')
    return 0 if counts['passed'] and result.wasSuccessful() and not messages else 1


def main():
    mode = sys.argv[1]
    loader = unittest.defaultTestLoader
    if mode == 'quick':
        suite = loader.loadTestsFromNames([
            'test_cli', 'test_install_engine', 'test_backup', 'test_safety', 'test_app_configs',
            'test_run_suite',
        ])
    elif mode == 'native':
        suite = loader.loadTestsFromNames([
            'test_platforms.NativeInstallers', 'test_vim', 'test_zsh', 'test_tmux',
            'test_zsh_diagnostics.NativeStartupProbe',
        ])
    else:
        suite = loader.discover('.')
    options = {'verbosity': 2 if '-v' in sys.argv else 1}
    if mode == 'ci':
        allowed = allowed_ci_skips(platform.system())
        required = set(Path(__file__).with_name('required-tests.txt').read_text().splitlines())
        options.update(expected=required - allowed, allowed_skips=allowed)
    return run(suite, **options)


if __name__ == '__main__':
    sys.exit(main())
