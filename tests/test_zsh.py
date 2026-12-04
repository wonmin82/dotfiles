import shlex

from support import IsolatedTest, ROOT, snapshot_tree


class ZshRegression(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.zsh = self.require_command('zsh')
        # Zsh's system compinit interprets some multibyte stack paths as patterns.
        # The installer contract exercises multibyte paths independently.
        self.home = self.root / 'zsh home'
        self.home.mkdir()
        self.env['HOME'] = str(self.home)
        self.simulate_platform('Darwin')
        self.run_installer('zsh')
        self.shell_dir = self.home / '.zsh'

    def isolate_startup(self):
        antigen = self.home / '.zsh_data/antigen'
        antigen.mkdir(parents=True)
        (antigen / 'antigen.zsh').write_text('''
antigen() {
    print -r -- "$*" >> "$HOME/antigen-calls"
    if [[ $1 == apply ]]; then
        autoload -Uz compinit
        compinit -D -i
    fi
}
''')
        (self.home / '.zsh_data/LS_COLORS/.git').mkdir(parents=True)
        self.env['DISPLAY'] = ':fixture/ubuntu-linux-gnu'
        # Keep the installed startup path but pin probes to disposable commands.
        brew = self.shell_dir / 'homebrew.zsh'
        brew.write_text(brew.read_text()
                        .replace('/opt/homebrew', str(self.work / 'arm'))
                        .replace('/usr/local', str(self.work / 'intel'))
                        .replace('/usr/bin/uname -m', 'uname -m'))

    def test_zdotdir_guidance_never_runs_startup_hooks(self):
        for startup in (self.home / '.zshenv.path', self.work / '.zshenv'):
            startup.write_text('print executed > "$HOME/ran-startup"\n')
        self.env['ZDOTDIR'] = str(self.work)
        before = snapshot_tree(self.root)
        preview = self.run_installer('zsh', '--dry-run')
        self.assertIn('ZDOTDIR is set', preview.stderr)
        self.assertEqual(before, snapshot_tree(self.root))
        self.run_installer('zsh')
        self.assertEqual(before, snapshot_tree(self.root))
        result = self.run_command([self.zsh, '-dc', 'print -r -- "$ZDOTDIR"'])
        self.assertEqual(result.stdout.strip(), str(self.work))
        self.assertTrue((self.home / 'ran-startup').is_file())
        (self.home / 'ran-startup').unlink()
        del self.env['ZDOTDIR']
        result = self.run_command([self.zsh, '-dc', 'print -r -- "$ZDOTDIR"'])
        self.assertEqual(result.stdout.strip(), str(self.shell_dir))

    def test_login_and_interactive_startup_load_plugins_keys_and_iterm(self):
        self.isolate_startup()
        maps = self.shell_dir / '.zkbd'
        self.assertFalse(maps.exists())
        maps.mkdir()
        for term in ('xterm-256color', 'screen-256color', 'tmux-256color'):
            with self.subTest(term=term):
                self.env['TERM'] = term
                user_map = maps / f'{term}-ubuntu-linux-gnu'
                user_map.write_text("typeset -gA key; key[Home]='user-sequence'\n")
                for flags in ('-dic', '-dlic'):
                    result = self.run_command([self.zsh, flags, '''
(( $+functions[itp] )) || exit 10
[[ ${key[Home]} == user-sequence ]] || exit 11
print -r -- "$ZDOTDIR"
print -r -- "$ZSH_TMUX_CONFIG"
'''])
                    self.assertIn(str(self.shell_dir), result.stdout)
                    self.assertIn(str(self.home / '.tmux.conf'), result.stdout)
        calls = (self.home / 'antigen-calls').read_text().splitlines()
        self.assertIn('bundle git', calls)
        self.assertEqual(calls.count('apply'), 6)

    def test_missing_keymap_uses_macos_terminfo(self):
        self.isolate_startup()
        self.assertFalse((self.shell_dir / '.zkbd').exists())
        self.run_command([self.zsh, '-dic', """
[[ -n ${terminfo[khome]} && ${key[Home]} == "${terminfo[khome]}" ]]
"""])

    def test_homebrew_architecture_preference_fallback_and_path_uniqueness(self):
        fixture = self.fixtures / 'homebrew.zsh'
        arm = self.work / 'arm'
        intel = self.work / 'intel'
        original = (ROOT / 'zsh/homebrew.zsh').read_text()
        fixture.write_text(original.replace('/opt/homebrew', str(arm))
                           .replace('/usr/local', str(intel))
                           .replace('/usr/bin/uname -m', 'uname -m'))
        for prefix in (arm, intel):
            (prefix / 'bin').mkdir(parents=True)
            brew = prefix / 'bin/brew'
            brew.write_text(f'''#!/bin/bash
[[ "$*" == "shellenv zsh" ]] || exit 1
printf '%s\\n' 'export HOMEBREW_PREFIX={prefix}'
''')
            brew.chmod(0o755)
        real_uname = self.bin / 'uname'
        self.env['TEST_BREW_SOURCE'] = str(fixture)
        command = '''
OSTYPE=darwin26.0
source "$TEST_BREW_SOURCE"
source "$TEST_BREW_SOURCE"
print -r -- "$HOMEBREW_PREFIX"
print -r -l -- $path
'''
        for arch, preferred in (('arm64', arm), ('x86_64', intel), ('arm64', intel)):
            self.mock_command(real_uname.name, f"printf '%s\\n' {shlex.quote(arch)}")
            run = self.run_command([self.zsh, '-fic', command])
            lines = run.stdout.splitlines()
            self.assertEqual(lines[:2], [str(preferred), str(preferred / 'bin')])
            self.assertEqual(len(lines[1:]), len(set(lines[1:])))
            if arch == 'x86_64':
                (arm / 'bin/brew').unlink()

    def test_mise_uv_and_optional_cli_integrations_with_offline_fixtures(self):
        self.isolate_startup()
        self.mock_command('mise', '''
[[ "$*" == 'activate zsh' && $MISE_ACTIVATE_SHIMS == false ]]
printf '%s\\n' '_mise_hook() { :; }'
''')
        for cmd in ('uv', 'uvx'):
            self.mock_command(cmd, f'''
[[ $MISE_OFFLINE == true && $MISE_AUTO_INSTALL == false ]]
printf '%s\\n' 'compdef _files {cmd}'
''')
        self.mock_command('atuin', '''
[[ $MISE_OFFLINE == true && $ATUIN_NOBIND == true && "$*" == 'init zsh' ]]
printf '%s\\n' 'fixture_search() { :; }' 'zle -N atuin-search fixture_search'
''')
        self.mock_command('fzf', '''
[[ "$*" == --zsh ]]
printf '%s\\n' 'fzf_fixture() { :; }'
for key in completion file-widget cd-widget history-widget; do
    printf 'zle -N fzf-%s fzf_fixture\\n' "$key"
done
''')
        self.mock_command('zoxide', '''
[[ "$*" == 'init zsh' ]]
printf '%s\\n' 'z() { :; }' 'zi() { :; }'
''')
        for cmd in ('eza', 'bat'):
            self.mock_command(cmd, ':')
        self.run_command([self.zsh, '-dic', '''
(( $+functions[_mise_hook] && $+functions[z] && $+functions[zi] )) || exit 11
__dotfiles_uv_completions
[[ ${_comps[uv]} == _files && ${_comps[uvx]} == _files ]] || exit 12
[[ $widgets[fzf-history-widget] == user:fzf_fixture ]] || exit 13
[[ $(bindkey -M emacs '^R') == *atuin-search ]] || exit 14
[[ $aliases[ell] == eza* && $aliases[bcat] == bat* ]] || exit 15
'''])
        for cmd in ('atuin', 'eza', 'bat', 'zoxide'):
            (self.bin / cmd).unlink()
        self.run_command([self.zsh, '-dic', '''
(( ! $+functions[z] && ! $+aliases[bcat] )) || exit 11
[[ $(bindkey -M emacs '^R') != *atuin-search ]] || exit 12
'''])
