import os

from support import snapshot_tree
from test_zsh import ZshFixture


COMMANDS = ('show-completion-status', 'verify-completions', 'refresh-completions')


class Completion(ZshFixture):
    def setUp(self):
        super().setUp()
        self.isolate_startup(loader=False)
        self.add_command('zsh')
        (self.bin / 'git').unlink()
        self.data = self.plugin_root.parent
        self.data.mkdir()
        self.cache_lock = self.plugin_root / 'maintenance.lock'
        self.dump = self.data / '.zcompdump-dotfiles.1.2'
        self.runtime = self.shell_dir / 'runtime'

    def shell(self, script, *args, before='', code=0):
        return self.startup_shell('''
fixture_path=$PATH
source "$HOME/.zshenv"
path=("$fixture_path")
''' + before + '''
source "$ZDOTDIR/.zshrc"
''' + script, *args, flags='-dfic', code=code)

    def test_read_only_and_live_state(self):
        (self.runtime / 'plugins/state.zsh').unlink()
        (self.runtime / 'plugins/maintenance.zsh').write_text('if then')
        self.dump.touch()
        orphan = self.data / '.zcompdump-dotfiles.4.5.zwc'
        orphan.touch()
        for name in ('rm', 'mkdir', 'rmdir', 'touch', 'mv'):
            self.mock_command(name, 'echo "$0" >> "$HOME/writes"; exit 98')
        before = snapshot_tree(self.data)
        result = self.shell("""
fpath+=('/unused')
print "expected: $#fpath"
show-completion-status && verify-completions && refresh-completions --dry-run
""", before='compinit() { compdef() { :; }; }')
        self.assertIn('Initialization: ready', result.stdout)
        self.assertIn('Cache: managed', result.stdout)
        self.assertIn('Dump present: no', result.stdout)
        self.assertIn('Managed dumps: 1, .zwc: 1', result.stdout)
        self.assertIn('fpath entries: ' + result.stdout.splitlines()[0].split()[-1], result.stdout)
        self.assertIn('orphaned', result.stderr)
        self.assertFalse((self.home / 'writes').exists())
        self.assertEqual(snapshot_tree(self.data), before)
        self.cache_lock.mkdir(parents=True)
        result = self.shell('show-completion-status || exit 9; verify-completions', code=1)
        self.assertIn('Lock present: yes', result.stdout)
        self.assertIn('Cache: uncached', result.stdout)
        self.cache_lock.rmdir()
        result = self.shell('show-completion-status || exit 9; verify-completions',
                            before='compinit() { return 42; }', code=1)
        self.assertIn('Initialization: failed', result.stdout)

    def test_arguments_before_module_checks(self):
        (self.runtime / 'maintenance/lock.zsh').unlink()
        for name in COMMANDS:
            result = self.shell("""
"$1" --help || exit 20
for arg in '' -- --all --force --verbose --json; do
    "$1" "$arg"
    [[ $? == 2 ]] || exit 21
done
"$1" --help --help
[[ $? == 2 ]] || exit 22
"$1" --dry-run --help
[[ $? == 2 ]] || exit 23
if [[ $1 == refresh-completions ]]; then
    "$1" --dry-run --dry-run
else
    "$1" --dry-run
fi
[[ $? == 2 ]] || exit 24
"$1"
""", name, code=1)
            self.assertEqual(result.stdout.count('Usage:'), 1)
            self.assertEqual(result.stderr.count('Usage:'), 9)
            self.assertEqual(result.stderr.count('dotfiles installer'), 1)

    def test_independent_registration(self):
        for name in COMMANDS:
            for setup in ('functions[$1]="return 88"', 'alias "$1=:"', 'alias -g "$1=)"',
                          'zmodload -ab zsh/example "$1"', 'external'):
                with self.subTest(name=name, setup=setup):
                    if setup == 'external':
                        self.mock_command(name, 'exit 99')
                    self.shell("""
before=$functions[$1]
source "$ZDOTDIR/runtime/completion/commands.zsh"
[[ $before == "$functions[$1]" ]] || exit 31
if [[ $2 == function ]]; then
    "$1"
    [[ $? == 88 ]] || exit 32
else
    (( ! $+functions[$1] )) || exit 33
fi
shift 2
for other; do (( $+functions[$other] )) || exit 34; done
""", name, 'function' if setup.startswith('functions') else 'other',
                               *(other for other in COMMANDS if other != name),
                               before='' if setup == 'external' else setup)
            (self.bin / name).unlink()

    def test_module_damage_and_stat_resolution(self):
        for relative in ('completion/cache.zsh', 'completion/commands.zsh',
                         'completion/maintenance.zsh', 'maintenance/lock.zsh'):
            module = self.runtime / relative
            original = module.read_bytes()
            for damage in (None, 'if then'):
                with self.subTest(module=relative, damage=damage):
                    if damage:
                        module.write_text(damage)
                    else:
                        module.unlink()
                    result = self.shell("""
[[ -o sharehistory && -o zle && $+functions[compdef] == 1 ]] || exit 42
[[ $(whence stat) == "$prior" ]] || exit 43
if [[ $1 == completion/commands.zsh ]]; then
    (( ! $+functions[verify-completions] ))
else
    [[ $1 != completion/cache.zsh || $_dotfiles_completion_mode == uncached ]] || exit 44
    verify-completions
    [[ $? == 1 ]]
fi
""", relative, before='prior=$(whence stat)')
                    self.assertIn('dotfiles installer', result.stderr)
                    module.write_bytes(original)
        self.shell('[[ $_dotfiles_completion_mode == uncached ]]',
                   before='zmodload() { [[ $2 != zsh/stat ]] && builtin zmodload "$@"; }')

    def test_rebuild_only_in_next_shell(self):
        directory = self.work / 'functions'
        directory.mkdir()
        mapping = directory / '_example72'
        setup = 'fpath=("$1" $fpath)'
        mapping.write_text('#compdef old72\n')
        # A second compinit may rebuild for host-specific audit reasons.
        # Change the declaration while the original shell and dump are live.
        self.shell("""
[[ $_comps[old72] == _example72 && -s $_dotfiles_completion_dump ]] || exit 10
dump=$(<"$_dotfiles_completion_dump")
[[ $dump == *old72* && $dump != *new72* ]] || exit 13
print -r -- '#compdef new72' >| "$1/_example72" || exit 14
compdef _files local72
before=$(typeset -p fpath _comps widgets)
verify-completions && refresh-completions --dry-run || exit 11
[[ $(<"$_dotfiles_completion_dump") == "$dump" && $_comps[old72] == _example72 ]] || exit 15
refresh-completions || exit 16
[[ $(typeset -p fpath _comps widgets) == "$before" ]] || exit 12
refresh-completions
""", directory, before=setup)
        self.assertFalse(self.completion_dumps())
        self.shell('[[ $_comps[new72] == _example72 && -z $_comps[old72] ]]', directory, before=setup)
        self.assertTrue(self.completion_dumps())

    def refresh(self, script='refresh-completions', code=0):
        return self.shell(script, before='compinit() { compdef() { :; }; }', code=code)

    def test_selection_and_revalidation(self):
        self.refresh()
        self.assertFalse(self.plugin_root.exists())
        keep = ['.zcompdump', '.zcompdump-dotfiles.1.2.tmp', '.zcompdump-dotfiles.1.2.zwc.old',
                '.zcompdump-dotfiles.1.2\n', '.zcompdump-dotfiles.-1.2', 'other']
        for name in keep:
            (self.data / name).touch()
        nested = self.data / 'nested'
        nested.mkdir()
        (nested / self.dump.name).touch()
        expected = snapshot_tree(self.data)
        for name in ('1.2', '1.2.zwc', '3.4.zwc', '00.01'):
            (self.data / ('.zcompdump-dotfiles.' + name)).touch()
        before = snapshot_tree(self.data)
        preview = self.refresh('refresh-completions --dry-run')
        self.assertIn('Planned: 4. No changes made.', preview.stdout)
        self.assertEqual(preview.stdout.count('Would remove:'), 4)
        self.assertEqual(snapshot_tree(self.data), before)
        self.dump.chmod(0o666)
        self.refresh(code=1)
        self.dump.chmod(0o644)
        self.assertIn('Removed: 4, failed: 0', self.refresh().stdout)
        self.plugin_root.rmdir()
        self.assertEqual(snapshot_tree(self.data), expected)

    def test_unsafe_sets_and_permissions(self):
        self.dump.touch()
        bad = self.data / '.zcompdump-dotfiles.2.3.zwc'
        for create in (bad.mkdir, lambda: bad.symlink_to(self.dump), lambda: bad.symlink_to('missing'),
                       lambda: os.link(self.dump, bad), lambda: os.mkfifo(bad)):
            create()
            self.refresh('''
verify-completions
[[ $? == 1 ]] || exit 10
refresh-completions --dry-run
[[ $? == 1 ]] || exit 11
refresh-completions
''', code=1)
            self.assertTrue(self.dump.exists())
            bad.rmdir() if bad.is_dir() else bad.unlink()
        for mode in (0o777, 0o600, 0o555):
            self.data.chmod(mode)
            try:
                if mode == 0o555:
                    self.assertIn('cannot save', self.refresh('verify-completions').stderr)
                self.refresh('refresh-completions --dry-run', 1)
                self.refresh(code=1)
            finally:
                self.data.chmod(0o755)
        self.assertTrue(self.dump.exists())

    def test_data_paths(self):
        self.dump.touch()
        linked = self.work / 'linked'
        linked.symlink_to(self.data)
        for value in ('', 'relative', '/', '//', '/./', '/tmp/..', str(linked) + '/.'):
            self.shell('ZSHDATADIR=$1; _dotfiles_completion_data=$1; refresh-completions',
                       value, code=1)
        other = self.work / '새 경로'
        other.mkdir()
        (other / self.dump.name).touch()
        result = self.shell("""
ZSHDATADIR=$1
shift
for name; do
    "$name"
    [[ $? == 1 ]] || exit 11
done
refresh-completions --dry-run
""", other, *COMMANDS, 'install-plugins', 'update-plugins', code=1)
        self.assertIn(str(other), result.stdout)
        self.assertIn(str(self.data), result.stdout)
        self.assertTrue((other / self.dump.name).exists())
        self.assertTrue(self.dump.exists())
        self.env['ZSHDATADIR'] = str(other)
        self.refresh()
        self.assertFalse((other / self.dump.name).exists())

    def test_lock_changes_and_partial_deletion(self):
        self.dump.touch()
        self.cache_lock.mkdir(parents=True)
        self.refresh('refresh-completions --dry-run', 1)
        self.refresh(code=1)
        self.cache_lock.rmdir()
        self.mock_command('rm', '''
if [[ $2 == *.2.3 ]]; then exit 37; fi
/bin/rm "$@"
''')
        for name in ('2.3', '3.4'):
            (self.data / ('.zcompdump-dotfiles.' + name)).touch()
        result = self.refresh(code=1)
        self.assertIn('Removed: 1, failed: 1, unprocessed: 1', result.stderr)
        self.assertFalse(self.cache_lock.exists())
        self.mock_command('rm', '''
lock="$HOME/.zsh_data/antidote/maintenance.lock"
mv "$lock" "$lock.old"
mkdir "$lock"
exit 1
''')
        result = self.refresh(code=1)
        self.assertIn('Cannot release lock', result.stderr)
        self.assertTrue(self.cache_lock.is_dir())

    def test_recheck_after_acquisition_and_missing_data(self):
        self.dump.touch()
        self.mock_command('mkdir', '''
/bin/mkdir "$@"
if [[ $2 == */maintenance.lock ]]; then
    ln -s missing "$HOME/.zsh_data/.zcompdump-dotfiles.3.4"
fi
''')
        self.refresh(code=1)
        self.assertTrue(self.dump.exists())
        self.assertFalse(self.cache_lock.exists())
        self.assertTrue((self.data / '.zcompdump-dotfiles.3.4').is_symlink())
        self.refresh('''
command mv "$ZSHDATADIR" "$HOME/aside" || exit 10
refresh-completions --dry-run && refresh-completions && [[ ! -e $ZSHDATADIR ]]
''')

    def test_startup_only_checks_active_pair(self):
        other = self.data / '.zcompdump-dotfiles.7.8'
        other.symlink_to('missing')
        self.mock_command('cksum', 'echo 1 2')
        self.refresh('[[ $_dotfiles_completion_mode == managed ]]')
        self.dump.touch()
        self.dump.chmod(0o666)
        self.refresh('[[ $_dotfiles_completion_mode == uncached ]]')
        self.dump.chmod(0o600)
        os.link(self.dump, self.data / 'hardlink')
        self.refresh('[[ $_dotfiles_completion_mode == uncached ]]')

    def test_interrupt_and_cleanup(self):
        self.dump.touch()
        self.mock_command('rm', 'kill -"$TEST_SIGNAL" "$PPID"; exit 1')
        for signal, rc in (('HUP', 129), ('INT', 130), ('TERM', 143)):
            self.env['TEST_SIGNAL'] = signal
            self.refresh(code=rc)
            self.assertFalse(self.cache_lock.exists())
        self.mock_command('rm', 'touch "$HOME/.zsh_data/antidote/maintenance.lock/user"; /bin/rm "$@"')
        result = self.refresh(code=1)
        self.assertTrue((self.cache_lock / 'user').exists())
        self.assertNotIn('Open a new', result.stdout)

    def test_signal_after_lock_creation(self):
        self.dump.write_text('keep')
        self.interrupt_lock_creation()
        self.mock_command('rm', 'echo unexpected >> "$HOME/deletions"; exit 98')
        for signal, rc in (('HUP', 129), ('INT', 130), ('TERM', 143)):
            with self.subTest(signal=signal):
                self.env['TEST_SIGNAL'] = signal
                self.refresh(code=rc)
                self.assertFalse((self.home / 'deletions').exists())
                self.assertEqual(self.dump.read_text(), 'keep')
                try:
                    self.assertFalse(self.cache_lock.exists())
                    self.refresh('refresh-completions --dry-run')
                finally:
                    if self.cache_lock.is_dir():
                        self.cache_lock.rmdir()

    def test_unconfirmed_lock_is_preserved(self):
        self.dump.touch()
        self.plugin_root.mkdir()
        self.mock_command('rmdir', 'echo unexpected >> "$HOME/releases"; exit 98')
        for failure in ('race', 'metadata'):
            with self.subTest(failure=failure):
                self.env['TEST_FAILURE'] = failure
                self.mock_command('mkdir', """
/bin/mkdir "$@"
echo keep > "$2/user"
if [[ $TEST_FAILURE == metadata ]]; then chmod 777 "$2"; fi
kill -TERM "$PPID"
[[ $TEST_FAILURE != race ]] || exit 37
""")
                result = self.refresh(code=143)
                self.assertEqual((self.cache_lock / 'user').read_text(), 'keep\n')
                self.assertTrue(self.dump.exists())
                self.refresh(code=1)
                self.assertTrue((self.cache_lock / 'user').exists())
                (self.cache_lock / 'user').unlink()
                self.cache_lock.rmdir()
                self.assertFalse((self.home / 'releases').exists())
                self.assertIn('Cannot confirm lock acquisition', result.stderr)
