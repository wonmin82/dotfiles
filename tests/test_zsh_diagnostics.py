import platform
import time

from support import IsolatedTest, snapshot_tree


class DiagnosticFallback(IsolatedTest):
    def test_unavailable_or_invalid_probe_uses_explicit_prediction(self):
        self.simulate_platform('Darwin')
        checkout = self.copy_checkout()
        helper = checkout / 'lib/install-probe.sh'
        for mock in ('return 124', """printf 'unrecognized output\\n'"""):
            helper.write_text(f'bounded_probe() {{ {mock}; }}\n')
            before = snapshot_tree(self.home)
            result = self.run_installer('zsh', '--dry-run')
            self.assertIn('could not be safely verified', result.stderr)
            self.assertNotIn('Observed ZDOTDIR', result.stdout)
            self.assertIn('Predicted ZDOTDIR after installation:', result.stdout)
            self.assertEqual(before, snapshot_tree(self.home))


class NativeStartupProbe(IsolatedTest):
    def setUp(self):
        super().setUp()
        if platform.system() != 'Darwin':
            self.skipTest('native macOS sandbox test')

    def test_observed_and_predicted_startup_and_blocked_write(self):
        self.run_installer('zsh')
        self.assertIn(f'Observed ZDOTDIR (installed): {self.home}/.zsh',
                      self.run_installer('zsh').stdout)
        hook = self.home / '.zshenv.path'
        hook.write_text('''
ZDOTDIR="$HOME/custom"
unsetopt RCS
print -r sealed > "$HOME/probe-should-not-write"
''')
        before = snapshot_tree(self.home)
        preview = self.run_installer('zsh', '--dry-run', '--force')
        self.assertIn(f'Observed ZDOTDIR (current): {self.home}/custom (RCS off)', preview.stdout)
        self.assertIn('disabled RCS', preview.stderr)
        self.assertIn('Predicted ZDOTDIR after installation:', preview.stdout)
        self.assertEqual(before, snapshot_tree(self.home))

        self.work.joinpath('.zshenv').write_text('ZDOTDIR="$HOME/overridden"\n')
        self.env['ZDOTDIR'] = str(self.work)
        self.assertIn(f'Observed ZDOTDIR (current): {self.home}/overridden',
                      self.run_installer('zsh', '--dry-run').stdout)

    def test_probe_timeout_falls_back_without_running_installation(self):
        (self.home / '.zshenv').write_text('while true; do :; done\n')
        before = snapshot_tree(self.home)
        started = time.monotonic()
        result = self.run_installer('zsh', '--dry-run')
        self.assertLess(time.monotonic() - started, 10)
        self.assertIn('could not be safely verified', result.stderr)
        self.assertNotIn('Observed ZDOTDIR', result.stdout)
        self.assertEqual(before, snapshot_tree(self.home))
