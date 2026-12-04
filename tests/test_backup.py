import os

from support import IsolatedTest, snapshot_tree


class Backups(IsolatedTest):
    def test_mac_unifies_backup_and_writes_restorable_manifest(self):
        if os.geteuid() == 0:
            self.skipTest('the macOS installer requires a regular user')
        self.simulate_platform('Darwin')
        outside = self.work / "별도 config + '(file)"
        self.env['BAT_CONFIG_PATH'] = str(outside)
        self.run_installer('mac')
        self.assertEqual(self.backup_runs(), [])

        names = ('.gitconfig', '.vimrc', '.zsh/.zshrc', '.config/atuin/config.toml')
        for relative in names:
            (self.home / relative).write_text(relative)
        outside.write_text('old bat')
        outside.chmod(0o640)
        stamp = 1600000000
        os.utime(outside, (stamp, stamp))

        before = snapshot_tree(self.root)
        preview = self.run_installer('mac', '-f', '-n')
        self.assertIn('Planned backups: 5', preview.stdout)
        warning = ('[WARN] Replacing the Atuin configuration may change its '
                   'database location, credential paths, and sync policy.')
        self.assertIn(warning, preview.stderr.splitlines())
        self.assertEqual(before, snapshot_tree(self.root))
        result = self.run_installer('mac', '-f')
        self.assertIn(warning, result.stderr.splitlines())
        self.assertEqual(result.stdout.count('==> Installation summary'), 1)
        run, = self.backup_runs()
        self.assertEqual(run.stat().st_mode & 0o777, 0o700)
        for relative in names:
            self.assertEqual((run / 'home' / relative).read_text(), relative)
        saved, = run.glob('external/*/*')
        self.assertEqual(saved.read_text(), 'old bat')
        self.assertEqual(saved.stat().st_mtime, stamp)
        self.assertEqual(saved.stat().st_mode & 0o777, 0o640)
        manifest = (run / 'manifest.txt').read_text()
        self.assertIn('external/', manifest)
        self.assertIn("file\t", manifest)
        self.assertIn("config", manifest)
        _, original_q, backup_q = manifest.splitlines()[-1].split('\t')
        decoded = self.run_command(
            ['/bin/bash', '-c', f"printf '%s\\n' {original_q} {backup_q}"]
        ).stdout.splitlines()
        self.assertEqual(decoded, [str(outside), str(saved)])
        self.assert_file_matches(outside, 'common/.config/bat/config', mode=0o640)

        previous = snapshot_tree(run)
        (self.home / '.gitconfig').write_text('another edit')
        self.run_installer('mac', '-f')
        self.assertEqual(len(self.backup_runs()), 2)
        self.assertEqual(previous, snapshot_tree(run))

    def test_failed_backup_does_not_replace_any_existing_file(self):
        self.run_installer('vim')
        target = self.home / '.vimrc'
        runtime = self.home / '.vim/dotvim/config/appearance.vim'
        target.write_text('before loader')
        runtime.write_text('before runtime')
        self.mock_command('cp', """
if [[ $1 == -pP && $2 == -- && $3 == */.vimrc ]]; then exit 7; fi
exec /bin/cp "$@"
""")
        result = self.run_installer('vim', '-f', code=1)
        self.assertIn('Cannot back up', result.stderr)
        self.assertEqual(runtime.read_text(), 'before runtime')
        self.assertEqual(target.read_text(), 'before loader')
        self.assertFalse(self.lock().exists())
        self.assertNotIn('[OK]', result.stdout)

    def test_invalid_backup_directory_is_rejected_before_changes(self):
        target = self.home / '.vimrc'
        target.write_text('keep')
        (self.home / '.dotfiles-backup').symlink_to(self.work)
        before = snapshot_tree(self.root)
        for args in (('--force',), ('--force', '--dry-run')):
            self.assertIn('Backup directory', self.run_installer('vim', *args, code=1).stderr)
        self.assertEqual(before, snapshot_tree(self.root))
