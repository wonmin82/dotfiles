"""Select suites and report standard unittest results with explicit counts."""

import sys
import unittest


def main():
    mode = sys.argv[1]
    loader = unittest.defaultTestLoader
    if mode == 'quick':
        suite = loader.loadTestsFromNames([
            'test_cli', 'test_install_engine', 'test_backup', 'test_safety', 'test_app_configs',
        ])
    elif mode == 'native':
        suite = loader.loadTestsFromNames([
            'test_platforms.NativeInstallers', 'test_vim', 'test_zsh', 'test_tmux',
        ])
    else:
        suite = loader.discover('.')
    runner = unittest.TextTestRunner(verbosity=2 if '-v' in sys.argv else 1)
    result = runner.run(suite)
    failed, errors, skipped = len(result.failures), len(result.errors), len(result.skipped)
    passed = result.testsRun - failed - errors - skipped
    print(f'Passed: {passed} | Failed: {failed} | Errors: {errors} | Skipped: {skipped}')
    if not passed:
        print('No tests passed.', file=sys.stderr)
    return 0 if passed and result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
