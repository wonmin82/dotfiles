import os
import pty
import select
import subprocess

from support import IsolatedTest, snapshot_tree

INSTALLERS = ('mac', 'ubuntu', 'cygwin', 'synology', 'vim', 'zsh')
OPTIONS = ('--help', '--force', '--dry-run', '--verbose', '--quiet', '--no-color',
           '--backup', '--skip-existing')


class InstallerCLI(IsolatedTest):
    def test_help_and_invalid_options_are_side_effect_free(self):
        self.simulate_platform('Unknown')
        self.env['HOME'] = 'invalid'
        before = snapshot_tree(self.root)
        for name in INSTALLERS:
            with self.subTest(name=name):
                for flag in ('-h', '--help'):
                    result = self.run_installer(name, flag)
                    self.assertEqual(result.stderr, '')
                    for option in OPTIONS:
                        self.assertIn(option, result.stdout)
                for flags in (('--unknown',), ('--apply-atuin-config',),
                              ('--help', '--unknown'), ('-v', '-q'),
                              ('--skip-existing', '-f'), ('--backup', '--skip-existing')):
                    result = self.run_installer(name, *flags, code=2)
                    self.assertEqual(result.stdout, '')
                    self.assertIn('[ERROR]', result.stderr)
        self.assertEqual(before, snapshot_tree(self.root))

    def test_scope_specific_options(self):
        for name in INSTALLERS:
            text = self.run_installer(name, '--help').stdout
            self.assertEqual('--system' in text, name == 'ubuntu')
            self.assertEqual('--change-shell' in text, name == 'zsh')
            if name != 'ubuntu':
                self.run_installer(name, '--system', code=2)
            if name != 'zsh':
                self.run_installer(name, '--change-shell', code=2)
        self.simulate_platform('Linux')
        self.run_installer('zsh', '--macos', '--dry-run', code=1)

    def test_aliases_option_order_and_non_terminal_output(self):
        self.copy_checkout()
        (self.home / '.vimrc').write_text('preserve')
        before = snapshot_tree(self.home)
        first = self.run_installer('vim', '-f', '-n', '-v')
        second = self.run_installer('vim', '--verbose', '--dry-run', '--backup', '--no-color')
        self.assertEqual(first.stdout, second.stdout)
        self.assertIn('[DRY-RUN] [OVERWRITE]', first.stdout)
        self.assertIn(str(self.home), first.stdout)
        self.assertNotIn('\x1b[', first.stdout + first.stderr)
        self.assertIn('[SKIP]', self.run_installer('vim', '-n', '--skip-existing').stdout)
        self.assertEqual('', self.run_installer('vim', '--dry-run', '-q').stdout)
        self.assertEqual(before, snapshot_tree(self.home))

    def test_ansi_color_only_on_terminal_and_respects_both_controls(self):
        self.simulate_platform('Linux', distro='synology')
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)

        def terminal_output(*args):
            proc = subprocess.run(self.installer_command('synology', *args), env=self.env,
                                  stdout=slave, stderr=subprocess.PIPE, timeout=10)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            if select.select([master], [], [], 2)[0]:
                return os.read(master, 32768)
            self.fail('No terminal output')

        self.assertIn(b'\x1b[', terminal_output('-n'))
        self.assertNotIn(b'\x1b[', terminal_output('-n', '--no-color'))
        self.env['NO_COLOR'] = ''
        self.assertNotIn(b'\x1b[', terminal_output('-n'))
