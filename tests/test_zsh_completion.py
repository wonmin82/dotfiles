import os

from support import snapshot_tree
from test_zsh import ZshFixture


COMMANDS = ('show-completion-status', 'verify-completions')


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
show-completion-status && verify-completions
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
"$1"
""", name, code=1)
            self.assertEqual(result.stdout.count('Usage:'), 1)
            self.assertEqual(result.stderr.count('Usage:'), 7)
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
