"""Run unittest and require applicable test groups on CI."""

import platform
import sys
import unittest

QUICK_GROUPS = ('test_cli', 'test_install_engine', 'test_manifests', 'test_backup', 'test_safety', 'test_app_configs')
RUNTIME_GROUPS = ('test_vim', 'test_zsh', 'test_tmux')
NATIVE = 'test_platforms.NativeInstallers.test_'


def case_id(test):
    return getattr(test, 'test_case', test).id()


class SuiteResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.started = set()

    def startTest(self, test):
        self.started.add(test.id())
        super().startTest(test)


def run(suite, *, verbosity=1, required_groups=(), allowed_skips=(), stream=None):
    discovered = suite.countTestCases()
    runner = unittest.TextTestRunner(verbosity=verbosity, resultclass=SuiteResult, stream=stream)
    result = runner.run(suite)

    # unittest reports multiple failing subtests separately. Count each parent once.
    errors = {case_id(test) for test, _ in result.errors}
    failures = {case_id(test) for test, _ in result.failures} - errors
    skips = {case_id(test) for test, _ in result.skipped}
    passed = result.started - errors - failures - skips
    runner.stream.writeln(
        f'Discovered: {discovered} | Ran: {result.testsRun} | Passed: {len(passed)} | '
        f'Failed: {len(failures)} | Errors: {len(errors)} | Skipped: {len(skips - errors - failures)}'
    )
    problems = []
    if required_groups:
        for group in required_groups:
            if not any(case == group or case.startswith(group + '.') for case in passed):
                problems.append(f'Missing passing required test group: {group}')
        for case in sorted(skips - set(allowed_skips)):
            problems.append(f'Required test skipped: {case}')
        for problem in problems:
            runner.stream.writeln(problem)
        runner.stream.writeln('Mandatory CI coverage: ' +
                              ('failed' if problems or not result.wasSuccessful() else 'passed'))
    if not passed:
        runner.stream.writeln('No tests passed.')
    return 0 if passed and result.wasSuccessful() and not problems else 1


def ci_groups(system):
    required = QUICK_GROUPS + RUNTIME_GROUPS + ('test_platforms.PlatformEntryPoints', 'test_run_suite')
    mac = {NATIVE + 'macos_system_bash'}
    ubuntu = {NATIVE + 'ubuntu_user', NATIVE + 'ubuntu_system_in_disposable_container'}
    optional = {NATIVE + 'cygwin_permissions_and_links', NATIVE + 'synology_tools'}
    if system == 'Darwin':
        return required + tuple(sorted(mac)), optional | ubuntu
    if system == 'Linux':
        return required + tuple(sorted(ubuntu)), optional | mac
    raise ValueError(f'Unsupported CI platform: {system}')


def main():
    mode = sys.argv[1]
    loader = unittest.defaultTestLoader
    if mode == 'quick':
        suite = loader.loadTestsFromNames(QUICK_GROUPS + ('test_run_suite',))
    elif mode == 'native':
        suite = loader.loadTestsFromNames(('test_platforms.NativeInstallers',) + RUNTIME_GROUPS)
    else:
        suite = loader.discover('.')
    required, allowed = ci_groups(platform.system()) if mode == 'ci' else ((), ())
    return run(suite, verbosity=2 if '-v' in sys.argv else 1,
               required_groups=required, allowed_skips=allowed)


if __name__ == '__main__':
    sys.exit(main())
