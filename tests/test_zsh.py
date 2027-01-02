import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import support
from support import IsolatedTest, ROOT, cancellation, cleanup_deadline, snapshot_tree


APT_UPGRADE_CALLS = (
    'sudo <aptitude> <update>',
    'sudo <aptitude> <-d> <-y> <upgrade>',
    'sudo <DEBIAN_FRONTEND=noninteractive> <aptitude> <-y> <upgrade>',
)
APT_CLEANUP_CALLS = (
    'dpkg <--get-selections>',
    'sudo <aptitude> <-y> <purge> <fixture-obsolete> <fixture-library:armhf>',
    'sudo <aptitude> <-y> <autoclean>',
)
APT_REFRESH_CALLS = APT_UPGRADE_CALLS + APT_CLEANUP_CALLS
KEPT_PACKAGE_SELECTIONS = 'fixture-deinstall-helper\tinstall\nfixture-held\thold\n'
USER_UPDATE_CALLS = (
    'update-plugins',
    'vim <+try | call DeinUpdate() | catch | echomsg v:exception | cquit | endtry +qall>',
)
# A mise stand-in. Supplemental queries must run offline, without automatic
# installation and with confirmations off. Activation must not see those settings.
# $0 is the file that runs, which TEST_MISE_EXE_LOG records.
MISE_MOCK = r'''
{ printf 'mise'; printf ' <%s>' "$@"; printf '\n'; } >> "$TEST_MISE_LOG"
[[ -z ${TEST_MISE_EXE_LOG-} ]] || printf '%s\n' "$0" >> "$TEST_MISE_EXE_LOG"
supplemental() {
    [[ ${MISE_OFFLINE-} == true && ${MISE_AUTO_INSTALL-} == false && ${MISE_YES-} == false ]] || exit 97
}
if [[ $1 == --dry-run ]]; then
    [[ ${TEST_NO_ROOT_FLAG-} != 1 ]] || exit 2
    shift
fi
case "$*" in
    'activate zsh')
        [[ ${MISE_OFFLINE-unset} == unset && ${MISE_ACTIVATE_SHIMS-} == "${TEST_MISE_SHIMS:-false}" ]] || exit 96
        [[ $TEST_MISE_LAYOUT != fail ]] || exit 1
        # Like mise, the activation's mise function runs this executable.
        printf 'mise() { command %q "$@"; }\n' "$0"
        cat "$TEST_MISE_SCRIPTS/$TEST_MISE_LAYOUT"
        ;;
    --version)
        [[ ${TEST_MISE_VERSION-} != fail ]] || exit 1
        printf '%s\n' "${TEST_MISE_VERSION:-2026.12.7 fixture}"
        ;;
    'prune --tools'|'prune --tools --dry-run')
        [[ -z ${MISE_CD+x} && $MISE_SELF_UPDATE_AUTO == false &&
           $MISE_SYSTEM_DEPS == warn && $MISE_SYSTEM_PACKAGES_SUDO == false ]] || exit 95
        printf 'pruning from %s\n' "$PWD"
        exit "${TEST_MISE_PRUNE_STATUS:-0}"
        ;;
    'ls --current --installed --json')
        supplemental
        [[ ! -e .fixture-fail ]] || exit "${TEST_MISE_FAILURE_STATUS:-1}"
        if [[ -r .fixture-json ]]; then cat .fixture-json; else printf '{}\n'; fi
        ;;
    'hook-env '*)
        [[ ${TEST_MISE_HOOK_FAIL-} != 1 ]] || exit 42
        printf '%s\n' '__fixture_mise_apply'
        [[ $* != *'--reason precmd' ]] || printf '%s\n' 'export __MISE_ZSH_PRECMD_RUN=1'
        ;;
    'completion zsh')
        supplemental
        case ${TEST_MISE_COMPLETION:-ok} in
            fail) exit "${TEST_MISE_FAILURE_STATUS:-1}" ;;
            # Valid code that must not run, because the command failed.
            failcode) printf '%s\n' '#compdef mise' 'touch "$HOME/failed-code-ran"'; exit 1 ;;
            other) printf '%s\n' '#compdef other' '_mise() { REPLY=other; }' ;;
            syntax) printf '%s\n' '#compdef mise' 'if then' ;;
            # A script that leaves no _mise behind.
            vanish) printf '%s\n' '#compdef mise' 'unfunction _mise' ;;
            # Output with only the header, a script that does nothing, and one
            # that defines the bootstrap again: none defines a real _mise.
            empty) ;;
            header) printf '%s\n' '#compdef mise' ;;
            noop) printf '%s\n' '#compdef mise' ':' ;;
            bootstrap)
                printf '%s\n' '#compdef mise' '_mise() { __dotfiles_mise_complete "$@"; }' \
                    'if [[ $funcstack[1] == _mise ]]; then _mise "$@"; fi'
                ;;
            # A completion that finds nothing, and one whose body uses a word that the user aliases.
            nocandidates)
                printf '%s\n' '#compdef mise' '_mise() { return 1; }' 'if [[ $funcstack[1] == _mise ]]; then _mise "$@"; fi'
                ;;
            words)
                printf '%s\n' '#compdef mise' 'fixture_word() { REPLY=mise-words; }' '_mise() { fixture_word; }' \
                    'if [[ $funcstack[1] == _mise ]]; then _mise "$@"; else compdef _mise mise; fi'
                ;;
            *)
                # Like the real script, it defines _mise and runs it when autoloaded.
                printf '%s\n' '#compdef mise' "_mise() { REPLY=mise-${TEST_MISE_COMPLETION:-ok}; }" \
                    'if [[ $funcstack[1] == _mise ]]; then _mise "$@"; else compdef _mise mise; fi'
                ;;
        esac
        ;;
    *) exit 98 ;;
esac
'''
# Like hook-env, the hook selects the tools listed in the current directory
# and composes MANPATH there. As mise does with its own record, it first
# restores the value it changed, whatever was added to it since.
MISE_HOOK = r'''
__fixture_mise_apply() {
    if (( ${+__FIXTURE_MANPATH_OLD} )); then
        if [[ $__FIXTURE_MANPATH_OLD == 0: ]]; then unset MANPATH; else export MANPATH=${__FIXTURE_MANPATH_OLD#1:}; fi
        unset __FIXTURE_MANPATH_OLD
    fi
    local -a tools
    [[ ! -r .fixture-tools ]] || tools=("${(@f)$(<.fixture-tools)}")
    path=("${tools[@]}" "${(@)path:#${(b)TEST_MISE_ROOT}/*}")
    if [[ -r .fixture-native-man ]]; then
        export __FIXTURE_MANPATH_OLD=${+MANPATH}:${MANPATH-}
        export MANPATH=$(<.fixture-native-man):${MANPATH-}
    fi
    # Like the completions of packslip tools, registered by mise itself.
    if [[ -r .fixture-native-comp ]]; then
        functions[_native_$(<.fixture-native-comp)]='REPLY=native'
        compdef _native_$(<.fixture-native-comp) $(<.fixture-native-comp)
    fi
    export __MISE_DIFF=${TEST_MISE_ENV_RECORD:-fixture}
}
_mise_hook() {
    print -r -- 'mise <hook-env>' >> "$TEST_MISE_LOG"
    __fixture_mise_apply
}
'''
MISE_LAYOUTS = {
    # mise 2026.6 and later.
    'modern': MISE_HOOK + '''
_mise_hook_precmd() { _mise_hook --reason precmd; }
_mise_hook_chpwd() { _mise_hook --reason chpwd; }
autoload -Uz add-zsh-hook
add-zsh-hook precmd _mise_hook_precmd
add-zsh-hook chpwd _mise_hook_chpwd
_mise_hook --force
''',
    # mise 2024.12 and earlier select the tools at the first prompt.
    'legacy': MISE_HOOK + '''
typeset -ag precmd_functions chpwd_functions
precmd_functions=(_mise_hook $precmd_functions)
chpwd_functions=(_mise_hook $chpwd_functions)
''',
    'nohooks': MISE_HOOK + '_mise_hook\n',
    'evalfail': MISE_HOOK + 'false\n',
    # Activation removes the native hooks and appends them again. Preserve
    # the eval and skip behavior of the v2026.12.14 Zsh wrappers.
    'dispatch': MISE_HOOK + '''
autoload -Uz add-zsh-hook
add-zsh-hook -d precmd _mise_hook_precmd
add-zsh-hook -d chpwd _mise_hook_chpwd
unset __MISE_DIFF
export __MISE_ZSH_CHPWD_RAN=0 __MISE_ZSH_PRECMD_RUN=0
_mise_hook() { eval "$(mise hook-env --shell-pid $$ -s zsh "$@")"; }
_mise_hook_precmd() {
    if [[ $__MISE_ZSH_CHPWD_RAN == 1 ]]; then
        export __MISE_ZSH_CHPWD_RAN=0
        unset __MISE_ZSH_ACTIVATE_PATH __MISE_ZSH_ACTIVATE_ENV
        return
    fi
    if [[ $__MISE_ZSH_PRECMD_RUN == 0 && $PATH == ${__MISE_ZSH_ACTIVATE_PATH-} &&
            ${MISE_ENV-} == ${__MISE_ZSH_ACTIVATE_ENV-} ]]; then
        export __MISE_ZSH_PRECMD_RUN=1
        unset __MISE_ZSH_ACTIVATE_PATH __MISE_ZSH_ACTIVATE_ENV
        return
    fi
    unset __MISE_ZSH_ACTIVATE_PATH __MISE_ZSH_ACTIVATE_ENV
    _mise_hook --reason precmd
}
_mise_hook_chpwd() {
    export __MISE_ZSH_CHPWD_RAN=1
    _mise_hook --reason chpwd
}
add-zsh-hook precmd _mise_hook_precmd
add-zsh-hook chpwd _mise_hook_chpwd
_mise_hook --force
export __MISE_ZSH_ACTIVATE_PATH=$PATH __MISE_ZSH_ACTIVATE_ENV=${MISE_ENV-}
''',
}
# Run the prompt hooks as Zsh does before a prompt, and count logged calls.
PROMPT = '''
prompt() { local hook; for hook in $precmd_functions; do (( ! $+functions[$hook] )) || $hook; done; }
calls() { local -a lines=("${(@f)$(<$TEST_MISE_LOG)}"); print -r -- ${#${(M)lines:#*<$1>*}}; }
'''


class ZshFixture(IsolatedTest):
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

    def isolate_startup(self, on_plugins='', *, loader=True):
        self.plugin_root = self.home / '.zsh_data/antidote'
        self.plugin_loader = self.plugin_root / 'loader.zsh'
        if loader:
            self.plugin_root.mkdir(parents=True)
            omz = self.fixtures / 'omz'
            (omz / 'lib').mkdir(parents=True)
            self.env['TEST_OMZ_ROOT'] = str(omz)
            fixture = self.fixtures / 'ordinary.zsh'
            fixture.write_text('''
(( $+functions[compdef] )) || return 90
print -r -- plugins >> "$HOME/startup-trace"
if __dotfiles_liquidprompt; then
    print -r -- liquidprompt >> "$HOME/startup-trace"
''' + on_plugins + '\nfi\n')
            self.env['TEST_ORDINARY_PLUGIN'] = str(fixture)
            result = self.run_command([self.zsh, '-dfc', '''
source "$HOME/.zshenv"
source "$ZDOTDIR/runtime/plugins/state.zsh"
__dotfiles_plugins_metadata "$(<"$ZDOTDIR/runtime/plugins/bundles.zsh")"
print -r -- "$REPLY"
cat <<'LOADER'
typeset -g _dotfiles_omz_root="$TEST_OMZ_ROOT"
typeset -g _dotfiles_bundle_completion='fpath+=("$TEST_OMZ_ROOT/lib"); print -r -- paths >> "$HOME/startup-trace"'
typeset -g _dotfiles_bundle_plugins='source "$TEST_ORDINARY_PLUGIN"'
typeset -g _dotfiles_bundle_editor='print -rl -- autosuggestions highlighting >> "$HOME/startup-trace"'
LOADER
'''])
            self.plugin_loader.write_text(result.stdout)
        self.env['DISPLAY'] = ':fixture/ubuntu-linux-gnu'
        # Keep the installed startup path but pin probes to disposable commands.
        brew = self.shell_dir / 'runtime/integrations/homebrew.zsh'
        brew.write_text(brew.read_text()
                        .replace('/opt/homebrew', str(self.work / 'arm'))
                        .replace('/usr/local', str(self.work / 'intel'))
                        .replace('/usr/bin/uname -m', 'uname -m'))
        # Detect the platform from TEST_SYSENV_OSTYPE, simulated macOS by
        # default, and from fixture files instead of the host's /etc.
        self.etc = self.fixtures / 'etc'
        self.etc.mkdir(exist_ok=True)
        self.env.setdefault('TEST_SYSENV_OSTYPE', 'darwin26.0')
        self.redirect_fixture_paths('runtime/environment/platform.zsh', (
            ('${OSTYPE:-$(uname -s 2>/dev/null)}', '${TEST_SYSENV_OSTYPE:-$OSTYPE}'),
            ('/etc/os-release', f'{self.etc}/os-release'),
            ('/etc/synoinfo.conf', f'{self.etc}/synoinfo.conf'),
        ))
        self.redirect_fixture_paths('runtime/completion/styles.zsh',
                                    (('/etc/X11/rgb.txt', f'{self.etc}/X11/rgb.txt'),))

    def redirect_fixture_paths(self, module, replacements):
        path = self.shell_dir / module
        text = path.read_text()
        for old, new in replacements:
            self.assertIn(old, text)
            self.assertNotIn(' ', new)
            text = text.replace(old, new)
            self.assertIn(new, text)
            self.assertNotIn(old, text.replace(new, ''))
        path.write_text(text)

    def interrupt_lock_creation(self):
        self.mock_command('mkdir', """
/bin/mkdir "$@"
if [[ ${2-} == "$HOME/.zsh_data/antidote/maintenance.lock" ]]; then
    kill -"$TEST_SIGNAL" "$PPID"
fi
""")

    def completion_dumps(self):
        return {dump.name: dump.read_bytes() for dump in self.plugin_root.parent.glob('.zcompdump-dotfiles.*')}

    def startup_shell(self, script, *args, flags='-dfc', code=0):
        # With -f, only the test script sources the installed startup files.
        return self.run_command([self.zsh, flags, script, 'startup', *args], code=code)


class ZshRegression(ZshFixture):
    def test_iterm2_apply_probes_python_before_the_helper(self):
        script = '''
_dotfiles_base_initialized=1
source "$HOME/.zshenv"
source "$HOME/.zsh/runtime/terminal/colors.zsh"
source "$HOME/.zsh/runtime/integrations/iterm2.zsh"
functions[fixture_theme_tool]=$functions[__dotfiles_theme_tool]
__dotfiles_theme_tool() {
    print -r -- "$1" >> "$HOME/tool-lookups"
    fixture_theme_tool "$@"
}
apply-iterm2-colors "$@"
'''
        args = [self.zsh, '-dfc', script, 'fixture']
        self.env['FIXTURE_PYTHON'] = sys.executable
        missing = self.run_command(args + ['--list'], code=1)
        self.assertIn('No installed direct Python interpreter', missing.stderr)
        self.assertIn('--setup', missing.stderr)
        lookups = self.home / 'tool-lookups'
        lookups.unlink()
        for options in ([], ['--help'], ['-h']):
            self.assertIn('Usage:', self.run_command(args + options).stdout)
            self.assertFalse(lookups.exists())
        self.mock_command('python3', r'''
[[ $MISE_AUTO_INSTALL == false && $MISE_OFFLINE == true ]]
if [[ $2 == -c ]]; then
    printf 'probe\n' >> "$HOME/python-calls"
    [[ $FIXTURE_PYTHON_VERSION != broken ]] || exit 60
    exec "$FIXTURE_PYTHON" -EBs -c '
import ast, os, signal, sys
if os.environ.get("FIXTURE_PYTHON_SIGNAL"):
    signum = getattr(signal, "SIG" + os.environ["FIXTURE_PYTHON_SIGNAL"])
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)
version = tuple(map(int, sys.argv[1].split(".")))
ast.parse(sys.argv[2], feature_version=version)
sys.version_info = version
exec(sys.argv[2])
' "$FIXTURE_PYTHON_VERSION" "$3"
fi
printf 'helper %s\n' "$3" >> "$HOME/python-calls"
''')
        calls = self.home / 'python-calls'
        for options in ([], ['--help'], ['-h']):
            self.assertIn('Usage:', self.run_command(args + options).stdout)
            self.assertFalse(calls.exists())
        shim_dir = self.work / 'mise shims'
        shim_dir.mkdir()
        (shim_dir / 'python3').symlink_to(
            self.mock_command('mise', 'touch "$HOME/shim-invoked"; exit 99'))
        self.env['MISE_SHIMS_DIR'] = str(shim_dir)
        self.env['PATH'] = f"{shim_dir}:{self.env['PATH']}"
        for version in ('3.7', '3.8', 'broken'):
            with self.subTest(version=version):
                self.env['FIXTURE_PYTHON_VERSION'] = version
                result = self.run_command(args + ['--list'], code=1)
                self.assertIn('Python 3.9+', result.stderr)
                self.assertIn('Could not check Python' if version == 'broken' else 'older than Python 3.9',
                              result.stderr)
                if version == 'broken':
                    self.assertIn('(exit 60)', result.stderr)
                self.assertIn('--setup', result.stderr)
                self.assertIn('https://github.com/catppuccin/iterm', result.stderr)
                self.assertEqual(calls.read_text().splitlines(), ['probe'])
                calls.unlink()
        self.env['FIXTURE_PYTHON_VERSION'] = '3.9'
        self.run_command(args + ['--list'])
        self.assertEqual(calls.read_text().splitlines(), ['probe', 'helper --list'])
        self.assertFalse((self.home / 'shim-invoked').exists())
        for signal_name, status in (('HUP', 129), ('INT', 130), ('TERM', 143)):
            with self.subTest(signal=signal_name):
                calls.write_text('')
                lookups.write_text('')
                self.env['FIXTURE_PYTHON_SIGNAL'] = signal_name
                result = self.run_command(args + ['--setup'], code=None)
                self.assertEqual(lookups.read_text().splitlines(), ['python3'])
                self.assertEqual(calls.read_text().splitlines(), ['probe'])
                self.assertEqual(result.stdout, '')
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(result.stderr, '')

    def isolate_maintenance(self):
        self.isolate_startup()
        self.add_command('zsh')
        self.mock_command('stty', ':')
        self.mock_command('ps', ':')
        self.mock_command('sleep', '''
printf 'sleep <%s>\\n' "$@"
exit "$TEST_SLEEP_STATUS"
''')
        (self.plugin_root / 'manager').mkdir()
        self.mock_command('vim', '''
printf 'vim <%s>\\n' "$*"
if [[ $TEST_FAIL_STEP == vim ]]; then exit "$TEST_FAIL_STATUS"; fi
''')
        self.env['TEST_DPKG_SELECTIONS'] = (
            KEPT_PACKAGE_SELECTIONS + 'fixture-obsolete\tdeinstall\nfixture-library:armhf  deinstall\n'
        )
        self.mock_command('dpkg', '''
[[ $# == 1 && $1 == --get-selections ]]
# Report the invocation separately from the captured package selections.
printf 'dpkg <%s>\\n' "$1" >&3
printf '%s' "$TEST_DPKG_SELECTIONS"
if [[ 'dpkg <--get-selections>' == "$TEST_FAIL_STEP" ]]; then exit "$TEST_FAIL_STATUS"; fi
''')
        self.mock_command('sudo', '''
printf -v arguments ' <%s>' "$@"
call="sudo$arguments"
printf '%s\\n' "$call"
if [[ $call == "$TEST_FAIL_STEP" ]]; then exit "$TEST_FAIL_STATUS"; fi
''')
        (self.home / '.vim_data/bundle').mkdir(parents=True)

    def run_maintenance(self, command, *args, calls=(), code=0, platform=('macos', ''), setup=''):
        # Supply platform facts before loading the installed code. Keep startup
        # command resolution inside the fixture PATH even on other native hosts.
        script = '''
fixture_path=$PATH
source "$HOME/.zshenv"
path=("$fixture_path")
readonly _SYSENV_OS=$1 _SYSENV_DIST=$2
shift 2
source "$ZDOTDIR/.zshrc"
function __dotfiles_plugin_command() {
    print -r -- update-plugins
    if [[ $TEST_FAIL_STEP == update-plugins ]]; then return "$TEST_FAIL_STATUS"; fi
}
function command_not_found_handler() { print -ru2 -- "Unexpected command: $1"; return 127; }
function clean-system() { print unexpected-cleanup; return 81; }
exec 3>&1
''' + setup + '''
"$@"
call_status=$?
print -r -- "status $call_status"
'''
        self.env.setdefault('TEST_FAIL_STEP', '')
        self.env.setdefault('TEST_FAIL_STATUS', '0')
        self.env.setdefault('TEST_SLEEP_STATUS', '0')
        run = self.run_command([self.zsh, '-dfi', '-c', script, 'maintenance',
                                *platform, command, *args])
        self.assertNotIn('Unexpected command:', run.stderr)
        self.assertEqual(run.stdout.splitlines(), [*calls, f'status {code}'], run.stderr)
        return run.stderr

    def user_paths(self):
        return [f'{self.home}/.local/bin', f'{self.home}/.local/go/bin']

    def with_platform_paths(self, entries):
        # Base initialization appends the host's Snap and DSM directories when present.
        entries = list(entries)
        if '/snap/bin' not in entries and shutil.which('snap', path=os.pathsep.join(entries)):
            entries.append('/snap/bin')
        if os.path.exists('/etc/synoinfo.conf') and '/usr/local/git/bin' not in entries:
            entries.append('/usr/local/git/bin')
        bun = f'{self.home}/.local/share/bun/bin'
        if bun not in entries:
            entries.append(bun)
        return entries

    def mock_brew(self):
        return self.mock_command('brew', '''
printf 'brew'
printf ' <%s>' "$@"
printf '\\n'
if [[ "brew $1" == "$TEST_FAIL_STEP" ]]; then exit "$TEST_FAIL_STATUS"; fi
# Homebrew returns zero when listing updates without named packages.
if [[ $1 == outdated ]]; then printf '%s\\n' 'outdated-package'; fi
''')

    def test_retry_preserves_arguments_and_stops_at_success_or_attempt_limit(self):
        self.isolate_maintenance()
        setup = '''
calls=0
attempt_command() {
    (( ++calls ))
    printf 'command <%s>\\n' "$@"
    if (( calls >= TEST_SUCCEED_ON )); then return 0; fi
    if (( calls == 20 )); then return 47; fi
    return 9
}
'''
        args = ('two words', '', '*?;$[x]"')
        attempt = [f'command <{arg}>' for arg in args]
        for succeed_on, calls, code in ((1, 1, 0), (3, 3, 0), (20, 20, 0), (21, 20, 47)):
            with self.subTest(succeed_on=succeed_on):
                self.env['TEST_SUCCEED_ON'] = str(succeed_on)
                trace = (attempt + ['sleep <3>']) * (calls - 1) + attempt
                stderr = self.run_maintenance('retry', 'attempt_command', *args,
                                              calls=trace, code=code, setup=setup)
                self.assertEqual(stderr.count('Retrying in 3 seconds'), calls - 1)
                if code:
                    self.assertIn('stopped after 20/20 attempts (exit 47)', stderr)
                else:
                    self.assertNotIn('stopped after', stderr)

    def test_retry_usage_and_interrupt_statuses(self):
        self.isolate_maintenance()
        stderr = self.run_maintenance('retry', code=2)
        self.assertIn('Usage: retry command [arguments...]', stderr)
        setup = '''
attempt_command() {
    print -r -- command
    return "$TEST_COMMAND_STATUS"
}
'''
        for command_status, sleep_status, trace in (
                (130, 0, ['command']), (143, 0, ['command']),
                (9, 62, ['command', 'sleep <3>']), (9, 130, ['command', 'sleep <3>'])):
            with self.subTest(command_status=command_status, sleep_status=sleep_status):
                self.env['TEST_COMMAND_STATUS'] = str(command_status)
                self.env['TEST_SLEEP_STATUS'] = str(sleep_status)
                code = sleep_status or command_status
                stderr = self.run_maintenance('retry', 'attempt_command', setup=setup,
                                              calls=trace, code=code)
                self.assertIn(f'exit {code}', stderr)

    def test_macos_refresh_default_and_greedy_command_order(self):
        self.isolate_maintenance()
        self.mock_brew()
        for command in ('update-packages', 'update-system'):
            for args in ((), ('--greedy',)):
                with self.subTest(command=command, args=args):
                    flag = ' <--greedy>' if args else ''
                    calls = ['brew <update>', f'brew <outdated>{flag}', 'outdated-package',
                             f'brew <upgrade>{flag}', 'brew <cleanup>']
                    if command == 'update-system':
                        calls += USER_UPDATE_CALLS
                    self.run_maintenance(command, *args, calls=calls)

    def test_macos_refresh_returns_brew_failure_and_stops(self):
        self.isolate_maintenance()
        self.mock_brew()
        trace = []
        for step, code in (('update', 41), ('outdated', 1), ('upgrade', 43), ('cleanup', 44)):
            self.env.update(TEST_FAIL_STEP=f'brew {step}', TEST_FAIL_STATUS=str(code))
            flag = ' <--greedy>' if step in ('outdated', 'upgrade') else ''
            trace.append(f'brew <{step}>{flag}')
            for command in ('update-packages', 'update-system'):
                with self.subTest(command=command, step=step):
                    self.run_maintenance(command, '--greedy', calls=trace, code=code)
            if step == 'outdated':
                trace.append('outdated-package')
        self.run_maintenance('clean-packages', calls=['brew <cleanup>'], code=44)

    def test_macos_refresh_and_cleanup_skip_unavailable_brew(self):
        self.isolate_maintenance()
        for command in ('update-packages', 'clean-packages', 'update-system'):
            with self.subTest(command=command):
                calls = ()
                if command == 'update-system':
                    calls = USER_UPDATE_CALLS
                stderr = self.run_maintenance(command, calls=calls)
                self.assertIn('Homebrew is unavailable', stderr)
        self.mock_brew().chmod(0o644)
        stderr = self.run_maintenance('update-packages', '--greedy')
        self.assertIn('Homebrew is unavailable', stderr)

    def test_macos_refresh_rejects_invalid_arguments_before_side_effects(self):
        self.isolate_maintenance()
        for command in ('update-packages', 'update-system'):
            with self.subTest(command=command, brew=False):
                stderr = self.run_maintenance(command, '--unknown', code=2)
                self.assertIn('Usage:', stderr)
                self.assertNotIn('Skipping', stderr)
        self.mock_brew()
        for command in ('update-packages', 'update-system'):
            for args in (('--unknown',), ('--greedy', '--greedy'), ('unexpected',),
                         ('--greedy', 'unexpected'), ('--greedy=true',), ('',)):
                with self.subTest(command=command, args=args):
                    stderr = self.run_maintenance(command, *args, code=2)
                    self.assertIn(f'{command} [--greedy]', stderr)

    def test_other_platform_refresh_arguments_and_default_behavior(self):
        self.isolate_maintenance()
        for platform, has_package_refresh in ((('linux', 'ubuntu'), True), (('linux', 'synologydsm'), False)):
            commands = ('update-system', 'update-packages') if has_package_refresh else ('update-system',)
            for command in commands:
                with self.subTest(platform=platform, command=command):
                    stderr = self.run_maintenance(command, '--greedy', platform=platform, code=2)
                    self.assertIn('--greedy is macOS-only', stderr)
                    calls = APT_REFRESH_CALLS if has_package_refresh else ()
                    if command == 'update-system':
                        calls += USER_UPDATE_CALLS
                    self.run_maintenance(command, platform=platform, calls=calls)

    def test_aliases_and_removal_confirmation(self):
        self.isolate_startup()
        (self.home / "run-glances").write_text("glances\n")
        self.mock_command('glances', 'echo "$*" >&2; exit 37')
        for gls, expected in ((False, 'ls -hF -G'), (True, 'gls -hF --color=auto')):
            if gls:
                self.mock_command('gls', 'exit 99')
            result = self.startup_shell("""
fixture=$PATH
source "$HOME/.zshenv"
path=("$fixture")
setopt rm_star_silent
source "$ZDOTDIR/.zshrc"
[[ ! -o rm_star_silent && $aliases[rm] == 'rm -i' ]] || exit 10
print -rl -- "$aliases[ls]" "$aliases[l]" "$aliases[la]" "$aliases[ll]" "$aliases[lsa]" "$aliases[astyle]"
source "$HOME/run-glances"
""", flags='-dfic', code=37)
            self.assertIn('--process-short-name --disable-plugins gpu', result.stderr)
            self.assertEqual(result.stdout.splitlines(), [
                expected, 'ls -lah', 'ls -lAh', 'ls -lh', 'ls -lah',
                'astyle --style=break --indent=force-tab=4 --unpad-paren --pad-header --pad-oper '
                '--align-pointer=name --align-reference=name'])

    def test_manpager_path_and_inherited_colors(self):
        self.isolate_startup()
        providers = ('Kervlo', 'global', 'project', 'shims', 'Homebrew', 'system')
        for provider in providers:
            directory = self.work / provider
            directory.mkdir()
            vim = directory / 'vim'
            vim.write_text(f'#!/bin/sh\necho {provider} >> "$HOME/vim-log"\n')
            vim.chmod(0o755)
        self.env['PROVIDERS'] = str(self.work)
        script = """
fixture=$PATH
source "$HOME/.zshenv"
path=("$fixture")
[[ -z $1 ]] || path=("$PROVIDERS/$1" $path)
source "$ZDOTDIR/.zshrc"
[[ ! -e $HOME/vim-log ]] || exit 10
print -r -- "${MANPAGER-missing}|${GREP_COLOR-missing}|${GREP_COLORS-missing}"
if [[ -n $1 && $2 == auto ]]; then
    [[ ${(t)MANPAGER} == *export* ]] || exit 11
    ${=MANPAGER}
    path=("$PROVIDERS/$3" $path)
    rehash
    ${=MANPAGER}
    path=("$fixture")
    [[ -n $MANPAGER ]] || exit 12
elif [[ $2 == auto ]]; then
    path=("$PROVIDERS/global" $path)
    (( ! ${+MANPAGER} )) || exit 13
fi
"""
        for i, provider in enumerate(providers):
            other = providers[i - 1]
            run = self.startup_shell(script, provider, 'auto', other, flags='-dfic')
            self.assertEqual(run.stdout.strip(), 'vim --not-a-term -M +MANPAGER -|missing|missing')
            log = self.home / 'vim-log'
            self.assertEqual(log.read_text().splitlines(), [provider, other])
            log.unlink()
        self.assertEqual(self.startup_shell(script, '', 'auto', flags='-dfic').stdout.strip(),
                         'missing|missing|missing')
        for pager in ('', '/custom/pager'):
            self.env.update(MANPAGER=pager, GREP_COLOR='31', GREP_COLORS='ms=32')
            for provider in ('', 'system'):
                result = self.startup_shell(script, provider, 'explicit', flags='-dfic')
                self.assertEqual(result.stdout.strip(), f'{pager}|31|ms=32')

    def test_manpager_after_mise_before_uv(self):
        self.isolate_startup()
        self.mock_command('vim', 'exit 99')
        self.mock_command('mise', 'exit 99')
        variables = self.shell_dir / 'runtime/environment/variables.zsh'
        variables.write_text(variables.read_text().replace('if (( ! ${+MANPAGER}',
                             'print pager; if (( ! ${+MANPAGER}'))
        integrations = self.shell_dir / 'runtime/integrations'
        (integrations / 'uv.zsh').write_text('print "uv:$MANPAGER"\n')
        for setup, expected in (('return 1', 'vim --not-a-term -M +MANPAGER -'),
                                ('return 0', 'vim --not-a-term -M +MANPAGER -'),
                                ('export MANPAGER=custom', 'custom')):
            (integrations / 'mise.zsh').write_text('print mise\n' + setup + '\n')
            run = self.run_command([self.zsh, '-dic', ':'])
            self.assertEqual(run.stdout.splitlines(), ['mise', 'pager', 'uv:' + expected])

    def test_destructive_arguments(self):
        for name in ('docker', 'uname', 'sudo', 'dpkg'):
            self.mock_command(name, 'echo "$0" >> "$HOME/calls"')
        for command in ('clean-kernels', 'clean-docker-unused', 'clean-docker-all'):
            for args in (('--help',), ('--dry-run',), ('--',), ('x',), ('',), ('x', 'y')):
                result = self.startup_shell("""
source "$HOME/.zshenv"
path=("$1")
shift
_SYSENV_DIST=ubuntu
source "$HOME/.zsh/runtime/commands/maintenance.zsh"
source "$HOME/.zsh/runtime/commands/tools.zsh"
vared() { print prompt >> "$HOME/calls"; }
"$@"
""", str(self.bin), command, *args, code=2)
                self.assertEqual(result.stderr.splitlines(), [f'Usage: {command}'])
                self.assertEqual(result.stdout, '')
                self.assertFalse((self.home / 'calls').exists())

        self.startup_shell("""
source "$HOME/.zshenv"
path=("$1")
_SYSENV_DIST=ubuntu
source "$HOME/.zsh/runtime/commands/maintenance.zsh"
source "$HOME/.zsh/runtime/commands/tools.zsh"
vared() { answer=y; }
clean-kernels && clean-docker-unused && clean-docker-all
""", str(self.bin))
        calls = [Path(line).name for line in (self.home / 'calls').read_text().splitlines()]
        self.assertEqual(calls.count('uname'), 1)
        self.assertEqual(calls.count('dpkg'), 2)
        self.assertEqual(calls.count('docker'), 3)
        self.assertNotIn('sudo', calls)

    def test_updates_preserve_data_and_optional_theme_status(self):
        self.isolate_maintenance()
        files = [self.home / name for name in ('.wget-hsts', '.xsession-errors.old')]
        for item in files:
            target = self.fixtures / item.name
            target.write_text('keep')
            item.symlink_to(target)
        for flags in ('-dfic', '-dflic'):
            self.startup_shell("""
source "$HOME/.zshenv"
readonly _SYSENV_OS=linux _SYSENV_DIST=ubuntu
source "$ZDOTDIR/.zshrc"
""", flags=flags)
        for command in ('update-user', 'update-system'):
            for rc in (0, 1, 37, 127, 128, 130, 143):
                stderr = self.run_maintenance(
                    command, platform=('linux', 'ubuntu'), code=rc if rc >= 128 else 0,
                    setup=f'function update-themes() {{ return {rc}; }}',
                    calls=(APT_REFRESH_CALLS if command == 'update-system' else ()) + USER_UPDATE_CALLS)
                self.assertEqual(stderr.count('optional theme refresh failed'), int(0 < rc < 128))
                for item in files:
                    self.assertEqual(item.readlink(), self.fixtures / item.name)
                    self.assertEqual(item.read_text(), 'keep')

    def test_retired_names_preserve_user_commands(self):
        names = ('btrfs-optimize', 'optimize-btrfs', 'vmware-tools-reconfigure',
                 'reconfigure-vmware-tools', 'system-clean', 'clean-system')
        for available in (False, True):
            if available:
                for name in (*names, 'btrfs'):
                    self.mock_command(name, 'exit 99')
            self.startup_shell("""
source "$HOME/.zshenv"
path=("$1")
shift
readonly _SYSENV_OS=linux _SYSENV_DIST=ubuntu
load_commands() {
    source "$HOME/.zsh/runtime/commands/maintenance.zsh"
    source "$HOME/.zsh/runtime/commands/tools.zsh"
}
load_commands
for name; do
    (( ! $+functions[$name] && ! $+aliases[$name] )) || exit 10
    functions[$name]='return 81'
    alias "$name=user"
done
load_commands
for name; do
    [[ $aliases[$name] == user && $functions[$name] == *'return 81'* ]] || exit 11
    [[ ! -x $path[1]/$name || $commands[$name] == $path[1]/$name ]] || exit 12
done
""", str(self.bin), *names)

    def test_optional_tool_names_and_user_aliases(self):
        script = """
path=("$1")
alias clean-docker-unused=user-unused clean-docker-all=user-all
source "$HOME/.zsh/runtime/commands/tools.zsh" || exit 1
for name in clean-docker-unused clean-docker-all; do
    print -r -- "${+functions[$name]} ${aliases[$name]}"
done
"""
        for available in (False, True):
            with self.subTest(available=available):
                if available:
                    self.mock_command('docker', 'exit 99')
                result = self.run_command([self.zsh, '-dfc', script, 'tools', str(self.bin)])
                self.assertEqual(result.stdout.splitlines(), [
                    f'{int(available)} user-{name}' for name in ('unused', 'all')])

    def test_platform_detection_reads_ostype_and_os_release_only(self):
        self.isolate_maintenance()
        # On a macOS host, homebrew.zsh runs and asks for the architecture,
        # which is not part of the platform detection.
        startup = self.shell_dir / 'runtime/integrations/homebrew.zsh'
        startup.write_text(startup.read_text().replace('uname -m', 'print -r -- arm64'))
        log = self.home / 'probe-trace'
        # Record each run of a probe that the previous detection used.
        for probe in ('uname', 'cat', 'sed', 'awk', 'grep', 'tr', 'lsb_release'):
            real = shutil.which(probe, path=os.defpath)
            body = f'printf "%s\\n" {probe} >> "$HOME/probe-trace"\n'
            self.mock_command(probe, body + (f'exec {shlex.quote(real)} "$@"' if real else 'exit 127'))
        os_release, synology, rpi = self.etc / 'os-release', self.etc / 'synoinfo.conf', self.etc / 'rpi-issue'
        script = '''
source "$HOME/.zshenv"
eval "$1"
source "$ZDOTDIR/.zshrc"
for name in update-lscolors kernel-cleanup docker-clean-unused docker-clean-all btrfs-optimize mise-status iterm2-apply-colors vmware-tools-reconfigure; do
    (( ! $+functions[$name] && ! $+aliases[$name] && ! $+galiases[$name] )) || exit 61
done
(( $+functions[refresh-ls-colors] )) || exit 62
if [[ $_SYSENV_OS == macos ]]; then (( $+functions[apply-iterm2-colors] )); else (( ! $+functions[apply-iterm2-colors] )); fi || exit 63
print -r -- "$_SYSENV_OS|$_SYSENV_DIST|${(t)_SYSENV_OS}|${(t)_SYSENV_DIST}"
print -r -- "${+_SYSENV_KERNEL}${+_SYSENV_MACH}${+_SYSENV_OSSTR}${+_SYSENV_DISTROBASEDON}${+_SYSENV_PSEUDONAME}${+SYSENV_PSEUDONAME}${+_SYSENV_REV}"
print -r -- "${+functions[clean-packages]}${+functions[update-packages]}${+functions[clean-system]}${+functions[update-system]}${+functions[update-user]}${+functions[clean-kernels]}"
'''
        ubuntu, dsm, macos, generic = '110111', '000110', '110110', '000010'
        # name, OSTYPE, os-release, DSM marker, Raspberry Pi marker, setup, OS, distribution, functions
        cases = (
            ('macOS', 'darwin26.0', 'ID=ubuntu', False, False, '', 'macos', '', macos),
            ('Ubuntu', 'linux-gnu', 'NAME="Ubuntu"\nID=ubuntu\nID_LIKE=debian', False, False, '', 'linux', 'ubuntu',
             ubuntu),
            ('double quotes', 'linux-gnu', 'ID="ubuntu"', False, False, '', 'linux', 'ubuntu', ubuntu),
            ('single quotes', 'linux-gnu', "ID='ubuntu'", False, False, '', 'linux', 'ubuntu', ubuntu),
            ('DSM first', 'linux-gnu', 'ID=ubuntu', True, False, '', 'linux', 'synologydsm', dsm),
            ('Debian', 'linux-gnu', 'ID=debian', False, False, '', 'linux', 'debian', generic),
            ('Ubuntu derivative', 'linux-gnu', 'ID=linuxmint\nID_LIKE="ubuntu debian"', False, False, '',
             'linux', 'linuxmint', generic),
            ('ID_LIKE only', 'linux-gnu', 'ID_LIKE=ubuntu', False, False, '', 'linux', '', generic),
            # Raspberry Pi OS is generic Linux, and its marker changes nothing.
            ('Raspbian ID', 'linux-gnu', 'ID=raspbian\nID_LIKE=debian', False, True, '', 'linux', 'raspbian',
             generic),
            ('Debian on Raspberry Pi', 'linux-gnu', 'ID=debian', False, True, '', 'linux', 'debian', generic),
            ('marker without ID', 'linux-gnu', None, False, True, '', 'linux', '', generic),
            ('Ubuntu with marker', 'linux-gnu', 'ID=ubuntu', False, True, '', 'linux', 'ubuntu', ubuntu),
            ('DSM with marker', 'linux-gnu', None, True, True, '', 'linux', 'synologydsm', dsm),
            ('musl', 'linux-musl', 'ID=alpine', False, False, '', 'linux', 'alpine', generic),
            # Invalid identifiers are never used, and never run.
            ('command', 'linux-gnu', 'ID=$(touch "$HOME/pwned")', False, False, '', 'linux', '', generic),
            ('backquotes', 'linux-gnu', 'ID=`touch "$HOME/pwned"`', False, False, '', 'linux', '', generic),
            ('unbalanced', 'linux-gnu', 'ID="ubuntu', False, False, '', 'linux', '', generic),
            ('uppercase', 'linux-gnu', 'ID=Ubuntu', False, False, '', 'linux', '', generic),
            ('trailing text', 'linux-gnu', 'ID=ubuntu;touch "$HOME/pwned"', False, False, '', 'linux', '', generic),
            ('empty', 'linux-gnu', 'ID=', False, False, '', 'linux', '', generic),
            ('other system', 'freebsd14.1', 'ID=ubuntu', False, False, '', 'freebsd', '', generic),
            # A read-only _SYSENV_OS set before .zshrc skips the detection.
            ('read-only', 'linux-gnu', 'ID=debian', False, False, "readonly _SYSENV_OS=linux _SYSENV_DIST=ubuntu",
             'linux', 'ubuntu', ubuntu),
        )
        for name, ostype, release, dsm_marker, rpi_marker, setup, system, dist, functions in cases:
            with self.subTest(name=name):
                for path, present in ((synology, dsm_marker), (rpi, rpi_marker)):
                    if present:
                        path.write_text('fixture\n')
                    else:
                        path.unlink(missing_ok=True)
                os_release.unlink(missing_ok=True)
                if release is not None:
                    os_release.write_text(release + '\n')
                log.unlink(missing_ok=True)
                self.env.update(TEST_SYSENV_OSTYPE=ostype, TMUX='fixture')
                result = self.run_command([self.zsh, '-dfi', '-c', script, 'detect', setup])
                self.assertEqual(result.stdout.splitlines()[-3:], [
                    f'{system}|{dist}|scalar-readonly|scalar-readonly', '0000000', functions])
                self.assertFalse(log.exists(), log.read_text() if log.exists() else '')
                self.assertFalse((self.home / 'pwned').exists())
        # An unreadable file leaves the distribution empty.
        os_release.write_text('ID=ubuntu\n')
        os_release.chmod(0)
        if not os.access(os_release, os.R_OK):
            result = self.run_command([self.zsh, '-dfi', '-c', script, 'detect', ''])
            self.assertEqual(result.stdout.splitlines()[-3], 'linux||scalar-readonly|scalar-readonly')
        os_release.chmod(0o644)

        # Generic Linux, including Raspbian, keeps the user maintenance without
        # aptitude.
        for dist in ('raspbian', 'debian', ''):
            with self.subTest(dist=dist):
                self.run_maintenance('update-user', platform=('linux', dist), calls=USER_UPDATE_CALLS)
                stderr = self.run_maintenance('update-user', '--invalid', platform=('linux', dist), code=2)
                self.assertIn('Usage: update-user', stderr)

    def test_maintenance_failures_stop_dependent_updates(self):
        self.isolate_maintenance()
        update = APT_UPGRADE_CALLS[0]
        for distro in ('ubuntu',):
            self.env.update(TEST_FAIL_STEP=update, TEST_FAIL_STATUS='37')
            for command in ('update-packages', 'update-system'):
                with self.subTest(distro=distro, command=command):
                    self.run_maintenance(
                        command, platform=('linux', distro), code=37,
                        calls=(update, 'sleep <3>') * 19 + (update,))
        for index, step in enumerate(('update-plugins', 'vim')):
            self.env.update(TEST_FAIL_STEP=step, TEST_FAIL_STATUS='32')
            self.run_maintenance('update-user', platform=('linux', 'ubuntu'), code=32,
                                 calls=USER_UPDATE_CALLS[:index + 1])
        self.env.update(TEST_FAIL_STEP='', TEST_FAIL_STATUS='0')
        (self.plugin_root / 'manager').rmdir()
        for platform in (('macos', ''), ('linux', 'ubuntu'), ('linux', 'raspbian'), ('linux', ''),
                         ('linux', 'synologydsm')):
            with self.subTest(platform=platform):
                calls = USER_UPDATE_CALLS[1:]
                stderr = self.run_maintenance('update-user', platform=platform, calls=calls)
                self.assertIn('Run install-plugins', stderr)
        for command in ('install-plugins', 'update-user',
                        'clean-packages'):
            self.run_maintenance(command, '--invalid', code=2)

    def test_aptitude_upgrade_failures_propagate(self):
        self.isolate_maintenance()
        platform = ('linux', 'ubuntu')
        for index in (1, 2):
            step = APT_UPGRADE_CALLS[index]
            self.env.update(TEST_FAIL_STEP=step, TEST_FAIL_STATUS='39')
            calls = APT_UPGRADE_CALLS[:index]
            if index == 1:
                calls += (step, 'sleep <3>') * 19
            with self.subTest(step=step):
                self.run_maintenance('update-system', platform=platform, calls=(*calls, step), code=39)

    def test_package_cleanup_purges_only_deinstall_selections(self):
        self.isolate_maintenance()
        self.run_maintenance('clean-packages', platform=('linux', 'ubuntu'), calls=APT_CLEANUP_CALLS)
        self.env['TEST_DPKG_SELECTIONS'] = KEPT_PACKAGE_SELECTIONS
        query, _, autoclean = APT_CLEANUP_CALLS
        self.run_maintenance('clean-packages', platform=('linux', 'ubuntu'), calls=(query, autoclean))

    def test_package_cleanup_failures_stop_dependent_refresh_steps(self):
        self.isolate_maintenance()
        self.mock_command('snap', 'exit 99')
        self.mock_command('rustup', '''printf 'rustup <%s>\\n' "$@"''')
        for index, code in enumerate((45, 46, 47)):
            step = APT_CLEANUP_CALLS[index]
            self.env.update(TEST_FAIL_STEP=step, TEST_FAIL_STATUS=str(code))
            cleanup_calls = APT_CLEANUP_CALLS[:index + 1]
            for command in ('clean-packages', 'update-packages', 'update-system'):
                with self.subTest(command=command, step=step):
                    calls = cleanup_calls if command == 'clean-packages' else APT_UPGRADE_CALLS + cleanup_calls
                    self.run_maintenance(command, platform=('linux', 'ubuntu'), calls=calls, code=code)

    def test_ubuntu_snap_failure_propagates_to_system_refresh(self):
        self.isolate_maintenance()
        self.mock_command('snap', 'exit 99')
        snap_refresh = 'sudo <snap> <refresh>'
        self.env.update(TEST_FAIL_STEP=snap_refresh, TEST_FAIL_STATUS='38')
        self.run_maintenance(
            'update-system', platform=('linux', 'ubuntu'), code=38,
            calls=(*APT_REFRESH_CALLS, snap_refresh))

    def test_missing_plugin_config_stops_before_package_updates(self):
        self.isolate_maintenance()
        self.mock_brew()
        for filename in ('state.zsh', 'commands.zsh', 'bundles.zsh'):
            with self.subTest(filename=filename):
                config = self.shell_dir / 'runtime/plugins' / filename
                original = config.read_bytes()
                for invalid in ('absent', 'empty'):
                    with self.subTest(invalid=invalid):
                        if invalid == 'absent':
                            config.unlink()
                        else:
                            config.write_text('')
                        for command in ('update-system', 'update-user'):
                            diagnostic = self.run_maintenance(command, code=1)
                            self.assertIn('Restore it with the dotfiles installer', diagnostic)
                            self.assertNotIn('Skipping plugins', diagnostic)
                        config.write_bytes(original)
        self.assertIn('Restore it with the dotfiles installer', self.run_maintenance(
            'update-system', code=1, setup='unfunction __dotfiles_plugin_command\n'))

    def test_failed_plugin_config_load_stops_before_maintenance(self):
        self.isolate_maintenance()
        self.mock_brew()
        self.mock_command('snap', 'exit 99')
        self.mock_command('zsh', "printf '%s\\n' 'unexpected maintenance process'; exit 99")
        for manager_installed in (True, False):
            if not manager_installed:
                (self.plugin_root / 'manager').rmdir()
            for filename in ('state.zsh', 'commands.zsh', 'bundles.zsh'):
                config = self.shell_dir / 'runtime/plugins' / filename
                original = config.read_text()
                # Fail after defining the functions, including for files with an explicit return.
                if filename in ('state.zsh', 'commands.zsh'):
                    self.assertTrue(original.endswith('return 0\n'))
                    config.write_text(original.removesuffix('return 0\n') + 'return 27\n')
                else:
                    config.write_text(original + '\nreturn 27\n')
                try:
                    for command, platform in (
                        ('update-system', ('macos', '')),
                        ('update-system', ('linux', 'ubuntu')),
                        ('update-user', ('macos', '')),
                        ('install-plugins', ('macos', '')),
                    ):
                        with self.subTest(manager=manager_installed, file=filename,
                                          command=command, platform=platform):
                            diagnostic = self.run_maintenance(
                                command, platform=platform, code=1,
                                setup='source "$ZDOTDIR/.zshrc"\n[[ $? == 1 ]] || exit 90\n')
                            self.assertIn(f'could not load {config}', diagnostic)
                            self.assertIn('Restore it with the dotfiles installer', diagnostic)
                            self.assertNotIn('Skipping plugins', diagnostic)
                finally:
                    config.write_text(original)
        self.add_command('zsh')
        diagnostic = self.run_maintenance('update-user', calls=USER_UPDATE_CALLS[1:])
        self.assertIn('Skipping plugins. Run install-plugins', diagnostic)

    def test_required_modules_preflight_and_fatal_source_failure(self):
        self.isolate_startup()
        runtime = self.shell_dir / 'runtime'
        required = (
            'environment/platform.zsh', 'environment/variables.zsh',
            'plugins/prepare.zsh', 'plugins/load.zsh', 'plugins/editor.zsh',
            'completion/init.zsh', 'completion/styles.zsh',
            'terminal/settings.zsh', 'terminal/prompt.zsh', 'terminal/zle.zsh',
            'shell/options.zsh', 'shell/history.zsh', 'shell/session.zsh',
            'integrations/uv.zsh', 'integrations/python.zsh',
            'commands/maintenance.zsh', 'commands/tools.zsh', 'commands/aliases.zsh', 'commands/mc.zsh',
        )
        script = '''
source "$HOME/.zshenv"
compinit() { compdef() { :; }; }
source "$ZDOTDIR/.zshrc"
[[ $? == 1 && $_dotfiles_zsh_status == 1 ]] || exit 10
(( ! ${+_dotfiles_runtime} && ! ${+_dotfiles_stage} && ! ${+_dotfiles_startup_error} &&
   ! ${+_dotfiles_bundle_editor} && ! ${+_dotfiles_fzf_previous_chords} &&
   ! $+functions[__dotfiles_finalize_startup] )) || exit 11
[[ $1 == source ]] || (( ! ${+_SYSENV_OS} )) || exit 12
source "$ZDOTDIR/.zshrc"
[[ $? == 1 ]]
'''
        trace = self.home / 'startup-trace'
        for relative in required:
            module = runtime / relative
            original = module.read_bytes()
            for failure in ('absent', 'directory', 'empty', 'unreadable', 'source'):
                with self.subTest(module=relative, failure=failure):
                    trace.unlink(missing_ok=True)
                    try:
                        if failure == 'absent':
                            module.unlink()
                        elif failure == 'directory':
                            module.unlink()
                            module.mkdir()
                        elif failure == 'empty':
                            module.write_bytes(b'')
                        elif failure == 'unreadable':
                            module.chmod(0)
                            if os.access(module, os.R_OK):
                                continue
                        else:
                            module.write_text('false\n')
                        result = self.startup_shell(script, failure, flags='-dfic')
                        self.assertIn(str(module), result.stderr)
                        self.assertEqual(result.stderr.count(str(module)), 1)
                        self.assertIn('Restore it with the dotfiles installer', result.stderr)
                        if failure != 'source':
                            self.assertFalse(trace.exists())
                        elif trace.exists():
                            self.assertNotIn('highlighting', trace.read_text())
                    finally:
                        if module.is_dir():
                            module.rmdir()
                        elif module.exists():
                            module.chmod(0o644)
                        module.write_bytes(original)
        (runtime / required[0]).unlink()
        result = self.startup_shell('''
source "$HOME/.zshenv"
source "$ZDOTDIR/.zshrc"
[[ $? == 0 ]] && (( ! ${+_dotfiles_zsh_status} ))
''')
        self.assertEqual(result.stderr, '')

    def test_required_source_preserves_zsh_error_options_and_trap(self):
        self.isolate_startup()
        script = '''
builtin source "$HOME/.zshenv"
readonly _SYSENV_OS=linux _SYSENV_DIST=''
zstyle() {
    if [[ $1 == ':completion::complete:*' && $2 == use-cache ]]; then
        print -r -- failed-zstyle
        return 27
    fi
    if [[ $1 == ':completion::complete:*' && $2 == cache-path ]]; then
        print -r -- next-zstyle
    fi
    builtin zstyle "$@"
}
if [[ $1 == trap ]]; then
    TRAPZERR() { print -r -- "trap:$?"; }
else
    setopt "$1"
fi
builtin source "$ZDOTDIR/.zshrc"
print -r -- "startup:$?:$_dotfiles_zsh_status"
(( ! $+functions[__dotfiles_finalize_startup] )) || exit 92
builtin source "$ZDOTDIR/.zshrc"
print -r -- "reentry:$?:$_dotfiles_zsh_status"
'''
        trace = self.home / 'startup-trace'
        for option in ('err_return', 'err_exit'):
            with self.subTest(option=option):
                trace.unlink(missing_ok=True)
                result = self.startup_shell(script, option, flags='-dfic', code=27)
                self.assertEqual(result.stdout.splitlines(), ['failed-zstyle'])
                self.assertEqual(result.stderr, '')
                self.assertEqual(trace.read_text().splitlines(), ['paths', 'plugins', 'liquidprompt'])
        trace.unlink()
        result = self.startup_shell(script, 'trap', flags='-dfic')
        self.assertEqual(result.stdout.splitlines(), [
            'failed-zstyle', 'trap:27', 'next-zstyle', 'startup:0:0', 'reentry:0:0',
        ])
        self.assertEqual(result.stderr, '')
        self.assertEqual(trace.read_text().splitlines(),
                         ['paths', 'plugins', 'liquidprompt', 'autosuggestions', 'highlighting'])

    def test_reentry_before_startup_finalization(self):
        self.isolate_startup()
        settings = self.shell_dir / 'runtime/terminal/settings.zsh'
        settings.write_text('''
builtin source "$ZDOTDIR/.zshrc"
[[ $? == 1 && $_dotfiles_zsh_status == 1 ]] || return 27
print -r -- reentry >> "$HOME/startup-trace"
''' + settings.read_text())
        self.plugin_shell('''
(( startup_status == 0 && ! ${+_dotfiles_runtime} && ! ${+_dotfiles_startup_error} )) &&
    builtin source "$ZDOTDIR/.zshrc"
''')
        self.assertEqual((self.home / 'startup-trace').read_text().splitlines(),
                         ['reentry', 'paths', 'plugins', 'liquidprompt', 'autosuggestions', 'highlighting'])

    def test_interrupt_leaves_startup_sentinel_without_reinitializing(self):
        self.isolate_startup()
        stage = self.shell_dir / 'runtime/terminal/settings.zsh'
        stage.write_text('''
print -r -- startup-waiting
read -r fixture_input
return 27
''')
        tmux = self.tmux_server('interrupt')
        self.run_command(tmux + ['new-session', '-d', '-s', 'interrupt', '-x', '160', '-y', '40',
                                 self.zsh, '-dfi'])
        send = tmux + ['send-keys', '-t', 'interrupt']
        self.run_command(send + ['builtin source "$HOME/.zshenv"; builtin source "$ZDOTDIR/.zshrc"',
                                 'Enter'])
        self.tmux_wait(tmux, 'interrupt', 'startup-waiting')
        self.run_command(send + ['C-c'])
        self.run_command(send + ['builtin source "$ZDOTDIR/.zshrc"; print -r -- "reentry:$?:$_dotfiles_zsh_status"',
                                 'Enter'])
        pane = self.tmux_wait(tmux, 'interrupt', 'reentry:1:1')
        self.assertEqual(pane.count('startup-waiting'), 1, pane)
        self.assertFalse((self.home / 'startup-trace').exists())

    def test_plugin_config_failure_clears_bundles_and_keeps_completion(self):
        self.isolate_startup()
        trace = self.home / 'startup-trace'
        script = '''
source "$HOME/.zshenv"
_dotfiles_omz_root=$HOME
_dotfiles_bundle_completion='print -r -- stale-completion >> "$HOME/startup-trace"'
_dotfiles_bundle_plugins='print -r -- stale-plugins >> "$HOME/startup-trace"'
_dotfiles_bundle_editor='print -r -- stale-editor >> "$HOME/startup-trace"'
source "$ZDOTDIR/.zshrc"
[[ $? == 1 ]] &&
    (( $+functions[compdef] && $+functions[update-user] && ! ${+_dotfiles_omz_root} &&
       ! ${+_dotfiles_bundle_completion} && ! ${+_dotfiles_bundle_plugins} &&
       ! ${+_dotfiles_bundle_editor} ))
'''
        for name in ('state.zsh', 'commands.zsh', 'bundles.zsh'):
            path = self.shell_dir / 'runtime/plugins' / name
            original = path.read_bytes()
            for failure in ('absent', 'empty', 'unreadable', 'missing-functions', 'source'):
                with self.subTest(module=name, failure=failure):
                    try:
                        if failure == 'absent':
                            path.unlink()
                        elif failure == 'empty':
                            path.write_bytes(b'')
                        elif failure == 'unreadable':
                            path.chmod(0)
                            if os.access(path, os.R_OK):
                                continue
                        elif failure == 'missing-functions':
                            path.write_text('return 0\n')
                        else:
                            path.write_bytes(original.removesuffix(b'return 0\n') + b'\nreturn 27\n')
                        result = self.startup_shell(script, flags='-dfic')
                        self.assertIn('Restore it with the dotfiles installer', result.stderr)
                        self.assertFalse(trace.exists())
                        self.assertEqual(len(self.completion_dumps()), 1)
                    finally:
                        if path.exists():
                            path.chmod(0o644)
                        path.write_bytes(original)

    def test_maintenance_validation_precedes_updates_and_skips(self):
        self.isolate_maintenance()
        self.mock_brew()
        maintenance = self.shell_dir / 'runtime/plugins/maintenance.zsh'
        config = self.shell_dir / 'runtime/plugins/state.zsh'
        original = maintenance.read_bytes()
        trace = self.home / 'zsh-command-trace'
        self.mock_command('zsh', f'''
printf '<%s>\\n' "$@" >> "$HOME/zsh-command-trace"
[[ ${{FPATH+exported}} != exported ]] || exit 93
[[ "$#" == 2 && "$1" == -dfn ]] || exit 94
[[ ! -e "$HOME/interpreter-fails" ]] || exit 95
exec {shlex.quote(self.zsh)} "$@"
''')
        for failure in ('absent', 'empty', 'directory', 'unreadable', 'syntax', 'interpreter'):
            with self.subTest(failure=failure):
                try:
                    if failure == 'absent':
                        maintenance.unlink()
                    elif failure == 'empty':
                        maintenance.write_bytes(b'')
                    elif failure == 'directory':
                        maintenance.unlink()
                        maintenance.mkdir()
                    elif failure == 'unreadable':
                        maintenance.chmod(0)
                        if os.access(maintenance, os.R_OK):
                            continue
                    elif failure == 'syntax':
                        maintenance.write_text('if then\n')
                    else:
                        (self.home / 'interpreter-fails').touch()
                    (self.home / 'startup-trace').unlink(missing_ok=True)
                    trace.unlink(missing_ok=True)
                    self.plugin_shell('(( startup_status == 0 ))')
                    self.assertFalse(trace.exists())
                    self.assertIn('highlighting', (self.home / 'startup-trace').read_text())
                    for command in ('update-system', 'update-user', 'install-plugins'):
                        with self.subTest(command=command):
                            trace.unlink(missing_ok=True)
                            result = self.run_maintenance(command, code=1, setup='export FPATH\n')
                            self.assertIn(str(maintenance), result)
                            self.assertNotIn('Skipping plugins', result)
                            if failure in ('syntax', 'interpreter'):
                                self.assertIn('could not validate syntax', result)
                                self.assertEqual(trace.read_text().splitlines(), ['<-dfn>', f'<{maintenance}>'])
                            else:
                                self.assertFalse(trace.exists())
                finally:
                    if maintenance.is_dir():
                        maintenance.rmdir()
                    elif maintenance.exists():
                        maintenance.chmod(0o644)
                    maintenance.write_bytes(original)
                    (self.home / 'interpreter-fails').unlink(missing_ok=True)
        (self.plugin_root / 'manager').rmdir()
        maintenance.write_text('if then\n')
        diagnostic = self.run_maintenance('update-user', code=1)
        self.assertIn('could not validate syntax', diagnostic)
        self.assertNotIn('Skipping plugins', diagnostic)
        trace.unlink()
        # F2 must be revalidated after startup, before even attempting F3's syntax process.
        for path in (config, maintenance):
            with self.subTest(deleted=path.name):
                before = path.read_bytes()
                diagnostic = self.run_maintenance(
                    'update-system', code=1, setup=f'command rm -- {shlex.quote(str(path))}\n')
                self.assertIn(str(path), diagnostic)
                self.assertFalse(trace.exists())
                path.write_bytes(before)

    def test_partial_startup_is_reported_and_is_not_repeated(self):
        self.isolate_startup()
        self.add_command('zsh')
        run = self.run_command([self.zsh, '-dfi', '-c', '''
source "$HOME/.zshenv"
readonly _SYSENV_OS=macos _SYSENV_DIST=''
compinit() { print -r -- attempted; return 27; }
source "$ZDOTDIR/.zshrc"
[[ $? == 1 && -n $HISTFILE ]] || exit 10
(( $+functions[update-user] && $+functions[install-plugins] )) || exit 11
source "$ZDOTDIR/.zshrc"
[[ $? == 1 ]] || exit 12
update-plugins
[[ $? == 1 ]]
'''])
        self.assertEqual(run.stdout.splitlines(), ['attempted'])
        self.assertIn('completion initialization failed', run.stderr)
        self.assertIn('Antidote is missing. Run install-plugins first.', run.stderr)
        self.assertEqual((self.home / 'startup-trace').read_text().splitlines(),
                         ['paths', 'autosuggestions', 'highlighting'])

    def test_dotfiles_startup_failures_preserve_other_initialization(self):
        self.isolate_startup()
        self.add_command('zsh')
        config = self.shell_dir / 'runtime/plugins/bundles.zsh'
        original = config.read_text()
        trace = self.home / 'startup-trace'
        for failure, diagnostic, plugins in (
            ('config', 'could not load', False),
            ('data', 'could not prepare', False),
            ('cache', 'could not prepare Oh My Zsh cache', True),
            ('save', 'could not preserve user ZLE widgets', False),
            ('restore', 'could not restore user ZLE widgets', True),
            ('keypad', 'could not register the terminal keypad hooks', True),
            ('history', 'could not register the history completion widget', True),
            ('ctrl-z', 'could not register the Ctrl-Z widget', True),
        ):
            with self.subTest(failure=failure):
                trace.unlink(missing_ok=True)
                config.write_text(original + '\nreturn 27\n' if failure == 'config' else original)
                result = self.run_command([self.zsh, '-dfi', '-c', '''
source "$HOME/.zshenv"
readonly _SYSENV_OS=macos _SYSENV_DIST=''
failure=$1
case $failure in
    data)
        TERM=dumb
        ZSHDATADIR=$HOME/not-a-directory
        print -r -- fixture > "$ZSHDATADIR"
        ;;
    cache)
        ZSH_CACHE_DIR=$HOME/cache-file
        print -r -- fixture > "$ZSH_CACHE_DIR"
        ;;
    save|restore|history|ctrl-z)
        personal-widget() { return 0; }
        zle -N zle-line-init personal-widget
        zle -N zle-line-finish personal-widget
        zle() {
            case "$failure:$*" in
                'save:-A zle-line-finish _dotfiles_saved_zle-line-finish') return 27 ;;
                'restore:-A _dotfiles_saved_zle-line-init zle-line-init') return 27 ;;
                'history:-C complete-history complete-word _generic') return 27 ;;
                'ctrl-z:-N fancy-ctrl-z') return 27 ;;
            esac
            builtin zle "$@"
        }
        ;;
    keypad)
        add-zle-hook-widget() { print -r -- "$1" >> "$HOME/keypad-trace"; return 27; }
        ;;
esac
source "$ZDOTDIR/.zshrc"
[[ $? == 1 && -n $HISTFILE ]] || exit 10
(( $+functions[update-user] && $+functions[install-plugins] && $+functions[compdef] )) || exit 11
if [[ $failure == save || $failure == restore ]]; then
    zstyle -a zle-line-finish widgets finish || exit 12
    [[ $finish[1] == *:user:personal-widget ]] || exit 13
    (( ! $+widgets[_dotfiles_saved_zle-line-finish] )) || exit 14
fi
source "$ZDOTDIR/.zshrc"
[[ $? == 1 ]] || exit 15
if [[ $failure == keypad ]]; then
    update-plugins
    [[ $? == 1 ]] || exit 16
fi
''', 'startup', failure])
                self.assertIn(diagnostic, result.stderr)
                self.assertEqual(result.stderr.count(diagnostic), 1)
                stages = trace.read_text().splitlines() if trace.exists() else []
                self.assertEqual(stages.count('plugins'), int(plugins))
                self.assertEqual(stages.count('highlighting'), int(failure not in ('config', 'data')))
                if failure == 'keypad':
                    self.assertEqual((self.home / 'keypad-trace').read_text().splitlines(), ['line-finish'])
                    self.assertIn('Antidote is missing. Run install-plugins first.', result.stderr)

    def test_omz_widgets_and_completion_audit_preserve_user_state(self):
        self.isolate_startup()
        unsafe = self.work / 'unaudited'
        unsafe.mkdir()
        (unsafe / '_unsafe_fixture').write_text('#compdef unsafe_fixture\n')
        unsafe.chmod(0o777)
        self.env['TEST_UNSAFE_FPATH'] = str(unsafe)
        # Simulate OMZ's direct widgets and the path it adds with its library bundle.
        ordinary = self.fixtures / 'ordinary.zsh'
        ordinary.write_text(ordinary.read_text() + '''
zle-line-init() { print -r -- unexpected-keypad; }
zle-line-finish() { print -r -- unexpected-keypad; }
zle -N zle-line-init
zle -N zle-line-finish
zle -N self-insert unexpected-magic
zle -N bracketed-paste fixture-paste-magic
fpath+=("$ZSH/lib")
''')
        self.mock_command('fzf', '''
printf '%s\\n' 'fixture_fzf() { :; }'
for widget in completion file-widget cd-widget history-widget; do
    printf 'zle -N fzf-%s fixture_fzf\\n' "$widget"
done
''')
        (self.home / '.zshenv.local').write_text('''
fpath+=("$TEST_UNSAFE_FPATH")
zle-line-init() { print -r -- user-init; }
personal-finish() { return 0; }
personal-insert() { return 0; }
zle -N zle-line-init
zle -N zle-line-finish personal-finish
zle -N self-insert personal-insert
bindkey -M emacs '^Xd' backward-char
''')
        result = self.run_command([self.zsh, '-dic', '''
(( ! ${fpath[(Ie)$TEST_UNSAFE_FPATH]} && ! $+_comps[unsafe_fixture] )) || exit 10
zstyle -a zle-line-init widgets init || exit 11
zstyle -a zle-line-finish widgets finish || exit 12
[[ $init[1] == *:user:zle-line-init && $init[2] == *:__dotfiles_keypad_start ]] || exit 13
[[ $finish[1] == *:user:personal-finish && $finish[2] == *:__dotfiles_keypad_finish ]] || exit 14
(( $#init == 2 && $#finish == 2 )) || exit 15
[[ $(bindkey -M emacs '^Xd') == *backward-char ]] || exit 16
[[ $widgets[self-insert] == user:personal-insert &&
   $widgets[bracketed-paste] == user:fixture-paste-magic ]] || exit 17
zle-line-init
'''])
        self.assertEqual(result.stdout.strip(), 'user-init')
        (self.fixtures / 'omz/lib').chmod(0o777)
        result = self.run_command([self.zsh, '-dic', '''
(( ! ${fpath[(Ie)$ZSH/lib]} && $+functions[compdef] && $+functions[install-plugins] )) &&
    [[ $widgets[self-insert] == user:personal-insert ]]
'''])
        self.assertIn('excluded by completion security checks', result.stderr)

    def test_zdotdir_guidance_never_runs_startup_hooks(self):
        for startup in (self.home / '.zshenv.local', self.work / '.zshenv'):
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
        completion_fixture = self.fixtures / 'completion'
        completion_fixture.mkdir()
        (completion_fixture / 'compinit').write_text(
            'print -r -- compinit >> "$HOME/startup-trace"\n'
            'builtin source "$TEST_SYSTEM_COMPINIT" "$@"\n')
        self.env['TEST_COMPINIT_DIR'] = str(completion_fixture)
        (self.home / '.zshenv.local').write_text('''
for directory in "$fpath[@]"; do
    if [[ -r $directory/compinit ]]; then
        export TEST_SYSTEM_COMPINIT=$directory/compinit
        break
    fi
done
fpath=("$TEST_COMPINIT_DIR" $fpath)
''')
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
        calls = (self.home / 'startup-trace').read_text().splitlines()
        self.assertEqual(calls, ['paths', 'compinit', 'plugins', 'liquidprompt',
                                 'autosuggestions', 'highlighting'] * 6)

    def test_missing_keymap_uses_macos_terminfo(self):
        self.isolate_startup()
        self.assertFalse((self.shell_dir / '.zkbd').exists())
        self.run_command([self.zsh, '-dic', """
[[ -n ${terminfo[khome]} && ${key[Home]} == "${terminfo[khome]}" ]]
"""])

    def test_completion_uses_native_process_completion_and_keeps_registrations(self):
        self.isolate_startup()
        ps_trace = self.home / 'ps-trace'
        # Each mode prints the format of one ps implementation and, like BSD and
        # BusyBox ps, rejects the GNU options that the previous styles used.
        self.mock_command('ps', r'''
printf '%s\n' "$*" >> "$HOME/ps-trace"
case ${TEST_PS_MODE-procps} in
    bsd)
        for argument; do
            case $argument in --*|*h*) printf '%s\n' "ps: illegal option -- $argument" >&2; exit 1 ;; esac
        done
        printf '%s\n' '  PID TTY           TIME CMD' ' 4242 ttys000    0:00.01 -zsh' ' 4343 ttys000    0:00.00 fixture-bsd-process'
        ;;
    procps)
        printf '%s\n' '    PID TTY          TIME CMD' '   4242 pts/0    00:00:00 zsh' '   4444 pts/0    00:00:00 fixture-procps-process'
        ;;
    busybox)
        (( $# == 0 )) || { printf '%s\n' 'ps: invalid option' >&2; exit 1; }
        printf '%s\n' 'PID   USER     TIME  COMMAND' ' 4545 admin     0:00 fixture-busybox-process'
        ;;
esac
''')
        user = self.work / 'user completions'
        user.mkdir()
        (user / '_nproc').write_text('#compdef nproc\nREPLY=user-nproc\n')
        rgb = self.etc / 'X11/rgb.txt'
        rgb.parent.mkdir()
        script = '''
print -r -- "${_comps[ls]-none} ${_comps[nproc]-none} ${_comps[sleep]-none} ${_comps[dirname]-none}"
zstyle -L ':completion:*:*:kill:*:processes'
zstyle -L ':completion:*:processes-names'
zstyle -s ':completion:*:colors' path colors && print -r -- "colors $colors" || print -r -- 'colors default'
'''
        for name, text, present in (('native', None, False), ('user', f'fpath=({shlex.quote(str(user))} $fpath)', True)):
            with self.subTest(name=name):
                override = self.home / '.zshenv.local'
                override.unlink(missing_ok=True)
                if text is not None:
                    override.write_text(text + '\n')
                if present:
                    rgb.write_text('255 250 250\t\tsnow\n')
                else:
                    rgb.unlink(missing_ok=True)
                result = self.run_command([self.zsh, '-dic', script])
                lines = result.stdout.splitlines()
                # Commands without a completion of their own are not mapped to _gnu_generic.
                self.assertEqual(lines[0], f'_ls {"_nproc" if present else "none"} none none')
                self.assertEqual(lines[1:-1], [
                    "zstyle ':completion:*:*:kill:*:processes' list-colors '=(#b) #([0-9]#)*=0=01;31'"])
                self.assertEqual(lines[-1], f'colors {rgb}' if present else 'colors default')
        (self.home / '.zshenv.local').unlink()
        # Startup runs no process or help probe for completion.
        self.assertFalse(ps_trace.exists())

        # A real Tab completes process IDs from each ps format.
        tmux = self.tmux_server('kill')
        self.run_command(tmux + ['new-session', '-d', '-s', 'kill', '-x', '160', '-y', '40', self.zsh, '-di'],
                         timeout=5)
        for mode in ('bsd', 'procps', 'busybox'):
            with self.subTest(mode=mode):
                self.run_command(tmux + ['send-keys', '-t', 'kill', 'C-u', f'export TEST_PS_MODE={mode}', 'Enter'])
                self.tmux_complete(tmux, 'kill', 'kill ', f'fixture-{mode}-process')
                self.run_command(tmux + ['send-keys', '-t', 'kill', 'C-g', 'C-u', 'clear', 'Enter'])
        # Without ps, the shell keeps working.
        (self.bin / 'ps').unlink()
        self.run_command(tmux + ['send-keys', '-t', 'kill', 'C-u', 'hash -r', 'Enter'])
        self.tmux_complete(tmux, 'kill', 'kill ', 'kill ')
        self.run_command(tmux + ['send-keys', '-t', 'kill', 'C-g', 'C-u', 'print -r -- still-$((20+3))', 'Enter'])
        self.tmux_wait(tmux, 'kill', 'still-23')
        calls = ps_trace.read_text().splitlines()
        self.assertTrue(calls)
        self.assertFalse([call for call in calls if '--forest' in call or call.startswith('ax')], calls)

    def test_history_options_share_one_file_and_keep_user_settings(self):
        self.isolate_startup()
        history = self.home / '.zsh_data/.zsh_history'
        history.parent.mkdir(parents=True, exist_ok=True)
        history.write_text(': 1700000000:0;: earlier-entry\n')
        options = '''
print -r -- "$HISTFILE|$HISTSIZE|$SAVEHIST|${HISTCONTROL-unset}|${(t)HISTCONTROL-}"
for option in append_history share_history extended_history inc_append_history inc_append_history_time \
        hist_ignore_all_dups hist_save_no_dups hist_ignore_space; do
    [[ -o $option ]] && print -rn -- "+$option " || print -rn -- "-$option "
done
print
'''
        expected = ('+append_history +share_history +extended_history -inc_append_history '
                    '-inc_append_history_time +hist_ignore_all_dups +hist_save_no_dups +hist_ignore_space ')
        # Dotfiles no longer sets HISTCONTROL and keeps an inherited value.
        for name, environment, hstr, atuin in (
            ('default', {}, False, False),
            ('inherited HISTCONTROL', {'HISTCONTROL': 'ignoreboth'}, False, False),
            ('hstr', {}, True, False),
            ('Atuin', {}, False, True),
            ('hstr and Atuin', {}, True, True),
        ):
            with self.subTest(name=name):
                self.env.pop('HISTCONTROL', None)
                self.env.update(environment)
                if hstr:
                    self.mock_command('hstr', ':')
                else:
                    (self.bin / 'hstr').unlink(missing_ok=True)
                if atuin:
                    self.mock_command('atuin', '''
[[ "$*" == 'init zsh' ]]
printf '%s\\n' 'fixture_search() { :; }' 'zle -N atuin-search fixture_search'
''')
                else:
                    (self.bin / 'atuin').unlink(missing_ok=True)
                result = self.run_command([self.zsh, '-dic', options + """
bindkey '^R'
print -r -- "${aliases[hh]-}|${HSTR_CONFIG-}|${(t)HISTFILE}"
"""])
                binding, settings = result.stdout.splitlines()[-2:]
                self.assertEqual('atuin-search' in binding, atuin)
                self.assertEqual('hstr' in binding, hstr and not atuin)
                self.assertEqual(settings, 'hstr|hicolor,raw-history-view|scalar-export' if hstr else '||scalar')
                control = f"{environment['HISTCONTROL']}|scalar-export" if environment else 'unset|'
                self.assertEqual(result.stdout.splitlines()[:2], [f'{history}|10000|10000|{control}', expected])
        self.env.pop('HISTCONTROL', None)
        (self.bin / 'hstr').unlink(missing_ok=True)
        # A non-interactive shell leaves Zsh's defaults alone.
        result = self.run_command([self.zsh, '-dc', 'source "$ZDOTDIR/.zshrc"; ' + options])
        default = self.run_command([self.zsh, '-dfc', options])
        self.assertEqual(result.stdout.splitlines()[1], default.stdout.splitlines()[1])
        self.assertIn('-share_history', default.stdout)

    def test_shared_history(self):
        self.check_shared_history()

    def test_shared_history_with_hstr(self):
        self.mock_command('hstr', ':')
        self.check_shared_history()

    def check_shared_history(self):
        self.isolate_startup()
        history = self.plugin_root.parent / '.zsh_history'
        history.write_text(': 1700000000:0;: earlier-entry\n')

        def persisted():
            lines = history.read_text().splitlines()
            self.assertEqual(lines[0], ': 1700000000:0;: earlier-entry')
            self.assertTrue(all(line.startswith(': ') and ';' in line for line in lines), lines)
            self.assertEqual([line.split(';', 1)[1] for line in lines if line.endswith('-marker')],
                             [': first-marker', ': second-marker'])
            self.assertNotIn('space-marker', history.read_text())

        self.addCleanup(persisted)  # Runs after the writers have stopped.
        writers = self.tmux_server('history', history=True)
        for session in ('first', 'second'):
            writers.start(session)
        tmux = writers.tmux

        def run(session, line):
            self.run_command(tmux + ['send-keys', '-t', session, 'C-u', line, 'Enter'])

        for marker in ('first', 'second'):
            if marker == 'second':
                run('first', ' : space-marker')
            run('first', f': {marker}-marker')
            run('first', f'print ready-{marker}$((1+1))')
            self.tmux_wait(tmux, 'first', f'ready-{marker}2')
            self.assertIn(f';: {marker}-marker', history.read_text())
            run('second', '')
            run('second', f'm={marker}; fc -ln 1 | grep "^: $m-marker$"')
            self.tmux_wait(tmux, 'second', f': {marker}-marker')
        for session in ('first', 'second'):
            run(session, 'm=space; print hidden-$(fc -ln 1 | grep -c "$m-marker")')
            self.tmux_wait(tmux, session, 'hidden-0')
        persisted()

    def test_prompt_selection_and_idle_titles(self):
        self.isolate_startup()
        script = '''
source "$HOME/.zshenv"
readonly _SYSENV_OS=$1 _SYSENV_DIST=$2
DISABLE_AUTO_TITLE=true
PROMPT='fixture prompt' RPROMPT='fixture right prompt'
ZSH_THEME_GIT_PROMPT_PREFIX=fixture
source "$ZDOTDIR/.zshrc"
[[ $ZSH_THEME_TERM_TITLE_IDLE == '%n@%m: %~' &&
   $ZSH_THEME_TERM_TAB_TITLE_IDLE == '%2~' && $DISABLE_AUTO_TITLE == true ]] || exit 10
if [[ $3 == risto ]]; then
    [[ -o promptsubst && -z $RPROMPT && -z $ZSH_THEME_GIT_PROMPT_PREFIX &&
       $PROMPT == *'$(git_prompt_info)'* ]]
else
    [[ $PROMPT == 'fixture prompt' && $RPROMPT == 'fixture right prompt' &&
       $ZSH_THEME_GIT_PROMPT_PREFIX == fixture ]]
fi
'''
        trace = self.home / 'startup-trace'
        for os_name, distro, theme in (('macos', '', 'liquidprompt'), ('linux', 'ubuntu', 'liquidprompt'),
                                        ('linux', 'synologydsm', 'risto')):
            with self.subTest(os_name=os_name, distro=distro):
                trace.unlink(missing_ok=True)
                self.run_command([self.zsh, '-dfi', '-c', script, 'prompt', os_name, distro, theme])
                calls = trace.read_text().splitlines()
                self.assertIn('plugins', calls)
                self.assertEqual(calls.count('liquidprompt'), int(theme == 'liquidprompt'))
        startup = (self.shell_dir / 'runtime/terminal/prompt.zsh').read_text()
        self.assertNotRegex(startup, r'\bLP_[A-Z_]+\b|title-(?:preexec|precmd|set-\w+)|\btitle_functions\b')
        config = (self.home / '.config/liquidpromptrc').read_text()
        self.assertEqual(re.findall(r'^LP_COLOR_.*$', config, re.MULTILINE),
                         ['LP_COLOR_CHANGES="$YELLOW"', 'LP_COLOR_ERR="$BOLD_RED"'])

    def test_liquidprompt_path_splitting_and_function_contract(self):
        self.isolate_startup('''
        (( $+functions[_lp_path_format] )) || source "$TEST_LP_FIXTURE"
''')
        fixture = self.fixtures / 'liquidprompt.zsh'
        self.env['TEST_LP_FIXTURE'] = str(fixture)
        fixture.write_text(r'''
_LP_VERSION=(2 3 0 rc.1)
_lp_path_format() {
    (( ++fixture_calls ))
    fixture_option=$options[shwordsplit]
    fixture_args=("$@")
    local IFS=/ display_path=$PWD slashes=${PWD//[^\/]}
    local -a parts methods
    parts=($display_path)
    IFS=,
    methods=( $LP_PATH_METHOD )
    case ${methods[-1]} in
        truncate_to_last_dir) lp_path=${parts[${#slashes}+1]-} ;;
        truncate_chars_from_path_left)
            lp_path=$display_path
            (( ${#parts[@]} > 2 )) && lp_path=".../${parts[-2]}/${parts[-1]}"
            ;;
        *) lp_path=$display_path ;;
    esac
    lp_path_format="$1${lp_path}$3"
    return "$fixture_status"
}
''')
        path = self.work / 'long parent directory to shorten' / 'kept' / 'last % [dir]'
        path.mkdir(parents=True)
        self.run_command([self.zsh, '-dfi', '-c', r'''
source "$HOME/.zshenv"
readonly _SYSENV_OS=macos _SYSENV_DIST=''
cd -- "$1" || exit 10
unsetopt sh_word_split

check_path() {
    local LP_PATH_METHOD=$1 expected=$2 fixture_status=$3 inside_option=$4
    local caller_option=$options[shwordsplit] fixture_option lp_path lp_path_format
    local -i fixture_calls=0
    local -a fixture_args
    _lp_path_format 'format with spaces: *' '' 'suffix: $[x]'
    [[ $? == "$fixture_status" && $options[shwordsplit] == "$caller_option" ]] || exit 11
    [[ $fixture_calls == 1 && $fixture_option == "$inside_option" ]] || exit 12
    [[ ${#fixture_args[@]} == 3 && ${fixture_args[1]} == 'format with spaces: *' &&
       -z ${fixture_args[2]} && ${fixture_args[3]} == 'suffix: $[x]' ]] || exit 13
    [[ $lp_path == "$expected" && $lp_path_format == "format with spaces: *${expected}"'suffix: $[x]' ]] || exit 14
}

(
    source "$TEST_LP_FIXTURE"
    check_path truncate_to_last_dir '' 0 off
    check_path truncate_chars_from_path_left "$PWD" 0 off
) || exit 15

source "$ZDOTDIR/.zshrc"
source "$ZDOTDIR/.zshrc"
[[ ! -o sh_word_split ]] || exit 16
check_path truncate_to_last_dir 'last % [dir]' 0 on
check_path truncate_chars_from_path_left '.../kept/last % [dir]' 23 on
setopt sh_word_split
check_path truncate_to_last_dir 'last % [dir]' 23 on
check_path 'unknown,truncate_chars_from_path_left' '.../kept/last % [dir]' 0 on
unsetopt sh_word_split

# Manually replacing the plugin function leaves the new definition in use.
_lp_path_format() { [[ ! -o sh_word_split ]] && lp_path=reloaded; }
source "$ZDOTDIR/.zshrc"
_lp_path_format && [[ $lp_path == reloaded ]]
''', 'liquidprompt', str(path)])

    def test_liquidprompt_workaround_is_limited_to_observed_version_and_platform(self):
        self.isolate_startup()
        fixture = self.fixtures / 'liquidprompt-versions.zsh'
        fixture.write_text('''
        [[ $TEST_LP_MODE != no-plugin ]] || return 0
        case $TEST_LP_VERSION in
            unset) ;;
            empty) typeset -ga _LP_VERSION=() ;;
            scalar) typeset -g _LP_VERSION='2 3 0 rc.1' ;;
            *) typeset -ga _LP_VERSION=("${(@s:|:)TEST_LP_VERSION}") ;;
        esac
        [[ $TEST_LP_MODE != no-function ]] || return 0
        _lp_path_format() { print -r -- "$options[shwordsplit]"; }
        typeset -g fixture_original=${functions[_lp_path_format]}
        if [[ $TEST_LP_MODE == copy-fails ]]; then
            functions() { fixture_copy_attempted=yes; return 1; }
        fi
''')
        self.env['TEST_LP_VERSION_FIXTURE'] = str(fixture)
        script = '''
source "$HOME/.zshenv"
readonly _SYSENV_OS=$1 _SYSENV_DIST=$2
unsetopt sh_word_split
source "$TEST_LP_VERSION_FIXTURE"
source "$ZDOTDIR/.zshrc"
[[ ! -o sh_word_split ]] || exit 10
if [[ $TEST_LP_MODE == no-plugin || $TEST_LP_MODE == no-function ]]; then
    (( ! $+functions[_lp_path_format] && ! $+functions[_dotfiles_lp_path_format_original] ))
    exit $?
fi
if [[ $TEST_LP_MODE == copy-fails ]]; then
    [[ $fixture_copy_attempted == yes ]] || exit 11
fi
if [[ $3 == on ]]; then
    (( $+functions[_dotfiles_lp_path_format_original] )) || exit 12
else
    (( ! $+functions[_dotfiles_lp_path_format_original] )) || exit 13
    [[ ${functions[_lp_path_format]} == "$fixture_original" ]] || exit 14
fi
_lp_path_format
'''
        affected = '2|3|0|rc.1'
        cases = [
            (version, 'load', 'macos', '', 'off')
            for version in ('2|3|0|rc.2', '2|3|0', '2|3|1', '2|2|1', '2|4|0', '3|0|0',
                            'unset', 'empty', 'scalar', '2.3|0|rc|1', '2|3|0 rc.1')
        ] + [
            (affected, 'load', 'macos', '', 'on'),
            (affected, 'load', 'linux', 'ubuntu', 'on'),
            (affected, 'load', 'linux', 'synologydsm', 'off'),
            (affected, 'no-function', 'macos', '', ''),
            (affected, 'no-plugin', 'macos', '', ''),
            (affected, 'copy-fails', 'macos', '', 'off'),
        ]
        for version, mode, os_name, distro, expected in cases:
            with self.subTest(version=version, mode=mode, os_name=os_name, distro=distro):
                self.env.update(TEST_LP_VERSION=version, TEST_LP_MODE=mode)
                run = self.run_command([self.zsh, '-dfi', '-c', script, 'liquidprompt',
                                        os_name, distro, expected])
                self.assertEqual(run.stdout.strip(), expected, run.stderr)

    def test_risto_expands_git_status_exit_code_jobs_and_truncated_path(self):
        self.isolate_startup()
        self.mock_command('stty', ':')
        self.mock_command('git', 'touch "$HOME/unexpected-git-call"; exit 99')
        self.env['LANG'] = 'en_US.UTF-8'
        path = self.home / ('界' * 30) / 'tail'
        path.mkdir(parents=True)
        trace = self.home / 'git-prompt-calls'
        trace.touch()
        script = r'''
source "$HOME/.zshenv"
readonly _SYSENV_OS=linux _SYSENV_DIST=synologydsm
source "$ZDOTDIR/.zshrc"
unsetopt BGNICE
cd "$HOME" || exit 10
print -rP -- '%(!.privileged.regular)|%n|%m'

# No function, as when the Git library is unavailable.
print -rP -- "$PROMPT<input>"
(exit 127); print -rP -- "$PROMPT<input>"
git_prompt_info() {
    print -r -- "${mode:-empty}" >> "$HOME/git-prompt-calls"
    local branch state=$ZSH_THEME_GIT_PROMPT_CLEAN
    case $mode in
        clean) branch=main ;;
        lookalike) branch='topic%F{red}*%f' ;;
        dirty) branch='topic%n'; state=$ZSH_THEME_GIT_PROMPT_DIRTY ;;
        *) return 23 ;;
    esac
    print -rn -- "${ZSH_THEME_GIT_PROMPT_PREFIX}${branch//\%/%%}${state}${ZSH_THEME_GIT_PROMPT_SUFFIX}"
    return 23
}
:; print -rP -- "$PROMPT<input>"
(exit 41); print -rP -- "$PROMPT<input>"
mode=clean
:; print -rP -- "$PROMPT<input>"
(exit 42); print -rP -- "$PROMPT<input>"
mode=lookalike
:; print -rP -- "$PROMPT<input>"
mode=dirty
:; print -rP -- "$PROMPT<input>"
(exit 127); print -rP -- "$PROMPT<input>"
cd "$1" || exit 11
"$2" 30 </dev/null >/dev/null 2>&1 &
job1=$!
"$2" 30 </dev/null >/dev/null 2>&1 &
job2=$!
(exit 127); print -rP -- "$PROMPT<input>"
kill $job1 $job2
wait $job1 $job2 2>/dev/null

# Exercise the true branch on regular-user hosts using a true native condition.
if [[ $(print -P '%(!.yes.no)') == no ]]; then
    psvar[1]=privileged
    PROMPT=${PROMPT//'%(!.'/'%(1V.'}
fi
cd "$HOME" || exit 12
mode=empty
:; print -rP -- "$PROMPT<input>"
mode=dirty
(exit 127); print -rP -- "$PROMPT<input>"
'''
        # Track named ANSI foregrounds and bold, independent of the terminal palette.
        red, green, yellow, blue, default = 31, 32, 33, 34, 39

        def styled_runs(line):
            foreground, bold = default, False
            runs = []
            for part in re.split(r'(\x1b\[[0-9;]*m)', line.replace('\x1b(B', '')):
                if part.startswith('\x1b['):
                    for sgr in map(int, (part[2:-1] or '0').split(';')):
                        if sgr == 0:
                            foreground, bold = default, False
                        elif sgr in (1, 22):
                            bold = sgr == 1
                        else:
                            self.assertIn(sgr, (red, green, yellow, blue, default))
                            foreground = sgr
                elif part:
                    runs.extend((char, foreground, bold) for char in part)
            return runs

        cases = (
            ('no Git function', {}),
            ('no Git function and failure', {'status': 127}),
            ('no Git information', {}),
            ('no Git information and failure', {'status': 41}),
            ('clean', {'branch': 'main'}),
            ('clean and failure', {'branch': 'main', 'status': 42}),
            ('dirty suffix lookalike', {'branch': 'topic%F{red}*%f'}),
            ('dirty', {'branch': 'topic%n*', 'dirty': True}),
            ('dirty and failure', {'branch': 'topic%n*', 'dirty': True, 'status': 127}),
            ('jobs, dirty and failure', {'branch': 'topic%n*', 'dirty': True, 'status': 127,
                                         'jobs': 2, 'directory': '…' + '界' * 13 + '/tail'}),
            ('privileged', {'root': True}),
            ('privileged, dirty and failure', {'branch': 'topic%n*', 'dirty': True, 'status': 127,
                                               'root': True}),
        )

        def check_prompt(line, *, branch='', dirty=False, status=0, jobs=0, directory='~', root=False):
            root = root or privilege == 'privileged'
            segments = [('[', default, False), (user, yellow if root else default, root),
                        ('@', default, False), (host, blue if ssh else default, False),
                        (f':{directory}] ', default, False)]
            if jobs:
                segments.extend([(f'J:{jobs}', yellow, True), (' ', default, False)])
            if branch:
                segments.extend([(branch, yellow if dirty else green, False), (' ', default, False)])
            if status:
                segments.extend([(str(status), red, True), (' ', default, False)])
            marker = '#' if root else ('±' if branch else '❯')
            segments.extend([(marker, red if root else default, True), (' <input>', default, False)])
            expected = [(char, foreground, bold) for part, foreground, bold in segments for char in part]
            self.assertEqual(styled_runs(line), expected)

        for ssh in (False, True):
            if ssh:
                self.env['SSH_CONNECTION'] = '192.0.2.1 52000 192.0.2.2 22'
            trace.write_text('')
            result = self.run_command([self.zsh, '-dfi', '-c', script, 'prompt', str(path),
                                       self.require_command('sleep')])
            self.assertEqual(result.stderr, '')
            identity, *lines = result.stdout.splitlines()
            privilege, user, host = identity.split('|')
            self.assertEqual(len(lines), len(cases), result.stdout)
            for line, (case, attributes) in zip(lines, cases):
                with self.subTest(ssh=ssh, case=case):
                    check_prompt(line, **attributes)
            self.assertEqual(trace.read_text().splitlines(),
                             ['empty', 'empty', 'clean', 'clean', 'lookalike', 'dirty', 'dirty',
                              'dirty', 'empty', 'dirty'])
            self.assertFalse((self.home / 'unexpected-git-call').exists())

    def test_missing_loader_and_changed_completion_paths(self):
        self.isolate_startup(loader=False)
        self.assertFalse(self.plugin_root.exists())
        (self.bin / 'git').unlink()
        legacy = self.plugin_root.parent / '.zcompdump'
        legacy.parent.mkdir()
        legacy.write_text('legacy dump')
        for directory, function in ((self.work / 'initial', '_initial'), (self.work / 'other', '_other')):
            directory.mkdir()
            (directory / function).write_text('#compdef dotfiles_fixture\n')
        self.env['TEST_FPATH'] = str(self.work / 'initial')
        (self.home / '.zshenv.local').write_text('fpath=("$TEST_FPATH" $fpath)\n')
        script = '''
[[ $options[interactive] == on && -n $HISTFILE ]] || exit 10
[[ ${_comps[dotfiles_fixture]} == "$1" && ${_comps[itp]} == __itp_completion ]] || exit 11
(( $+functions[install-plugins] && $+functions[update-plugins] &&
   $+functions[update-themes] && $+functions[refresh-ls-colors] )) || exit 12
[[ $(bindkey '^Z') == *fancy-ctrl-z ]] || exit 13
[[ "$skip_global_compinit" == 1 ]] || exit 14
for old in system-refresh local-refresh package-refresh lscolors-refresh \
    __dotfiles_update_lscolors system-clean package-cleanup python-package-refresh; do
    if whence "$old" >/dev/null; then exit 15; fi
done
'''
        dumps = set()
        initial_dump = None
        for function, flags in (('_initial', '-dic'), ('_initial', '-dlic'), ('_other', '-dic')):
            with self.subTest(function=function, flags=flags):
                if function == '_other':
                    self.env['TEST_FPATH'] = str(self.work / 'other')
                if flags == '-dlic':
                    # Force Zsh to regenerate the selected dump in its native format.
                    dump = legacy.parent / next(iter(dumps))
                    contents = re.sub(rb'^#files: \d+', b'#files: 0', dump.read_bytes())
                    self.assertTrue(contents.startswith(b'#files: 0'))
                    dump.write_bytes(contents)
                result = self.run_command([self.zsh, flags, script, 'completion', function])
                self.assertIn('Run install-plugins', result.stderr)
                current = set(self.completion_dumps())
                if function == '_initial':
                    self.assertEqual(len(current), 1)
                    initial_dump = legacy.parent / next(iter(current))
                    if dumps:
                        self.assertEqual(current, dumps)
                        self.assertNotIn(b'#files: 0\t', dump.read_bytes().splitlines()[0])
                else:
                    self.assertEqual(len(current), 2)
                    self.assertLess(dumps, current)
                dumps = current
        foreign = self.work / 'foreign-dump'
        foreign.write_text('exit 93\n')
        initial_dump.unlink()
        initial_dump.symlink_to(foreign)
        self.env['TEST_FPATH'] = str(self.work / 'initial')
        self.run_command([self.zsh, '-dic', script, 'completion', '_initial'])
        self.assertTrue(initial_dump.is_symlink())
        self.assertEqual(foreign.read_text(), 'exit 93\n')
        self.assertEqual(legacy.read_text(), 'legacy dump')
        self.assertFalse(self.plugin_root.exists())
        self.run_command([self.zsh, '-dc', '(( ! $+functions[install-plugins] && ! $+functions[compdef] ))'])

    def test_rejected_loader_does_not_evaluate_any_bundle(self):
        self.isolate_startup()
        loader = self.plugin_loader
        original = loader.read_bytes()
        suspect = self.fixtures / 'external-loader'
        suspect.write_bytes(original)
        for invalid in ('incomplete', 'symlink', 'directory', 'absent'):
            with self.subTest(invalid=invalid):
                loader.unlink()
                if invalid == 'incomplete':
                    loader.write_bytes(b'\n'.join(original.splitlines()[:3]) + b'\n')
                elif invalid == 'symlink':
                    loader.symlink_to(suspect)
                elif invalid == 'directory':
                    loader.mkdir()
                try:
                    result = self.plugin_shell('''
(( startup_status == 0 && $+functions[compdef] && $+functions[update-user] &&
   ! ${+_dotfiles_bundle_editor} && ! ${+_dotfiles_bundle_plugins} ))
''')
                    self.assertIn('loader missing or incompatible', result.stderr)
                    self.assertFalse((self.home / 'startup-trace').exists())
                    self.assertEqual(suspect.read_bytes(), original)
                finally:
                    if invalid == 'directory':
                        loader.rmdir()
                    else:
                        loader.unlink(missing_ok=True)
                    loader.write_bytes(original)

    def test_completion_cache_rejects_unsafe_dump_and_compiled_dump(self):
        self.isolate_startup(loader=False)
        data = self.plugin_root.parent
        self.plugin_root.mkdir(parents=True)
        dump = data / '.zcompdump-dotfiles.123.456'
        compiled = dump.with_suffix(dump.suffix + '.zwc')
        lock = self.plugin_root / 'maintenance.lock'
        foreign = self.fixtures / 'untouched'
        foreign.write_text('fixture\n')
        self.mock_command('cksum', 'printf "%s\\n" "$TEST_CHECKSUM"')
        self.env['TEST_CHECKSUM'] = '123 456'
        script = '''
source "$HOME/.zshenv"
compinit() { print -r -- "$@"; compdef() { :; }; }
builtin source "$ZDOTDIR/.zshrc" && builtin source "$ZDOTDIR/.zshrc"
'''
        self.assertEqual(self.startup_shell(script, flags='-dfic').stdout.splitlines(),
                         [f'-i -d {dump}'])
        for path in (dump, compiled):
            path.write_text('user-owned cache fixture\n')
            self.assertEqual(path.stat().st_uid, os.geteuid())
        self.assertEqual(self.startup_shell(script, flags='-dfic').stdout.splitlines(),
                         [f'-i -d {dump}'])
        for path in (dump, compiled):
            self.assertEqual(path.read_text(), 'user-owned cache fixture\n')
            path.unlink()
        for path, kind in ((dump, 'directory'), (dump, 'link'),
                           (compiled, 'directory'), (compiled, 'link'), (lock, 'directory'), (lock, 'link')):
            with self.subTest(path=path, kind=kind):
                if kind == 'directory':
                    path.mkdir()
                else:
                    path.symlink_to(foreign if path != lock else self.fixtures / 'missing')
                try:
                    self.assertEqual(self.startup_shell(script, flags='-dfic').stdout.splitlines(), ['-i -D'])
                    self.assertEqual(foreign.read_text(), 'fixture\n')
                    self.assertTrue(path.is_dir() if kind == 'directory' else path.is_symlink())
                finally:
                    if kind == 'directory':
                        path.rmdir()
                    else:
                        path.unlink()
        self.env['TEST_CHECKSUM'] = '123 not-a-length'
        self.assertEqual(self.startup_shell(script, flags='-dfic').stdout.splitlines(), ['-i -D'])
        (self.bin / 'cksum').unlink()
        self.assertEqual(self.startup_shell(script, flags='-dfic').stdout.splitlines(), ['-i -D'])

    def test_standalone_uses_one_declaration_evaluation_and_metadata_snapshot(self):
        self.mock_antidote()
        plugins = self.shell_dir / 'runtime/plugins'
        bundles = plugins / 'bundles.zsh'
        state = plugins / 'state.zsh'
        trace = self.home / 'declaration-trace'
        with bundles.open('a') as stream:
            stream.write('''
if [[ ! -o interactive ]]; then
    print -r -- "bundles:$ZSH_EVAL_CONTEXT" >> "$HOME/declaration-trace"
    [[ ! -e $lock && ${(t)FPATH} != *export* ]] || return 98
    print -r -- '# modified' 'after declaration read' >> "$config/bundles.zsh"
fi
''')
        state.write_text('''
[[ -o interactive ]] || print -r -- "state:$ZSH_EVAL_CONTEXT" >> "$HOME/declaration-trace"
''' + state.read_text())
        result = self.plugin_shell('''
__fixture_metadata() {
    local REPLY
    __dotfiles_plugins_metadata "$(<"$ZDOTDIR/runtime/plugins/bundles.zsh")"
    print -r -- "$REPLY"
}
__fixture_metadata
export FPATH
install-plugins
''')
        self.assertEqual(trace.read_text().splitlines(), ['state:toplevel:file', 'bundles:toplevel:eval'])
        self.assertEqual(self.plugin_loader.read_text().splitlines()[0], result.stdout.splitlines()[0])
        self.assertNotIn('modified after declaration read', result.stdout)
        self.assertTrue(bundles.read_text().endswith('# modified after declaration read\n'))
        self.assertIn('loader missing or incompatible', self.plugin_shell('(( startup_status == 0 ))').stderr)

    def test_local_environment_is_optional_and_uses_only_the_current_path(self):
        legacy = self.home / '.zshenv.path'
        legacy.write_text('print -ru2 -- fixture-legacy; export FIXTURE_LEGACY=1\n')
        before = snapshot_tree(self.home)
        result = self.startup_shell('''
source "$HOME/.zshenv"
(( ! ${+FIXTURE_LEGACY} && ! ${+FIXTURE_LOCAL} ))
''')
        self.assertEqual(result.stderr, '')
        self.assertEqual(snapshot_tree(self.home), before)
        extension = self.fixtures / 'local-environment'
        extension.write_text('(( ++FIXTURE_LOCAL )); export FIXTURE_LOCAL\n')
        (self.home / '.zshenv.local').symlink_to(extension)
        self.startup_shell('''
source "$HOME/.zshenv"
source "$HOME/.zshenv"
[[ $FIXTURE_LOCAL == 1 ]] && (( ! ${+FIXTURE_LEGACY} ))
''')
        before = snapshot_tree(self.home)
        self.run_installer('zsh', '--force')
        self.assertEqual(snapshot_tree(self.home), before)

    def mock_antidote(self):
        self.isolate_startup(loader=False)
        self.add_command('zsh')
        self.env['TEST_ANTIDOTE'] = str(self.fixtures / 'antidote.zsh')
        self.env['TEST_PLUGIN_FAILURE'] = ''
        self.env['TEST_GIT_VERSION'] = '2.29.0'
        manager_source = self.fixtures / 'antidote.zsh'
        manager_source.write_text(r'''
print -r -- 'manager sourced' >> "$HOME/maintenance-trace"
antidote() {
    print -r -- "$1" >> "$HOME/maintenance-trace"
    zstyle -t ':antidote:snapshot:automatic' enabled && return 70
    [[ $ANTIDOTE_CONFIG == /dev/null && $ANTIDOTE_HOME == "$HOME/.zsh_data/antidote/repos" ]] || return 71
    case $1 in
        --version) return 0 ;;
        path)
            [[ -d "$ANTIDOTE_HOME/$2" ]] || return 71
            print -r -- "$ANTIDOTE_HOME/$2"
            return 0
            ;;
        update)
            if [[ $TEST_PLUGIN_FAILURE == update ]]; then return 42; fi
            if [[ -d $ANTIDOTE_HOME/trapd00r/LS_COLORS ]]; then
                print -r -- updated >> "$ANTIDOTE_HOME/trapd00r/LS_COLORS/update-trace"
            fi
            return 0
            ;;
    esac
    local line repo subdir entry kind condition pre post arg
    local -a args
    while IFS= read -r line; do
        args=(${(z)line})
        repo="$ANTIDOTE_HOME/${args[1]}"
        kind=source
        subdir= condition= pre= post=
        # Like Antidote, a later annotation of the same name wins.
        for arg in "${args[@]:1}"; do
            case $arg in
                path:*) subdir=/${arg#path:} ;;
                kind:*) kind=${arg#kind:} ;;
                conditional:*) condition=${arg#conditional:} ;;
                pre:*) pre=${arg#pre:} ;;
                post:*) post=${arg#post:} ;;
            esac
        done
        entry="${repo}${subdir}"
        entry=${entry%/.}
        print -r -- "$line" >> "$HOME/bundles-trace"
        if [[ $kind == (clone|fpath) ]]; then
            mkdir -p -- "$entry" || return 72
            if [[ $entry == */ollama_zsh_completion && $TEST_PLUGIN_FAILURE != missing-ollama ]]; then
                print -r -- '#compdef ollama' > "$entry/_ollama"
            elif [[ $kind == clone && $TEST_PLUGIN_FAILURE != broken-checkout ]]; then
                mkdir -p -- "$entry/.git"
                print -r -- fixture > "$entry/.git/HEAD"
            fi
        elif [[ $entry == */lib ]]; then
            print -r -- 'print -r -- first >>| "$HOME/library-trace"; typeset -g fixture_library=ready' > "$entry/first.zsh"
            print -r -- '[[ $fixture_library == ready ]] && print -r -- last >>| "$HOME/library-trace"' > "$entry/last.zsh"
        elif [[ $entry == */lscolors.sh ]]; then
            if [[ $TEST_PLUGIN_FAILURE == lscolors-bundle ]]; then return 74; fi
            mkdir -p -- "$repo" || return 73
            if [[ $TEST_PLUGIN_FAILURE != lscolors-target ]]; then
                print -rl -- 'export LS_COLORS="di=38;5;30:*.py=38;5;41"' \
                    'print -r -- sourced >> "$HOME/lscolors-trace"' > "$entry"
            fi
        elif [[ $TEST_PLUGIN_FAILURE != missing-file || $entry != *zsh-autosuggestions.zsh ]]; then
            mkdir -p -- "${entry:h}" || return 73
            case $entry in
                *zsh-autosuggestions.zsh) print -r -- '[[ -z ${TEST_FAILED_EDITOR-} ]] || return 23' > "$entry" ;;
                *zsh-syntax-highlighting.zsh) print -r -- 'typeset -gi fixture_highlight_loaded=1' > "$entry" ;;
                *) print -r -- ':' > "$entry" ;;
            esac
        fi
        if [[ $TEST_PLUGIN_FAILURE == syntax && $entry == *zsh-autosuggestions.zsh ]]; then
            print -r -- 'if ('
            return 0
        fi
        [[ $kind != clone ]] || continue
        # Antidote 2.4 places the hooks inside the condition, around the load script.
        [[ -z $condition ]] || print -r -- "if $condition; then"
        [[ -z $pre ]] || print -r -- "$pre"
        if [[ $kind == fpath || $entry == */lib ]]; then
            print -r -- 'fpath+=('${(q)entry}')'
        fi
        if [[ $kind == source ]]; then
            if [[ $entry == */lib ]]; then
                print -rl -- "source ${(q)entry}/first.zsh" "source ${(q)entry}/last.zsh"
            else
                print -r -- "source ${(q)entry}"
            fi
        fi
        [[ -z $post ]] || print -r -- "$post"
        [[ -z $condition ]] || print -r -- fi
    done
}
''')
        self.mock_command('git', '''
printf '%s\\n' "$*" >> "$HOME/git-trace"
case $1 in
    --version) printf 'git version %s\\n' "$TEST_GIT_VERSION" ;;
    clone)
        printf '%s\\n' clone >> "$HOME/maintenance-trace"
        test "$2" = --depth=1
        test "$3" = https://github.com/mattmc3/antidote.git
        mkdir -p "$4/.git" "$4/functions"
        touch "$4/functions/antidote-update"
        cp "$TEST_ANTIDOTE" "$4/antidote.zsh"
        ;;
    -C) test "$3 $4 $5" = 'rev-parse --verify HEAD' ;;
    --git-dir=*) test "$2 $3 $4 $5" = 'rev-parse --verify --quiet HEAD^{commit}' &&
        test -f "${1#--git-dir=}/HEAD" ;;
    *) exit 99 ;;
esac
''')

    def plugin_shell(self, code, status=0, *, platform='macos', dist=''):
        setup = '''
fixture_path=$PATH
source "$HOME/.zshenv"
path=("$fixture_path")
readonly _SYSENV_OS=$1 _SYSENV_DIST=$2
source "$ZDOTDIR/.zshrc"
startup_status=$?
'''
        return self.run_command([self.zsh, '-dfi', '-c', setup + code, 'maintenance', platform, dist], code=status)

    def test_lscolors_uses_antidote_maintenance_and_runtime_terminfo(self):
        self.mock_antidote()
        shell = self.plugin_shell
        # Feed Zsh deterministic capabilities, independent of the host's database.
        (self.home / '.zshenv.local').write_text('''
# Disable the system's implicit autoload of the terminfo parameter.
builtin zmodload -Fa zsh/terminfo -p:terminfo
zmodload() {
    if [[ $# != 1 || $1 != zsh/terminfo ]]; then
        builtin zmodload "$@"
        return $?
    fi
    case $TERM in
        dotfiles-256) typeset -gA terminfo=(colors 256 khome fixture-home smkx start rmkx finish) ;;
        dotfiles-8) typeset -gA terminfo=(colors 8 khome fixture-home smkx start rmkx finish) ;;
        dotfiles-failed) return 1 ;;
        *) typeset -gA terminfo=() ;;
    esac
}
''')
        keys = '''
[[ $(bindkey fixture-home) == *beginning-of-line ]] &&
    [[ $(__dotfiles_keypad_start) == start && $(__dotfiles_keypad_finish) == finish ]] &&
    zstyle -a zle-line-init widgets init && [[ $init[1] == *:__dotfiles_keypad_start ]] &&
    zstyle -a zle-line-finish widgets finish && [[ $finish[1] == *:__dotfiles_keypad_finish ]]
'''
        self.env['TERM'] = 'dotfiles-256'
        result = shell('(( startup_status == 0 && $+functions[compdef] )) || exit 10\n' + keys)
        self.assertIn('loader missing or incompatible', result.stderr)
        git_trace = self.home / 'git-trace'
        self.assertFalse(git_trace.exists())

        legacy = self.plugin_root.parent / 'LS_COLORS'
        (legacy / '.git').mkdir(parents=True)
        (legacy / '.git/HEAD').write_text('ref: refs/heads/local\n')
        (legacy / 'LS_COLORS').write_text('DIR 01;33 # local edit\n')
        original = snapshot_tree(legacy)

        self.env['TERM'] = 'dumb'
        shell('install-plugins')
        checkout = self.plugin_root / 'repos/trapd00r/LS_COLORS'
        self.assertTrue((checkout / 'lscolors.sh').is_file())
        shell('update-plugins')
        self.assertEqual((checkout / 'update-trace').read_text(), 'updated\n')
        declaration = 'trapd00r/LS_COLORS path:lscolors.sh conditional:__dotfiles_lscolors'
        self.assertEqual((self.home / 'bundles-trace').read_text().splitlines().count(declaration), 2)

        published = self.plugin_loader.read_bytes()
        maintenance = (self.home / 'maintenance-trace').read_bytes()
        git_calls = git_trace.read_bytes()
        source_trace = self.home / 'lscolors-trace'
        self.assertFalse(source_trace.exists())
        self.env['LS_COLORS'] = 'di=01;33'
        for term in ('dumb', 'dotfiles-8', 'dotfiles-unknown', 'dotfiles-failed'):
            with self.subTest(term=term):
                self.env['TERM'] = term
                script = '''
(( startup_status == 0 )) && [[ $LS_COLORS == 'di=01;33' ]] || exit 11
zstyle -a ':completion:fixtures' list-colors colors && [[ $colors[1] == 'di=01;33' ]]
'''
                if term == 'dotfiles-8':
                    script = script.rstrip() + ' || exit 12\n' + keys
                result = shell(script)
                self.assertEqual(result.stderr, '')
                self.assertFalse(source_trace.exists())

        self.env['TERM'] = 'dotfiles-256'
        shell('''
(( startup_status == 0 && ! $+commands[dircolors] && ! $+commands[gdircolors] )) || exit 13
[[ $(command env | command grep '^LS_COLORS=') == 'LS_COLORS=di=38;5;30:*.py=38;5;41' ]] || exit 14
zstyle -a ':completion:fixtures' list-colors colors || exit 15
[[ $colors[1] == 'di=38;5;30' && $colors[2] == '*.py=38;5;41' && ${#colors} == 2 ]] || exit 16
source "$ZDOTDIR/.zshrc" && LS_COLORS=child command zsh -dic '[[ $LS_COLORS == "di=38;5;30:*.py=38;5;41" ]]'
''')
        self.assertEqual(source_trace.read_text().splitlines(), ['sourced', 'sourced'])

        config = self.shell_dir / 'runtime/plugins/bundles.zsh'
        with config.open('a') as stream:
            stream.write('\n# Mismatched declarations\n')
        result = shell('(( startup_status == 0 )) && [[ $LS_COLORS == "di=01;33" ]] || exit 17\n' + keys)
        self.assertIn('loader missing or incompatible', result.stderr)
        with config.open('a') as stream:
            stream.write('return 27\n')
        result = shell('(( startup_status == 1 )) && [[ $LS_COLORS == "di=01;33" ]] || exit 18\n' + keys)
        self.assertIn('could not load', result.stderr)
        self.assertEqual(source_trace.read_text().splitlines(), ['sourced', 'sourced'])
        self.assertEqual(snapshot_tree(legacy), original)
        self.assertEqual(git_trace.read_bytes(), git_calls)
        self.assertEqual((self.home / 'maintenance-trace').read_bytes(), maintenance)
        self.assertEqual(self.plugin_loader.read_bytes(), published)

    def test_vivid_refresh_fallback_and_post_mise_selection(self):
        self.mock_antidote()
        (self.bin / 'python3').symlink_to(sys.executable)
        cache = self.xdg / 'data/dotfiles/themes/vivid/ls-colors'
        local_config = self.home / '.zshenv.local'
        local_config.write_text("""
builtin zmodload -Fa zsh/terminfo -p:terminfo
zmodload() {
    if [[ $# == 1 && $1 == zsh/terminfo ]]; then
        typeset -gA terminfo=(colors "${TEST_COLORS:-256}")
    else
        builtin zmodload "$@"
    fi
}
""")
        self.env['TEST_COLORS'] = '256'
        self.plugin_shell('install-plugins')
        trace = self.home / 'vivid-calls'
        self.env['TEST_VIVID_TRACE'] = str(trace)
        vivid = self.mock_command('vivid', r'''[[ $MISE_AUTO_INSTALL == false && $MISE_OFFLINE == true && $HOME != "$TEST_ACTUAL_HOME" ]]
printf '%s\n' "$*" >> "$TEST_VIVID_TRACE"
case "$*" in
    --help) printf '%s\n' '--color-mode 24-bit 8-bit' ;;
    themes) printf '%s\n' catppuccin-mocha ;;
    '--color-mode 24-bit generate catppuccin-mocha') printf '%s\n' 'di=0;38;2;1;2;3' ;;
    '--color-mode 8-bit generate catppuccin-mocha')
        [[ ${TEST_VIVID_FAIL:-0} == 0 ]] || exit "$TEST_VIVID_FAIL"
        printf '%s\n' "${TEST_INDEXED:-di=0;38;5;123}"
        ;;
    *) exit 90 ;;
esac
''')
        self.env['TEST_ACTUAL_HOME'] = str(self.home)
        self.assertFalse(cache.exists())
        self.assertFalse(trace.exists())
        self.assertIn('updated', self.plugin_shell('refresh-ls-colors').stdout)
        original = snapshot_tree(cache.parent)
        self.assertEqual(trace.read_text().splitlines(), [
            '--help', 'themes', '--color-mode 24-bit generate catppuccin-mocha',
            '--color-mode 8-bit generate catppuccin-mocha',
        ])
        self.assertIn('unchanged', self.plugin_shell('refresh-ls-colors').stdout)
        self.assertEqual(snapshot_tree(cache.parent), original)
        for failure, output in [('9', ''), ('0', 'di=0;38;2;1;2;3'), ('0', 'di=0;38;5;256'),
                                ('0', 'bad value')]:
            with self.subTest(failure=failure, output=output):
                self.env.update(TEST_VIVID_FAIL=failure, TEST_INDEXED=output)
                self.plugin_shell('refresh-ls-colors', 1)
                self.assertEqual(snapshot_tree(cache.parent), original)
        self.env.pop('TEST_VIVID_FAIL')
        self.env.pop('TEST_INDEXED')
        previous_calls = trace.read_bytes()
        verify = """
[[ ${LS_COLORS-unset} == "$EXPECTED_LS" ]] || exit 51
zstyle -a ':completion:fixture' list-colors colors || exit 52
[[ "${(j.:.)colors}" == "${EXPECTED_LS#unset}" ]] || exit 53
zstyle -a ':completion:x:y:-command-:anything' list-colors command_style || exit 54
[[ -z $command_style ]] || exit 55
"""
        managed = 'di=0;38;5;123'
        fallback = 'di=38;5;30:*.py=38;5;41'
        self.env['EXPECTED_LS'] = managed
        self.plugin_shell(verify)
        self.env.update(TEST_COLORS='16777216', EXPECTED_LS='di=0;38;2;1;2;3')
        self.plugin_shell(verify)
        self.env.update(TEST_COLORS='256', TMUX='fixture', SSH_CONNECTION='fixture', EXPECTED_LS=managed)
        self.plugin_shell(verify)
        moved = vivid.with_name('vivid-disabled')
        vivid.rename(moved)
        self.env.update(EXPECTED_LS=fallback, LS_COLORS=managed)
        self.plugin_shell(verify)
        self.assertEqual(snapshot_tree(cache.parent), original)
        shims = self.work / 'shims'
        shims.mkdir()
        (shims / 'vivid').symlink_to(moved)
        self.env['MISE_SHIMS_DIR'] = str(shims)
        self.env['TEST_SHIMS'] = str(shims)
        with local_config.open('a') as stream:
            stream.write('path=("$TEST_SHIMS" $path)\n')
        self.plugin_shell(verify)
        self.assertIn('skipped', self.plugin_shell('refresh-ls-colors').stdout)
        # The final stage must see an executable added after plugin/completion setup.
        late = self.work / 'late-bin'
        late.mkdir()
        moved.rename(late / 'vivid')
        self.env.update(TEST_LATE=str(late), EXPECTED_LS=managed)
        (self.shell_dir / 'runtime/integrations/python.zsh').write_text('path=("$TEST_LATE" $path)\n')
        self.plugin_shell(verify)
        self.assertEqual(trace.read_bytes(), previous_calls)
        original_cache = cache.read_bytes()
        cache.write_bytes(original_cache + b'garbage')
        self.env['EXPECTED_LS'] = fallback
        self.plugin_shell(verify)
        cache.write_bytes(original_cache)
        self.env.update(LS_COLORS='', EXPECTED_LS='')
        self.plugin_shell(verify)
        self.env.update(LS_COLORS='di=33', EXPECTED_LS='di=33', DOTFILES_LS_COLORS_MODE='preserve')
        self.plugin_shell(verify)
        del self.env['DOTFILES_LS_COLORS_MODE']
        with local_config.open('a') as stream:
            stream.write('export LS_COLORS=di=34\n')
        self.env['EXPECTED_LS'] = 'di=34'
        self.plugin_shell(verify)
        with local_config.open('a') as stream:
            stream.write('unset LS_COLORS\n')
        self.env['EXPECTED_LS'] = 'unset'
        self.plugin_shell(verify)
        self.assertEqual(trace.read_bytes(), previous_calls)

    def test_ls_colors_cache_path_policy(self):
        data = self.home / "data 'override' #[]"
        relative = 'dotfiles/themes/vivid/ls-colors'
        cache = data / relative
        cache.parent.mkdir(parents=True)
        content = b'dotfiles vivid catppuccin-mocha v1\n24-bit di=0;38;2;1;2;3\n8-bit di=0;38;5;123\n'
        cache.write_bytes(content)
        cache.chmod(0o600)
        vivid = self.mock_command('vivid', 'exit 90')
        home_alias = self.root / 'home-alias'
        home_alias.symlink_to(self.home)
        other = self.root / 'other-home-parent'
        (other / 'subdir').mkdir(parents=True)
        shutil.copytree(data, other / self.home.name / data.name)
        (self.root / 'hop').symlink_to(other / 'subdir')
        ambiguous_home = self.root / 'ambiguous-home'
        ambiguous_home.symlink_to(f'hop/../{self.home.name}')
        middle = self.home / 'alias'
        nested = self.home / 'nested'
        shutil.copytree(data, nested / data.name)
        middle.symlink_to(nested)
        (self.home / 'data-alias').symlink_to(data)
        cache_alias = self.home / 'cache-alias'
        cache_alias.mkdir()
        (cache_alias / 'dotfiles').symlink_to(data / 'dotfiles')
        unsafe = self.home / 'unsafe'
        shutil.copytree(data, unsafe / data.name)
        unsafe.chmod(0o777)
        external = self.xdg / 'external data'
        shutil.copytree(data, external)
        shutil.copytree(data, self.home / '.cache')
        self.env['XDG_CACHE_HOME'] = str(self.home / '.cache')
        legacy = self.home / '.cache' / relative
        legacy_before = snapshot_tree(legacy.parent)
        shutil.copytree(data, self.home / '.local/share')
        shell = '''
_dotfiles_base_initialized=1
source "${1:h:h:h}/startup/zshenv.zsh"
source "$1"
builtin zmodload -Fa zsh/terminfo -p:terminfo
typeset -gA terminfo=(colors 256)
ZSHDATADIR=$HOME/unrelated-zsh-data
if [[ -n $TEST_SHELL_DATA ]]; then
    typeset +x XDG_DATA_HOME
    XDG_DATA_HOME=$TEST_SHELL_DATA
fi
LS_COLORS=di=33
if [[ -n $TEST_FOREIGN ]]; then
    zmodload zsh/stat
    zstat() {
        builtin zstat "$@" || return
        if [[ ${@: -1} == "$TEST_FOREIGN" || ( $TEST_FOREIGN == file && $* == *" -f "* ) ]]; then
            info[uid]=$((EUID + 1))
        fi
    }
fi
__dotfiles_finalize_ls_colors
print -r -- "$LS_COLORS"
'''

        def expect(location, value, *, home=self.home, foreign='', shell_data=''):
            self.env.update(HOME=str(home), TEST_FOREIGN=str(foreign), TEST_SHELL_DATA=shell_data)
            if location is None:
                self.env.pop('XDG_DATA_HOME', None)
            else:
                self.env['XDG_DATA_HOME'] = str(location)
            result = self.run_command([self.zsh, '-dfc', shell, 'cache',
                                       str(ROOT / 'zsh/runtime/terminal/colors.zsh')])
            self.assertEqual(result.stdout.strip(), value)
            self.assertEqual(result.stderr, '')

        expect(data, 'di=0;38;5;123')
        expect(home_alias / data.name, 'di=0;38;5;123', home=home_alias)
        expect(data, 'di=0;38;5;123', home=home_alias)
        expect(ambiguous_home / data.name, 'di=33', home=ambiguous_home)
        expect(external, 'di=0;38;5;123')
        for location in (None, '', 'relative'):
            expect(location, 'di=0;38;5;123')
        expect(None, 'di=0;38;5;123', shell_data=str(cache_alias))
        (self.home / '.local/share' / relative).unlink()
        expect(None, 'di=33')
        self.assertEqual(snapshot_tree(legacy.parent), legacy_before)
        for location in (middle / data.name, self.home / 'data-alias', cache_alias,
                         unsafe / data.name, str(unsafe / '..' / data.name), f'/{data}'):
            with self.subTest(path=location):
                expect(location, 'di=33')
        expect(data, 'di=33', foreign=data)
        expect(data, 'di=33', foreign='file')
        original = cache.with_name('original')
        cache.rename(original)
        cache.symlink_to(original)
        expect(data, 'di=33')
        cache.unlink()
        os.link(original, cache)
        expect(data, 'di=33')
        cache.unlink()
        original.rename(cache)
        vivid.unlink()
        expect(data, 'di=33')
        self.assertEqual(cache.read_bytes(), content)

    def test_ls_colors_sysopen_compatibility(self):
        cache = self.xdg / 'data/dotfiles/themes/vivid/ls-colors'
        cache.parent.mkdir(parents=True)
        rgb, indexed = 'di=0;38;2;1;2;3', 'di=0;38;5;123'
        content = f'dotfiles vivid catppuccin-mocha v1\n24-bit {rgb}\n8-bit {indexed}\n'.encode()
        self.mock_command('vivid', 'exit 90')
        replacement = cache.with_name('replacement')
        replacement.write_bytes(content)
        replacement.chmod(0o600)
        self.env.update(TEST_CACHE=str(cache), TEST_MV=str(self.bin / 'mv'))
        shell = '''
_dotfiles_base_initialized=1
source "${1:h:h:h}/startup/zshenv.zsh"
source "$1"
zmodload zsh/system && zmodload zsh/stat || exit 50
builtin zmodload -Fa zsh/terminfo -p:terminfo
typeset -A terminfo=(colors "$TEST_COLORS")
typeset -a probes opens opened
integer reads=0
sysopen() {
    if [[ ${@: -1} == /dev/null ]]; then
        probes+=("$3")
        if [[ $TEST_FAULT == no-probe || ($TEST_FAULT != native-failure && $3 == *nonblock*) ]]; then
            print -ru2 -- 'fixture: sysopen probe rejected'
            return 1
        fi
    else
        opens+=("$3")
        for opened_fd in "${opened[@]}"; do
            [[ ! -e /dev/fd/$opened_fd ]] || exit 51
        done
        if [[ $TEST_FAULT == native-failure ]]; then
            print -ru2 -- 'fixture: cache open failed'
            return 1
        fi
        if [[ $TEST_FAULT == replace ]]; then
            "$TEST_MV" -- "${TEST_CACHE:h}/replacement" "$TEST_CACHE" || exit 52
        fi
    fi
    # The native-failure fixture models support even on a pre-5.9 test host.
    if [[ $TEST_FAULT == native-failure ]]; then
        builtin sysopen -r -o nofollow,cloexec -u "$5" -- "${@: -1}" || return
    else
        builtin sysopen "$@" || return
    fi
    opened+=("${(P)5}")
}
zstat() {
    builtin zstat "$@" || return
    case $TEST_FAULT:$* in
        (owner:*-L*"$TEST_CACHE") info[uid]=$(( EUID + 1 )) ;;
        (after-file:*-L*"$TEST_CACHE"|after-home:*-H*"$HOME"|after-path:*-L*"${TEST_CACHE:h}")
            if (( reads )); then
                (( info[inode] += 1 ))
            fi
            ;;
    esac
    return 0
}
sysread() {
    (( ++reads ))
    builtin sysread "$@"
}
LS_COLORS=di=33
if [[ $TEST_FAULT == preserve ]]; then
    DOTFILES_LS_COLORS_MODE=preserve
fi
if [[ $TEST_FAULT == fifo ]]; then
    # Exercise the pre-open check even if the startup eligibility check passed earlier.
    __dotfiles_read_ls_colors "$TEST_CACHE" || :
else
    __dotfiles_finalize_ls_colors
    zstyle -a ':completion:fixture' list-colors colors || exit 53
    [[ ${(j.:.)colors} == "$LS_COLORS" ]] || exit 54
fi
for opened_fd in "${opened[@]}"; do
    [[ ! -e /dev/fd/$opened_fd ]] || exit 55
done
print -r -- "$LS_COLORS" "${(j.:.)probes}" "${(j.:.)opens}" "$reads"
'''
        supported = 'nofollow,nonblock,cloexec'
        compatible = 'nofollow,cloexec'
        probes = f'{supported}:{compatible}'

        def expect(fault='', *, colors=256, value='di=33', probe=probes, opened='', reads=0):
            self.env.update(TEST_FAULT=fault, TEST_COLORS=str(colors))
            result = self.run_command([self.zsh, '-dfc', shell, 'cache',
                                       str(ROOT / 'zsh/runtime/terminal/colors.zsh')], timeout=5)
            self.assertEqual(result.stdout, f'{value} {probe} {opened} {reads}\n')
            self.assertEqual(result.stderr, '')

        expect(probe='')
        cache.write_bytes(content)
        cache.chmod(0o600)
        expect(value=indexed, opened=compatible, reads=1)
        expect(colors=16777216, value=rgb, opened=compatible, reads=1)
        expect(colors=16, probe='')
        expect('preserve', probe='')
        expect('no-probe')
        expect('native-failure', probe=supported, opened=supported)
        expect('owner')
        cache.parent.chmod(0o770)
        expect(probe='')
        cache.parent.chmod(0o700)
        cache.chmod(0o640)
        expect()
        cache.chmod(0o600)
        for invalid in (b'', b'x' * 131073):
            with self.subTest(size=len(invalid)):
                cache.write_bytes(invalid)
                expect()
        for invalid in (content + b'extra', content.replace(b'v1', b'v2'),
                        content.replace(b'8-bit ', b'24-bit '), content.replace(b';123', b';256')):
            with self.subTest(content=invalid):
                cache.write_bytes(invalid)
                expect(opened=compatible, reads=1)
        cache.unlink()
        os.mkfifo(cache, 0o600)
        expect('fifo')
        cache.unlink()
        cache.symlink_to(replacement)
        expect()
        cache.unlink()
        os.link(replacement, cache)
        expect()
        cache.unlink()
        cache.write_bytes(content)
        cache.chmod(0o600)
        expect('replace', opened=compatible)
        for fault in ('after-file', 'after-home', 'after-path'):
            with self.subTest(fault=fault):
                expect(fault, opened=compatible, reads=1)

    def test_theme_maintenance_preserves_required_failures_and_interruption(self):
        self.isolate_maintenance()
        setup = """
function __dotfiles_refresh_theme() {
    theme_outcome=updated
    print -r -- "$1" >&3
    if [[ $1 == "${TEST_THEME_FAILURE:-}" ]]; then return "$TEST_THEME_STATUS"; fi
}
"""
        self.env.update(TEST_THEME_FAILURE='atuin', TEST_THEME_STATUS='73')
        targets = ('iterm2', 'atuin', 'delta', 'mc', 'lscolors')
        self.run_maintenance('update-themes', setup=setup, code=1,
                             calls=(*targets, 'update-themes: 4 updated, 0 unchanged, 0 skipped, 1 failed.'))
        self.run_maintenance('update-themes', 'atuin', setup=setup, code=73, calls=('atuin',))
        self.run_maintenance('update-themes', 'mc', setup=setup, calls=('mc',))
        self.run_maintenance('refresh-ls-colors', setup=setup, calls=('lscolors',))
        self.assertIn('Usage: refresh-ls-colors', self.run_maintenance('refresh-ls-colors', 'extra', code=2))
        self.run_maintenance('update-themes', 'lscolors', setup=setup, code=2)
        diagnostics = self.run_maintenance('update-user', setup=setup,
                                            calls=(*USER_UPDATE_CALLS, *targets))
        self.assertIn('optional theme refresh failed', diagnostics)
        for status in ('130', '143'):
            with self.subTest(status=status):
                self.env['TEST_THEME_STATUS'] = status
                self.run_maintenance('update-user', setup=setup, code=int(status),
                                     calls=(*USER_UPDATE_CALLS, 'iterm2', 'atuin'))
        self.env['TEST_THEME_STATUS'] = '73'

    def test_mc_refresh_uses_identical_helper_arguments_for_both_commands(self):
        self.isolate_maintenance()
        direct = self.mock_command('mc', 'exit 77')
        mise = self.mock_command('mise', 'exit 88')
        shims = self.work / 'shims'
        shims.mkdir()
        (shims / 'mc').symlink_to(mise)
        other = self.work / 'other'
        other.mkdir()
        os.link(mise, other / 'mc')
        self.env.update(TEST_MC_SHIMS=str(shims), TEST_MC_OTHER=str(other), TEST_MC_DIRECT=str(direct))
        self.mock_command('python3', r'''
if [[ $* == '-IB -c '* ]]; then echo ok; exit 0; fi
[[ $MISE_AUTO_INSTALL == false && $MISE_OFFLINE == true ]]
if [[ ${10-} == --batch ]]; then printf updated >&3; set -- "${@:1:9}"; fi
[[ $# == 9 && $1 == -IB && $2 == "$HOME/.local/libexec/dotfiles/theme_assets.py" &&
   $3 == mc && $4 == --tool && $5 == "$TEST_MC_DIRECT" && $6 == --curl &&
   $7 == "${TEST_MC_DIRECT%/*}/curl" && $8 == --git && -z $9 ]]
printf 'mc refreshed\n'
exit "${TEST_MC_STATUS:-0}"
''')
        setup = '''
path=("$TEST_MC_SHIMS" "$TEST_MC_OTHER" $path)
functions[fixture_refresh]=$functions[__dotfiles_refresh_theme]
__dotfiles_refresh_theme() {
    if [[ $1 == mc ]]; then fixture_refresh "$@"; else theme_outcome=updated; print -r -- "$1"; fi
}
'''
        self.run_maintenance('update-themes', 'mc', setup=setup, calls=('mc refreshed',))
        self.run_maintenance('update-themes', setup=setup,
                             calls=('iterm2', 'atuin', 'delta', 'mc refreshed', 'lscolors',
                                    'update-themes: 5 updated, 0 unchanged, 0 skipped, 0 failed.'))
        self.env['TEST_MC_STATUS'] = '73'
        self.run_maintenance('update-themes', 'mc', setup=setup, code=73, calls=('mc refreshed',))
        self.run_maintenance('update-themes', setup=setup, code=1,
                             calls=('iterm2', 'atuin', 'delta', 'mc refreshed', 'lscolors',
                                    'update-themes: 4 updated, 0 unchanged, 0 skipped, 1 failed.'))
        direct.unlink()
        skipped = 'mc: skipped: installed executable unavailable'
        self.run_maintenance('update-themes', 'mc', setup=setup, calls=(skipped,))
        self.run_maintenance('update-themes', setup=setup,
                             calls=('iterm2', 'atuin', 'delta', skipped, 'lscolors',
                                    'update-themes: 4 updated, 0 unchanged, 1 skipped, 0 failed.'))

    def test_invalid_lscolors_targets_keep_the_published_loader(self):
        self.mock_antidote()
        self.env['TERM'] = 'dumb'
        self.plugin_shell('install-plugins')
        published = self.plugin_loader.read_bytes()
        published_inode = self.plugin_loader.stat().st_ino
        lock = self.plugin_root / 'maintenance.lock'
        target = self.plugin_root / 'repos/trapd00r/LS_COLORS/lscolors.sh'

        def check_failure(failure, status, message='', *, command='install-plugins'):
            self.env['TEST_PLUGIN_FAILURE'] = failure
            result = self.plugin_shell(command, status)
            if message:
                self.assertIn(message, result.stderr)
            self.assertEqual(self.plugin_loader.read_bytes(), published)
            self.assertEqual(self.plugin_loader.stat().st_ino, published_inode)
            self.assertFalse(lock.exists())

        check_failure('lscolors-bundle', 74)
        target.chmod(0)
        diagnostic = f'Missing plugin target in completion bundle: {target}'
        if not os.access(target, os.R_OK):
            check_failure('lscolors-target', 1, diagnostic)
        target.unlink()
        check_failure('lscolors-target', 1, diagnostic)
        target.mkdir()
        check_failure('lscolors-target', 1, diagnostic, command='update-plugins')
        target.rmdir()
        self.env['TEST_PLUGIN_FAILURE'] = ''
        self.plugin_shell('install-plugins')
        self.assertTrue(target.is_file())

    def test_plugin_signal_after_lock_creation(self):
        self.mock_antidote()
        self.plugin_root.mkdir(parents=True)
        self.plugin_loader.write_text('# previous loader\n')
        cache = self.plugin_root.parent / '.zcompdump-dotfiles.4.5'
        cache.write_text('keep')
        self.interrupt_lock_creation()
        lock = self.plugin_root / 'maintenance.lock'
        for command, signal, rc in (('install-plugins', 'TERM', 143), ('update-plugins', 'INT', 130)):
            with self.subTest(command=command):
                if command == 'update-plugins':
                    (self.plugin_root / 'manager').mkdir()
                self.env['TEST_SIGNAL'] = signal
                self.plugin_shell(command, rc)
                self.assertFalse((self.home / 'maintenance-trace').exists())
                self.assertEqual(self.plugin_loader.read_text(), '# previous loader\n')
                self.assertEqual(cache.read_text(), 'keep')
                try:
                    self.assertFalse(lock.exists())
                finally:
                    if lock.is_dir():
                        lock.rmdir()

    def test_plugin_loader_publication_signals(self):
        self.mock_antidote()
        self.plugin_shell('install-plugins')
        self.mock_command('mv', """
if [[ ${1-} != -f || ${4-} != "$HOME/.zsh_data/antidote/loader.zsh" ]]; then
    exec /bin/mv "$@"
fi
[[ -s $3 ]]
if [[ $TEST_PHASE == before ]]; then
    kill -TERM "$PPID"
    exit 37
fi
/bin/mv "$@"
case $TEST_PHASE in
    unknown) /bin/mv "$4" "$HOME/aside"; exit 37 ;;
    cleanup) ln -s missing "$HOME/.zsh_data/.zcompdump-dotfiles.7.8"
             touch "$HOME/.zsh_data/antidote/maintenance.lock/user" ;;
esac
kill -"$TEST_SIGNAL" "$PPID"
""")
        self.mock_command('rmdir', """
if [[ $TEST_PHASE == cleanup ]]; then
    kill -HUP "$PPID"
    echo attempted >> "$HOME/releases"
fi
exec /bin/rmdir "$@"
""")
        lock = self.plugin_root / 'maintenance.lock'
        for phase, signal, rc in (('before', 'TERM', 143), ('after', 'HUP', 129),
                                  ('after', 'INT', 130), ('after', 'TERM', 143),
                                  ('unknown', '', 37), ('cleanup', 'TERM', 143)):
            with self.subTest(phase=phase, signal=signal):
                self.env.update(TEST_PHASE=phase, TEST_SIGNAL=signal)
                self.plugin_loader.write_text('# previous loader\n')
                old = self.plugin_loader.stat()
                result = self.plugin_shell('update-plugins', rc)
                self.assertNotIn('loader is ready', result.stdout)
                self.assertEqual(lock.exists(), phase == 'cleanup')
                if phase == 'before':
                    self.assertTrue(os.path.samestat(old, self.plugin_loader.stat()))
                    self.assertEqual(self.plugin_loader.read_text(), '# previous loader\n')
                    self.assertIn('before loader publication', result.stderr)
                elif phase == 'unknown':
                    self.assertTrue((self.home / 'aside').exists())
                    self.assertIn('Cannot confirm loader publication', result.stderr)
                    self.assertNotIn('before loader publication', result.stderr)
                else:
                    self.assertFalse(os.path.samestat(old, self.plugin_loader.stat()))
                    self.assertIn('# dotfiles loader', self.plugin_loader.read_text())
                    self.assertIn('already published', result.stderr)
                    self.assertNotIn('before loader publication', result.stderr)
                    if phase == 'cleanup':
                        self.assertIn('invalidation failed', result.stderr)
                        self.assertIn('Cannot release lock', result.stderr)
                        self.assertTrue((lock / 'user').exists())
                        self.assertEqual((self.home / 'releases').read_text().splitlines(), ['attempted'])

    def test_plugin_cache_failure_boundaries(self):
        self.mock_antidote()
        cache = self.plugin_root.parent / '.zcompdump-dotfiles.4.5'
        cache.parent.mkdir(exist_ok=True)
        cache.write_text('keep')
        unsafe = cache.with_suffix('.6')
        unsafe.symlink_to(cache)
        self.plugin_shell('install-plugins', 1)
        manager = self.plugin_root / 'manager/antidote.zsh'
        self.assertFalse(manager.exists())
        unsafe.unlink()
        fixture = Path(self.env['TEST_ANTIDOTE'])
        original = fixture.read_text()
        fixture.write_text('return 1\n')
        self.plugin_shell('install-plugins', 1)
        self.assertEqual(cache.read_text(), 'keep')
        manager.write_text(original + '\ncommand ln -s "$HOME" "$ZSHDATADIR/.zcompdump-dotfiles.4.6"\n')
        self.assertIn('initial cache invalidation', self.plugin_shell('install-plugins', 1).stderr)
        self.assertEqual(cache.read_text(), 'keep')
        self.assertFalse(self.plugin_loader.exists())
        unsafe.unlink()
        manager.write_text(original)
        self.mock_command('rmdir', 'exit 1')
        lock = self.plugin_root / 'maintenance.lock'
        result = self.plugin_shell('install-plugins', 1)
        self.assertIn('already published', result.stderr)
        self.assertTrue(self.plugin_loader.is_file())
        self.assertNotIn('loader is ready', result.stdout)
        lock.rmdir()
        for rc in (37, 130, 143):
            manager.write_text(original.replace('update)\n', f'''update)
            command ln -s "$HOME" "$ZSHDATADIR/.zcompdump-dotfiles.4.6"
            return {rc}
'''))
            result = self.plugin_shell('update-plugins', rc)
            self.assertIn('before loader publication', result.stderr)
            self.assertIn('invalidation failed', result.stderr)
            self.assertIn('Cannot release lock', result.stderr)
            unsafe.unlink()
            lock.rmdir()

    def test_plugin_maintenance_publication_activation_and_recovery(self):
        self.mock_antidote()
        shell = self.plugin_shell
        legacy = self.home / '.zsh_data/antigen-repo'
        legacy.mkdir(parents=True)
        (legacy / 'state').write_text('Antigen state')
        trace = self.home / 'maintenance-trace'
        bundles = self.home / 'bundles-trace'
        manager = self.plugin_root / 'manager'
        lock = self.plugin_root / 'maintenance.lock'
        self.run_installer('zsh', '--force', '--dry-run')
        self.run_installer('zsh')
        self.assertFalse(self.plugin_root.exists())
        self.assertFalse(trace.exists())

        self.assertIn('Run install-plugins first', shell('update-plugins', 1).stderr)
        shell('update-plugins --invalid', 2)
        declarations = self.shell_dir / 'runtime/plugins/bundles.zsh'
        healthy_declarations = declarations.read_text()
        declarations.write_text(healthy_declarations + '\nreturn 27\n')
        self.assertIn('could not load', shell('update-plugins', 1).stderr)
        self.assertFalse(trace.exists())
        declarations.write_text(healthy_declarations)
        shell('install-plugins')
        self.assertTrue(self.plugin_loader.exists())
        self.assertNotIn('ollama', bundles.read_text())
        self.assertNotIn('debian', bundles.read_text())
        self.assertEqual(trace.read_text().splitlines().count('clone'), 1)
        self.assertFalse(self.completion_dumps())
        self.env['TEST_FAILED_EDITOR'] = '1'
        shell('(( fixture_highlight_loaded ))')
        del self.env['TEST_FAILED_EDITOR']

        self.mock_command('ollama', 'exit 99')
        shell('(( ! $+_comps[ollama] ))')
        shell(r"""
alias git=false zsh=false
git() { return 98; }
zsh() { return 98; }
install-plugins && [[ $aliases[git] == false && $aliases[zsh] == false ]] &&
    (( $+functions[git] && $+functions[zsh] && ! $+_comps[ollama] ))
""")
        self.assertIn('branch:main kind:fpath', bundles.read_text())
        self.assertEqual(trace.read_text().splitlines().count('clone'), 1)
        self.assertNotIn('update', trace.read_text().splitlines())

        library_trace = self.home / 'library-trace'
        library_trace.write_text('')
        before = trace.read_bytes()
        for _ in range(2):
            shell('[[ ${_comps[ollama]} == _ollama && $fixture_library == ready ]] && source "$ZDOTDIR/.zshrc"')
        self.assertEqual(library_trace.read_text().splitlines(), ['first', 'last'] * 2)
        self.env['TEST_OLLAMA'] = str(self.bin / 'ollama')
        shell('''
[[ ${_comps[ollama]} == _ollama ]] &&
    command rm -- "$TEST_OLLAMA" &&
    command zsh -dic '(( ! $+_comps[ollama] ))'
''')
        shell('(( ! $+_comps[ollama] ))')
        self.assertEqual(before, trace.read_bytes())
        self.assertEqual((legacy / 'state').read_text(), 'Antigen state')

        dumps = self.completion_dumps()
        published = self.plugin_loader.read_bytes()
        self.env['TEST_GIT_VERSION'] = '2.28.0'
        self.assertIn('Git 2.29+', shell('update-plugins', 1).stderr)
        self.assertEqual(self.completion_dumps(), dumps)
        self.env['TEST_GIT_VERSION'] = '2.29.0'
        lock.mkdir()
        self.assertIn('active plugin maintenance operation', shell('install-plugins', 1).stderr)
        self.assertEqual(self.completion_dumps(), dumps)
        lock.rmdir()
        manager_source = manager / 'antidote.zsh'
        unavailable = manager_source.with_suffix('.away')
        manager_source.rename(unavailable)
        self.assertIn('Incomplete Antidote installation', shell('update-user', 1).stderr)
        self.assertEqual(self.completion_dumps(), dumps)
        unavailable.rename(manager_source)

        git_dir = manager / '.git'
        relocated_git = self.work / 'old-manager-git'
        git_dir.rename(relocated_git)
        git_dir.symlink_to(relocated_git, target_is_directory=True)
        self.assertIn('Incomplete Antidote installation', shell('update-plugins', 1).stderr)
        self.assertEqual(self.completion_dumps(), dumps)
        git_dir.unlink()
        relocated_git.rename(git_dir)

        self.env['TEST_PLUGIN_FAILURE'] = 'update'
        shell('update-plugins', 42)
        self.assertFalse(self.completion_dumps())
        self.assertEqual(self.plugin_loader.read_bytes(), published)
        self.assertFalse(lock.exists())

        # Inject absent source content and malformed output for a loader stage.
        for failure in ('missing-file', 'syntax'):
            with self.subTest(failure=failure):
                self.env['TEST_PLUGIN_FAILURE'] = failure
                (self.plugin_root / 'repos/zsh-users/zsh-autosuggestions/zsh-autosuggestions.zsh').unlink()
                error = 'Missing plugin target in editor' if failure == 'missing-file' else 'invalid editor bundle'
                self.assertIn(error, shell('install-plugins', 1).stderr)
                self.assertFalse(self.completion_dumps())
                self.assertEqual(self.plugin_loader.read_bytes(), published)
                self.assertFalse(lock.exists())
                self.env['TEST_PLUGIN_FAILURE'] = ''
                shell('install-plugins')
                published = self.plugin_loader.read_bytes()

        self.mock_command('docker', 'exit 99')
        self.mock_command('ollama', 'exit 99')
        self.mock_command('tmux', 'exit 99')
        shell('install-plugins', platform='linux')
        repos = self.plugin_root / 'repos'
        for failure, target, error in (
            ('missing-ollama', 'ocodo/ollama_zsh_completion/_ollama', 'Missing Ollama completion'),
            ('broken-checkout', 'thewtex/tmux-mem-cpu-load/.git/HEAD', 'Incomplete tmux-mem-cpu-load checkout'),
        ):
            with self.subTest(failure=failure):
                shell('true', platform='linux')
                self.assertTrue(self.completion_dumps())
                published = self.plugin_loader.read_bytes()
                self.env['TEST_PLUGIN_FAILURE'] = failure
                (repos / target).unlink()
                self.assertIn(error, shell('install-plugins', 1, platform='linux').stderr)
                self.assertEqual(self.plugin_loader.read_bytes(), published)
                self.assertFalse(self.completion_dumps())
                self.assertFalse(lock.exists())
                if failure == 'missing-ollama':
                    (self.bin / 'ollama').unlink()
                # The broken target is inactive in this macOS session.
                shell('install-plugins')
                self.assertFalse((repos / target).exists())
                self.mock_command('ollama', 'exit 99')
                self.env['TEST_PLUGIN_FAILURE'] = ''
                shell('install-plugins', platform='linux')
                self.assertTrue((repos / target).is_file())

        declarations.write_text(declarations.read_text() + '\n# Declaration compatibility fixture\n')
        result = shell('[[ -z ${ZSH_CACHE_DIR-} ]] && (( $+functions[compdef] ))')
        self.assertIn('loader missing or incompatible', result.stderr)
        shell('update-plugins')
        self.assertIn('update', trace.read_text().splitlines())
        self.assertNotIn('loader missing or incompatible', shell('true').stderr)
        self.assertFalse(lock.exists())

    def test_old_loaders_are_rejected_until_install_plugins_on_every_platform(self):
        self.mock_antidote()
        declarations = self.shell_dir / 'runtime/plugins/bundles.zsh'
        current = declarations.read_text()
        # The declarations before the brew plugin needed a verified installation.
        brew = ("'conditional:__dotfiles_homebrew pre:__dotfiles_homebrew_before post:__dotfiles_homebrew_after' \\\n"
                '\t\t\t\tplugins/brew/brew.plugin.zsh')
        self.assertEqual(current.count(brew), 1)
        previous = current.replace(brew, "'' plugins/brew/brew.plugin.zsh")
        trace, git_trace = self.home / 'maintenance-trace', self.home / 'git-trace'
        for platform, dist in (('macos', ''), ('linux', ''), ('linux', 'synologydsm')):
            with self.subTest(platform=platform, dist=dist):
                declarations.write_text(previous)
                self.plugin_shell('install-plugins', platform=platform, dist=dist)
                declarations.write_text(current)
                before = (trace.read_bytes(), git_trace.read_bytes(), self.plugin_loader.read_bytes())
                # A new shell keeps working without the old loader's plugins and generates nothing.
                result = self.plugin_shell('''
(( startup_status == 0 && $+functions[compdef] && ! $+functions[git_prompt_info] )) || exit 10
[[ -z ${_dotfiles_bundle_plugins-} && -z ${ZSH_CACHE_DIR-} ]] || exit 11
''', platform=platform, dist=dist)
                self.assertEqual(result.stderr.count(
                    'plugin loader missing or incompatible. Run install-plugins'), 1, result.stderr)
                self.assertEqual((trace.read_bytes(), git_trace.read_bytes(), self.plugin_loader.read_bytes()), before)
                # install-plugins publishes a compatible loader from the existing checkouts, without an update.
                self.plugin_shell('install-plugins', platform=platform, dist=dist)
                self.assertNotIn('update', trace.read_text().splitlines())
                self.assertEqual(git_trace.read_text().splitlines().count('clone'), 0)
                self.assertEqual(self.plugin_shell('(( startup_status == 0 ))', platform=platform, dist=dist).stderr, '')
        self.assertEqual(trace.read_text().splitlines().count('clone'), 1)

    def test_brew_plugin_needs_the_verified_homebrew_installation(self):
        self.mock_antidote()
        arm = self.work / 'arm'
        site = arm / 'share/zsh/site-functions'
        brew_trace = self.home / 'brew-trace'
        brew = arm / 'bin/brew'
        self.env['TEST_ARM'] = str(arm)
        startup = self.shell_dir / 'runtime/integrations/homebrew.zsh'
        startup.write_text(startup.read_text().replace('uname -m', 'print -r -- arm64'))

        # Maintenance runs in a clean Zsh without Homebrew's environment, and
        # macOS still installs the plugin. Whether it loads is decided at startup.
        self.plugin_shell('(( ! $+_dotfiles_homebrew_prefix )) && install-plugins')
        plugin = self.plugin_root / 'repos/ohmyzsh/ohmyzsh/plugins/brew/brew.plugin.zsh'

        def completion_stage():
            lines = self.run_command([self.zsh, '-dfc', 'source "$1"; print -r -- "$_dotfiles_bundle_completion"',
                                      'loader', str(self.plugin_loader)]).stdout.splitlines()
            return [index for index, line in enumerate(lines) if line.endswith('/plugins/brew/brew.plugin.zsh')], lines

        sources, stage = completion_stage()
        self.assertEqual(len(sources), 1)
        self.assertEqual(stage[sources[0] - 2:sources[0]] + stage[sources[0] + 1:sources[0] + 3], [
            'if __dotfiles_homebrew; then', '__dotfiles_homebrew_before', '__dotfiles_homebrew_after', 'fi'])
        self.plugin_shell('install-plugins', platform='linux')
        self.assertEqual(completion_stage()[0], [])
        self.plugin_shell('install-plugins')
        # Like the upstream plugin, run shellenv without brew on PATH, ask brew
        # for a missing prefix, and add sbin and completion paths.
        plugin.write_text(r'''
print -r -- loaded >> "$HOME/brew-plugin-trace"
if (( ! $+commands[brew] )); then
    if [[ -x $TEST_ARM/bin/brew ]]; then BREW_LOCATION=$TEST_ARM/bin/brew; else return; fi
    eval "$("$BREW_LOCATION" shellenv)"
    unset BREW_LOCATION
fi
if [[ -z "$HOMEBREW_PREFIX" ]]; then
    export HOMEBREW_PREFIX="$(brew --prefix)"
fi
if [[ -d "$HOMEBREW_PREFIX/sbin" && ! "$PATH" == *"$HOMEBREW_PREFIX/sbin"* ]]; then
    export PATH="$HOMEBREW_PREFIX/sbin:$PATH"
fi
fpath+=("$HOMEBREW_PREFIX/share/zsh/site-functions" "$TEST_ARM/share/other")
export FPATH
alias bi='brew install' bubo='brew update && brew outdated'
function brews() { print -r -- brews; }
''')
        # The Homebrew installation appears only after maintenance.
        for directory in (arm / 'bin', arm / 'sbin', site):
            directory.mkdir(parents=True)
        brew.write_text(r'''#!/bin/bash
printf '%s\n' "$*" >> "$HOME/brew-trace"
case $* in
    'shellenv zsh')
        [[ -z ${TEST_BREW_FAIL-} ]] || exit 1
        printf 'export HOMEBREW_PREFIX=%q HOMEBREW_CELLAR=%q HOMEBREW_REPOSITORY=%q;\n' \
            "$TEST_ARM" "$TEST_ARM/Cellar" "$TEST_ARM"
        printf '%s\n' "fpath[1,0]=\"$TEST_ARM/share/zsh/site-functions\";" 'export FPATH;'
        ;;
    --prefix) printf '%s\n' "$TEST_ARM" ;;
    *) exit 1 ;;
esac
''')
        brew.chmod(0o755)
        wrapper = self.home / '.local/bin/brew'
        wrapper.parent.mkdir(parents=True)
        wrapper.write_text(f'#!/bin/sh\nexec {shlex.quote(str(brew))} "$@"\n')
        wrapper.chmod(0o755)
        script = '''
OSTYPE=darwin26.0
PATH=$1
source "$HOME/.zshenv"
readonly _SYSENV_OS=$2 _SYSENV_DIST=''
eval "$3"
source "$ZDOTDIR/.zshrc"
[[ ${(t)FPATH} == *-export* ]] && exported=exported || exported=local
print -r -- "$PATH"
print -r -- "${(j.:.)${(@M)fpath:#$TEST_ARM/*}}|$exported"
print -r -- "${aliases[bi]-none}|${aliases[bubo]-none}|${+functions[brews]}"
'''
        trace = self.home / 'brew-plugin-trace'
        override = self.home / '.zshenv.local'
        consistent = dict(HOMEBREW_PREFIX=str(arm), HOMEBREW_CELLAR=f'{arm}/Cellar', HOMEBREW_REPOSITORY=str(arm))

        def start(inherited, environment=None, text=None, setup='', platform='macos'):
            for name in ('HOMEBREW_PREFIX', 'HOMEBREW_CELLAR', 'HOMEBREW_REPOSITORY', 'TEST_BREW_FAIL'):
                self.env.pop(name, None)
            self.env.update(environment or {})
            override.unlink(missing_ok=True)
            if text is not None:
                override.write_text(text + '\n')
            trace.unlink(missing_ok=True)
            brew_trace.unlink(missing_ok=True)
            result = self.startup_shell(script, ':'.join(inherited), platform, setup, flags='-dfic')
            self.assertEqual(result.stderr, '')
            path, completion, plugin = result.stdout.splitlines()[-3:]
            calls = brew_trace.read_text().splitlines() if brew_trace.exists() else []
            return path.split(':'), completion, plugin, trace.exists(), calls

        bin_, sbin, fixture = str(arm / 'bin'), str(arm / 'sbin'), str(self.bin)
        local, go = self.user_paths()
        base = [bin_, sbin, fixture]
        arranged = self.with_platform_paths([bin_, sbin, fixture, local, go])
        loaded, off = 'brew install|brew update && brew outdated|1', 'none|none|0'
        # name, inherited PATH, environment, override, setup, final PATH, completions, plugin, brew calls
        cases = (
            ('verified', base, consistent, None, '', arranged, f'{site}|local', loaded, []),
            ('verified after shellenv', base, {}, None, '', arranged, f'{site}|local', loaded, ['shellenv zsh']),
            ('exported FPATH', base, consistent, 'export FPATH', '', arranged, f'{site}|exported', loaded, []),
            # The plugin does not add sbin, which your PATH leaves out.
            ('without sbin', base, consistent, 'path=("${(@)path:#$TEST_ARM/sbin}")', '',
             [bin_, fixture, local, go, f'{self.home}/.local/share/bun/bin'], f'{site}|local', loaded, []),
            # Your brew wrapper comes first, so nothing is initialized.
            ('wrapper', [local, *base], consistent, None, '',
             self.with_platform_paths([local, bin_, sbin, fixture, go]), '|local', off, []),
            ('failed shellenv', base, dict(TEST_BREW_FAIL='1'), None, '', arranged, '|local', off, ['shellenv zsh']),
            # Without brew on your PATH, the plugin would run shellenv itself.
            ('no brew on PATH', [fixture], consistent, 'path=(/override "${(@)path:#$TEST_ARM/*}")', '',
             ['/override', fixture, local, go, f'{self.home}/.local/share/bun/bin'], '|local', off, []),
            # The environment changes after initialization, before the plugin loads.
            ('changed prefix', base, consistent, None, 'source "$ZDOTDIR/runtime/integrations/homebrew.zsh"; HOMEBREW_PREFIX=$HOME',
             arranged, f'{site}|local', off, []),
            ('wrapper after initialization', base, consistent, None,
             'source "$ZDOTDIR/runtime/integrations/homebrew.zsh"; path=("$HOME/.local/bin" $path)',
             [local, *arranged], f'{site}|local', off, []),
        )
        for name, inherited, environment, text, setup, path, completion, plugin, calls in cases:
            with self.subTest(name=name):
                self.assertEqual(start(inherited, environment, text, setup),
                                 (path, completion, plugin, plugin == loaded, calls))

        # Your own aliases stay where the plugin does not load. On Linux an
        # inherited HOMEBREW_PREFIX adds no completion path.
        self.assertEqual(start([fixture], consistent, "alias bi='print -r -- user-bi'")[1:],
                         ('|local', 'print -r -- user-bi|none|0', False, []))
        self.assertEqual(start(base, consistent, platform='linux')[1:], ('|local', off, False, []))

    def test_macos_login_restores_startup_paths_after_path_helper(self):
        local, go = self.user_paths()
        script = '''
OSTYPE=darwin26.0
PATH=/project:/usr/bin:/bin
source "$HOME/.zshenv"
[[ ${(t)_dotfiles_login_path} == scalar ]] || exit 10
# Simulate /etc/zprofile, where path_helper moves system entries first.
path=(/usr/local/bin /usr/bin /bin /Library/Apple/usr/bin $path /Library/Apple/usr/bin)
export MANPATH=/usr/share/man:/usr/local/share/man
source "$ZDOTDIR/.zprofile"
print -r -- "${PATH-unset}|${+path}|${(j.:.)path}"
print -r -- "${MANPATH-unset}"
(( ! ${+_dotfiles_login_path} && ! ${+_dotfiles_login_manpath} && ! ${+_dotfiles_path_override} )) || exit 11
# Base initialization runs once, so sourcing again keeps the restored state.
source "$HOME/.zshenv"
print -r -- "${PATH-unset}"
# PATH and path stay tied.
path=(/after)
print -r -- "$PATH"
'''
        # A known directory added at login follows the base insertion rule. Others are appended.
        restored = ':'.join(self.with_platform_paths(['/project', local, go, '/usr/local/bin', '/usr/bin', '/bin'])
                            + ['/Library/Apple/usr/bin'])
        manual = f'{self.home}/.local/share/man:'
        override = self.home / '.zshenv.local'
        # An explicit PATH, including an unset or empty one, and an unset MANPATH stay exactly as set.
        for name, text, state, manpath in (
            ('no override', None, f'{restored}|1|{restored}', manual),
            ('replaced', 'path=(/mine /usr/bin)\nunset MANPATH', '/mine:/usr/bin|1|/mine:/usr/bin', 'unset'),
            ('unset', 'unset PATH', 'unset|0|', manual),
            ('empty', "PATH=''", '|1|', manual),
        ):
            with self.subTest(name=name):
                override.unlink(missing_ok=True)
                if text is not None:
                    override.write_text(text + '\n')
                result = self.startup_shell(script, flags='-dflc')
                self.assertEqual(result.stdout.splitlines(), [state, manpath, state.split('|')[0], '/after'])
        override.unlink(missing_ok=True)

        # On Intel, path_helper adds Homebrew's /usr/local/bin. It must stay ahead of /usr/bin.
        arm, intel = str(self.work / 'arm'), str(self.work / 'intel')
        for name in ('.zshenv', '.zsh/runtime/integrations/homebrew.zsh'):
            startup = self.home / name
            startup.write_text(startup.read_text().replace('/opt/homebrew', arm).replace('/usr/local', intel)
                               .replace('/usr/bin/uname -m', 'print -r -- $TEST_ARCH'))
        brew = self.work / 'intel/bin/brew'
        brew.parent.mkdir(parents=True)
        brew.write_text(r'''#!/bin/bash
[[ $* == 'shellenv zsh' ]] || exit 1
printf '%s\n' 'export HOMEBREW_PREFIX="@P@";' 'export HOMEBREW_CELLAR="@P@/Cellar";' \
    'export HOMEBREW_REPOSITORY="@P@";' 'path=("@P@/bin" "@P@/sbin" "${(@)path:#@P@/(s|)bin}");'
'''.replace('@P@', intel))
        brew.chmod(0o755)
        self.env.update(TEST_ARCH='x86_64', TEST_INTEL=intel)
        script = '''
OSTYPE=darwin26.0
PATH=/usr/bin:/bin:/usr/sbin:/sbin
source "$HOME/.zshenv"
path=("$TEST_INTEL/bin" /usr/bin /bin /usr/sbin /sbin /Library/Apple/usr/bin $path)
source "$ZDOTDIR/.zprofile"
print -r -- "${PATH-unset}"
print -r -- "${HOMEBREW_PREFIX-unset}|${commands[brew]-none}"
'''
        restored = self.with_platform_paths([local, go, f'{intel}/bin', f'{intel}/sbin',
                                             '/usr/bin', '/bin', '/usr/sbin', '/sbin'])
        # Homebrew initialization keeps an explicit PATH, also when it is unset or empty.
        for name, text, expected in (
            ('no override', None, [':'.join(restored + ['/Library/Apple/usr/bin']), f'{intel}|{intel}/bin/brew']),
            ('replaced', 'path=("$TEST_INTEL/bin" /usr/bin)', [f'{intel}/bin:/usr/bin', f'{intel}|{intel}/bin/brew']),
            ('unset', 'unset PATH', ['unset', 'unset|none']),
            ('empty', "PATH=''", ['', 'unset|none']),
        ):
            with self.subTest(name=f'Homebrew {name}'):
                override.unlink(missing_ok=True)
                if text is not None:
                    override.write_text(text + '\n')
                result = self.startup_shell(script, flags='-dflic')
                self.assertEqual(result.stderr, '')
                self.assertEqual(result.stdout.splitlines(), expected)

    def test_homebrew_architecture_precedence_and_explicit_choices(self):
        local, go = self.user_paths()
        kervlo = f'{self.home}/.local/kervlo/active/bin'
        arm, intel, unknown, link, shadow, wrong = (
            str(self.work / name) for name in ('arm', 'intel', 'unknown', 'link', 'shadow', 'wrong'))
        original = (ROOT / 'zsh/runtime/integrations/homebrew.zsh').read_text()
        fixture, absent = self.fixtures / 'homebrew.zsh', self.fixtures / 'homebrew-absent.zsh'
        fixture.write_text(original.replace('/opt/homebrew', arm).replace('/usr/local', intel)
                           .replace('/usr/bin/uname -m', 'print -r -- $TEST_ARCH'))
        absent.write_text(original.replace('/opt/homebrew', str(self.work / 'no-arm'))
                          .replace('/usr/local', str(self.work / 'no-intel'))
                          .replace('/usr/bin/uname -m', 'print -r -- $TEST_ARCH'))
        trace = self.work / 'brew-trace'
        # Like Homebrew's zsh shellenv, the generated code moves its directories
        # first and exports FPATH. Like brew.sh, the Cellar is the repository's
        # Cellar directory when it exists, otherwise the prefix's. Modes produce
        # output that evaluates but does not describe the installation.
        brew_source = r'''#!/bin/bash
printf '%s %s\n' @PREFIX@ "${PATH%%:*}" >> "$TEST_BREW_TRACE"
[[ $* == 'shellenv zsh' && ${TEST_BREW_FAIL-} != @PREFIX@ ]] || exit 1
prefix='@PREFIX@' repository='@REPOSITORY@'
if [[ -d $repository/Cellar ]]; then cellar=$repository/Cellar; else cellar=$prefix/Cellar; fi
mode=${TEST_BREW_MODE-}
case $mode in
    empty) exit 0 ;;
    prefix) prefix_value=$TEST_WORK/wrong ;;
    cellar) cellar=$TEST_WORK/wrong/Cellar ;;
    repository) repository=$TEST_WORK/wrong ;;
esac
printf 'export HOMEBREW_PREFIX=%q;\n' "${prefix_value-$prefix}"
printf 'export HOMEBREW_CELLAR=%q;\n' "$cellar"
[[ $mode == missing ]] || printf 'export HOMEBREW_REPOSITORY=%q;\n' "$repository"
printf '%s\n' "fpath[1,0]=\"$prefix/share/zsh/site-functions\";" 'export FPATH;' \
    "export PATH=\"$prefix/bin:$prefix/sbin\${PATH+:\$PATH}\";" \
    '[ -z "${MANPATH-}" ] || export MANPATH=":${MANPATH#:}";' \
    "export INFOPATH=\"$prefix/share/info:\${INFOPATH:-}\";"
case $mode in
    eval-fail) printf '%s\n' false ;;
    shadow) printf '/bin/ln -s %q %q;\n' "$TEST_UNKNOWN/bin/brew" "$TEST_WORK/shadow/brew" ;;
esac
'''
        # ARM Homebrew keeps its repository in the prefix. Intel Homebrew links
        # bin/brew to the repository in its Homebrew subdirectory.
        repositories = {arm: arm, intel: f'{intel}/Homebrew', unknown: unknown}
        for prefix, repository in repositories.items():
            executable = Path(repository, 'bin/brew')
            executable.parent.mkdir(parents=True)
            executable.write_text(brew_source.replace('@PREFIX@', prefix).replace('@REPOSITORY@', repository))
            executable.chmod(0o755)
            if repository != prefix:
                Path(prefix, 'bin').mkdir()
                Path(prefix, 'bin/brew').symlink_to('../Homebrew/bin/brew')
        # Another directory name reaches the official ARM brew.
        (self.work / 'link').symlink_to('arm')
        Path(shadow).mkdir()
        self.env.update(TEST_BREW_TRACE=str(trace), TEST_ARM=arm, TEST_INTEL=intel, TEST_UNKNOWN=unknown,
                        TEST_WORK=str(self.work))
        script = '''
OSTYPE=darwin26.0
PATH=$1
source "$HOME/.zshenv"
# A later startup stage can leave other entries, such as duplicates.
[[ -z $2 ]] || PATH=$2
source "$TEST_BREW_SOURCE"
source "$TEST_BREW_SOURCE"
print -r -- "$PATH"
print -r -- "${HOMEBREW_PREFIX-unset}|${HOMEBREW_CELLAR-unset}|${HOMEBREW_REPOSITORY-unset}|$(whence -p brew)"
print -r -- "${MANPATH-unset}|${INFOPATH-unset}"
# Match each fpath entry, not the joined string. A child sees FPATH only when it is exported.
[[ ${(t)FPATH} == *-export* ]] && exported=exported || exported=local
child=$(/bin/sh -c 'printf %s "${FPATH+exported}"')
# Only a successful initialization records its installation.
print -r -- "${(j.:.)${(@M)fpath:#$TEST_WORK/*}}|$exported|${child:-local}|${_dotfiles_homebrew_prefix-unset}"
(( ! ${+_dotfiles_path_override} && ! ${+_dotfiles_infopath_default} && _dotfiles_homebrew_checked ))
'''
        manual, info = f'{self.home}/.local/share/man:', f'{self.home}/.local/share/info:'
        user = f'{local}:{go}'
        metadata = ('HOMEBREW_PREFIX', 'HOMEBREW_CELLAR', 'HOMEBREW_REPOSITORY')
        consistent = dict(zip(metadata, (arm, f'{arm}/Cellar', arm)))
        consistent_intel = dict(zip(metadata, (intel, f'{intel}/Cellar', f'{intel}/Homebrew')))
        override = self.home / '.zshenv.local'
        variables = ('TEST_ARCH', 'TEST_BREW_FAIL', 'TEST_BREW_MODE', 'MANPATH', 'INFOPATH', *metadata)

        def run(architecture, inherited, environment=None, text=None, *, source=fixture, after=''):
            trace.write_text('')
            for name in variables:
                self.env.pop(name, None)
            self.env.update(TEST_ARCH=architecture, TEST_BREW_SOURCE=str(source), **(environment or {}))
            override.unlink(missing_ok=True)
            if text is not None:
                override.write_text(text + '\n')
            result = self.startup_shell(script, inherited, after, flags='-dfic')
            path, selection, documents, completion = result.stdout.splitlines()
            return result.stderr, path.split(':'), selection, documents, completion, trace.read_text().splitlines()

        def summary(prefix, brew):
            # Metadata of an initialized installation, or unset, and the brew that PATH selects.
            selected = f'{brew}/bin/brew' if brew else ''
            if prefix == 'unset':
                return f'unset|unset|unset|{selected}'
            return f'{prefix}|{prefix}/Cellar|{repositories[prefix]}|{selected}'

        def completion(prefix, *extra, exported='local', first=None):
            # The initialized installation's completions, before extra entries unless first lists
            # the entries before them, and the installation that initialization recorded.
            entries = [f'{prefix}/share/zsh/site-functions'] if prefix != 'unset' else []
            entries = list(first or ()) + entries + list(extra)
            return f'{":".join(entries)}|{exported}|{exported}|{prefix}'

        # name, architecture, inherited PATH, environment, user override, expected PATH, prefix, brew, brew calls
        cases = (
            ('preferred', 'arm64', f'/project:{kervlo}:/usr/bin:/bin', {}, None,
             ['/project', kervlo, local, go, f'{arm}/bin', f'{arm}/sbin', '/usr/bin', '/bin'], arm, arm, [arm]),
            ('dual ARM', 'arm64', f'/project:{kervlo}:{intel}/bin:{intel}/sbin:{arm}/bin:{arm}/sbin:{user}:/usr/bin',
             {}, None, ['/project', kervlo, f'{arm}/bin', f'{arm}/sbin', f'{intel}/bin', f'{intel}/sbin',
                        local, go, '/usr/bin'], arm, arm, [arm]),
            ('dual Rosetta', 'x86_64', f'{arm}/bin:{intel}/bin:{user}:/usr/bin', {}, None,
             [f'{intel}/bin', f'{intel}/sbin', f'{arm}/bin', local, go, '/usr/bin'], intel, intel, [intel]),
            # Entries move only across the two installations' own entries, and only
            # when every moved entry stays within that range.
            ('system first', 'arm64', f'/usr/bin:/project:{kervlo}:{intel}/bin:{arm}/bin', {}, None,
             [local, go, '/usr/bin', '/project', kervlo, f'{arm}/bin', f'{arm}/sbin', f'{intel}/bin'],
             arm, arm, [arm]),
            ('Kervlo between', 'arm64', f'/project:{intel}/bin:{kervlo}:{arm}/bin:{arm}/sbin:/usr/bin', {}, None,
             ['/project', f'{intel}/bin', kervlo, f'{arm}/bin', f'{arm}/sbin', local, go, '/usr/bin'],
             'unset', intel, []),
            ('Kervlo between bin and sbin', 'arm64',
             f'/project:{intel}/bin:{arm}/bin:{kervlo}:{arm}/sbin:/usr/bin', {}, None,
             ['/project', f'{intel}/bin', f'{arm}/bin', kervlo, f'{arm}/sbin', local, go, '/usr/bin'],
             'unset', intel, []),
            ('project between bin and sbin', 'arm64', f'{intel}/bin:{arm}/bin:/project:{arm}/sbin:{user}:/usr/bin',
             {}, None, [f'{intel}/bin', f'{arm}/bin', '/project', f'{arm}/sbin', local, go, '/usr/bin'],
             'unset', intel, []),
            ('user between bin and sbin', 'arm64', f'{intel}/bin:{arm}/bin:{local}:{arm}/sbin:{go}:/usr/bin', {}, None,
             [f'{intel}/bin', f'{arm}/bin', local, f'{arm}/sbin', go, '/usr/bin'], 'unset', intel, []),
            ('system between bin and sbin', 'arm64', f'{intel}/bin:{arm}/bin:/usr/bin:{arm}/sbin:{user}', {}, None,
             [f'{intel}/bin', f'{arm}/bin', '/usr/bin', f'{arm}/sbin', local, go], 'unset', intel, []),
            ('Rosetta Kervlo between bin and sbin', 'x86_64',
             f'{arm}/bin:{intel}/bin:{kervlo}:{intel}/sbin:{user}:/usr/bin', {}, None,
             [f'{arm}/bin', f'{intel}/bin', kervlo, f'{intel}/sbin', local, go, '/usr/bin'], 'unset', arm, []),
            ('sbin before bin', 'arm64', f'/project:{intel}/bin:{arm}/sbin:{arm}/bin:{user}:/usr/bin', {}, None,
             ['/project', f'{arm}/sbin', f'{arm}/bin', f'{intel}/bin', local, go, '/usr/bin'], arm, arm, [arm]),
            ('interleaved', 'arm64', f'/project:{intel}/bin:{arm}/bin:{intel}/sbin:{arm}/sbin:/usr/bin', {}, None,
             ['/project', f'{arm}/bin', f'{arm}/sbin', f'{intel}/bin', f'{intel}/sbin', local, go, '/usr/bin'],
             arm, arm, [arm]),
            ('moved bin, missing sbin', 'arm64', f'{intel}/bin:{arm}/bin:{kervlo}:/usr/bin', {}, None,
             [f'{arm}/bin', f'{arm}/sbin', f'{intel}/bin', kervlo, local, go, '/usr/bin'], arm, arm, [arm]),
            ('alternate sbin first', 'arm64', f'/project:{intel}/sbin:{arm}/bin:{user}:/usr/bin', {}, None,
             ['/project', f'{arm}/bin', f'{arm}/sbin', f'{intel}/sbin', local, go, '/usr/bin'], arm, arm, [arm]),
            ('alternate only', 'arm64', f'{intel}/bin:{user}:/usr/bin', {}, None,
             [f'{arm}/bin', f'{arm}/sbin', f'{intel}/bin', local, go, '/usr/bin'], arm, arm, [arm]),
            ('preferred bin only', 'arm64', f'/project:{arm}/bin:{kervlo}:/usr/bin', {}, None,
             ['/project', f'{arm}/bin', f'{arm}/sbin', kervlo, local, go, '/usr/bin'], arm, arm, [arm]),
            ('preferred sbin only', 'arm64', f'/project:{kervlo}:{arm}/sbin:/usr/bin', {}, None,
             ['/project', kervlo, f'{arm}/bin', f'{arm}/sbin', local, go, '/usr/bin'], arm, arm, [arm]),
            ('existing position', 'arm64', f'{user}:/usr/bin:{arm}/bin:{arm}/sbin', {}, None,
             [local, go, '/usr/bin', f'{arm}/bin', f'{arm}/sbin'], arm, arm, [arm]),
            # A brew that is not the selected official one is never evaluated.
            ('unknown brew', 'arm64', f'{unknown}/bin:{user}:/usr/bin', {}, None,
             [f'{unknown}/bin', local, go, '/usr/bin'], 'unset', unknown, []),
            ('linked brew', 'arm64', f'{link}/bin:{user}:/usr/bin', {}, None,
             [f'{link}/bin', local, go, f'{arm}/bin', f'{arm}/sbin', '/usr/bin'], arm, link, [arm]),
            # Matching inherited metadata needs no brew call, but completions are still added.
            ('consistent', 'arm64', f'{arm}/bin:{arm}/sbin:{user}:/usr/bin', consistent, None,
             [f'{arm}/bin', f'{arm}/sbin', local, go, '/usr/bin'], arm, arm, []),
            ('consistent Intel', 'x86_64', f'{intel}/bin:{intel}/sbin:{user}:/usr/bin', consistent_intel, None,
             [f'{intel}/bin', f'{intel}/sbin', local, go, '/usr/bin'], intel, intel, []),
            ('stale', 'arm64', f'{user}:/usr/bin', consistent_intel, None,
             [local, go, f'{arm}/bin', f'{arm}/sbin', '/usr/bin'], arm, arm, [arm]),
            ('stale repository', 'arm64', f'{arm}/bin:{arm}/sbin:{user}:/usr/bin',
             {**consistent, 'HOMEBREW_REPOSITORY': f'{intel}/Homebrew'}, None,
             [f'{arm}/bin', f'{arm}/sbin', local, go, '/usr/bin'], arm, arm, [arm]),
            ('Intel repository at prefix', 'x86_64', f'{intel}/bin:{intel}/sbin:{user}:/usr/bin',
             {**consistent_intel, 'HOMEBREW_REPOSITORY': intel}, None,
             [f'{intel}/bin', f'{intel}/sbin', local, go, '/usr/bin'], intel, intel, [intel]),
            ('generation failure', 'arm64', f'{user}:/usr/bin', dict(TEST_BREW_FAIL=arm), None,
             [local, go, f'{intel}/bin', f'{intel}/sbin', '/usr/bin'], intel, intel, [arm, intel]),
            ('explicit documents', 'arm64', f'{user}:/usr/bin', dict(MANPATH='/manual::/other:', INFOPATH='/info'),
             None, [local, go, f'{arm}/bin', f'{arm}/sbin', '/usr/bin'], arm, arm, [arm]),
            # An explicit PATH is never arranged.
            ('override Intel', 'arm64', '/usr/bin', {}, 'path=(/mine "$TEST_INTEL/bin" /usr/bin)',
             ['/mine', f'{intel}/bin', '/usr/bin'], intel, intel, [intel]),
            ('override dual', 'arm64', '/usr/bin', {}, 'path=("$TEST_INTEL/bin" "$TEST_ARM/bin" /usr/bin)',
             [f'{intel}/bin', f'{arm}/bin', '/usr/bin'], intel, intel, [intel]),
            ('override without brew', 'arm64', '/usr/bin', {}, 'path=(/mine /usr/bin)',
             ['/mine', '/usr/bin'], 'unset', None, []),
            ('override unknown brew', 'arm64', '/usr/bin', {}, 'path=("$TEST_UNKNOWN/bin" /usr/bin)',
             [f'{unknown}/bin', '/usr/bin'], 'unset', unknown, []),
        )
        for name, architecture, inherited, environment, text, expected, prefix, brew, calls in cases:
            with self.subTest(name=name):
                stderr, path, selection, documents, fpath, brew_calls = run(architecture, inherited, environment, text)
                self.assertEqual(stderr, '')
                self.assertEqual(path, self.with_platform_paths(expected) if text is None else expected)
                # The selected brew matches the initialized installation. Otherwise nothing is initialized.
                self.assertEqual(selection, summary(prefix, brew))
                # Each call requests the full environment instead of an idempotent empty result.
                self.assertEqual(brew_calls, [f'{call} /usr/bin' for call in calls])
                # Only the initialized installation adds its completions, also without a brew call.
                # FPATH stays unexported, although Homebrew's code exports it.
                self.assertEqual(fpath, completion(prefix))
                if name == 'explicit documents':
                    self.assertEqual(documents, '/manual::/other:|/info')
                elif calls:
                    # Homebrew's leading MANPATH colon is discarded. It may extend only the Info default.
                    self.assertEqual(documents, f'{manual}|{prefix}/share/info:{info}')
                else:
                    self.assertEqual(documents, f'{manual}|{info}')

        # A later duplicate of this installation outside the range is not moved across other entries.
        base = self.with_platform_paths([local, go, '/usr/bin'])
        for name, after, expected, prefix, brew, calls in (
            ('duplicate across Kervlo', [f'{intel}/bin', f'{arm}/bin', kervlo, f'{arm}/bin', f'{arm}/sbin', '/usr/bin'],
             None, 'unset', intel, []),
            ('duplicate alternate', [f'{intel}/bin', f'{arm}/bin', f'{intel}/bin', f'{arm}/sbin', '/usr/bin'],
             [f'{arm}/bin', f'{arm}/sbin', f'{intel}/bin', f'{intel}/bin', '/usr/bin'], arm, arm, [arm]),
        ):
            with self.subTest(name=name):
                stderr, path, selection, documents, fpath, brew_calls = run(
                    'arm64', f'{user}:/usr/bin', after=':'.join(after))
                self.assertEqual((stderr, path, selection, fpath), ('', expected or after, summary(prefix, brew),
                                                                   completion(prefix)))
                self.assertEqual(brew_calls, [f'{call} /usr/bin' for call in calls])

        # Generator or evaluation success alone does not complete initialization. A
        # failure is reported once and leaves PATH, the document paths, fpath and the
        # FPATH export state as before. The other installation is not tried, and the
        # second source does not retry.
        for mode, inherited, values, selected, diagnostic in (
            ('empty', f'{user}:/usr/bin', ('unset', 'unset', 'unset'), '', 'did not get a consistent'),
            ('missing', f'{user}:/usr/bin', (arm, f'{arm}/Cellar', 'unset'), '', 'did not get a consistent'),
            ('prefix', f'{user}:/usr/bin', (wrong, f'{arm}/Cellar', arm), '', 'did not get a consistent'),
            ('cellar', f'{user}:/usr/bin', (arm, f'{wrong}/Cellar', arm), '', 'did not get a consistent'),
            ('repository', f'{user}:/usr/bin', (arm, f'{arm}/Cellar', wrong), '', 'did not get a consistent'),
            ('eval-fail', f'{user}:/usr/bin', (arm, f'{arm}/Cellar', arm), '', 'could not evaluate'),
            # The evaluated code puts another brew first on the arranged PATH.
            ('shadow', f'{shadow}:{user}:/usr/bin', (arm, f'{arm}/Cellar', arm), f'{shadow}/brew',
             'did not get a consistent'),
        ):
            with self.subTest(mode=mode):
                stderr, path, selection, documents, fpath, brew_calls = run(
                    'arm64', inherited, dict(TEST_BREW_MODE=mode))
                expected = self.with_platform_paths(inherited.split(':')[:-1] + ['/usr/bin'])
                self.assertEqual(path, expected)
                self.assertEqual(selection, f'{"|".join(values)}|{selected}')
                self.assertEqual((documents, fpath), (f'{manual}|{info}', completion('unset')))
                self.assertEqual(brew_calls, [f'{arm} /usr/bin'])
                self.assertEqual(stderr.count(f'dotfiles: {diagnostic}'), 1, stderr)
                self.assertEqual(stderr.count('dotfiles:'), 1, stderr)
                Path(shadow, 'brew').unlink(missing_ok=True)

        # Homebrew uses the repository's Cellar directory when it exists, otherwise the prefix's.
        repository_cellar, prefix_cellar = f'{intel}/Homebrew/Cellar', f'{intel}/Cellar'
        intel_path = self.with_platform_paths([f'{intel}/bin', f'{intel}/sbin', local, go, '/usr/bin'])
        for name, directories, inherited_cellar, cellar, calls in (
            ('repository Cellar', [repository_cellar], None, repository_cellar, [intel]),
            ('both Cellars', [repository_cellar, prefix_cellar], None, repository_cellar, [intel]),
            ('no Cellar', [], None, prefix_cellar, [intel]),
            ('inherited repository Cellar', [repository_cellar], repository_cellar, repository_cellar, []),
            ('stale prefix Cellar', [repository_cellar], prefix_cellar, repository_cellar, [intel]),
            ('unrelated Cellar', [], f'{wrong}/Cellar', prefix_cellar, [intel]),
        ):
            with self.subTest(name=name):
                for directory in directories:
                    Path(directory).mkdir()
                environment = {} if inherited_cellar is None else {**consistent_intel,
                                                                    'HOMEBREW_CELLAR': inherited_cellar}
                stderr, path, selection, documents, fpath, brew_calls = run(
                    'x86_64', f'{intel}/bin:{intel}/sbin:{user}:/usr/bin', environment)
                for directory in directories:
                    Path(directory).rmdir()
                self.assertEqual((stderr, path, fpath), ('', intel_path, completion(intel)))
                self.assertEqual(selection, f'{intel}|{cellar}|{intel}/Homebrew|{intel}/bin/brew')
                self.assertEqual(brew_calls, [f'{call} /usr/bin' for call in calls])

        # An exported FPATH stays exported, and existing completion entries are kept once.
        own = f'{self.work}/own-completions'
        for name, environment, text, expected, calls in (
            ('exported FPATH', {}, f'export FPATH\nfpath=("{own}" $fpath)',
             completion(arm, own, exported='exported'), [arm]),
            ('existing completions', consistent, f'fpath=("{arm}/share/zsh/site-functions" "{own}" $fpath)',
             completion(arm, own), []),
            # Homebrew's code moves an existing entry first. It keeps its position.
            ('existing completions after shellenv', {}, f'fpath=("{own}" "{arm}/share/zsh/site-functions" $fpath)',
             completion(arm, first=[own]), [arm]),
        ):
            with self.subTest(name=name):
                stderr, path, selection, documents, fpath, brew_calls = run(
                    'arm64', f'{arm}/bin:{arm}/sbin:{user}:/usr/bin', environment, text)
                self.assertEqual((stderr, selection, fpath), ('', summary(arm, arm), expected))
                self.assertEqual(brew_calls, [f'{call} /usr/bin' for call in calls])

        with self.subTest(name='no installation'):
            stderr, path, selection, documents, fpath, brew_calls = run(
                'arm64', f'{user}:/usr/bin', source=absent)
            self.assertEqual((stderr, path, selection, documents, fpath, brew_calls),
                             ('', base, 'unset|unset|unset|', f'{manual}|{info}', completion('unset'), []))

        # Without the matching .zshenv, the module leaves startup unchanged.
        override.unlink(missing_ok=True)
        trace.write_text('')
        result = self.run_command([self.zsh, '-dfic', 'OSTYPE=darwin26.0; source "$TEST_BREW_SOURCE" || exit 10; '
                                   'print -r -- "${HOMEBREW_PREFIX-unset}"'])
        self.assertEqual((result.stdout, result.stderr, trace.read_text()), ('unset\n', '', ''))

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
[[ $aliases[ell] == eza* && $aliases[bcat] == 'bat --paging=never' ]] || exit 15
'''])
        (self.home / '.zshenv.local').write_text("""
builtin zmodload -Fa zsh/terminfo -p:terminfo
zmodload() {
    if [[ $# == 1 && $1 == zsh/terminfo ]]; then
        typeset -gA terminfo=(colors 16777216)
    else
        builtin zmodload "$@"
    fi
}
""")
        preview_opts = self.run_command([self.zsh, '-dic', '''
[[ $FZF_DEFAULT_OPTS == *"prompt:#cba6f7"* ]] || exit 16
[[ $FZF_CTRL_T_OPTS == *"bat-preview "* && $FZF_CTRL_T_OPTS != *--theme* ]] || exit 17
print -r -- "$FZF_CTRL_T_OPTS"
''']).stdout.strip()
        _, preview = shlex.split(preview_opts)
        odd_file = self.work / "-quote's\nline.py"
        odd_file.write_text('fixture\n')
        preview = preview.replace('{}', shlex.quote(str(odd_file)))
        for bat in ('bat', 'batcat'):
            self.mock_command(bat, f'''printf '%s\\0' {bat} "$@"''')
            self.assertEqual(self.run_command(['/bin/sh', '-c', preview]).stdout.split('\0'), [
                bat, '--color=always', '--style=numbers', '--paging=never', '--line-range=:300',
                '--', str(odd_file), '',
            ])
            (self.bin / bat).unlink()
        self.env['FZF_DEFAULT_OPTS'] = '--color=fg:blue'
        self.run_command([self.zsh, '-dic', '''
[[ $FZF_DEFAULT_OPTS == '--color=fg:blue' && ! -v FZF_CTRL_T_OPTS ]]
'''])
        del self.env['FZF_DEFAULT_OPTS']
        self.env['FZF_DEFAULT_OPTS_FILE'] = str(self.fixtures / 'user-fzf')
        self.run_command([self.zsh, '-dic', '[[ ! -v FZF_DEFAULT_OPTS && ! -v FZF_CTRL_T_OPTS ]]'])
        del self.env['FZF_DEFAULT_OPTS_FILE']
        for cmd in ('atuin', 'eza', 'zoxide'):
            (self.bin / cmd).unlink()
        self.run_command([self.zsh, '-dic', '''
(( ! $+functions[z] && ! $+aliases[bcat] )) || exit 11
[[ $(bindkey -M emacs '^R') != *atuin-search ]] || exit 12
'''])

    def test_bat_shortcuts_preserve_zsh_alias_and_function_priority(self):
        cli = ROOT / 'zsh/runtime/integrations/cli.zsh'
        first = self.mock_command('bat', 'printf "raw <%s>\n" "$*"')
        replacement = self.work / 'replacement'
        replacement.mkdir()
        replaced = replacement / 'bat'
        replaced.write_text('#!/bin/sh\nprintf "replacement <%s>\\n" "$*"\n')
        replaced.chmod(0o755)
        self.env.update(REPLACEMENT=str(replacement), RAW_BAT=str(first))
        script = self.fixtures / 'bat-shortcuts.zsh'
        script.write_text('''
rehash
alias bat='print -r -- early'
source "$1"
bcat one
alias bat='print -r -- late'
bat one
bcat two
bplain three
unalias bat
bcat four
function bat { print -r -- "user-fn $*" }
bplain five
function bat { print -r -- "new-fn $*" }
bcat six
command bat direct
"$RAW_BAT" absolute
unfunction bat
path=("$REPLACEMENT" "$path[@]")
bcat seven
''')
        result = self.run_command([self.zsh, '-dfi', str(script), str(cli)])
        self.assertEqual(result.stdout.splitlines(), [
            'early --paging=never one', 'late one', 'late --paging=never two',
            'late --plain --paging=never three', 'raw <--paging=never four>',
            'user-fn --plain --paging=never five', 'new-fn --paging=never six',
            'raw <direct>', 'raw <absolute>', 'replacement <--paging=never seven>',
        ])
        self.mock_command('batcat', 'printf "batcat <%s>\n" "$*"')
        for both in (True, False):
            if not both:
                first.unlink()
            script.write_text('''
rehash
function bcat { print -r -- "user bcat $*" }
alias bplain='print -r -- user-bplain'
source "$1"
bcat one
bplain two
unfunction bcat
unalias bplain
source "$1"
bcat three
batcat four
''')
            result = self.run_command([self.zsh, '-dfi', str(script), str(cli)])
            self.assertEqual(result.stdout.splitlines(), [
                'user bcat one', 'user-bplain two',
                ('raw' if both else 'batcat') + ' <--paging=never three>', 'batcat <four>',
            ])

    def test_base_paths_keep_inherited_order_without_startup_writes(self):
        local, go = self.user_paths()
        trace = self.work / 'uname-trace'
        self.mock_command('uname', f'printf "%s\\n" "$*" >> {shlex.quote(str(trace))}')
        script = '''
if [[ $1 == unset ]]; then
    unset PATH
else
    PATH=$1
fi
source "$HOME/.zshenv"
print -r -- "$PATH"
# Sourcing again keeps the user's removal.
path=("${(@)path:#$2}")
source "$HOME/.zshenv"
print -r -- "$PATH"
'''
        before = snapshot_tree(self.home)
        for inherited, expected in (
            ('unset', [local, go]),
            ('', [local, go]),
            ('/project::/usr/bin:/project:relative/bin:/missing:',
             ['/project', local, go, '/usr/bin', 'relative/bin', '/missing']),
            (f'/project:{go}:/usr/bin', ['/project', local, go, '/usr/bin']),
            (f'/usr/bin:/project:{local}', [go, '/usr/bin', '/project', local]),
            ('/custom/one:/custom/two', ['/custom/one', '/custom/two', local, go]),
            (str(self.bin), [str(self.bin), local, go]),
        ):
            with self.subTest(inherited=inherited):
                expected = self.with_platform_paths(expected)
                result = self.startup_shell(script, inherited, local)
                self.assertEqual(result.stderr, '')
                first, second = result.stdout.splitlines()
                self.assertEqual(first.split(':'), expected)
                self.assertEqual(second.split(':'), [entry for entry in expected if entry != local])
        self.assertFalse(trace.exists())
        self.assertEqual(before, snapshot_tree(self.home))

    def test_search_and_build_variables_keep_inherited_values(self):
        names = ('MANPATH', 'INFOPATH', 'GOPATH', 'LD_LIBRARY_PATH', 'LD_RUN_PATH',
                 'LIBRARY_PATH', 'CPATH', 'PKG_CONFIG_PATH')
        home = self.home
        defaults = {
            'MANPATH': f'{home}/.local/share/man:',
            'INFOPATH': f'{home}/.local/share/info:',
            'GOPATH': f'{home}/.local/go:{home}/work/go',
        }
        explicit = {
            'MANPATH': ':/manual::', 'INFOPATH': '/info:', 'GOPATH': '/go path',
            'LD_LIBRARY_PATH': '/lib:', 'LD_RUN_PATH': '/run', 'LIBRARY_PATH': '/library',
            'CPATH': ':/include', 'PKG_CONFIG_PATH': '/pkgconfig',
        }
        script = '''
source "$HOME/.zshenv"
for name in "$@"; do
    if [[ -v $name ]]; then
        print -r -- "$name=${(P)name}"
    else
        print -r -- "$name unset"
    fi
done
# An older .zshrc still uses the directory helper.
(( $+functions[__ensure_dir_exists] ))
'''
        before = snapshot_tree(home)
        for state in ('unset', 'empty', 'explicit'):
            with self.subTest(state=state):
                expected = []
                for name in names:
                    self.env.pop(name, None)
                    value = None
                    if state == 'explicit':
                        value = self.env[name] = explicit[name]
                    elif name in defaults and (name != 'GOPATH' or state == 'unset'):
                        value = defaults[name]
                        if state == 'empty':
                            self.env[name] = ''
                    elif state == 'empty':
                        value = self.env[name] = ''
                    expected.append(f'{name} unset' if value is None else f'{name}={value}')
                result = self.startup_shell(script, *names)
                self.assertEqual(result.stdout.splitlines(), expected)
        self.assertEqual(before, snapshot_tree(home))

    def test_user_override_runs_once_per_shell_and_is_final(self):
        local, go = self.user_paths()
        trace = self.work / 'override-trace'
        self.env.update(TEST_TRACE=str(trace), TEST_ZSH=self.zsh)
        (self.home / '.zshenv.local').write_text(
            'print -r -- sourced >> "$TEST_TRACE"\npath=(/override $path)\n')
        result = self.startup_shell('''
PATH=/first:/second
source "$HOME/.zshenv"
print -r -- "$PATH"
path=("${(@)path:#/first}")
source "$HOME/.zshenv"
print -r -- "$PATH"
# A new process initializes again but does not normalize the user's result.
"$TEST_ZSH" -dfc 'source "$HOME/.zshenv"; print -r -- "$PATH"'
''')
        self.assertEqual([line.split(':') for line in result.stdout.splitlines()], [
            ['/override', '/first', '/second', local, go, f'{self.home}/.local/share/bun/bin'],
            ['/override', '/second', local, go, f'{self.home}/.local/share/bun/bin'],
            ['/override', '/override', '/second', local, go, f'{self.home}/.local/share/bun/bin'],
        ])
        self.assertEqual(trace.read_text().splitlines(), ['sourced', 'sourced'])

    def mock_kervlo(self):
        cli = self.home / '.local/bin/kervlo'
        cli.parent.mkdir(parents=True, exist_ok=True)
        cli.unlink(missing_ok=True)
        # Bash builtins keep the mock independent of the PATH under test.
        cli.write_text(r'''#!/bin/bash
printf '%s\n' "$*" >> "$TEST_KERVLO_TRACE"
[[ $* == 'shellenv zsh' ]] || exit 2
case ${TEST_KERVLO_MODE-} in
    fail) exit 1 ;;
    partial) printf '%s\n' 'PATH=/unexpected:$PATH'; exit 1 ;;
esac
bin=$(printf '%q' "$HOME/.local/kervlo/active/bin")
man=$(printf '%q' "$HOME/.local/kervlo/active/share/man")
# Prepend each exact component only when it is absent, as documented.
printf 'case ":${PATH-}:" in *:%s:*) ;; *) PATH=%s${PATH:+":$PATH"} ;; esac\n' "$bin" "$bin"
printf 'case ":${MANPATH-}:" in *:%s:*) ;; *) MANPATH=%s:"${MANPATH-}" ;; esac\n' "$man" "$man"
printf '%s\n' 'export PATH MANPATH'
if [[ ${TEST_KERVLO_MODE-} == eval-fail ]]; then printf '%s\n' false; fi
''')
        cli.chmod(0o755)
        return cli

    def test_kervlo_shellenv_runs_at_most_once_when_paths_are_missing(self):
        local, go = self.user_paths()
        kervlo = f'{self.home}/.local/kervlo/active/bin'
        manual = f'{self.home}/.local/kervlo/active/share/man'
        default_manual = f'{self.home}/.local/share/man:'
        trace = self.work / 'kervlo-trace'
        self.env.update(TEST_KERVLO_TRACE=str(trace), TEST_ZSH=self.zsh)
        script = '''
PATH=$1
[[ -z $TEST_OSTYPE ]] || OSTYPE=$TEST_OSTYPE
source "$HOME/.zshenv"
print -r -- "$PATH"
print -r -- "${MANPATH-unset}"
kervlo=$HOME/.local/kervlo/active/bin
case $2 in
    resource) source "$HOME/.zshenv" ;;
    remove)
        path=("${(@)path:#$kervlo}")
        source "$HOME/.zshenv"
        ;;
    child)
        path=("${(@)path:#$kervlo}")
        "$TEST_ZSH" -dfc 'source "$HOME/.zshenv"; print -r -- "$PATH"'
        ;;
esac
[[ -z $2 ]] || print -r -- "$PATH"
'''

        def run(inherited, action='', mode='', manpath=None, flags='-dfc', ostype=''):
            trace.write_text('')
            self.env.update(TEST_KERVLO_MODE=mode, TEST_OSTYPE=ostype)
            self.env.pop('MANPATH', None)
            if manpath is not None:
                self.env['MANPATH'] = manpath
            result = self.startup_shell(script, inherited, action, flags=flags)
            return result, trace.read_text().splitlines()

        def joined(*entries):
            return ':'.join(self.with_platform_paths(entries))

        inherited = '/project:/usr/bin:/bin'
        base = joined('/project', local, go, '/usr/bin', '/bin')
        added = joined('/project', kervlo, local, go, '/usr/bin', '/bin')
        cli = self.home / '.local/bin/kervlo'
        cli.parent.mkdir(parents=True)
        for state in ('absent', 'broken link'):
            if state == 'broken link':
                cli.symlink_to(self.work / 'missing kervlo')
            for ostype in ('darwin26.0', 'linux-gnu'):
                with self.subTest(cli=state, ostype=ostype):
                    result, calls = run(inherited, ostype=ostype)
                    self.assertEqual(result.stdout.splitlines(), [base, default_manual])
                    self.assertEqual((calls, result.stderr), ([], ''))
        cli.unlink()

        self.mock_kervlo()
        before = snapshot_tree(self.home)
        for action, expected, count in (
            ('resource', [added, f'{manual}:{default_manual}', added], 1),
            ('remove', [added, f'{manual}:{default_manual}', base], 1),
            ('child', [added, f'{manual}:{default_manual}', added, base], 2),
        ):
            with self.subTest(action=action):
                result, calls = run(inherited, action)
                self.assertEqual(result.stdout.splitlines(), expected)
                self.assertEqual((calls, result.stderr), (['shellenv zsh'] * count, ''))
        self.assertEqual(before, snapshot_tree(self.home))

        # Automatic integration runs only on macOS and Linux, and keeps inherited entries elsewhere.
        for ostype, path, expected, count in (
            ('darwin26.0', inherited, [added, f'{manual}:{default_manual}'], 1),
            ('linux-gnu', inherited, [added, f'{manual}:{default_manual}'], 1),
            ('freebsd14.3', inherited, [base, default_manual], 0),
            ('freebsd14.3', f'/usr/bin:{kervlo}', [joined(local, go, '/usr/bin', kervlo), default_manual], 0),
        ):
            with self.subTest(ostype=ostype, path=path):
                result, calls = run(path, ostype=ostype)
                self.assertEqual(result.stdout.splitlines(), expected)
                self.assertEqual((calls, result.stderr), (['shellenv zsh'] * count, ''))

        lookalikes = f'{kervlo}/:{self.home}/.local/Kervlo/active/bin:/usr/bin'
        for name, path, manpath, expected, count in (
            ('both inherited', f'/usr/bin:{kervlo}', f'{manual}:',
             [joined(local, go, '/usr/bin', kervlo), f'{manual}:'], 0),
            ('only PATH inherited', f'/usr/bin:{kervlo}', None,
             [joined(local, go, '/usr/bin', kervlo), f'{manual}:{default_manual}'], 1),
            ('inexact components', lookalikes, f'{manual}/:',
             [joined(f'{kervlo}/', f'{self.home}/.local/Kervlo/active/bin', kervlo, local, go, '/usr/bin'),
              f'{manual}:{manual}/:'], 1),
        ):
            with self.subTest(name=name):
                result, calls = run(path, manpath=manpath)
                self.assertEqual(result.stdout.splitlines(), expected)
                self.assertEqual((calls, result.stderr), (['shellenv zsh'] * count, ''))

        # Failures are not retried in the same shell and never write to stdout.
        prepended = joined(kervlo, '/project', local, go, '/usr/bin', '/bin')
        for mode, expected, diagnostic in (
            ('fail', [base, default_manual, base], 'kervlo shellenv failed'),
            ('partial', [base, default_manual, base], 'kervlo shellenv failed'),
            ('eval-fail', [prepended, f'{manual}:{default_manual}', prepended], 'evaluation failed'),
        ):
            for flags in ('-dfc', '-dfic'):
                with self.subTest(mode=mode, flags=flags):
                    result, calls = run(inherited, 'resource', mode, flags=flags)
                    self.assertEqual(result.stdout.splitlines(), expected)
                    self.assertEqual(calls, ['shellenv zsh'])
                    if flags == '-dfc':
                        self.assertEqual(result.stderr, '')
                    else:
                        self.assertEqual(result.stderr.count(diagnostic), 1, result.stderr)

        cargo = self.home / '.cargo/env'
        cargo.parent.mkdir()
        cargo.write_text('case ":${PATH}:" in *:"$HOME/.cargo/bin":*) ;; '
                         '*) export PATH="$HOME/.cargo/bin:$PATH" ;; esac\n')
        result, calls = run('/project:/usr/bin')
        self.assertEqual(result.stdout.splitlines()[0],
                         joined(kervlo, f'{self.home}/.cargo/bin', '/project', local, go, '/usr/bin'))
        self.assertEqual(calls, ['shellenv zsh'])
        cargo.unlink()

        module = self.shell_dir / 'runtime/integrations/kervlo.zsh'
        original = module.read_text()
        marker = self.work / 'synoinfo.conf'
        marker.touch()
        self.assertIn('/etc/synoinfo.conf', original)
        for state in ('DSM', 'missing module'):
            with self.subTest(state=state):
                if state == 'DSM':
                    module.write_text(original.replace('/etc/synoinfo.conf', str(marker)))
                else:
                    module.unlink()
                result, calls = run(inherited)
                self.assertEqual(result.stdout.splitlines(), [base, default_manual])
                self.assertEqual((calls, result.stderr), ([], ''))
        module.write_text(original)

    def test_python_selection_follows_mise_and_keeps_explicit_interpreters(self):
        self.isolate_startup()
        pip = self.home / '.config/pip/pip.conf'
        pip.parent.mkdir(parents=True, exist_ok=True)
        pip.write_bytes((ROOT / 'common/.config/pip/pip.conf').read_bytes())
        tools = self.work / 'mise tools'
        tools.mkdir()
        for directory in (tools, self.bin):
            (directory / 'python3').write_text('#!/bin/sh\n')
            (directory / 'python3').chmod(0o755)
        self.env['TEST_MISE_TOOLS'] = str(tools)
        mise = self.mock_command('mise', r'''
[[ "$*" == 'activate zsh' ]]
printf '%s\n' '_mise_hook() { path=("$TEST_MISE_TOOLS" "${(@)path:#$TEST_MISE_TOOLS}"); }' \
    'precmd_functions=(_mise_hook $precmd_functions)'
''')
        wrapper = self.home / '.local/bin/virtualenvwrapper.sh'
        wrapper.parent.mkdir(parents=True)
        wrapper.write_text('print -r -- "$VIRTUALENVWRAPPER_PYTHON" >>| "$HOME/wrapper-trace"\n')
        trace = self.home / 'wrapper-trace'
        script = '''
print -r -- "${VIRTUALENV_PYTHON-unset}|${VIRTUALENVWRAPPER_PYTHON-unset}"
for hook in $precmd_functions; do $hook; done
for hook in $precmd_functions; do $hook; done
print -r -- "${VIRTUALENV_PYTHON-unset}|${VIRTUALENVWRAPPER_PYTHON-unset}"
[[ $PIP_CONFIG_FILE == "$HOME/.config/pip/pip.conf" && $WORKON_HOME == "$HOME/.virtualenvs" ]]
'''
        mise_python, host_python = str(tools / 'python3'), str(self.bin / 'python3')
        # Only unset interpreters are selected. Set values, including empty ones, stay unchanged,
        # and startup does not wait for mise when neither variable is unset.
        for name, environment, startup, prompt, wrapper_calls in (
            ('mise', {}, 'unset|unset', f'{mise_python}|{mise_python}', [mise_python]),
            ('both empty', {'VIRTUALENV_PYTHON': '', 'VIRTUALENVWRAPPER_PYTHON': ''}, '|', '|', ['']),
            ('empty and unset', {'VIRTUALENV_PYTHON': ''}, '|unset', f'|{mise_python}', [mise_python]),
            ('unset and empty', {'VIRTUALENVWRAPPER_PYTHON': ''}, 'unset|', f'{mise_python}|', ['']),
            ('explicit and empty', {'VIRTUALENV_PYTHON': '/explicit/a', 'VIRTUALENVWRAPPER_PYTHON': ''},
             '/explicit/a|', '/explicit/a|', ['']),
            ('one explicit', {'VIRTUALENV_PYTHON': '/explicit/python'}, '/explicit/python|unset',
             f'/explicit/python|{mise_python}', [mise_python]),
            ('both explicit', {'VIRTUALENV_PYTHON': '/explicit/a', 'VIRTUALENVWRAPPER_PYTHON': '/explicit/b'},
             '/explicit/a|/explicit/b', '/explicit/a|/explicit/b', ['/explicit/b']),
            ('no mise', {}, f'{host_python}|{host_python}', f'{host_python}|{host_python}', [host_python]),
            ('no python', {}, 'unset|unset', 'unset|unset', ['unset']),
        ):
            with self.subTest(name=name):
                for variable in ('VIRTUALENV_PYTHON', 'VIRTUALENVWRAPPER_PYTHON'):
                    self.env.pop(variable, None)
                self.env.update(environment)
                if name == 'no mise':
                    mise.unlink()
                if name == 'no python':
                    (self.bin / 'python3').unlink()
                trace.unlink(missing_ok=True)
                # The first line is printed before any prompt hook runs.
                result = self.run_command([self.zsh, '-dic', script])
                self.assertEqual(result.stdout.splitlines(), [startup, prompt])
                calls = trace.read_text().splitlines()
                self.assertEqual(calls, [call if call != 'unset' else '' for call in wrapper_calls])

    def mise_fixture(self, layout='modern', *, parser=True, startup=True):
        # The fixture tools live in a custom data directory whose path has a space.
        if startup:
            self.isolate_startup()
        self.mise_root = self.work / 'mise data'
        self.mise_log = self.home / 'mise-calls'
        scripts = self.fixtures / 'mise'
        scripts.mkdir()
        for name, code in MISE_LAYOUTS.items():
            (scripts / name).write_text(code)
        self.env.update(TEST_MISE_ROOT=str(self.mise_root), TEST_MISE_LOG=str(self.mise_log),
                        TEST_MISE_LAYOUT=layout, TEST_MISE_SCRIPTS=str(scripts))
        self.mise = self.mock_command('mise', MISE_MOCK)
        if parser:
            self.mise_parser()

    def mise_parser(self, log=False):
        # Discovery uses a parser from a standard directory such as ~/.local/bin.
        # A link to the host Python would lead out of ~/.local, so a script runs it.
        parser = self.home / '.local/bin/python3'
        parser.parent.mkdir(parents=True, exist_ok=True)
        parser.unlink(missing_ok=True)
        trace = 'echo parser >> "$TEST_MISE_LOG"\n' if log else ''
        parser.write_text(f'#!/bin/sh\n{trace}exec {shlex.quote(sys.executable)} "$@"\n')
        parser.chmod(0o755)
        return parser

    def mise_install(self, tool, version, *commands, man=True, info=True, completion=True):
        root = self.mise_root / 'installs' / tool / version
        (root / 'bin').mkdir(parents=True)
        for command in commands or (tool,):
            executable = root / 'bin' / command
            executable.write_text('#!/bin/sh\n')
            executable.chmod(0o755)
            if completion:
                site = root / 'share/zsh/site-functions'
                site.mkdir(parents=True, exist_ok=True)
                (site / f'_{command}').write_text(f'#compdef {command}\nREPLY={command}-{version}\n')
        if man:
            (root / 'share/man/man1').mkdir(parents=True)
        if info:
            (root / 'share/info').mkdir(parents=True)
        return root

    @staticmethod
    def mise_entry(root, version=None, **fields):
        return {'version': version or root.name, 'requested_version': version or root.name,
                'install_path': str(root), 'installed': True, 'active': True, **fields}

    def mise_project(self, directory, *roots, data=None, extra_path=(), native_man=None):
        # roots are in PATH order. mise lists them by version, which differs here.
        directory.mkdir(parents=True, exist_ok=True)
        entries = [*extra_path, *(f'{root}/bin' for root in roots)]
        (directory / '.fixture-tools').write_text(''.join(f'{entry}\n' for entry in entries))
        if data is None:
            data = {}
            for root in sorted(roots, key=lambda root: root.name):
                data.setdefault(root.parent.name, []).append(self.mise_entry(root))
        (directory / '.fixture-json').write_text(json.dumps(data))
        if native_man is not None:
            (directory / '.fixture-native-man').write_text(native_man)
        return directory

    def mise_calls(self, kind=None):
        calls = self.mise_log.read_text().splitlines() if self.mise_log.exists() else []
        return [call for call in calls if kind is None or call.startswith((f'mise <{kind}>', f'mise <--dry-run> <{kind}>'))]

    def mise_update_fixture(self, layout='modern'):
        self.isolate_maintenance()
        self.mise_fixture(layout, startup=False)
        # Provide the platform account database and filesystem root in the
        # installed fixture. Keep actual resolver, trust, exec and argv checks.
        self.mock_command('dscacheutil', f'''
[[ $* == "-q user -a uid $EUID" && -z ${{HOME-}} ]]
printf 'uid: %s\\ndir: %s\\n' "$EUID" {shlex.quote(str(self.home))}
''')
        self.mock_command('getent', f'''
[[ $* == "passwd $EUID" && -z ${{HOME-}} ]]
printf 'fixture:x:%s:1::%s:/bin/zsh\\n' "$EUID" {shlex.quote(str(self.home))}
''')
        self.redirect_fixture_paths('runtime/environment/trust.zsh', (
            ('/usr/bin/dscacheutil', str(self.bin / 'dscacheutil')),
            ('/usr/bin/getent', str(self.bin / 'getent')),
        ))
        self.redirect_fixture_paths('runtime/integrations/mise.zsh', (
            ('/.miserc.', f'{self.etc}/.miserc.'),
            ('/opt/homebrew', str(self.work / 'arm')),
            ('/usr/local/*)', f'{self.work}/intel/*)'),
            ('link=/usr/local/', f'link={self.work}/intel/'),
            ('|/usr/local)/bin/mise', f'|{self.work}/intel)/bin/mise'),
        ))
        # An isolated launch has neither the mock's controls nor its log.
        self.mise.write_text(self.mise.read_text().replace('set -euo pipefail', r'''set -euo pipefail
if [[ -z ${TEST_MISE_LOG-} ]]; then
    { printf 'native'; printf ' <%s>' "$@"; printf '\n'; } >> "$HOME/mise-calls"
    [[ $PWD == / && $MISE_SELF_UPDATE_AUTO == false && $MISE_SYSTEM_DEPS == warn &&
       $MISE_SYSTEM_PACKAGES_SUDO == false && -z ${MISE_CD+x}${__MISE_DIFF+x}${MISE_DATA_DIR+x} &&
       -z ${HTTPS_PROXY+x}${MISE_PYTHON_VERSION+x}${VIRTUAL_ENV+x}${CARGO_HOME+x} ]]
    if [[ $1 == --version ]]; then
        [[ $MISE_OFFLINE == true && $MISE_AUTO_INSTALL == false && $MISE_YES == false ]]
        if [[ -e $HOME/swap ]]; then /bin/mv "$HOME/swap" "$0"; fi
        if [[ -e $HOME/version ]]; then cat "$HOME/version"; else echo 2026.12.14; fi
        exit 0
    fi
    [[ -z ${MISE_OFFLINE+x}${MISE_AUTO_INSTALL+x}${MISE_YES+x} ]]
    printf 'upgrade <%s>\n' "$*"
    if [[ -f $HOME/result ]]; then exit "$(cat "$HOME/result")"; fi
    exit 0
fi'''))
        return r'''
unset XDG_CACHE_HOME XDG_STATE_HOME XDG_DATA_HOME
__dotfiles_path_order() { reply=("$TEST_MISE_LOG" relative "$HOME/missing" "${TEST_MISE_LOG:h}/.local/bin" "$TEST_BIN" "$TEST_BIN"); }
TEST_BIN=${commands[mise]:h}
export MISE_CD="$PWD" MISE_PYTHON_VERSION=bad HTTPS_PROXY=secret VIRTUAL_ENV=test
export MISE_SELF_UPDATE_AUTO=true MISE_SYSTEM_DEPS=auto MISE_SYSTEM_PACKAGES_SUDO=true
export CARGO_HOME="$HOME/.cargo/" MISE_DATA_DIR="$HOME/.local/share/mise"
'''

    def maintenance_during_dispatch(self):
        return self.mise_update_fixture('dispatch') + r'''
export TEST_MISE_VERSION=2026.12.14
snapshot() {
    typeset -p precmd_functions chpwd_functions _dotfiles_mise _dotfiles_mise_layout \
        _dotfiles_mise_warned _dotfiles_mise_comps _dotfiles_mise_installs _comps
    local name
    for name in __dotfiles_mise_before __dotfiles_mise_after; do
        print -r -- "$name ${+functions[$name]} ${functions[$name]-}"
    done
    print -rl -- "$PATH" "$MANPATH" "$INFOPATH" "$functions[mise]" "${(@kv)functions[(I)_mise_hook*]}"
}
check_command() {
    local expected=$1 before actual
    shift
    before=$(snapshot) || return 70
    "$@"
    actual=$?
    [[ $actual == $expected && $(snapshot) == "$before" ]] || {
        print -ru2 -- "$* changed dispatch state or returned $actual (expected $expected)"
        return 71
    }
}
exercise() {
    local tool rc
    for tool in update-mise clean-mise; do
        check_command 0 "$tool" --help && check_command 0 "$tool" --dry-run &&
            check_command 0 "$tool" || return $?
        for rc in 37 130 143; do
            print $rc >| "$HOME/result"
            TEST_MISE_PRUNE_STATUS=$rc check_command "$rc" "$tool" || return $?
        done
        command rm -f "$HOME/result"
    done
}
'''


    def test_mise_global_keeps_dispatch_state(self):
        setup = self.maintenance_during_dispatch()
        result = self.run_command([self.zsh, '-dic', setup + r'''
# Changing only a function must be observable with unchanged arrays.
mutate() { functions[$1]=$2; }
for name in __dotfiles_mise_before __dotfiles_mise_after _mise_hook_precmd; do
    saved_body=$functions[$name]
    check_command 0 mutate "$name" 'print changed' 2>/dev/null
    [[ $? == 71 ]] || exit 72
    check_command 0 unfunction "$name" 2>/dev/null
    [[ $? == 71 ]] || exit 73
    check_command 0 mutate "$name" '' 2>/dev/null
    [[ $? == 71 ]] || exit 74
    functions[$name]=$saved_body
done
for event in healthy precmd chpwd neither; do
    case $event in
        precmd) saved=("$chpwd_functions[@]"); chpwd_functions=() ;;
        chpwd) chpwd_functions=("$saved[@]"); precmd_functions=() ;;
        neither) chpwd_functions=() ;;
    esac
    exercise || exit $?
done
'''])
        self.assertEqual(len(result.stderr.splitlines()), 16)
        for line in result.stderr.splitlines():
            self.assertTrue(line.startswith('clean-mise: mise may process scheduled removals'), line)
        self.assertEqual(len(self.mise_calls('hook-env')), 1)
        self.assertEqual(len(self.mise_calls('ls')), 1)

        # Run the same dispatches with and without maintenance. Each line
        # ends at a real prompt. Only cd drives the directory callbacks.
        self.mise_parser(log=True)
        one, two = (self.mise_install('zig', v) for v in ('1.0', '2.0'))
        self.work = self.mise_project(self.work / 'one', one)
        second = self.mise_project(self.work.parent / 'two', two)
        self.env.update(TEST_ONE=str(self.work), TEST_TWO=str(second))
        script = self.home / 'follow.zsh'
        script.write_text(setup + r'''
record() { print -r -- "$*" >> "$TEST_MISE_LOG"; }
left() { record left; }
right() { record right; }
observe() {
    record "$1 $PWD $PATH $MANPATH $INFOPATH ${_comps[zig]-none} ${functions_source[_zig]-none}"
    typeset -p precmd_functions chpwd_functions _dotfiles_mise_layout _dotfiles_mise >> "$TEST_MISE_LOG"
}
step() {
    local event=$1 rc=$2
    shift 2
    precmd_functions=(left right)
    chpwd_functions=(left right)
    [[ $event != (healthy|precmd) ]] ||
        precmd_functions=(left __dotfiles_mise_before _mise_hook_precmd __dotfiles_mise_after right)
    [[ $event != (healthy|chpwd) ]] ||
        chpwd_functions=(left __dotfiles_mise_before _mise_hook_chpwd __dotfiles_mise_after right)
    record "start $event $rc $*"
    if [[ $arm == maintenance ]]; then
        print $rc >| "$HOME/result"
        TEST_MISE_PRUNE_STATUS=$rc check_command "$rc" "$@" >/dev/null || record failed
    fi
    record returned
}
move() {
    observe prompt
    if [[ $PWD == "$TEST_ONE" ]]; then
        builtin cd "$TEST_TWO" || record failed
    else
        builtin cd "$TEST_ONE" || record failed
    fi
    observe moved
}
record "pid $$"
''')
        batches = []
        for event in ('healthy', 'precmd', 'chpwd', 'neither'):
            for tool in ('update-mise', 'clean-mise'):
                commands = []
                for rc, option in ((0, ' --help'), (0, ' --dry-run'), (0, ''), (37, ''), (130, ''), (143, '')):
                    commands.extend([f'step {event} {rc} {tool}{option}', 'move', 'observe settled'])
                batches.append(commands)
        tmux = self.tmux_server('follow')

        def play(arm):
            self.mise_log.write_text('')
            self.run_command(tmux + ['new-session', '-d', '-s', arm, '-x', '160', '-y', '35', self.zsh, '-d'])
            start = f'arm={arm}; source "$HOME/follow.zsh"'
            for index, lines in enumerate([[start], *batches]):
                marker = f'{arm}-{index}>'
                keys = '\r'.join([*lines, f"PS1='{marker} '"])
                self.run_command(tmux + ['send-keys', '-t', arm, '-l', keys])
                self.run_command(tmux + ['send-keys', '-t', arm, 'Enter'])
                self.tmux_wait(tmux, arm, '\n' + marker)
            calls = self.mise_calls()
            self.assertEqual(calls.count('failed'), 0, arm)
            self.assertEqual(calls.count('returned'), 48)
            for stage in ('prompt ', 'moved ', 'settled '):
                self.assertEqual(sum(line.startswith(stage) for line in calls), 48, stage)
            # Three prompts and one cd per case, plus a prompt per batch marker.
            callbacks = [line for line in calls if line in ('left', 'right')]
            self.assertEqual(callbacks, ['left', 'right'] * (4 * 48 + len(batches)))
            pid, = [line.split()[1] for line in calls if line.startswith('pid ')]
            return [line.replace(f'<--shell-pid> <{pid}>', '<--shell-pid> <shell>') for line in calls
                    if not line.startswith(('pid ', 'native ', 'mise <--version>', 'mise <prune>'))]

        control = play('control')
        actual = play('maintenance')
        self.assertEqual(len(control), len(actual))
        for index, (expected, observed) in enumerate(zip(control, actual)):
            self.assertEqual(expected, observed, index)
        self.assertEqual(self.mise_calls().count('native <upgrade> <--global> <--dry-run>'), 4)
        self.assertEqual(self.mise_calls('prune').count('mise <prune> <--tools> <--dry-run>'), 4)
        self.assertEqual(self.mise_calls().count('native <upgrade> <--global>'), 16)
        self.assertEqual(self.mise_calls('prune').count('mise <prune> <--tools>'), 16)

    def test_mise_global_cli_and_verification(self):
        setup = self.mise_update_fixture()
        result = self.run_command([self.zsh, '-dic', setup + r'''
here=$PWD previous=$OLDPWD
export MISE_OFFLINE=true
update-mise --help || exit 51
for bad in '' -- --bump --yes --global python@3.14 asdf:uv 'a b' 'a/b' ä ＿ .bad; do
    update-mise "$bad"
    [[ $? == 2 ]] || exit 52
done
update-mise --dry-run --dry-run
[[ $? == 2 ]] || exit 53
update-mise python --dry-run
[[ $? == 2 ]] || exit 54
unset MISE_OFFLINE
update-mise || exit 55
update-mise --dry-run 7zip node python tool_1.0-rc++ || exit 56
update-mise uv || exit 57
[[ $PWD == "$here" && $OLDPWD == "$previous" && $MISE_SELF_UPDATE_AUTO == true &&
   $MISE_CD == "$here" && $MISE_DATA_DIR == "$HOME/.local/share/mise" ]] || exit 58
print 2026.12.13 > "$HOME/version"
update-mise
[[ $? == 1 ]] || exit 59
print 2026.12.14 >| "$HOME/version"
cp "$TEST_BIN/mise" "$HOME/swap"
update-mise
[[ $? == 1 ]] || exit 60
'''])
        self.assertIn('scheduled removals', result.stdout)
        self.assertIn('changed during verification', result.stderr)
        self.assertNotIn('secret', result.stderr)
        self.assertEqual([x for x in self.mise_calls() if x.startswith('native')], [
            'native <--version>', 'native <upgrade> <--global>',
            'native <--version>', 'native <upgrade> <--global> <--dry-run> <7zip> <node> <python> <tool_1.0-rc++>',
            'native <--version>', 'native <upgrade> <--global> <uv>',
            'native <--version>', 'native <--version>'])

    def test_mise_global_order_and_failures(self):
        setup = self.mise_update_fixture() + '''
functions[fixture_step]=$functions[__dotfiles_update_mise]
__dotfiles_update_mise() { print step; fixture_step "$@"; }
update-themes() { print themes >&3; }
update-mise() { exit 99; }
'''
        self.mock_brew()
        brew = ('brew <update>', 'brew <outdated> <--greedy>', 'outdated-package',
                'brew <upgrade> <--greedy>', 'brew <cleanup>')
        stages = (*USER_UPDATE_CALLS, 'step')
        success = (*stages, 'upgrade <upgrade --global>', 'themes')
        self.run_maintenance('update-system', '--greedy', setup=setup, calls=(*brew, *success))
        for dist in ('ubuntu', 'debian', 'synologydsm'):
            self.run_maintenance('update-user', setup=setup, platform=('linux', dist),
                                 calls=success)
        for rc in (37, 130, 143):
            (self.home / 'result').write_text(str(rc))
            self.run_maintenance('update-user', setup=setup, calls=success[:-1], code=rc)
        self.env.update(TEST_FAIL_STEP='vim', TEST_FAIL_STATUS='55')
        self.run_maintenance('update-user', setup=setup, calls=USER_UPDATE_CALLS, code=55)
        self.assertEqual(self.mise_calls('prune'), [])
        self.assertEqual([x for x in self.mise_calls() if x.startswith('native')],
                         ['native <--version>', 'native <upgrade> <--global>'] * 7)

    def test_mise_global_refuses_unsafe_launch_and_root(self):
        setup = self.mise_update_fixture()
        first = self.home / '.local/bin/mise'
        first.symlink_to(self.mise)
        self.mise_copy(self.bin / 'real-bin')
        self.env['TEST_ROOT'] = str(self.etc)
        result = self.run_command([self.zsh, '-dic', setup + r'''
deny() { update-mise --dry-run; [[ $? == 1 ]] || exit 70; }
update-mise --dry-run || exit 71
command rm -f "$HOME/.local/bin/mise"
cp "$TEST_BIN/mise" "$HOME/.local/bin/mise"
deny
command rm -f "$HOME/.local/bin/mise"
DOTFILES_MISE_BIN=relative deny
__MISE_TOOL_UPDATE='' deny
HOME=$TEST_ROOT deny
print secret > "$TEST_ROOT/.miserc.toml"
print secret > "$TEST_ROOT/.miserc.local.toml"
deny
command rm -f "$TEST_ROOT"/.miserc{,.local}.toml
for file in "$TEST_ROOT"/.miserc{,.local}.toml; do
    print secret > "$file"
    deny
    command rm -f "$file"
    command ln -s missing "$file"
    deny
    command rm -f "$file"
done
command mv "$TEST_BIN/mise" "$TEST_BIN/mise-old"
command ln -s real-bin "$TEST_BIN/mise"
deny
'''])
        self.assertNotIn('secret', result.stderr)
        self.assertIn('nested update', result.stderr)
        self.assertIn('verify HOME', result.stderr)
        self.assertEqual(result.stderr.count('cannot confirm absence'), 5)
        self.assertEqual([x for x in self.mise_calls() if x.startswith('native')],
                         ['native <--version>', 'native <upgrade> <--global> <--dry-run>'])


    def test_mise_global_account_records_and_platform_cache(self):
        setup = self.mise_update_fixture()
        for platform, lookup, record, cache, wrong in (
            (('macos', ''), 'dscacheutil', 'uid: $EUID\\ndir: %s\\n', 'Library/Caches', '.cache'),
            (('linux', 'ubuntu'), 'getent', 'fixture:x:$EUID:1::%s:/bin/zsh\\n', '.cache', 'Library/Caches'),
        ):
            with self.subTest(platform=platform):
                database = self.home / 'account'
                self.mock_command(lookup, f'''
/bin/cat {shlex.quote(str(database))}
[[ ! -f {shlex.quote(str(database))}.fail ]] || exit 37
''')
                self.env.update(RECORD=record, CACHE=cache, WRONG=wrong)
                self.run_maintenance('check_account', calls=('upgrade <upgrade --global --dry-run>',),
                                     platform=platform, setup=setup + r'''
check_account() {
    local valid=${RECORD//\$EUID/$EUID} row
    for row in '' malformed "${valid//$EUID/999999}" "$valid$valid" "$valid"; do
        printf "$row" "$HOME" >| "$HOME/account"
        XDG_CACHE_HOME="$HOME/$WRONG" update-mise --dry-run
        [[ $? == 1 ]] || return 90
        if [[ $row != "$valid" ]]; then
            XDG_CACHE_HOME="$HOME/$CACHE" update-mise --dry-run
            [[ $? == 1 ]] || return 91
        fi
    done
    # A well-formed row cannot override the lookup's failing exit status.
    : > "$HOME/account.fail"
    XDG_CACHE_HOME="$HOME/$CACHE" update-mise --dry-run
    [[ $? == 1 ]] || return 92
    command rm "$HOME/account.fail"
    XDG_CACHE_HOME="$HOME/$CACHE" update-mise --dry-run
}
''')
        self.assertEqual([x for x in self.mise_calls() if x.startswith('native')],
                         ['native <--version>', 'native <upgrade> <--global> <--dry-run>'] * 2)


    def test_mise_global_admission(self):
        setup = self.mise_update_fixture()
        paths = {
            'XDG_CONFIG_HOME': '.config', 'XDG_DATA_HOME': '.local/share', 'XDG_STATE_HOME': '.local/state',
            'XDG_CACHE_HOME': 'Library/Caches', 'MISE_CONFIG_DIR': '.config/mise',
            'MISE_DATA_DIR': '.local/share/mise', 'MISE_STATE_DIR': '.local/state/mise',
            'MISE_CACHE_DIR': 'Library/Caches/mise', 'MISE_INSTALLS_DIR': '.local/share/mise/installs',
            'MISE_INSTALL_STORE_DIR': '.local/share/mise/installs', 'MISE_DOWNLOADS_DIR': '.local/share/mise/downloads',
            'MISE_PLUGINS_DIR': '.local/share/mise/plugins', 'MISE_GLOBAL_CONFIG_ROOT': '.', 'MISE_TILDE_HOME': '.',
            'MISE_SYSTEM_CONFIG_DIR': '/etc/mise', 'MISE_SYSTEM_DIR': '/etc/mise',
            'MISE_SYSTEM_DATA_DIR': '/usr/local/share/mise', 'CARGO_HOME': '.cargo', 'RUSTUP_HOME': '.rustup',
        }
        conflicts = {}
        allowed = {}
        for name, path in paths.items():
            standard = str(self.home / path)
            allowed[name] = ['', standard, standard + '/']
            conflicts[name] = ['secret', standard + '//', standard + '/..', '~']
        for name in ('GLOBAL_CONFIG_FILE', 'CONFIG_FILE', 'SYSTEM_CONFIG_FILE', 'TMP_DIR'):
            allowed['MISE_' + name] = ['']
            conflicts['MISE_' + name] = ['secret']
        yes, no = ['1', 'TrUe', 'YES', 'y', 'On'], ['0', 'false', 'NO', 'N', 'oFf']
        for name in ('AUTO_ENV', 'ENV_CONF_D', 'USE_TOML', 'NO_CONFIG', 'OFFLINE', 'NO_HOOKS', 'SAFE',
                     'NO_ENV', 'PARANOID'):
            values = yes + no + ['unknown', '', 'config,env_files']
            blocked = {'AUTO_ENV': yes + no, 'ENV_CONF_D': yes + no, 'USE_TOML': no,
                       'PARANOID': [v for v in values if v not in no]}.get(name, yes)
            allowed['MISE_' + name] = [v for v in values if v not in blocked]
            conflicts['MISE_' + name] = blocked
        for name in ('ENV PROFILE ENVIRONMENT IGNORED_CONFIG_PATHS ENABLE_TOOLS DISABLE_TOOLS ENABLE_BACKENDS '
                     'DISABLE_BACKENDS SHIMS_DIR SYSTEM_SHIMS_DIR SYSTEM_INSTALLS_DIR SHARED_INSTALL_DIRS '
                     'SYSTEM_PLUGINS_DIRS INSTALL_LAYOUT UPGRADE_AUTO_PRUNE UPGRADE_PRUNE_AFTER PRUNE_EXCLUDE '
                     'PRUNE_FORGET_UNUSED_AFTER CARGO_HOME RUSTUP_HOME MINIMUM_RELEASE_AGE '
                     'MINIMUM_RELEASE_AGE_EXCLUDES INSTALL_BEFORE').split():
            conflicts['MISE_' + name] = ['', 'secret']
        self.assertEqual(len(conflicts), 55)
        cases = self.work / 'cases'
        cases.write_text(''.join(f'{kind}\t{name}\t{value}\n' for kind, group in
                                 (('allow', allowed), ('deny', conflicts))
                                 for name, values in group.items() for value in values))
        # Exercise all decisions in one shell. For each name also check
        # propagation through the three public entry paths.
        result = self.run_command([self.zsh, '-dic', setup + r'''
unset MISE_DATA_DIR CARGO_HOME
account_home=$HOME
export TEST_FAIL_STEP=
__dotfiles_require_plugin_config() { :; }
__dotfiles_plugin_preflight() { :; }
__dotfiles_manager_missing() { return 1; }
__dotfiles_plugin_command() { :; }
update-themes() { exit 67; }
clean-system() { exit 68; }
check() {
    local key=$2
    local "$key=secret"
    __dotfiles_mise_admit || exit 60
    export "$key=$3"
    if [[ $1 == allow ]]; then
        __dotfiles_mise_admit || { print -u2 "failed $key"; exit 61; }
    else
        __dotfiles_mise_admit 2>/dev/null && { print -u2 "unexpected $key"; exit 62; }
        if [[ $last != "$key" || $key == MISE_(OFFLINE|NO_HOOKS|SAFE|NO_ENV|PARANOID) ]]; then
            for op in update-mise 'update-mise --dry-run' update-user; do
                ${=op} > /dev/null 2>| "$HOME/diagnostic"
                [[ $? == 1 && $(<"$HOME/diagnostic") == *"$key"*'standard session'* &&
                   $(<"$HOME/diagnostic") != *secret* && ${(P)key} == "$3" ]] || {
                    print -u2 "$op $key $(<"$HOME/diagnostic")"; exit 63
                }
            done
            last=$key
        fi
    fi
}
while IFS=$'\t' read -r mode name value; do check "$mode" "$name" "$value"; done < cases
print done
'''], timeout=60)
        self.assertEqual(result.stdout, 'done\n')
        self.assertEqual([x for x in self.mise_calls() if x.startswith('native')], [])

    def test_mise_homebrew_replacement(self):
        setup = self.mise_update_fixture()
        prefix = self.work / 'arm'
        link = prefix / 'bin/mise'
        link.parent.mkdir(parents=True)
        self.mise_copy(prefix / 'bin/brew')
        old = self.mise_copy(prefix / 'Cellar/mise/1/bin/mise')
        new = self.mise_copy(prefix / 'Cellar/mise/2/bin/mise')
        new.write_text(self.mise.read_text().replace("printf 'upgrade ", "printf 'new "))
        self.env.update(OLD_FILE=str(old), NEW_FILE=str(new), LINK=str(link), DOTFILES_MISE_BIN=str(link))
        setup += r'''
__dotfiles_path_order() { reply=("${LINK:h}" "$TEST_BIN"); }
[[ $functions[mise] == *"$LINK"* ]] || exit 90
if [[ $PIN == both ]]; then
    functions[mise]="command $OLD_FILE \"\$@\""
fi
target=$LINK
[[ $PIN == stable ]] || target=$OLD_FILE
functions[_mise_hook]="eval \"\$($target hook-env --shell-pid \$\$ -s zsh)\""
before=$functions[mise]$functions[_mise_hook]
update-packages() {
    command ln -sf "$NEW_FILE" "$LINK" || exit 91
    [[ $REMOVE == no ]] || command rm -f "$OLD_FILE"
    return "$PACKAGE_STATUS"
}
update-themes() { [[ $before == "$functions[mise]$functions[_mise_hook]" ]] || exit 92; }
'''
        for pin in ('stable', 'both', 'hook'):
            for remove, status in (('no', 0), ('yes', 0), ('yes', 143)):
                with self.subTest(pin=pin, remove=remove, status=status):
                    if not old.exists():
                        self.mise_copy(old)
                    link.unlink(missing_ok=True)
                    link.symlink_to(old)
                    self.env.update(PIN=pin, REMOVE=remove, PACKAGE_STATUS=str(status))
                    calls = () if status else (*USER_UPDATE_CALLS, 'new <upgrade --global>')
                    diagnostic = self.run_maintenance('update-system', setup=setup, calls=calls, code=status)
                    self.assertEqual(diagnostic.count('Homebrew replaced mise'), int(pin != 'stable'), diagnostic)
        self.assertEqual([x for x in self.mise_calls() if x.startswith('native')],
                         ['native <--version>', 'native <upgrade> <--global>'] * 6)

        # Intel can use a separate repository. Once its Cellar exists,
        # even an otherwise valid prefix installation is the wrong file.
        prefix = self.work / 'intel'
        repo = prefix / 'Homebrew'
        link = prefix / 'bin/mise'
        link.parent.mkdir(parents=True)
        (link.parent / 'brew').symlink_to(self.mise_copy(repo / 'bin/brew'))
        self.env.update(LINK=str(link), DOTFILES_MISE_BIN=str(link), PACKAGE_STATUS='0', PIN='both')
        for base in (prefix, repo):
            old = self.mise_copy(base / 'Cellar/mise/1/bin/mise')
            new = self.mise_copy(base / 'Cellar/mise/2/bin/mise')
            new.write_text(self.mise.read_text())
            link.unlink(missing_ok=True)
            link.symlink_to(old)
            self.env.update(OLD_FILE=str(old), NEW_FILE=str(new), REMOVE='no')
            diagnostic = self.run_maintenance('update-system', setup=setup,
                                              calls=(*USER_UPDATE_CALLS, 'upgrade <upgrade --global>'))
            self.assertEqual(diagnostic.count('Homebrew replaced mise'), 1)
        expected = ['native <--version>', 'native <upgrade> <--global>']
        unsafe = self.mise_copy(repo / "Cellar/mise/4/bin/mise")
        unsafe.chmod(0o777)
        for target in (prefix / 'Cellar/mise/2/bin/mise', self.work / 'arm/Cellar/mise/2/bin/mise',
                       self.mise_copy(repo / 'Cellar/other/2/bin/mise'), repo / 'Cellar/mise/3/bin/mise', unsafe):
            link.unlink()
            link.symlink_to(old)
            self.env['NEW_FILE'] = str(target)
            diagnostic = self.run_maintenance('update-system', setup=setup, calls=USER_UPDATE_CALLS, code=1)
            self.assertNotIn('Homebrew replaced mise', diagnostic)
        self.assertEqual([x for x in self.mise_calls() if x.startswith('native')], expected * 8)

        # Keep the old file, but never use it after a confirmed change.
        self.env['NEW_FILE'] = str(new)
        interrupted = setup + r'''
update-themes() { print themes >&3; [[ $TEST_FAIL_STEP != themes ]] || return "$TEST_FAIL_STATUS"; }
'''
        for rc in (37, 130, 143):
            for stage, calls in (
                ('package', ()), ('update-plugins', USER_UPDATE_CALLS[:1]), ('vim', USER_UPDATE_CALLS),
                ('upgrade', (*USER_UPDATE_CALLS, 'upgrade <upgrade --global>')),
                ('themes', (*USER_UPDATE_CALLS, 'upgrade <upgrade --global>', 'themes')),
            ):
                with self.subTest(stage=stage, rc=rc):
                    link.unlink()
                    link.symlink_to(old)
                    self.env.update(TEST_FAIL_STEP=stage, TEST_FAIL_STATUS=str(rc),
                                    PACKAGE_STATUS=str(rc if stage == 'package' else 0))
                    (self.home / 'result').write_text(str(rc if stage == 'upgrade' else 0))
                    offset = len(self.mise_calls())
                    optional = stage == 'themes' and rc == 37
                    diagnostic = self.run_maintenance('update-system', setup=interrupted, calls=calls,
                                                      code=0 if optional else rc)
                    self.assertEqual(diagnostic.count('optional theme refresh failed'), int(optional))
                    self.assertEqual(diagnostic.count('Homebrew replaced mise'), 1, diagnostic)
                    self.assertEqual([x for x in self.mise_calls()[offset:] if x.startswith('native')],
                                     expected if stage in ('upgrade', 'themes') else [])


    def test_clean_mise_preserves_hook_state_and_native_status(self):
        self.mise_fixture()
        self.env['TEST_MISE_VERSION'] = '2026.12.14 fixture'
        result = self.run_command([self.zsh, '-dic', r'''
snapshot() {
    typeset -p precmd_functions chpwd_functions _dotfiles_mise _dotfiles_mise_layout \
        _dotfiles_mise_warned _dotfiles_mise_comps
    print -rl -- "${MANPATH-}" "${INFOPATH-}" "${functions[_mise_hook]-}" "${functions[mise]-}"
}
export MISE_CD="$HOME/elsewhere" MISE_SELF_UPDATE_AUTO=true MISE_SYSTEM_DEPS=auto MISE_SYSTEM_PACKAGES_SUDO=true
before=$(snapshot) here=$PWD previous=$OLDPWD
print -r -- '-- clean' >> "$TEST_MISE_LOG"
clean-mise --help || exit 60
clean-mise --dry-run extra && exit 61
[[ $? == 2 ]] || exit 62
clean-mise --dry-run || exit 63
TEST_MISE_PRUNE_STATUS=130 clean-mise
[[ $? == 130 ]] || exit 64
[[ $(snapshot) == "$before" && $PWD == "$here" && $OLDPWD == "$previous" &&
    $MISE_CD == "$HOME/elsewhere" && $MISE_SELF_UPDATE_AUTO == true &&
    $MISE_SYSTEM_DEPS == auto && $MISE_SYSTEM_PACKAGES_SUDO == true ]] || exit 65
'''])
        calls = self.mise_log.read_text().split('-- clean\n', 1)[1].splitlines()
        self.assertEqual(calls, ['mise <--version>', 'mise <prune> <--tools> <--dry-run>',
                                 'mise <--version>', 'mise <prune> <--tools>'])
        self.assertIn('Dry-run removes nothing', result.stdout)
        self.assertEqual(result.stdout.count(f'pruning from {self.work}\n'), 2)
        self.assertEqual(result.stderr.count('mise may process scheduled removals'), 1)

    def test_clean_mise_rejects_old_replaced_or_unverified_executable(self):
        self.mise_fixture()
        replacement = self.mise_copy(self.work / 'replacement/mise')
        self.env['TEST_MISE_REPLACEMENT'] = str(replacement)
        self.mise.write_text(self.mise.read_text().replace('    --version)\n', r'''    --version)
        if [[ ${TEST_MISE_REPLACE-} == 1 ]]; then
            mv -- "$TEST_MISE_REPLACEMENT" "$0"
        fi
'''))
        result = self.run_command([self.zsh, '-dic', r'''
TEST_MISE_VERSION=2026.12.13 clean-mise
[[ $? == 1 ]] || exit 60
DOTFILES_MISE_BIN=relative clean-mise
[[ $? == 1 ]] || exit 61
(readonly MISE_CD=$HOME/elsewhere; clean-mise --dry-run)
[[ $? == 1 ]] || exit 63
TEST_MISE_VERSION=2026.12.14 TEST_MISE_REPLACE=1 clean-mise
[[ $? == 1 ]] || exit 62
'''])
        self.assertEqual(self.mise_calls('--version'), ['mise <--version>'] * 2)
        self.assertEqual(self.mise_calls('prune'), [])
        self.assertIn('requires mise 2026.12.14 or later', result.stderr)
        self.assertIn('not a trusted absolute executable', result.stderr)
        self.assertIn('executable changed during verification', result.stderr)

    def test_clean_mise_help_absence_late_install_and_name_ownership(self):
        self.isolate_startup()
        late = self.mock_command('mise', 'exit 89')
        late_dir = self.work / 'late'
        late_dir.mkdir()
        late.rename(late_dir / 'mise')
        self.env['TEST_MISE_LATE'] = str(late_dir)
        self.env['TEST_MISE_DEST'] = str(late)
        result = self.run_command([self.zsh, '-dic', r'''
update-mise --help || exit 65
update-mise
[[ $? == 1 ]] || exit 66
__dotfiles_update_mise aggregate || exit 67
clean-mise --help || exit 60
clean-mise
[[ $? == 1 ]] || exit 61
(( ! $+commands[mise] )) || exit 71
command mv "$TEST_MISE_LATE/mise" "$TEST_MISE_DEST" || exit 72
update-mise
[[ $? == 1 ]] || exit 68
__dotfiles_update_mise aggregate
[[ $? == 1 ]] && (( ! $+functions[__dotfiles_mise_upgrade] )) || exit 69
clean-mise --dry-run
[[ $? == 1 ]] && (( ! $+functions[__dotfiles_mise_prune] )) || exit 62
'''])
        self.assertIn('mise is unavailable', result.stderr)
        self.assertIn('start a new Zsh session to load mise verification', result.stderr)
        late.rename(late_dir / 'mise')
        for owner in ('alias', 'function', 'PATH'):
            with self.subTest(owner=owner):
                if owner == 'PATH':
                    self.mock_command('clean-mise', 'echo external')
                    self.mock_command('update-mise', 'echo external')
                else:
                    code = "alias clean-mise='print -r -- user-alias'" if owner == 'alias' else (
                        'clean-mise() { print -r -- user-function; }')
                    (self.home / '.zshenv.local').write_text(code + '\n' + code.replace('clean-', 'update-') + '\n')
                result = self.run_command([self.zsh, '-dic', 'clean-mise; update-mise'])
                self.assertEqual(result.stdout.splitlines(), ['external' if owner == 'PATH' else f'user-{owner}'] * 2)
                (self.home / '.zshenv.local').unlink(missing_ok=True)

    def test_mise_absent_or_noninteractive_adds_nothing(self):
        self.isolate_startup()
        for cmd in ('uv', 'uvx'):
            self.mock_command(cmd, f"printf '%s\\n' 'compdef _files {cmd}'")
        # Without mise, nothing of the integration exists and uv completion is immediate.
        result = self.run_command([self.zsh, '-dic', '''
print -r -- "${+_dotfiles_mise} ${+functions[refresh-mise]} ${+functions[show-mise-status]}"
print -r -- "${(k)functions[(I)__dotfiles_mise_*]}|${(@M)precmd_functions:#*mise*}|${(@M)chpwd_functions:#*mise*}"
print -r -- "${+__DOTFILES_MISE_MANPATH} ${+__DOTFILES_MISE_INFOPATH} ${_comps[uv]} ${_comps[uvx]}"
print -r -- "$MANPATH|$INFOPATH"
'''])
        self.assertEqual(result.stdout.splitlines(), [
            '0 0 0', '||', '0 0 _files _files',
            f'{self.home}/.local/share/man:|{self.home}/.local/share/info:'])
        self.assertEqual(result.stderr, '')
        # A non-interactive shell neither activates mise nor loads the module.
        self.mise_fixture(startup=False)
        result = self.run_command([self.zsh, '-dc', '''
source "$ZDOTDIR/.zshrc"; source "$ZDOTDIR/runtime/integrations/mise.zsh"
print -r -- "${+_dotfiles_mise} ${+functions[_mise_hook]}"
'''])
        self.assertEqual((result.stdout, result.stderr), ('0 0\n', ''))
        self.assertEqual(self.mise_calls(), [])

    def mise_copy(self, path, **settings):
        # Another mise executable with its own fixture settings, such as
        # version='...', completion='...' or log=PATH for TEST_MISE_LOG.
        path.parent.mkdir(parents=True, exist_ok=True)
        prefix = ''.join(f'TEST_MISE_{name.upper()}={shlex.quote(str(value))}\n' for name, value in settings.items())
        path.write_text('#!/bin/bash\nset -euo pipefail\n' + prefix + MISE_MOCK)
        path.chmod(0o755)
        return path

    def test_mise_activation_layouts_and_failures(self):
        self.mise_fixture()
        status = PROMPT + '''
print -r -- "${(j: :)${(@M)precmd_functions:#*mise*}} | ${(j: :)${(@M)chpwd_functions:#*mise*}} | $_dotfiles_mise_initial_env"
show-mise-status | sed -n '1,4p;6p'
'''
        # mise 2026.6 and later select the initial tools during activation, and
        # sourcing the module again changes nothing.
        result = self.run_command([self.zsh, '-dic', status + 'source "$ZDOTDIR/runtime/integrations/mise.zsh"; prompt; ' + status])
        expected = ['__dotfiles_mise_before _mise_hook_precmd __dotfiles_mise_after | '
                    '__dotfiles_mise_before _mise_hook_chpwd __dotfiles_mise_after | 1',
                    'mise integration: active', f'executable: {self.mise} (from PATH)',
                    'activation: dotfiles, initial environment: verified, MISE_ACTIVATE_SHIMS=false',
                    'update boundary: verified', 'last discovery: empty']
        self.assertEqual(result.stdout.splitlines(), expected * 2)
        self.assertEqual((result.stderr, len(self.mise_calls('activate'))), ('', 1))
        # An explicit shims setting stays as set.
        self.env['TEST_MISE_SHIMS'] = self.env['MISE_ACTIVATE_SHIMS'] = 'true'
        self.run_command([self.zsh, '-dic', '[[ $MISE_ACTIVATE_SHIMS == true && -n $functions[_mise_hook] ]]'])
        del self.env['TEST_MISE_SHIMS'], self.env['MISE_ACTIVATE_SHIMS']

        # mise 2024.12 and earlier select the tools at the first prompt, so
        # discovery and the Python selection wait for it.
        self.mise_log.unlink()
        self.env['TEST_MISE_LAYOUT'] = 'legacy'
        result = self.run_command([self.zsh, '-dic', status + '''
print -r -- "before: $(calls ls) ${+functions[__dotfiles_python_environment]}"
prompt; prompt
print -r -- "after: $(calls ls) $_dotfiles_mise[discovery]"
'''])
        # Until then, the healthy integration reports its pending discovery.
        self.assertEqual(result.stdout.splitlines(), [
            '__dotfiles_mise_before _mise_hook __dotfiles_mise_after | '
            '__dotfiles_mise_before _mise_hook __dotfiles_mise_after | 0',
            'mise integration: active (initial discovery pending)', f'executable: {self.mise} (from PATH)',
            'activation: dotfiles, initial environment: deferred, MISE_ACTIVATE_SHIMS=false',
            'update boundary: verified', 'last discovery: pending', 'before: 0 1', 'after: 1 empty'])

        # Without a recognized hook, only startup and refresh-mise update the resources.
        self.env['TEST_MISE_LAYOUT'] = 'nohooks'
        result = self.run_command([self.zsh, '-dic', status + 'refresh-mise; print -r -- "refresh $?"'])
        self.assertIn('mise integration: degraded', result.stdout)
        self.assertIn('update boundary: unavailable', result.stdout)
        self.assertIn('refresh 1', result.stdout)
        self.assertIn('only startup and refresh-mise update the resources', result.stderr)

        # Activation failures stop the integration without stopping the shell.
        for layout, message in (('fail', 'mise activate zsh failed'),
                                ('evalfail', 'evaluating mise activate zsh failed')):
            with self.subTest(layout=layout):
                self.mise_log.unlink(missing_ok=True)
                self.env['TEST_MISE_LAYOUT'] = layout
                result = self.run_command([self.zsh, '-dic', PROMPT + '''
prompt; prompt
show-mise-status | sed -n 1p
print -r -- "${(j: :)${(@M)precmd_functions:#__dotfiles_mise*}} ${+__DOTFILES_MISE_MANPATH} done"
'''])
                self.assertEqual(result.stdout.splitlines(), ['mise integration: failed', ' 0 done'])
                self.assertEqual(result.stderr.count(message), 1, result.stderr)
                self.assertEqual(self.mise_calls('ls'), [])

        # A missing module is reported, and the rest of the startup continues.
        self.env['TEST_MISE_LAYOUT'] = 'modern'
        (self.shell_dir / 'runtime/integrations/mise.zsh').unlink()
        result = self.run_command([self.zsh, '-dic', 'print -r -- "${+functions[_mise_hook]} $_dotfiles_zsh_status"'])
        self.assertEqual(result.stdout, '0 1\n')
        self.assertIn('mise.zsh is missing, so mise is not activated', result.stderr)

    def test_mise_reactivation_repairs_the_next_interactive_dispatch(self):
        maintenance = self.maintenance_during_dispatch()
        self.mise_parser(log=True)
        one, two = (self.mise_install('zig', version) for version in ('1.0', '2.0'))
        self.work = self.mise_project(self.work / 'one', one)
        second = self.mise_project(self.work.parent / 'two', two)
        self.env.update(TEST_MISE_ONE=str(self.work), TEST_MISE_TWO=str(second))
        (self.home / 'dispatch').touch()
        setup = self.home / 'dispatch.zsh'
        setup.write_text(maintenance + r'''
trace() { print -r -- "$*" >> "$HOME/dispatch"; }
left() { trace left; }
right() { trace right; }
functions[fixture_before]=$functions[__dotfiles_mise_before]
functions[fixture_after]=$functions[__dotfiles_mise_after]
__dotfiles_mise_before() { trace before; fixture_before; }
__dotfiles_mise_after() { trace after; fixture_after; }
precmd_functions=(left __dotfiles_mise_before _mise_hook_precmd __dotfiles_mise_after right)
chpwd_functions=(left __dotfiles_mise_before _mise_hook_chpwd __dotfiles_mise_after right)
wrap_native() {
    functions[fixture_precmd]=$functions[_mise_hook_precmd]
    functions[fixture_chpwd]=$functions[_mise_hook_chpwd]
    _mise_hook_precmd() { trace precmd; fixture_precmd; }
    _mise_hook_chpwd() { trace chpwd; fixture_chpwd; }
}
show() {
    trace "$1 ${path[1]:t} ${path[1]:h:t} ${MANPATH-} ${INFOPATH-} ${functions_source[_zig]-none}"
}
wrapper=$functions[mise]
eval "$(mise activate zsh)"
[[ $functions[mise] == "$wrapper" ]] || trace wrapper-changed
wrap_native
exercise >/dev/null || trace maintenance-failed
trace reactivated
cd "$TEST_MISE_TWO"; show early
''')
        tmux = self.tmux_server('mise-dispatch')
        self.run_command(tmux + ['new-session', '-d', '-s', 'dispatch', '-x', '160', '-y', '35', self.zsh, '-d'])

        def dispatch(command, marker):
            self.run_command(tmux + ['send-keys', '-t', 'dispatch', '-l', command + f"; PS1='{marker}> '"])
            self.run_command(tmux + ['send-keys', '-t', 'dispatch', 'Enter'])
            self.tmux_wait(tmux, 'dispatch', '\n' + marker + '>')

        dispatch('source "$HOME/dispatch.zsh"', 'after-cd')
        dispatch('show settled; trace reorder; '
                 'precmd_functions=(left __dotfiles_mise_before __dotfiles_mise_after right _mise_hook_precmd)',
                 'after-reorder')
        dispatch('trace next', 'after-next')
        lines = (self.home / 'dispatch').read_text().splitlines()
        early = next(line for line in lines if line.startswith('early '))
        settled = next(line for line in lines if line.startswith('settled '))
        self.assertRegex(early, r'^early bin 2\.0 .*1\.0/share/zsh/site-functions/_zig$')
        self.assertIn(f'{one}/share/man', early)
        self.assertIn(f'{one}/share/info', early)
        self.assertIn(f'{two}/share/man', settled)
        self.assertIn(f'{two}/share/info', settled)
        self.assertIn(f'{two}/share/zsh/site-functions/_zig', settled)
        self.assertEqual(lines, [
            'reactivated', 'left', 'before', 'after', 'right', 'chpwd', early,
            'left', 'right', 'before', 'precmd', 'after', settled,
            'reorder', 'left', 'before', 'after', 'right', 'precmd',
            'next', 'left', 'right', 'before', 'precmd', 'after',
        ])
        self.assertEqual(
            [re.sub(r' <--shell-pid> <\d+> <-s> <zsh>', '', call)
             for call in self.mise_calls('hook-env')],
            ['mise <hook-env> <--force>'] * 2 + ['mise <hook-env> <--reason> <chpwd>']
            + ['mise <hook-env> <--reason> <precmd>'] * 2,
        )
        self.assertEqual(len(self.mise_calls('ls')), 2)
        self.assertEqual(self.mise_calls().count('parser'), 2)
        self.assertEqual(self.mise_calls('completion'), [])

        # The repaired array can belong to the other event. Neither event
        # identifies itself to the shared after callback, so defer once in
        # both directions and catch up through the next dispatch.
        dispatch('precmd_functions=(left _mise_hook_precmd right); cd "$TEST_MISE_ONE"; show other-precmd',
                 'repair-precmd')
        dispatch('show precmd-repaired; chpwd_functions=(left _mise_hook_chpwd right); '
                 'print -r -- "$(<"$TEST_MISE_TWO/.fixture-tools")" >| .fixture-tools; '
                 'print -r -- "$(<"$TEST_MISE_TWO/.fixture-json")" >| .fixture-json',
                 'repair-chpwd')
        dispatch('show other-chpwd', 'settle-chpwd')
        dispatch('show chpwd-repaired', 'other-repaired')
        lines = (self.home / 'dispatch').read_text().splitlines()
        for label, active, resources in (
            ('other-precmd', one, two), ('precmd-repaired', one, one),
            ('other-chpwd', two, one), ('chpwd-repaired', two, two),
        ):
            with self.subTest(event=label):
                line = next(line for line in lines if line.startswith(label + ' '))
                self.assertTrue(line.startswith(f'{label} bin {active.name} '), line)
                self.assertIn(f'{resources}/share/man', line)
                self.assertIn(f'{resources}/share/info', line)
                self.assertTrue(line.endswith(f'{resources}/share/zsh/site-functions/_zig'), line)
        self.assertEqual(len(self.mise_calls('ls')), 4)

        # Absence from the live array is no proof of which event dispatched
        # this callback. A third party can edit that array mid-dispatch.
        dispatch('remove_owned() { trace removed; precmd_functions=(left _mise_hook_precmd right); }; '
                 'trace snapshot; precmd_functions=(left __dotfiles_mise_before remove_owned '
                 '__dotfiles_mise_after _mise_hook_precmd right)', 'snapshot-edited')
        dispatch('trace snapshot-next', 'snapshot-repaired')
        lines = (self.home / 'dispatch').read_text().splitlines()
        self.assertEqual(lines[lines.index('snapshot'):], [
            'snapshot', 'left', 'before', 'removed', 'after', 'precmd', 'right',
            'snapshot-next', 'left', 'before', 'precmd', 'after', 'right',
        ])
        self.assertEqual(len(self.mise_calls('ls')), 4)

    def test_mise_initial_discovery_uses_a_working_precmd(self):
        self.mise_fixture()
        project = self.mise_project(self.work / 'project', self.mise_install('zig', '1.0'))
        self.work = project
        setup = self.home / '.zshenv.local'
        for name, hooks, boundary, startup, completion in (
            ('both', '', 'verified', 'pending', '_zig'),
            ('precmd only', 'chpwd_functions=()', 'partial', 'pending', '_zig'),
            ('chpwd only', 'precmd_functions=()', 'partial', 'valid', 'none'),
            ('neither', 'precmd_functions=() chpwd_functions=()', 'unavailable', 'valid', 'none'),
            ('undefined', 'unfunction _mise_hook_precmd', 'partial', 'valid', 'none'),
        ):
            with self.subTest(name=name):
                setup.write_text('eval "$(MISE_ACTIVATE_SHIMS=false mise activate zsh)"\n' + hooks + '\n')
                self.mise_log.unlink(missing_ok=True)
                result = self.run_command([self.zsh, '-dic', PROMPT + r'''
show-mise-status | sed -n '1p;4p; /last discovery/p'
TEST_MISE_ENV_RECORD=fixture-precmd
prompt; prompt
print -r -- "${_comps[zig]-none} $_dotfiles_mise[discovery]"
'''])
                initial = 'active (initial discovery pending)' if name == 'both' else 'degraded'
                self.assertEqual(result.stdout.splitlines(), [
                    f'mise integration: {initial}', f'update boundary: {boundary}',
                    f'last discovery: {startup}', f'{completion} valid',
                ])
                self.assertEqual(len(self.mise_calls('ls')), 1)
                self.assertEqual(result.stderr, '')

    def test_mise_native_eval_failure_and_cd_skip(self):
        self.mise_fixture('dispatch')
        self.mise_parser(log=True)
        one, two = (self.mise_install('zig', version) for version in ('1.0', '2.0'))
        self.work = self.mise_project(self.work / 'one', one)
        other = self.mise_project(self.work.parent / 'other', one)
        updated = self.mise_project(self.work.parent / 'updated', two)
        self.env['TEST_MISE_HOOK_FAIL'] = '1'
        result = self.run_command([self.zsh, '-dic', PROMPT + r'''
show() {
    local version=none
    [[ $path[1] != "$TEST_MISE_ROOT"/* ]] || version=${path[1]:h:t}
    print -r -- "$1 $version ${_comps[zig]-none} $(calls ls) $(calls hook-env)"
}
show-mise-status | sed -n '3p'
command mise hook-env --force; print -r -- "hook-env $?"
_mise_hook --force; print -r -- "eval $? ${+__MISE_DIFF}"
show startup; prompt; prompt; show failed
unset TEST_MISE_HOOK_FAIL
prompt; show recovered
# In one command list, change the configuration after the native cd update.
cd "$1"; print -r -- "$(<"$2/.fixture-tools")" >| .fixture-tools
print -r -- "$(<"$2/.fixture-json")" >| .fixture-json
show chpwd; prompt; show skipped; prompt; show changed; prompt; show steady
''', 'startup', str(other), str(updated)])
        self.assertEqual(result.stdout.splitlines(), [
            'activation: dotfiles, initial environment: unconfirmed, MISE_ACTIVATE_SHIMS=false',
            'hook-env 42', 'eval 0 0', 'startup none none 0 3',
            'failed none none 1 4', 'recovered 1.0 _zig 2 5',
            'chpwd 1.0 _zig 2 6', 'skipped 1.0 _zig 2 6',
            'changed 2.0 _zig 3 7', 'steady 2.0 _zig 3 8',
        ])
        self.assertEqual(self.mise_calls().count('parser'), 3)
        self.assertEqual(result.stderr, '')

    def test_mise_recovers_before_cleanup_and_refreshes_after_deactivation(self):
        self.mise_fixture('dispatch')
        self.work = self.mise_project(self.work / 'project', self.mise_install('zig', '1.0'))
        other = self.mise_copy(self.work.parent / 'other/mise')
        result = self.run_command([self.zsh, '-dic', PROMPT + r'''
left() { :; }
right() { :; }
precmd_functions=(left "${precmd_functions[@]}" right)
deactivate() {
    add-zsh-hook -d precmd _mise_hook_precmd
    add-zsh-hook -d chpwd _mise_hook_chpwd
    unfunction _mise_hook_precmd _mise_hook_chpwd _mise_hook mise
    unset __MISE_DIFF
}
show() {
    print -r -- "$1 $(calls ls) ${_comps[zig]-none} ${(j: :)precmd_functions}"
}
deactivate; eval "$(MISE_ACTIVATE_SHIMS=false mise activate zsh)"; prompt; prompt; show early
eval "$("$1" activate zsh)"; prompt; prompt; show switched
deactivate; prompt; prompt; show cleaned
eval "$(MISE_ACTIVATE_SHIMS=false mise activate zsh)"; prompt; prompt; show manual
refresh-mise >/dev/null; show restored
''', 'startup', str(other)])
        layout = '__dotfiles_mise_before _mise_hook_precmd __dotfiles_mise_after'
        self.assertEqual(result.stdout.splitlines(), [
            f'early 1 _zig left right {layout}', f'switched 2 _zig left right {layout}',
            'cleaned 2 none left right', 'manual 2 none left right _mise_hook_precmd',
            f'restored 3 _zig left right {layout}',
        ])
        self.assertEqual(result.stderr, '')

    def test_mise_reports_live_hook_problems_and_preserves_external_callbacks(self):
        self.mise_fixture()
        self.work = self.mise_project(self.work / 'project', self.mise_install('zig', '1.0'))
        self.mise_parser(log=True)
        result = self.run_command([self.zsh, '-dic', PROMPT + r'''
left() { :; }
right() { :; }
show() {
    local before=$(snapshot)
    show-mise-status >| "$HOME/status"
    [[ $(snapshot) == "$before" ]] || exit 70
    sed -n '1p; /^update boundary/,+2p' "$HOME/status"
}
snapshot() {
    typeset -p precmd_functions chpwd_functions _dotfiles_mise _dotfiles_mise_layout _comps
    print -r -- "${MANPATH-} ${INFOPATH-}"
}
# A distant native duplicate leaves the cached adjacent positions intact.
precmd_functions=(left "${precmd_functions[@]}")
chpwd_functions=(right "${chpwd_functions[@]}")
prompt
print -r -- "${(j: :)precmd_functions}"
precmd_functions+=(left _mise_hook_precmd right)
show
# Repair only the owned entries in a visibly changed, ambiguous layout.
precmd_functions=(left __dotfiles_mise_before __dotfiles_mise_after __dotfiles_mise_before _mise_hook_precmd right _mise_hook_precmd)
prompt
print -r -- "${(j: :)precmd_functions}"
PS4='+ %N> '
setopt xtrace
prompt; prompt
unsetopt xtrace
# Mixing legacy and modern callbacks is also ambiguous.
chpwd_functions+=(_mise_hook)
show
refresh-mise --force >/dev/null 2>&1
print -r -- "${(j: :)chpwd_functions}"
# A valid event with no observers can be reattached by the other event's
# remaining observer. Same-length changes in a known bad layout count.
precmd_functions=(left _mise_hook_precmd right left right left)
show
for hook in $chpwd_functions; do $hook; done
print -r -- "${(j: :)precmd_functions}"
show
'''])
        self.assertEqual(result.stdout.splitlines(), [
            'left __dotfiles_mise_before _mise_hook_precmd __dotfiles_mise_after',
            'mise integration: degraded', 'update boundary: partial', '  precmd: duplicate', '  chpwd: verified',
            'left __dotfiles_mise_before __dotfiles_mise_after _mise_hook_precmd right _mise_hook_precmd',
            'mise integration: degraded', 'update boundary: unavailable', '  precmd: duplicate', '  chpwd: duplicate',
            'right __dotfiles_mise_before _mise_hook_chpwd __dotfiles_mise_after _mise_hook',
            'mise integration: degraded', 'update boundary: unavailable', '  precmd: misplaced', '  chpwd: duplicate',
            'left __dotfiles_mise_before _mise_hook_precmd __dotfiles_mise_after right left right left',
            'mise integration: degraded', 'update boundary: partial', '  precmd: verified', '  chpwd: duplicate',
        ])
        self.assertNotIn('> set -A', result.stderr)
        self.assertNotIn('> entries=(', result.stderr)
        self.assertEqual(len(self.mise_calls('ls')), 2)  # startup and explicit refresh
        self.assertEqual(self.mise_calls().count('parser'), 2)

    def test_mise_reports_missing_hook_definitions_without_reinstalling_them(self):
        self.mise_fixture()
        for removed, event_status, message in (
            ('__dotfiles_mise_before', 'unavailable', '__dotfiles_mise_before'),
            ('__dotfiles_mise_after', 'unavailable', '__dotfiles_mise_after'),
            ('__dotfiles_mise_before __dotfiles_mise_after', 'unavailable',
             '__dotfiles_mise_before __dotfiles_mise_after'),
            ('_mise_hook_precmd', 'partial', '_mise_hook_precmd'),
        ):
            with self.subTest(removed=removed):
                result = self.run_command([self.zsh, '-dic', PROMPT + r'''
unfunction ${=1}
snapshot() { typeset -p precmd_functions chpwd_functions _dotfiles_mise _dotfiles_mise_layout; }
before=$(snapshot)
show-mise-status
[[ $(snapshot) == "$before" ]] || exit 70
arrays=$(typeset -p precmd_functions chpwd_functions)
refresh-mise >| "$HOME/refresh"
print -r -- "refresh $?"
[[ $(typeset -p precmd_functions chpwd_functions) == "$arrays" ]] || exit 71
if [[ $1 == *__dotfiles* ]]; then
    for hook in ${=1}; do precmd_functions=("${(@)precmd_functions:#$hook}"); done
    arrays=$(typeset -p precmd_functions chpwd_functions)
    refresh-mise >/dev/null 2>&1
    [[ $(typeset -p precmd_functions chpwd_functions) == "$arrays" ]] || exit 72
fi
PS4='+ %N> '
setopt xtrace
prompt; prompt
unsetopt xtrace
show-mise-status | sed -n '1p;4p'
''', 'fixture', removed])
                lines = result.stdout.splitlines()
                self.assertEqual(lines[0], 'mise integration: degraded')
                self.assertEqual(lines[3], f'update boundary: {event_status}')
                self.assertEqual(lines[-3:], [
                    'refresh 1', 'mise integration: degraded', f'update boundary: {event_status}'])
                self.assertIn(message, result.stdout)
                self.assertNotIn('> set -A', result.stderr)
                self.assertNotIn('> entries=(', result.stderr)

    def test_mise_detects_changes_to_missing_hooks_without_repeated_inspection(self):
        self.mise_fixture()
        result = self.run_command([self.zsh, '-dic', PROMPT + r'''
external() { :; }
native=$functions[_mise_hook_chpwd]
chpwd_functions=(); prompt
PS4='+ %N> '
setopt xtrace
prompt; prompt
unsetopt xtrace
show-mise-status | sed -n '4p; /chpwd: native/p'
chpwd_functions=(external external); prompt
chpwd_functions=(external _mise_hook_chpwd)
unfunction _mise_hook_chpwd
prompt
show-mise-status | sed -n '4p; /chpwd: native/p'
functions[_mise_hook_chpwd]=$native
prompt
print -r -- "${(j: :)chpwd_functions}"
show-mise-status | sed -n 4p
chpwd_functions=(external _mise_hook); prompt
print -r -- "${(j: :)chpwd_functions}"
precmd_functions=(_mise_hook_precmd __dotfiles_mise_after)
show-mise-status | sed -n '/^  precmd: dotfiles/p'
precmd_functions=(__dotfiles_mise_before _mise_hook_precmd)
show-mise-status | sed -n '/^  precmd: dotfiles/p'
'''])
        self.assertEqual(result.stdout.splitlines(), [
            'update boundary: partial', '  chpwd: native callback is not registered',
            'update boundary: partial', '  chpwd: native callback _mise_hook_chpwd is undefined',
            'external __dotfiles_mise_before _mise_hook_chpwd __dotfiles_mise_after',
            'update boundary: verified',
            'external __dotfiles_mise_before _mise_hook __dotfiles_mise_after',
            '  precmd: dotfiles before callback is not registered',
            '  precmd: dotfiles after callback is not registered',
        ])
        self.assertNotIn('> snapshot=', result.stderr)
        self.assertNotIn('> set -A', result.stderr)
        self.assertNotIn('> entries=(', result.stderr)
        self.assertEqual(len(self.mise_calls('ls')), 1)

    def test_mise_partial_hooks_wait_for_native_completion_evidence(self):
        self.mise_fixture()
        root = self.mise_install('fixture', '1.0', 'zig', 'native-tool', 'user-tool')
        self.work = self.mise_project(self.work / 'one', root)
        other = self.mise_project(self.work.parent / 'two', root)
        setup = self.home / '.zshenv.local'
        for damage, event, boundary, recovered_boundary, initial_record, next_record in (
            ('chpwd_functions+=(_mise_hook_chpwd __dotfiles_mise_after)',
             'precmd', 'partial', 'verified', 'fixture', 'fixture-new-update'),
            ('precmd_functions+=(_mise_hook_precmd __dotfiles_mise_after)',
             'chpwd', 'partial', 'verified', 'fixture', 'fixture'),
            ('unfunction _mise_hook_chpwd; chpwd_functions+=(__dotfiles_mise_after); unset __MISE_DIFF',
             'precmd', 'partial', 'partial', 'empty', 'fixture-new-update'),
            ('precmd_functions+=(_mise_hook_precmd __dotfiles_mise_after); '
             'chpwd_functions+=(_mise_hook_chpwd __dotfiles_mise_after); export __MISE_DIFF=',
             'precmd', 'unavailable', 'verified', 'empty', 'fixture-new-update'),
        ):
            with self.subTest(damage=damage):
                for directory in (self.work, other):
                    (directory / '.fixture-native-comp').unlink(missing_ok=True)
                setup.write_text('eval "$(MISE_ACTIVATE_SHIMS=false mise activate zsh)"\n'
                                 'saved_chpwd=$functions[_mise_hook_chpwd]\n' + damage + '\n')
                self.mise_log.unlink(missing_ok=True)
                result = self.run_command([self.zsh, '-dic', PROMPT + r'''
show() {
    local boundary=$(show-mise-status | sed -n 's/^update boundary: //p')
    local baseline=none
    (( ! ${+_dotfiles_mise[native_baseline]} )) || baseline=${_dotfiles_mise[native_baseline]:-empty}
    print -r -- "$1 $boundary $_dotfiles_mise[natives] $_dotfiles_mise[discovery] ${_comps[zig]-none} ${_comps[native-tool]-none} ${_comps[user-tool]-none} $baseline ${__MISE_DIFF:-empty}"
}
compdef _files user-tool
show startup
print -r -- native-tool >| "$2/.fixture-native-comp"
print -r -- native-tool >| .fixture-native-comp
TEST_MISE_ENV_RECORD=ambiguous-update
if [[ $1 == precmd ]]; then prompt; else cd "$2"; fi
show ambiguous
refresh-mise >/dev/null 2>&1; show refresh
refresh-mise --force >/dev/null 2>&1; show forced
if [[ $4 == verified ]]; then
    functions[_mise_hook_chpwd]=$saved_chpwd
    precmd_functions=(_mise_hook_precmd)
fi
chpwd_functions=(_mise_hook_chpwd)
refresh-mise >/dev/null 2>&1; show repaired
prompt; show stale
show-mise-status >| "$HOME/status"
grep -Fxq '  native mise completions cannot be confirmed first, so package completions are off' "$HOME/status" || exit 73
# Refresh alone cannot confirm a newly changed record or consume the
# difference before an ordered observer gets a chance to check it.
TEST_MISE_ENV_RECORD=$3
__MISE_DIFF=$3
show-mise-status >/dev/null; show inspected
functions[_mise_hook_chpwd]=$saved_chpwd
refresh-mise --force >/dev/null 2>&1; show awaiting
external() { :; }
precmd_functions=(external "${precmd_functions[@]}")
prompt; show updated
functions[fixture_compdef]=$functions[compdef]
compdef() {
    [[ $1 != _zig ]] || (( ++registrations ))
    fixture_compdef "$@"
}
typeset -i registrations=0
prompt; prompt
(( registrations == 0 )) || exit 74
refresh-mise >/dev/null; show ready
refresh-mise --force >/dev/null; show ready-forced
''', 'fixture', event, str(other), next_record, recovered_boundary])
                initial = 'pending' if event == 'precmd' and boundary == 'partial' else 'valid'
                self.assertEqual(result.stdout.splitlines(), [
                    f'startup {boundary} pending {initial} none none _files {initial_record} {initial_record}',
                    f'ambiguous {boundary} pending valid none _native_native-tool _files {initial_record} ambiguous-update',
                    f'refresh {boundary} pending valid none _native_native-tool _files {initial_record} ambiguous-update',
                    f'forced {boundary} pending valid none _native_native-tool _files {initial_record} ambiguous-update',
                    f'repaired {recovered_boundary} pending valid none _native_native-tool _files ambiguous-update ambiguous-update',
                    f'stale {recovered_boundary} pending valid none _native_native-tool _files ambiguous-update ambiguous-update',
                    f'inspected {recovered_boundary} pending valid none _native_native-tool _files ambiguous-update {next_record}',
                    f'awaiting verified pending valid none _native_native-tool _files ambiguous-update {next_record}',
                    f'updated verified ready valid _zig _native_native-tool _files none {next_record}',
                    f'ready verified ready valid _zig _native_native-tool _files none {next_record}',
                    f'ready-forced verified ready valid _zig _native_native-tool _files none {next_record}',
                ])
                self.assertEqual(len(self.mise_calls('ls')), 7)
                self.assertEqual(self.mise_calls('completion'), [])
                self.assertEqual(result.stderr, '')

    def test_mise_automatic_repair_waits_for_new_native_evidence_in_a_pty(self):
        maintenance = self.maintenance_during_dispatch()
        root = self.mise_install('fixture', '1.0', 'zig', 'native-tool', 'user-tool')
        self.work = self.mise_project(self.work / 'one', root)
        other = self.mise_project(self.work.parent / 'two', root)
        (other / '.fixture-native-comp').write_text('native-tool')
        self.env['TEST_MISE_OTHER'] = str(other)
        (self.home / '.zshenv.local').write_text(
            'eval "$(MISE_ACTIVATE_SHIMS=false mise activate zsh)"\n'
            'chpwd_functions+=(_mise_hook_chpwd __dotfiles_mise_after)\n')
        stages = self.home / 'evidence'
        stages.touch()
        (self.home / 'evidence.zsh').write_text(maintenance + PROMPT + r'''
show() {
    local boundary=$(show-mise-status | sed -n 's/^update boundary: //p')
    print -r -- "$1 $boundary $_dotfiles_mise[natives] ${_dotfiles_mise[native_baseline]-none} $__MISE_DIFF ${_comps[zig]-none} ${_comps[native-tool]-none} ${_comps[user-tool]-none} $(calls hook-env)" >> "$HOME/evidence"
}
compdef _files user-tool
show initial
TEST_MISE_ENV_RECORD=ambiguous-update
cd "$TEST_MISE_OTHER"; show ambiguous
exercise >/dev/null || print unexpected >> "$HOME/evidence"
chpwd_functions=(_mise_hook_chpwd)
''')
        tmux = self.tmux_server('mise-evidence')
        self.run_command(tmux + ['new-session', '-d', '-s', 'evidence', '-x', '160', '-y', '35', self.zsh, '-d'])
        for marker, command in (
            ('repair', 'source "$HOME/evidence.zsh"'),
            ('repeat', 'show repaired'),
            ('update', 'show unchanged; TEST_MISE_ENV_RECORD=confirmed-update'),
            ('done', 'show confirmed'),
        ):
            self.run_command(tmux + ['send-keys', '-t', 'evidence', '-l', command + f"; PS1='r09-{marker}> '"])
            self.run_command(tmux + ['send-keys', '-t', 'evidence', 'Enter'])
            self.tmux_wait(tmux, 'evidence', f'\nr09-{marker}>')
        lines = [line.rsplit(' ', 1) for line in stages.read_text().splitlines()]
        self.assertEqual([stage for stage, _ in lines], [
            'initial partial pending fixture fixture none none _files',
            'ambiguous partial pending fixture ambiguous-update none _native_native-tool _files',
            'repaired verified pending ambiguous-update ambiguous-update none _native_native-tool _files',
            'unchanged verified pending ambiguous-update ambiguous-update none _native_native-tool _files',
            'confirmed verified ready none confirmed-update _zig _native_native-tool _files',
        ])
        first = int(lines[0][1])
        # Two existing ambiguous chpwd callbacks ran. The next precmd
        # skipped native work, although its after observer repaired chpwd.
        self.assertEqual([int(count) - first for _, count in lines], [0, 2, 2, 3, 4])
        self.assertEqual(len(self.mise_calls('ls')), 1)
        self.assertEqual(self.mise_calls('completion'), [])

    def test_mise_executable_selection_requires_trusted_paths(self):
        self.mise_fixture()
        executed = self.home / 'mise-executed'
        self.env['TEST_MISE_EXE_LOG'] = str(executed)
        script = PROMPT + 'prompt; print -r -- "${+functions[_mise_hook]}"; show-mise-status | sed -n "1,2p"'
        # DOTFILES_MISE_BIN selects an executable outside PATH, also through
        # several relative or absolute links to files and directories. Every
        # directory may be group-writable by a group of the user, as in a
        # Homebrew prefix.
        brew = self.work / 'brew prefix'
        cellar = self.mise_copy(brew / 'Cellar/mise/2026.12.7/bin/mise')
        (brew / 'bin').mkdir()
        (brew / 'bin/mise').symlink_to('../Cellar/mise/2026.12.7/bin/mise')
        (brew / 'opt').mkdir()
        (brew / 'opt/mise').symlink_to('../Cellar/mise/2026.12.7')
        for directory in (brew, brew / 'bin', brew / 'opt', *cellar.parents):
            if directory == self.work:
                break
            directory.chmod(0o775)
        cellar.chmod(0o775)
        # Linux alternatives: absolute links through another directory.
        system = self.work / 'system'
        alternative = self.mise_copy(system / 'usr/lib/mise/mise')
        (system / 'etc/alternatives').mkdir(parents=True)
        (system / 'etc/alternatives/mise').symlink_to(alternative)
        (system / 'usr/bin').mkdir()
        (system / 'usr/bin/mise').symlink_to(system / 'etc/alternatives/mise')
        # A user installation selected through a link to the current version.
        user = self.work / 'user'
        version = self.mise_copy(user / 'versions/2026.12.7/mise')
        (user / 'current').symlink_to('versions/2026.12.7')
        (user / 'bin').mkdir()
        (user / 'bin/mise').symlink_to('../current/mise')
        self.mise.unlink()
        for value, real in ((brew / 'bin/mise', cellar), (brew / 'opt/mise/bin/mise', cellar),
                            (system / 'usr/bin/mise', alternative), (user / 'bin/mise', version)):
            with self.subTest(value=value):
                self.env['DOTFILES_MISE_BIN'] = str(value)
                executed.unlink(missing_ok=True)
                result = self.run_command([self.zsh, '-dic', script])
                self.assertEqual(result.stdout.splitlines(), [
                    '1', 'mise integration: active', f'executable: {value} (from DOTFILES_MISE_BIN)'], result.stderr)
                # Activation and discovery run the file that was checked.
                self.assertEqual(set(executed.read_text().splitlines()), {str(real)})

        # Invalid or untrusted explicit settings are errors, and the mise on
        # PATH is not used instead.
        self.mise = self.mock_command('mise', MISE_MOCK)
        installed = self.mise_copy(self.work / 'tools dir/mise')
        writable = self.mise_copy(self.work / 'writable/mise')
        writable.chmod(0o777)
        open_dir = self.mise_copy(self.work / 'open dir/mise')
        open_dir.parent.chmod(0o777)
        unsafe_link = self.work / 'unsafe link/mise'
        unsafe_link.parent.mkdir()
        unsafe_link.symlink_to(open_dir)
        # A safe directory reached through a link in a directory others can write.
        open_parent = self.work / 'open parent'
        open_parent.mkdir()
        (open_parent / 'link').symlink_to(installed.parent)
        open_parent.chmod(0o777)
        # Intermediate links that others can replace, to the file and to a directory.
        middle = self.work / 'middle'
        middle.mkdir()
        (middle / 'mise').symlink_to(installed)
        (middle / 'tools').symlink_to(installed.parent)
        middle.chmod(0o777)
        # A link whose target passes through the file as if it were a directory.
        for name, target in (('via file', middle / 'mise'), ('via directory', '../middle/tools/mise'),
                             ('broken', '../missing/mise'), ('cycle', 'loop'), ('through file', '../tools dir/mise/../mise')):
            (self.work / name).mkdir()
            (self.work / name / 'mise').symlink_to(target)
        (self.work / 'cycle/loop').symlink_to('mise')
        # The system rejects a file followed by /, /. or /.. as well.
        for value in ('links/mise', str(self.work / 'missing/mise'), str(self.work / 'tools dir'), str(writable),
                      str(open_dir), str(unsafe_link), str(open_parent / 'link/mise'),
                      f'{installed}/', f'{installed}/.', f'{installed}/../mise',
                      *(str(self.work / name / 'mise') for name in ('via file', 'via directory', 'broken', 'cycle',
                                                                    'through file'))):
            with self.subTest(value=value):
                self.env['DOTFILES_MISE_BIN'] = value
                self.mise_log.unlink(missing_ok=True)
                executed.unlink(missing_ok=True)
                result = self.run_command([self.zsh, '-dic', PROMPT + 'prompt; ' + script])
                self.assertEqual(result.stdout.splitlines(), [
                    '0', 'mise integration: failed', 'executable: unknown (from none)'])
                self.assertEqual(result.stderr.count(f'DOTFILES_MISE_BIN={value} is not'), 1, result.stderr)
                self.assertEqual((self.mise_calls(), executed.exists()), ([], False))
        del self.env['DOTFILES_MISE_BIN']

        # An untrusted mise on PATH is not activated either.
        self.bin.chmod(0o777)
        try:
            result = self.run_command([self.zsh, '-dic', script])
        finally:
            self.bin.chmod(0o755)
        self.assertEqual(result.stdout.splitlines(), ['0', 'mise integration: failed', 'executable: unknown (from none)'])
        self.assertIn(f'{self.mise} is not an absolute path to an executable that only trusted users can change',
                      result.stderr)

    def test_mise_earlier_activation_uses_its_own_executable(self):
        self.mise_fixture()
        activate = '[[ ! -o interactive ]] || eval "$(MISE_ACTIVATE_SHIMS=false {} activate zsh)"\n'
        status = PROMPT + '''
show() { show-mise-status | sed -n "1,3p;6p"; }
show; prompt; show
'''
        # The activation's executable is used, identified as a file and not by
        # its version, which is never asked, so a failing --version does not
        # matter. mise is not activated again, and the first prompt, after
        # mise's own update, reconciles the resources.
        (self.home / '.zshenv.local').write_text(activate.format('mise'))
        self.env['TEST_MISE_VERSION'] = 'fail'
        result = self.run_command([self.zsh, '-dic', status])
        before = [f'executable: {self.mise} (from activation)',
                  'activation: existing, initial environment: unknown, MISE_ACTIVATE_SHIMS=unset']
        self.assertEqual(result.stdout.splitlines(), [
            'mise integration: active (initial discovery pending)', *before, 'last discovery: pending',
            'mise integration: active', *before, 'last discovery: empty'])
        self.assertEqual((len(self.mise_calls('activate')), result.stderr), (1, ''))
        del self.env['TEST_MISE_VERSION']

        # Different links to the same file are the same executable.
        links = []
        for name in ('first link', 'second link'):
            links.append(self.work / name / 'mise')
            links[-1].parent.mkdir()
            links[-1].symlink_to(self.mise)
        (self.home / '.zshenv.local').write_text(activate.format(shlex.quote(str(links[0]))))
        self.env['DOTFILES_MISE_BIN'] = str(links[1])
        self.mise_log.unlink()
        result = self.run_command([self.zsh, '-dic', PROMPT + 'prompt; show-mise-status | sed -n "1,2p"'])
        self.assertEqual(result.stdout.splitlines(), [
            'mise integration: active', f'executable: {links[0]} (from activation)'])
        self.assertEqual(len(self.mise_calls('ls')), 1)

        # Another file in DOTFILES_MISE_BIN, whether it reports the same
        # version or another, an activation without a mise function, or one
        # whose executable others can change: mise stays active, and dotfiles
        # runs nothing and adds nothing.
        same = self.mise_copy(self.work / 'same version/mise')
        newer = self.mise_copy(self.work / 'newer/mise', version='2027.1.0 other')
        unsafe = self.mise_copy(self.work / 'unsafe/mise')
        unsafe.parent.chmod(0o777)
        for setup, environment, message in (
            (activate.format('mise'), {'DOTFILES_MISE_BIN': str(same)},
             f'mise was activated with {self.mise}, which is not the file in DOTFILES_MISE_BIN={same}'),
            (activate.format('mise'), {'DOTFILES_MISE_BIN': str(newer)},
             f'mise was activated with {self.mise}, which is not the file in DOTFILES_MISE_BIN={newer}'),
            (activate.format('mise') + '[[ ! -o interactive ]] || unfunction mise\n', {},
             'the mise function of the activation names no single executable'),
            (activate.format(shlex.quote(str(unsafe))), {},
             f'mise was activated with {unsafe}, which is not a trusted absolute executable'),
        ):
            with self.subTest(message=message):
                (self.home / '.zshenv.local').write_text(setup)
                self.env.pop('DOTFILES_MISE_BIN', None)
                self.env.update(environment)
                self.mise_log.unlink()
                result = self.run_command([self.zsh, '-dic', PROMPT + '''
prompt; print -r -- "${+functions[_mise_hook]} ${+__DOTFILES_MISE_MANPATH} ${_comps[mise]-none}"
show-mise-status | sed -n '1p;/^limitations/,+1p'
'''])
                self.assertEqual(result.stdout.splitlines(), [
                    '1 0 none', 'mise integration: degraded', 'limitations and events:', f'  {message}'])
                self.assertEqual(result.stderr.count(message), 1, result.stderr)
                self.assertEqual([call for call in self.mise_calls() if 'hook-env' not in call],
                                 ['mise <activate> <zsh>'])
        self.env.pop('DOTFILES_MISE_BIN', None)

        # An activation of another executable than the mise on PATH takes
        # precedence: dotfiles queries that executable and never the other.
        other_log = self.home / 'other-calls'
        other = self.mise_copy(self.work / 'other mise/mise', log=other_log)
        (self.home / '.zshenv.local').write_text(activate.format(shlex.quote(str(other))))
        self.mise_log.unlink(missing_ok=True)
        result = self.run_command([self.zsh, '-dic', PROMPT + 'prompt; show-mise-status | sed -n "1,2p"'])
        self.assertEqual(result.stdout.splitlines(), ['mise integration: active', f'executable: {other} (from activation)'])
        self.assertEqual([call for call in self.mise_calls() if 'hook-env' not in call], [])
        self.assertIn('mise <--dry-run> <ls> <--current> <--installed> <--json>', other_log.read_text().splitlines())
        (self.home / '.zshenv.local').unlink()

        # With DOTFILES_MISE_BIN, activating another mise by hand is noticed at
        # the next prompt, and refresh-mise accepts the activation again once it
        # runs that file.
        self.env['DOTFILES_MISE_BIN'] = str(self.mise)
        result = self.run_command([self.zsh, '-dic', PROMPT + '''
eval "$(MISE_ACTIVATE_SHIMS=false "$1" activate zsh)"; prompt
show-mise-status | sed -n '1p;3p'
refresh-mise >/dev/null 2>&1; print -r -- "refresh $?"
eval "$(MISE_ACTIVATE_SHIMS=false command mise activate zsh)"
refresh-mise >/dev/null 2>&1; print -r -- "refresh $?"
show-mise-status | sed -n '1,3p'
# What mise deactivate removes, and a new activation of the same executable.
add-zsh-hook -d precmd _mise_hook_precmd; add-zsh-hook -d chpwd _mise_hook_chpwd
unfunction _mise_hook _mise_hook_precmd _mise_hook_chpwd mise; prompt
show-mise-status | sed -n 1p
eval "$(MISE_ACTIVATE_SHIMS=false command mise activate zsh)"
refresh-mise >/dev/null 2>&1; print -r -- "refresh $? ${(j: :)${(@M)precmd_functions:#*mise*}}"
''', 'startup', str(other)])
        self.assertEqual(result.stdout.splitlines(), [
            'mise integration: degraded', 'activation: existing, initial environment: unknown, MISE_ACTIVATE_SHIMS=false',
            'refresh 1', 'refresh 0', 'mise integration: active', f'executable: {self.mise} (from activation)',
            'activation: existing, initial environment: unknown, MISE_ACTIVATE_SHIMS=false',
            'mise integration: inactive',
            'refresh 0 __dotfiles_mise_before _mise_hook_precmd __dotfiles_mise_after'])
        # No version was ever asked.
        self.assertEqual(self.mise_calls('--version'), [])

    def test_mise_unverified_activation_is_observed_until_verified(self):
        self.mise_fixture()
        self.mise_parser(log=True)
        project = self.mise_project(self.work / 'project', self.mise_install('zig', '1.0'))
        other = self.mise_copy(self.work / 'other mise/mise')
        link = self.work / 'link/mise'
        link.parent.mkdir()
        link.symlink_to(self.mise)
        # mise is active before .zshrc, but DOTFILES_MISE_BIN names another file.
        (self.home / '.zshenv.local').write_text(
            '[[ ! -o interactive ]] || eval "$(MISE_ACTIVATE_SHIMS=false mise activate zsh)"\n')
        self.env.update(DOTFILES_MISE_BIN=str(other), TEST_MISE_PATH=str(self.mise))
        result = self.run_command([self.zsh, '-dic', PROMPT + r'''
mark() { print -r -- "-- $1" >> "$TEST_MISE_LOG"; }
show() { print -r -- "$1: $(show-mise-status | sed -n 's/^mise integration: //p') ${(j: :)${(@M)precmd_functions:#*mise*}} ${+__DOTFILES_MISE_MANPATH} ${_comps[mise]-none} ${_comps[zig]-none}"; }
activate() { eval "$(MISE_ACTIVATE_SHIMS=false "$1" activate zsh)"; }
mark startup
cd "$1"; prompt; prompt; show restricted
mark prompts
# A new activation is checked again and still does not match.
activate "$2"; prompt; show reactivated
mark reactivated
# --force cannot run the unverified file either.
refresh-mise --force >/dev/null 2>&1; print -r -- "force $?"
mark force
# A corrected setting alone changes nothing until refresh-mise checks it.
DOTFILES_MISE_BIN=$TEST_MISE_PATH; prompt; show corrected
mark corrected
refresh-mise >/dev/null 2>&1; print -r -- "refresh $?"; show recovered
mark recovered
prompt; prompt
mark unchanged
# An activation of another file returns to the restricted state.
activate "$3"; prompt; show mismatch
mark mismatch
prompt; prompt
mark repeated
''', 'startup', str(project), str(link), str(other)])
        hooks = '__dotfiles_mise_before _mise_hook_precmd __dotfiles_mise_after'
        self.assertEqual(result.stdout.splitlines(), [
            f'restricted: degraded {hooks} 0 none none',
            f'reactivated: degraded {hooks} 0 none none',
            'force 1',
            f'corrected: degraded {hooks} 0 none none',
            'refresh 0', f'recovered: active {hooks} 1 _mise _zig',
            f'mismatch: degraded {hooks} 0 none none',
        ])
        sections = {name: body.splitlines() for body, name in re.findall(r'(.*?)-- (\w+)\n', self.mise_log.read_text(), re.S)}
        discovery = ['mise <--dry-run> <ls> <--current> <--installed> <--json>', 'parser']
        for name, lines in sections.items():
            with self.subTest(section=name):
                expected = discovery if name == 'recovered' else []
                self.assertEqual([line for line in lines if line in discovery or 'completion' in line], expected)
        self.assertEqual(sections['unchanged'], ['mise <hook-env>'] * 2)
        self.assertEqual(sections['repeated'], ['mise <hook-env>'] * 2)
        message = f'which is not the file in DOTFILES_MISE_BIN={other}'
        self.assertEqual(result.stderr.count(message), 1, result.stderr)

        # An earlier activation of an untrusted file recovers at the next prompt
        # after an activation of a trusted one, with a single discovery.
        unsafe = self.mise_copy(self.work / 'unsafe/mise')
        unsafe.parent.chmod(0o777)
        (self.home / '.zshenv.local').write_text(
            f'[[ ! -o interactive ]] || eval "$(MISE_ACTIVATE_SHIMS=false {shlex.quote(str(unsafe))} activate zsh)"\n')
        del self.env['DOTFILES_MISE_BIN']
        self.mise_log.unlink()
        result = self.run_command([self.zsh, '-dic', PROMPT + '''
show() { print -r -- "$1: $(show-mise-status | sed -n 's/^mise integration: //p') $(calls ls) ${_comps[zig]-none}"; }
cd "$1"; prompt; show untrusted
eval "$(MISE_ACTIVATE_SHIMS=false command mise activate zsh)"; prompt; prompt; show trusted
''', 'startup', str(project)])
        self.assertEqual(result.stdout.splitlines(), ['untrusted: degraded 0 none', 'trusted: active 1 _zig'])
        (self.home / '.zshenv.local').unlink()

    def test_mise_refresh_checks_the_explicit_executable_again(self):
        self.mise_fixture()
        project = self.mise_project(self.work / 'project', self.mise_install('zig', '1.0'))
        other = self.mise_copy(self.work / 'other mise/mise')
        link, second = self.work / 'link/mise', self.work / 'second link/mise'
        for path in (link, second):
            path.parent.mkdir()
            path.symlink_to(self.mise)
        missing = self.work / 'missing/mise'
        self.env['DOTFILES_MISE_BIN'] = str(link)
        # refresh-mise checks DOTFILES_MISE_BIN against the activation again,
        # and never activates mise again or uses another executable.
        result = self.run_command([self.zsh, '-dic', PROMPT + '''
orig=$functions[mise]
check() {
    refresh-mise ${=2} >| "$HOME/out" 2>&1
    local ret=$?
    print -r -- "$1: $ret $(grep -E '^refresh-mise: [a-z]+ [(]' "$HOME/out" | sed 's/ [(].*//') | $(show-mise-status | sed -n 2p) | ${+__DOTFILES_MISE_MANPATH} $(calls activate) ${+functions[_mise_hook]} $([[ $functions[mise] == "$orig" ]] && print same)"
    grep -E '^refresh-mise: (mise was activated|DOTFILES_MISE_BIN=)' "$HOME/out" | sed 's/^refresh-mise: /  /'
}
cd "$1"; prompt; check start
DOTFILES_MISE_BIN=$2; check other --force
DOTFILES_MISE_BIN=$3; command ln -sfn "$2" "$3"; check retarget
command ln -sfn "$6" "$3"; DOTFILES_MISE_BIN=$4; check same
DOTFILES_MISE_BIN=$5; check invalid
DOTFILES_MISE_BIN=$3; check fixed
''', 'startup', str(project), str(other), str(link), str(second), str(missing), str(self.mise)])
        active = f'refresh-mise: active | executable: {self.mise} (from activation) | 1 1 1 same'
        degraded = 'refresh-mise: degraded | executable: unknown (from none) | 0 1 1 same'
        self.assertEqual(result.stdout.splitlines(), [
            f'start: 0 {active}',
            f'other: 1 {degraded}', f'  mise was activated with {self.mise}, which is not the file in DOTFILES_MISE_BIN={other}',
            f'retarget: 1 {degraded}', f'  mise was activated with {self.mise}, which is not the file in DOTFILES_MISE_BIN={link}',
            f'same: 0 {active}',
            f'invalid: 1 {degraded}', f'  DOTFILES_MISE_BIN={missing} is not a trusted absolute executable',
            f'fixed: 0 {active}',
        ], result.stderr)
        # Only the activation and discovery ran mise; prompts started nothing.
        self.assertEqual(len(self.mise_calls('activate')), 1)

    def test_mise_discovers_active_installations_and_standard_directories(self):
        self.mise_fixture()
        installs = self.mise_root / 'installs'
        old = self.mise_install('zig', '0.1.0')
        new = self.mise_install('zig', '0.2.0', info=False)
        # A link that leaves the installation is not used.
        outside = self.work / 'outside info'
        outside.mkdir()
        (new / 'share/info').symlink_to(outside)
        # Another installation of the same version, as identity layouts allow.
        variant = self.mise_install('zig', '0.2.0 variant', completion=False)
        # usr resolves to the installation itself, so its directories are not repeated.
        other = self.mise_install('fd', '1.0.0', man=False, completion=False)
        (other / 'usr').symlink_to('.')
        # Nested prefixes: an active bin directory below the root, and usr.
        nested = self.mise_install('deno', '1.0', man=False, info=False, completion=False)
        (nested / '.deno/bin').mkdir(parents=True)
        (nested / '.deno/share/man').mkdir(parents=True)
        (nested / 'usr/share/info').mkdir(parents=True)
        one = self.mise_project(self.work / 'project one', new, variant, old, other, nested,
                                extra_path=(nested / '.deno/bin',), data={
            # mise lists versions in its own order, and also system versions,
            # missing installations and inactive or uninstalled entries.
            'zig': [self.mise_entry(old), self.mise_entry(new), self.mise_entry(variant, '0.2.0')],
            'fd': [self.mise_entry(other)],
            'deno': [self.mise_entry(nested)],
            'node': [self.mise_entry(installs / 'node/system', 'system')],
            'gone': [self.mise_entry(installs / 'gone/1.0')],
            'lazy': [self.mise_entry(installs / 'lazy/2.0', installed=False)],
            'idle': [self.mise_entry(old, '0.1.0', active=False)],
        })
        two = self.mise_project(self.work / 'project two', old)
        empty = self.mise_project(self.work / 'project empty')
        failed = self.mise_project(self.work / 'project failed', old)
        (failed / '.fixture-fail').touch()
        script = PROMPT + '''
show() { print -r -- "$1 ${MANPATH-unset} ${INFOPATH-unset} $_dotfiles_mise[discovery]"; }
cd "$1"; prompt; show one
show-mise-status | sed -n '/^active installations/,/^MANPATH/p' | sed '$d'
cd "$2"; prompt; show two
cd "$3"; prompt; show empty
cd "$4"; prompt; show failed
cd "$2"; prompt; show two
# An unchanged environment keeps the last verified resources after a
# failure, and --force registers the kept completions again.
touch .fixture-fail; refresh-mise >/dev/null 2>&1; show unchanged
_zig; print -rl -- '#compdef zig' 'REPLY=updated' >| $TEST_MISE_ROOT/installs/zig/0.1.0/share/zsh/site-functions/_zig
refresh-mise --force; ret=$?; _zig; print -r -- "forced $ret $_comps[zig] $REPLY"
'''
        result = self.run_command([self.zsh, '-dic', script, 'startup', str(one), str(two), str(empty), str(failed)])
        man, info = f'{self.home}/.local/share/man', f'{self.home}/.local/share/info'
        output = result.stdout
        for path, label in ((variant, 'VARIANT'), (old, 'OLD'), (new, 'NEW'), (other, 'OTHER'), (nested, 'NESTED')):
            output = output.replace(str(path), label)
        self.assertEqual(output.splitlines(), [
            f'one {man}:NESTED/.deno/share/man:NEW/share/man:VARIANT/share/man:OLD/share/man: '
            f'{info}:NESTED/usr/share/info:VARIANT/share/info:OLD/share/info:OTHER/share/info: partial',
            'active installations: 5',
            '  deno 1.0: NESTED (PATH rank 1)', '  zig 0.2.0: NEW (PATH rank 2)',
            '  zig 0.2.0: VARIANT (PATH rank 3)', '  zig 0.1.0: OLD (PATH rank 4)',
            '  fd 1.0.0: OTHER (PATH rank 5)',
            f'two {man}:OLD/share/man: {info}:OLD/share/info: valid',
            f'empty {man}: {info}: empty',
            f'failed {man}: {info}: failed',
            f'two {man}:OLD/share/man: {info}:OLD/share/info: valid',
            f'unchanged {man}:OLD/share/man: {info}:OLD/share/info: failed',
            'refresh-mise: failed (active installations: 1, manual directories added: 1, Info directories added: 1, '
            'package completions added: 1)',
            'forced 1 _zig updated',
        ])
        self.assertEqual(result.stderr.count('mise could not list the active tools'), 1, result.stderr)
        self.assertIn('refresh-mise: mise --dry-run ls --current --installed --json failed', result.stderr)
        (two / '.fixture-fail').unlink()

        # Parsers must be trusted as well: an untrusted jq gives way to python3,
        # and a parser that others can change after its selection does not run.
        parser, jq = self.home / '.local/bin/python3', self.home / '.local/bin/jq'
        parser.unlink()
        parser.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n')
        parser.chmod(0o755)
        jq.write_text('#!/bin/sh\ntouch "$HOME/jq-ran"\n')
        jq.chmod(0o777)
        result = self.run_command([self.zsh, '-dic', PROMPT + '''
show-mise-status | sed -n 5p
chmod o+w "$HOME/.local/bin/python3"; cd "$1"; prompt; print -r -- "$_dotfiles_mise[discovery]"
''', 'startup', str(two)])
        self.assertEqual(result.stdout.splitlines(), [f'JSON parser: {parser}', 'failed'])
        self.assertFalse((self.home / 'jq-ran').exists())
        jq.unlink()

        # Without a trusted parser, python3 in another PATH directory is not used.
        parser.unlink()
        (self.bin / 'python3').symlink_to(sys.executable)
        self.mise_log.unlink()
        result = self.run_command([self.zsh, '-dic', 'show-mise-status | sed -n "1p;5,6p"'])
        self.assertEqual(result.stdout.splitlines(), [
            'mise integration: degraded', 'JSON parser: unavailable', 'last discovery: unavailable'])
        self.assertEqual(self.mise_calls('ls'), [])

    def test_mise_json_parser_must_be_independent(self):
        self.mise_fixture(parser=False)
        local_bin = self.home / '.local/bin'
        local_bin.mkdir(parents=True)
        project = self.mise_project(self.work / 'project', self.mise_install('zig', '1.0'))
        # A jq that a project provides, and one that is a mise shim, are not
        # parsers even from ~/.local/bin, so python3 is used. Its link stays in
        # ~/.local, and the file that it leads to runs.
        (project / 'bin').mkdir()
        (project / 'bin/jq').write_text('#!/bin/sh\ntouch "$HOME/project-jq-ran"\n')
        (project / 'bin/jq').chmod(0o755)
        (self.mise_root / 'shims').mkdir()
        (self.mise_root / 'shims/jq').symlink_to(self.mise)
        interpreter = self.home / '.local/opt/python/bin/python3.12'
        interpreter.parent.mkdir(parents=True)
        interpreter.write_text(f'#!/bin/sh\necho "$0" >> "$HOME/parser-ran"\nexec {shlex.quote(sys.executable)} "$@"\n')
        interpreter.chmod(0o755)
        (local_bin / 'python3').symlink_to('../opt/python/bin/python3.12')
        status = PROMPT + 'cd "$1"; prompt; show-mise-status | sed -n "1p;5,6p"'
        for target in (project / 'bin/jq', self.mise_root / 'shims/jq'):
            with self.subTest(jq=target):
                (local_bin / 'jq').unlink(missing_ok=True)
                (local_bin / 'jq').symlink_to(target)
                self.mise_log.unlink(missing_ok=True)
                result = self.run_command([self.zsh, '-dic', status, 'startup', str(project)])
                self.assertEqual(result.stdout.splitlines(), [
                    'mise integration: active', f'JSON parser: {local_bin}/python3', 'last discovery: valid'])
                # mise never ran as jq.
                self.assertFalse([call for call in self.mise_calls() if '<-r>' in call])
                self.assertFalse((self.home / 'project-jq-ran').exists())
        self.assertEqual(set((self.home / 'parser-ran').read_text().splitlines()), {str(interpreter)})

        # A link to a file owned by root may leave the prefix. When the parser
        # fails, the query fails without adding anything.
        (local_bin / 'jq').unlink()
        (local_bin / 'jq').symlink_to('/bin/sh')
        result = self.run_command([self.zsh, '-dic', status + '; print -r -- "${MANPATH##*zig*}"',
                                   'startup', str(project)])
        self.assertEqual(result.stdout.splitlines(), [
            'mise integration: failed', f'JSON parser: {local_bin}/jq', 'last discovery: failed',
            f'{self.home}/.local/share/man:'])
        (local_bin / 'jq').unlink()

        # Malformed or unexpected JSON fails the same way.
        for text in ('not json', '{"zig": "1.0"}', '[]', '{"zig": [1]}'):
            with self.subTest(json=text):
                (project / '.fixture-json').write_text(text)
                result = self.run_command([self.zsh, '-dic', status, 'startup', str(project)])
                self.assertEqual(result.stdout.splitlines(), [
                    'mise integration: failed', f'JSON parser: {local_bin}/python3', 'last discovery: failed'])

    def test_mise_search_paths_keep_existing_semantics(self):
        self.mise_fixture()
        root = self.mise_install('zig', '1.0')
        project = self.mise_project(self.work / 'project', root)
        man, info = f'{root}/share/man', f'{root}/share/info'
        kervlo = shlex.quote(f'{self.home}/.local/kervlo/active/share/man')
        script = PROMPT + '''
cd "$1"; prompt
print -r -- "${MANPATH-unset}|${INFOPATH-unset}"
cd ..; prompt
print -r -- "${+MANPATH}:${MANPATH-}|${+INFOPATH}:${INFOPATH-}"
'''
        # Additions go before a trailing default-search element, or at the end
        # without one. Unset and empty values, other empty elements, explicit
        # entries and their order stay as they were.
        for name, setup, applied, restored in (
            ('unset', 'unset MANPATH INFOPATH', 'M:|I:', '0:|0:'),
            ('empty', 'MANPATH= INFOPATH=', 'M:|I:', '1:|1:'),
            ('trailing', 'MANPATH=/a: INFOPATH=/i:', '/a:M:|/i:I:', '1:/a:|1:/i:'),
            ('leading', 'MANPATH=:/a INFOPATH=:/i', ':/a:M|:/i:I', '1::/a|1::/i'),
            ('interior', 'MANPATH=/a::/b INFOPATH=/i::/j', '/a::/b:M|/i::/j:I', '1:/a::/b|1:/i::/j'),
            ('no default', f'MANPATH={kervlo}:/user/man:/opt/homebrew/share/man INFOPATH=/opt/homebrew/share/info',
             'K:/user/man:/opt/homebrew/share/man:M|/opt/homebrew/share/info:I',
             '1:K:/user/man:/opt/homebrew/share/man|1:/opt/homebrew/share/info'),
            # A directory that is already present is neither added nor removed.
            ('present', f'MANPATH={shlex.quote(man)}: INFOPATH=/i:{shlex.quote(info)}',
             'M:|/i:I', '1:M:|1:/i:I'),
        ):
            with self.subTest(name=name):
                (self.home / '.zshenv.local').write_text(setup + '\n')
                result = self.run_command([self.zsh, '-dic', script, 'startup', str(project)])
                output = result.stdout.replace(man, 'M').replace(info, 'I')
                output = output.replace(f'{self.home}/.local/kervlo/active/share/man', 'K')
                self.assertEqual(output.splitlines(), [applied, restored])
        (self.home / '.zshenv.local').unlink()

        # Each search path has its own opt-out, also when it changes at runtime.
        script = PROMPT + '''
cd "$1"; prompt
print -r -- "${MANPATH##*:$2*}|${INFOPATH##*:$2*}"
DOTFILES_MISE_INFOPATH=no; prompt
print -r -- "${MANPATH##*:$2*}|${INFOPATH##*:$2*}"
'''
        self.env['DOTFILES_MISE_MANPATH'] = 'false'
        result = self.run_command([self.zsh, '-dic', script, 'startup', str(project), str(root)])
        self.assertEqual(result.stdout.splitlines(), [
            f'{self.home}/.local/share/man:|', f'{self.home}/.local/share/man:|{self.home}/.local/share/info:'])

    def test_mise_native_restoration_and_inherited_ownership(self):
        self.mise_fixture()
        root = self.mise_install('zig', '0.2.0')
        # Like a packslip root, the native manual directory is inside the installation.
        native = f'{root}/.packslip/man'
        project = self.mise_project(self.work / 'native project', root, native_man=native)
        plain = self.mise_project(self.work / 'plain project', root)
        child = self.work / 'child.zsh'
        child.write_text(PROMPT + '''
print -r -- "child $MANPATH"
cd ..; prompt
print -r -- "child left $MANPATH"
show-mise-status | sed -n '/^limitations/,/^skipped/p'
''')
        script = PROMPT + '''
cd "$1"; prompt; prompt
print -r -- "parent $MANPATH"
"$ZSH_FIXTURE" -di "$3"
cd ..; prompt
print -r -- "parent left $MANPATH"
cd "$2"; prompt
print -r -- "parent $MANPATH"
"$ZSH_FIXTURE" -di "$3"
MANPATH=/user/added:$MANPATH "$ZSH_FIXTURE" -di "$3"
# An invalid inherited record is ignored and removes nothing.
__DOTFILES_MISE_MANPATH=$'x\\n'$MANPATH$'\\n'$1/share/man "$ZSH_FIXTURE" -di "$3"
'''
        self.env['ZSH_FIXTURE'] = self.zsh
        result = self.run_command([self.zsh, '-dic', script, 'startup', str(project), str(plain), str(child)])
        default, ours = f'{self.home}/.local/share/man', f'{root}/share/man'
        self.assertEqual(result.stdout.splitlines(), [
            # The native entry stays first, and the native restoration keeps no stale entry.
            f'parent {native}:{default}:{ours}:',
            f'child {native}:{default}:{ours}:',
            f'child left {default}:',
            'limitations and events: none',
            f'parent left {default}:',
            # Where mise does not manage MANPATH, the inherited record lets the
            # child remove the parent's entry.
            f'parent {default}:{ours}:',
            f'child {default}:{ours}:',
            f'child left {default}:',
            'limitations and events: none',
            # A value changed before the child started keeps its entries.
            f'child /user/added:{default}:{ours}:',
            f'child left /user/added:{default}:{ours}:',
            'limitations and events:',
            '  MANPATH changed after dotfiles added entries, so they were kept',
            f'child {default}:{ours}:',
            f'child left {default}:{ours}:',
            'limitations and events:',
            '  ignored an invalid __DOTFILES_MISE_MANPATH record',
        ])

    def test_mise_resources_need_the_native_environment(self):
        self.mise_fixture()
        old, new = self.mise_install('zig', '1.0'), self.mise_install('zig', '2.0')
        # mise lists both, but only the old one is on PATH.
        project = self.mise_project(self.work / 'project', old, data={
            'zig': [self.mise_entry(old), self.mise_entry(new)]})
        script = PROMPT + """
show() { print -r -- "$1: $MANPATH ${(k)_dotfiles_mise_comps} $(show-mise-status | sed -n 1p)"; }
cd "$1"; prompt; show listed
show-mise-status | sed -n '/^active installations/,/^MANPATH/p;/^  mise lists/p' | sed '/^MANPATH/d'
# A refresh after a configuration change but before mise updates PATH.
print -r -- "$TEST_MISE_ROOT/installs/zig/2.0/bin" >| .fixture-tools
print -r -- '{"zig": [{"version": "2.0", "install_path": "'$TEST_MISE_ROOT/installs/zig/2.0'", "installed": true, "active": true}]}' >| .fixture-json
refresh-mise >/dev/null 2>&1; show early
prompt; show updated
"""
        result = self.run_command([self.zsh, '-dic', script, 'startup', str(project)])
        man = f'{self.home}/.local/share/man'
        self.assertEqual(result.stdout.replace(f'{self.mise_root}/installs/', '').splitlines(), [
            f'listed: {man}:zig/1.0/share/man: zig mise integration: degraded',
            'active installations: 2',
            '  zig 1.0: zig/1.0 (PATH rank 1)', '  zig 2.0: zig/2.0 (not run by the shell)',
            '  mise lists zig 2.0 as active, but the shell does not run it from PATH or through mise shims, '
            'so its resources are not used',
            f'early: {man}:  mise integration: degraded',
            f'updated: {man}:zig/2.0/share/man: zig mise integration: active',
        ])

    def test_mise_own_completion_follows_the_selected_executable(self):
        self.mise_fixture()
        b_log, c_log = self.home / 'b-calls', self.home / 'c-calls'
        b = self.mise_copy(self.work / 'b mise/mise', completion='b', log=b_log)
        b_link = self.work / 'b link/mise'
        b_link.parent.mkdir()
        b_link.symlink_to(b)
        # Another file that reports the same version and completion as mise A.
        c = self.mise_copy(self.work / 'c mise/mise', log=c_log)
        script = PROMPT + '''
complete() { REPLY=; _mise 2>/dev/null; print -r -- "$1: ${REPLY:-none} $(show-mise-status | sed -n 's/^mise completion: //p')"; }
activate() { eval "$(MISE_ACTIVATE_SHIMS=false "$1" activate zsh)"; prompt; }
'''
        def generated(log):
            return len([line for line in log.read_text().splitlines() if line == 'mise <--dry-run> <completion> <zsh>']) \
                if log.exists() else 0

        # A hard link, where available, names the same file. It is made before
        # the shell starts, because a new link changes the file's change time.
        b_hard = self.work / 'b hard/mise'
        b_hard.parent.mkdir()
        try:
            os.link(b, b_hard)
        except OSError:
            b_hard = b_link
        # mise A completes itself; another executable after a new activation
        # registers _mise again, so the next completion comes from it. A
        # normal refresh and other links to the same file keep it.
        result = self.run_command([self.zsh, '-dic', script + '''
complete A
activate "$1"; complete B
refresh-mise >/dev/null; complete refreshed
activate "$2"; complete link
activate "$4"; complete hard
activate "$3"; complete C
''', 'startup', str(b), str(b_link), str(c), str(b_hard)])
        self.assertEqual(result.stdout.splitlines(), [
            'A: mise-ok dotfiles', 'B: mise-b dotfiles', 'refreshed: mise-b dotfiles', 'link: mise-b dotfiles',
            'hard: mise-b dotfiles', 'C: mise-ok dotfiles'])
        self.assertEqual((len(self.mise_calls('completion')), generated(b_log), generated(c_log)), (1, 1, 1))

        # A failed generation belongs to its executable and does not stop
        # another one.
        self.env['TEST_MISE_COMPLETION'] = 'fail'
        result = self.run_command([self.zsh, '-dic', script + 'complete A; activate "$1"; complete B',
                                   'startup', str(b)])
        self.assertEqual(result.stdout.splitlines(), ['A: none failed', 'B: mise-b dotfiles'])
        del self.env['TEST_MISE_COMPLETION']

        # Your completions and functions stay. A _mise that another command
        # uses is registered for mise again, and another mapping for mise stays.
        user = self.work / 'user completions'
        user.mkdir()
        (user / '_mise').write_text('#compdef mise\nREPLY=user-mise\n')
        for setup, mapping, expected in (
            # R63: your _mise stays, but nothing completes mise with it, which is a limitation.
            ('_mise() { REPLY=user-function; }\n', '', ['A: user-function blocked', 'B: user-function blocked']),
            (f'fpath+=({shlex.quote(str(user))})\n', '', ['A: user-mise existing (_mise)', 'B: user-mise existing (_mise)']),
            ('', '_mise custom-mise', ['A: mise-ok dotfiles', 'B: mise-b dotfiles', 'custom-mise: _mise']),
            ('_other() { REPLY=other; }\n', '_other mise', ['A: mise-ok dotfiles', 'B: none existing (_other)',
                                                           'mise: _other']),
        ):
            with self.subTest(setup=setup, mapping=mapping):
                (self.home / '.zshenv.local').write_text(setup)
                b_log.unlink(missing_ok=True)
                result = self.run_command([self.zsh, '-dic', script + '''
complete A; [[ -z $2 ]] || compdef ${=2}
activate "$1"; complete B
[[ -z $2 ]] || print -r -- "${2#* }: $_comps[${2#* }]"
''', 'startup', str(b), mapping])
                self.assertEqual(result.stdout.splitlines(), expected, result.stderr)
                self.assertEqual(generated(b_log), 1 if expected[1].startswith('B: mise-b') else 0)
        (self.home / '.zshenv.local').unlink()

    def test_mise_executable_identity_owns_completion_and_kept_resources(self):
        self.mise_fixture()
        copies = self.work / 'copies'
        # Replacements of the mise on PATH: each completes or fails as named.
        for name in ('a', 'b', 'c', 'fail'):
            self.mise_copy(copies / name, completion=name)
        # A copy that fails to list the tools, as an untrusted project would.
        broken = self.mise_copy(copies / 'broken')
        broken.write_text(broken.read_text().replace(
            "'ls --current --installed --json')\n        supplemental\n",
            "'ls --current --installed --json')\n        supplemental\n        exit 1\n"))
        self.assertIn('exit 1', broken.read_text())
        self.env.update(TEST_MISE_PATH=str(self.mise), TEST_COPIES=str(copies))
        helpers = PROMPT + r'''
zmodload -F zsh/stat b:zstat
identity() { local -A st; zstat -H st -- "$TEST_MISE_PATH"; print -r -- "$st[device]:$st[inode]:$st[size]:$st[mtime]:$st[ctime]"; }
# Install another file at the same path, as a package manager does with a rename.
replace() { command cp -- "$TEST_COPIES/$1" "$TEST_MISE_PATH.new" && command chmod 755 "$TEST_MISE_PATH.new" &&
    command mv -f -- "$TEST_MISE_PATH.new" "$TEST_MISE_PATH"; }
complete() { REPLY=; _mise 2>/dev/null; print -r -- "$1: ${REPLY:-none} $(show-mise-status | sed -n 's/^mise completion: //p') $(calls completion) $([[ $_dotfiles_mise[self_id] == "$(identity)" ]] && print current || print other)"; }
'''
        # DR07: the registration belongs to the file at startup, but the first
        # Tab runs the file that is there then, and its result belongs to that
        # file. A prompt starts nothing and checks nothing.
        result = self.run_command([self.zsh, '-dic', helpers + '''
print -r -- "registered $([[ $_dotfiles_mise[self_id] == "$(identity)" ]] && print current)"
replace b; prompt; prompt
print -r -- "replaced $([[ $_dotfiles_mise[self_id] == "$(identity)" ]] && print current || print stale) $(calls completion)"
complete first
refresh-mise >/dev/null; prompt; complete refreshed
# Another file at the same path, or a changed one, registers again.
replace c; refresh-mise >/dev/null; complete replaced
command touch -m -t 202001020304 "$TEST_MISE_PATH"; refresh-mise >/dev/null; complete touched
'''])
        self.assertEqual(result.stdout.splitlines(), [
            'registered current', 'replaced stale 0', 'first: mise-b dotfiles 1 current',
            'refreshed: mise-b dotfiles 1 current', 'replaced: mise-c dotfiles 2 current',
            'touched: mise-c dotfiles 3 current'], result.stderr)

        # A failed generation belongs to the file that ran. The same file is
        # not run again, also after a refresh, while another file or --force
        # tries again.
        self.mise_log.unlink()
        result = self.run_command([self.zsh, '-dic', helpers + '''
replace fail; complete failed
prompt; refresh-mise >/dev/null 2>&1; complete again
refresh-mise --force >/dev/null 2>&1; complete forced
replace a; refresh-mise >/dev/null; complete recovered
'''])
        self.assertEqual(result.stdout.splitlines(), [
            'failed: none failed 1 current', 'again: none failed 1 current', 'forced: none failed 2 current',
            'recovered: mise-a dotfiles 3 current'], result.stderr)

        # D16: a failed query keeps the verified resources only while the
        # environment and the executable file are those of the last successful
        # query. Your own entries and completions stay throughout.
        zig = self.mise_install('zig', '1.0')
        project = self.mise_project(self.work / 'project', zig)
        (self.home / '.zshenv.local').write_text('MANPATH=/user/man:\n')
        self.mise_log.unlink()
        script = helpers + r'''
compdef _files user-cmd
show() { print -r -- "$1: ${MANPATH//$TEST_MISE_ROOT\/installs\//} ${_comps[zig]-none} $_comps[user-cmd] $(calls ls) ${(j: :)${(f)"$(show-mise-status | sed -n 's/^mise integration: //p;s/^last refresh: //p')"}}"; }
cd "$1"; prompt; show start
# The same file, but the query fails: the verified installation stays.
touch .fixture-fail; refresh-mise >/dev/null 2>&1; show kept
prompt; prompt; show repeated
command rm .fixture-fail; refresh-mise >/dev/null; show valid
# Another file that fails: nothing of the earlier query stays.
replace broken; refresh-mise >/dev/null 2>&1; show replaced
prompt; prompt; show repeated
# Another working file, but not the one that succeeded. It differs in size,
# because a reused inode within the same second could not be told apart.
replace fail; touch .fixture-fail; refresh-mise >/dev/null 2>&1; show other
# Its own successful query makes it the evidence again.
command rm .fixture-fail; refresh-mise >/dev/null; show recorded
touch .fixture-fail; refresh-mise >/dev/null 2>&1; show recorded-kept
# A file that untrusted users can change runs nothing and keeps nothing, at a
# prompt and when refresh-mise selects the executable again.
command rm .fixture-fail; refresh-mise >/dev/null; command chmod o+w "$TEST_MISE_PATH"
DOTFILES_MISE_INFOPATH=yes; prompt; show untrusted
refresh-mise >/dev/null 2>&1; show unverified
command chmod o-w "$TEST_MISE_PATH"; refresh-mise >/dev/null; show trusted
# Deactivation forgets the evidence.
add-zsh-hook -d precmd _mise_hook_precmd; add-zsh-hook -d chpwd _mise_hook_chpwd
unfunction _mise_hook _mise_hook_precmd _mise_hook_chpwd; prompt
print -r -- "deactivated: ${_dotfiles_mise[good]:-none}"
'''
        result = self.run_command([self.zsh, '-dic', script, 'startup', str(project)])
        zig_man = '/user/man:zig/1.0/share/man:'
        self.assertEqual(result.stdout.splitlines(), [
            f'start: {zig_man} _zig _files 2 active prompt: valid',
            f'kept: {zig_man} _zig _files 3 failed refresh-mise: failed, kept 1 of 1 verified installations',
            f'repeated: {zig_man} _zig _files 3 failed refresh-mise: failed, kept 1 of 1 verified installations',
            f'valid: {zig_man} _zig _files 4 active refresh-mise: valid',
            'replaced: /user/man: none _files 5 failed refresh-mise: failed',
            'repeated: /user/man: none _files 5 failed refresh-mise: failed',
            'other: /user/man: none _files 6 failed refresh-mise: failed',
            f'recorded: {zig_man} _zig _files 7 active refresh-mise: valid',
            f'recorded-kept: {zig_man} _zig _files 8 failed refresh-mise: failed, kept 1 of 1 verified installations',
            # Since R61 this is a failed verification, not a failed query.
            'untrusted: /user/man: none _files 9 degraded prompt: unavailable',
            'unverified: /user/man: none _files 9 degraded refresh-mise: unavailable',
            f'trusted: {zig_man} _zig _files 10 active refresh-mise: valid',
            'deactivated: none',
        ], result.stderr)
        (self.home / '.zshenv.local').unlink()

    def test_mise_unverifiable_executable_stops_reconciliation(self):
        # R61: an executable whose trust or identity check fails at a
        # reconciliation is no verified executable, even though its path stays.
        self.mise_fixture()
        self.mise_parser(log=True)
        project = self.mise_project(self.work / 'project', self.mise_install('zig', '1.0'))
        (project / '.fixture-native-comp').write_text('native-tool')
        (self.home / '.zshenv.local').write_text('MANPATH=/user/man:\n')
        untrusted = self.mise_copy(self.work / 'copies/untrusted')
        untrusted.write_text(untrusted.read_text().replace(
            'supplemental() {', 'printf "%s\\n" untrusted-ran >> "$TEST_MISE_LOG"\nsupplemental() {', 1))
        trusted = self.mise_copy(self.work / 'copies/trusted')
        self.env.update(TEST_MISE_PATH=str(self.mise), TEST_COPIES=str(self.work / 'copies'))
        helpers = PROMPT + r'''
mark() { print -r -- "-- $1" >> "$TEST_MISE_LOG"; }
show() { print -r -- "$1: $(show-mise-status | sed -n 's/^mise integration: //p;s/^last discovery: //p' | tr '\n' ' ')${MANPATH//$TEST_MISE_ROOT\/installs\//} ${_comps[zig]-none} ${_comps[mise]-none} ${+functions[_mise]} ${_comps[user-cmd]-none} ${_comps[native-tool]-none} ${_dotfiles_mise[good]:+evidence}"; }
replace() { command cp -- "$TEST_COPIES/$1" "$TEST_MISE_PATH.new" && command chmod "$2" "$TEST_MISE_PATH.new" &&
    command mv -f -- "$TEST_MISE_PATH.new" "$TEST_MISE_PATH"; }
compdef _files user-cmd
cd "$1"; prompt; show start
'''
        discovery = ['mise <--dry-run> <ls> <--current> <--installed> <--json>', 'parser']

        def sections():
            found = re.findall(r'(.*?)-- (\w+)\n', self.mise_log.read_text(), re.S)
            return {name: [line for line in body.splitlines() if line != 'mise <hook-env>'] for body, name in found}

        healthy = 'active valid /user/man:zig/1.0/share/man: _zig _mise 1 _files _native_native-tool evidence'
        restricted = 'degraded unavailable /user/man: none none 0 _files _native_native-tool '
        # A simulated identity failure: the file still passes the trust check.
        result = self.run_command([self.zsh, '-dic', helpers + r'''
functions[test_identity]=$functions[__dotfiles_mise_identity]
__dotfiles_mise_identity() { print -r -- identity >> "$TEST_MISE_LOG"; REPLY=; return 1; }
mark start
DOTFILES_MISE_INFOPATH=yes; prompt; show simulated
mark simulated
prompt; prompt; show repeated
mark repeated
refresh-mise --force >/dev/null 2>&1; print -r -- "force $?"
mark force
functions[__dotfiles_mise_identity]=$functions[test_identity]
prompt; show unchanged
mark unchanged
refresh-mise >/dev/null; print -r -- "refresh $?"; show recovered
mark recovered
''', 'startup', str(project)])
        self.assertEqual(result.stdout.splitlines(), [
            f'start: {healthy}', f'simulated: {restricted}', f'repeated: {restricted}', 'force 1',
            f'unchanged: {restricted}', 'refresh 0', f'recovered: {healthy}'], result.stderr)
        found = sections()
        self.assertEqual(found['simulated'], ['identity'])
        self.assertEqual(found['repeated'], [])
        self.assertEqual(found['force'], ['identity'])
        self.assertEqual(found['unchanged'], [])
        self.assertEqual(found['recovered'], discovery)
        self.assertEqual(result.stderr.count('can no longer be verified as a trusted file'), 1, result.stderr)

        # A real trust failure, and an untrusted file at the same path, never run.
        self.mise_log.unlink()
        result = self.run_command([self.zsh, '-dic', helpers + r'''
mark start
command chmod o+w "$TEST_MISE_PATH"; DOTFILES_MISE_INFOPATH=yes; prompt; show writable
prompt; prompt
mark writable
command chmod o-w "$TEST_MISE_PATH"; refresh-mise >/dev/null; show fixed
mark fixed
replace untrusted 777; DOTFILES_MISE_INFOPATH=no; prompt; show replaced
refresh-mise --force >/dev/null 2>&1; _mise 2>/dev/null; prompt
mark replaced
replace trusted 755; refresh-mise >/dev/null; show recovered
mark recovered
''', 'startup', str(project)])
        self.assertEqual(result.stdout.splitlines(), [
            f'start: {healthy}', f'writable: {restricted}', f'fixed: {healthy}', f'replaced: {restricted}',
            f'recovered: {healthy}'], result.stderr)
        found = sections()
        self.assertEqual(found['writable'], [])
        self.assertEqual(found['fixed'], discovery)
        self.assertEqual(found['replaced'], [])
        self.assertEqual(found['recovered'], discovery)
        self.assertNotIn('untrusted-ran', self.mise_log.read_text())
        (self.home / '.zshenv.local').unlink()

    def test_mise_first_completion_checks_the_executable(self):
        # R67: when the executable fails its check at the first Tab, the shell
        # is restricted as after a failed check at a reconciliation (R61). A
        # failed generation of a verified file keeps the earlier failure rule.
        self.mise_fixture()
        self.mise_parser(log=True)
        project = self.mise_project(self.work / 'project', self.mise_install('zig', '1.0'))
        (project / '.fixture-native-comp').write_text('native-tool')
        (self.home / '.zshenv.local').write_text('MANPATH=/user/man:\n')
        self.env.update(TEST_MISE_PATH=str(self.mise), INFOPATH='/user/info:')
        helpers = PROMPT + r'''
mark() { print -r -- "-- $1" >> "$TEST_MISE_LOG"; }
show() { print -r -- "$1: $(show-mise-status | sed -n 's/^mise integration: //p;s/^last discovery: //p;s/^mise completion: //p' | tr '\n' '|')${_dotfiles_mise[exe]:+exe} ${MANPATH//$TEST_MISE_ROOT\/installs\//} ${_comps[zig]-none} ${_comps[mise]-none} ${+functions[_mise]} ${_comps[user-cmd]-none} ${_comps[native-tool]-none} ${_dotfiles_mise[good]:+evidence}"; }
restricted() {
    [[ $INFOPATH == /user/info: && $_dotfiles_mise[source] == none &&
       $(show-mise-status) == *$'\nupdate boundary: verified\n'* && $_dotfiles_mise[self_failed] == 0 &&
       ${+functions[_zig]} -eq 0 ]] && print -r -- 'restricted resources'
}
compdef _files user-cmd
cd "$1"; prompt; show start
mark start
'''
        start = ('start: active|valid|dotfiles|exe /user/man:zig/1.0/share/man: _zig _mise 1 _files '
                 '_native_native-tool evidence')
        restricted = 'degraded|unavailable|{}| /user/man: none {} 0 _files _native_native-tool '
        discovery = ['mise <--dry-run> <ls> <--current> <--installed> <--json>', 'parser']

        def sections():
            found = re.findall(r'(.*?)-- (\w+)\n', self.mise_log.read_text(), re.S)
            return {name: [line for line in body.splitlines() if line != 'mise <hook-env>'] for body, name in found}

        for name, fail, fix in (
            ('transient identity', r'''
functions[test_identity]=$functions[__dotfiles_mise_identity]
__dotfiles_mise_identity() {
    print -r -- identity >> "$TEST_MISE_LOG"
    if (( ++identity_checks == 1 )); then REPLY=; return 1; fi
    test_identity "$@"
}
''', 'functions[__dotfiles_mise_identity]=$functions[test_identity]'),
            ('pre-execution trust', r'''
functions[test_trusted]=$functions[__dotfiles_mise_trusted]
__dotfiles_mise_trusted() {
    if [[ $1 == "$TEST_MISE_PATH" ]]; then
        print -r -- "trust:${funcstack[2]}" >> "$TEST_MISE_LOG"
        if [[ $funcstack[2] == __dotfiles_mise_run ]]; then REPLY=; return 1; fi
    fi
    test_trusted "$@"
}
''', 'functions[__dotfiles_mise_trusted]=$functions[test_trusted]'),
            ('untrusted', 'command chmod o+w "$TEST_MISE_PATH"', 'command chmod o-w "$TEST_MISE_PATH"'),
        ):
            with self.subTest(failure=name):
                self.mise_log.unlink(missing_ok=True)
                result = self.run_command([self.zsh, '-dic', helpers + fail + r'''
_mise; print -r -- "tab $?"; show first; restricted
mark first
# A mapping of yours does not hide the unverified executable.
compdef _files mise; show user
mark user
prompt; prompt; show repeated
mark repeated
''' + fix + r'''
prompt; show still
mark still
refresh-mise >/dev/null; print -r -- "refresh $?"; show recovered
mark recovered
''', 'startup', str(project)])
                self.assertEqual(result.stdout.splitlines(), [
                    start, 'tab 1', 'first: ' + restricted.format('none', 'none'), 'restricted resources',
                    'user: ' + restricted.format('existing (_files)', '_files'),
                    'repeated: ' + restricted.format('existing (_files)', '_files'),
                    'still: ' + restricted.format('existing (_files)', '_files'), 'refresh 0',
                    'recovered: active|valid|existing (_files)|exe /user/man:zig/1.0/share/man: _zig _files 0 _files '
                    '_native_native-tool evidence'], result.stderr)
                found = sections()
                checks = {'transient identity': ['identity'], 'pre-execution trust': [
                    'trust:__dotfiles_mise_identity', 'trust:__dotfiles_mise_run']}
                self.assertEqual(found['first'], checks.get(name, []))
                self.assertEqual(found['user'], [])
                self.assertEqual(found['repeated'], [])
                self.assertEqual(found['still'], [])
                self.assertEqual(found['recovered'], discovery)
                self.assertEqual(result.stderr.count('can no longer be verified as a trusted file'), 1, result.stderr)
                if name == 'pre-execution trust':
                    self.assertIn('before running mise completion zsh', result.stderr)

        # A verified file whose generation fails keeps the packages and the
        # discovery; only the completion for mise has failed.
        self.env.update(TEST_MISE_COMPLETION='fail', TEST_MISE_FAILURE_STATUS='126')
        self.mise_log.unlink()
        result = self.run_command([self.zsh, '-dic', helpers + r'''
_mise 2>/dev/null; print -r -- "tab $?"; show failed
prompt; prompt; _mise 2>/dev/null; show again
mark failed
''', 'startup', str(project)])
        self.assertEqual(result.stdout.splitlines(), [
            start, 'tab 1',
            'failed: degraded|valid|failed|exe /user/man:zig/1.0/share/man: _zig none 0 _files _native_native-tool '
            'evidence',
            'again: degraded|valid|failed|exe /user/man:zig/1.0/share/man: _zig none 0 _files _native_native-tool '
            'evidence'], result.stderr)
        self.assertEqual(sections()['failed'], ['mise <--dry-run> <completion> <zsh>'])
        del self.env['TEST_MISE_COMPLETION'], self.env['TEST_MISE_FAILURE_STATUS']
        (self.home / '.zshenv.local').unlink()

    def test_mise_discovery_trust_failure_does_not_keep_verified_resources(self):
        self.mise_fixture()
        self.mise_parser(log=True)
        project = self.mise_project(self.work / 'project', self.mise_install('zig', '1.0'))
        (project / '.fixture-native-comp').write_text('native-tool')
        replacement = self.mise_copy(self.work / 'replacement/mise')
        self.env.update(TEST_MISE_PATH=str(self.mise), MANPATH='/user/man:', INFOPATH='/user/info:',
                        TEST_MISE_FAILURE_STATUS='126')
        result = self.run_command([self.zsh, '-dic', PROMPT + r'''
mark() { print -r -- "-- $1" >> "$TEST_MISE_LOG"; }
show() {
    local state=$(show-mise-status | sed -n 's/^mise integration: //p;s/^last discovery: //p' | tr '\n' '|')
    print -r -- "$1: $state${_dotfiles_mise[exe]:+exe} ${_dotfiles_mise[good]:+good} ${_comps[zig]-none} ${_comps[mise]-none}"
}
cd "$1"; prompt; _mise; _zig
compdef _mise shared-mise; compdef _zig shared-zig
compdef _files user-cmd
show start
evidence=$_dotfiles_mise[good]
touch .fixture-fail; refresh-mise >/dev/null 2>&1; show failed
[[ $_dotfiles_mise[good] == "$evidence" ]] && print -r -- 'same evidence'
command rm .fixture-fail
functions[test_trusted]=$functions[__dotfiles_mise_trusted]
__dotfiles_mise_trusted() {
    if [[ $1 == "$TEST_MISE_PATH" ]]; then
        print -r -- "trust:${funcstack[2]}" >> "$TEST_MISE_LOG"
        if [[ $funcstack[2] == __dotfiles_mise_run ]]; then REPLY=; return 1; fi
    fi
    test_trusted "$@"
}
mark start
refresh-mise >/dev/null; print -r -- "refresh $?"; show unverified
[[ $MANPATH == /user/man: && $INFOPATH == /user/info: &&
   $_comps[native-tool] == _native_native-tool && $_comps[user-cmd] == _files &&
   $_comps[shared-mise] == _mise && $_comps[shared-zig] == _zig &&
   -n $functions[_mise] && -n $functions[_zig] ]] && print -r -- 'user and shared resources kept'
mark unverified
prompt; prompt; mark repeated
refresh-mise --force >/dev/null 2>&1; print -r -- "force $?"; show forced
mark forced
# Use a new activation, with a distinguishable executable, to recover.
functions[__dotfiles_mise_trusted]=$functions[test_trusted]
compdef -d shared-mise; unfunction _mise
eval "$(MISE_ACTIVATE_SHIMS=false "$2" activate zsh)"
prompt; _mise; show recovered
mark recovered
prompt; prompt; mark quiet
''', 'startup', str(project), str(replacement)])
        self.assertEqual(result.stdout.splitlines(), [
            'start: active|valid|exe good _zig _mise', 'failed: failed|failed|exe good _zig _mise', 'same evidence',
            'refresh 1', 'unverified: degraded|unavailable|  none none', 'user and shared resources kept',
            'force 1', 'forced: degraded|unavailable|  none none', 'recovered: active|valid|exe good _zig _mise',
        ], result.stderr)
        trace = self.mise_log.read_text().replace('mise <hook-env>\n', '')
        checks = ['trust:__dotfiles_mise_resolve', 'trust:__dotfiles_mise_identity', 'trust:__dotfiles_mise_run']
        self.assertEqual(trace.split('-- start\n')[1].split('-- unverified\n')[0].splitlines(), checks)
        self.assertIn('-- unverified\n-- repeated\n', trace)
        self.assertEqual(trace.split('-- repeated\n')[1].split('-- forced\n')[0].splitlines(), checks)
        self.assertEqual(trace.split('-- forced\n')[1].split('-- recovered\n')[0].splitlines(), [
            'mise <activate> <zsh>', 'mise <--dry-run> <ls> <--current> <--installed> <--json>', 'parser', 'mise <--dry-run> <completion> <zsh>'])
        self.assertTrue(trace.endswith('-- recovered\n-- quiet\n'), trace)
        self.assertIn('before running mise ls --current --installed --json', result.stderr)
        self.assertEqual(result.stderr.count('dotfiles: the mise executable'), 1, result.stderr)

    def test_mise_releases_owned_completions_without_compdef(self):
        # R62: without compdef nothing new is registered, but what dotfiles
        # owns and no longer wants is released, and nothing else.
        self.mise_fixture()
        first = self.mise_project(self.work / 'first', self.mise_install('zig', '1.0'))
        (first / '.fixture-native-comp').write_text('native-tool')
        broken = self.mise_project(self.work / 'broken', self.mise_install('fd', '1.0'))
        (broken / '.fixture-fail').write_text('')
        (self.home / '.zshenv.local').write_text('MANPATH=/user/man:\n')
        helpers = PROMPT + r'''
show() { print -r -- "$1: $(show-mise-status | sed -n 's/^mise integration: //p') ${MANPATH//$TEST_MISE_ROOT\/installs\//} info:${#${(@M)${(@s.:.)INFOPATH}:#$TEST_MISE_ROOT/*}} ${_comps[zig]-none} ${+functions[_zig]} [${(k)_dotfiles_mise_comps}] ${_comps[mise]-none} ${+functions[_mise]} ${_comps[user-cmd]-none} ${_comps[native-tool]-none}"; }
compdef _files user-cmd
cd "$1"; prompt; show start
'''
        # Scenario A: compdef disappears, then the environment changes and the
        # query fails there, so nothing of the earlier query may stay.
        result = self.run_command([self.zsh, '-dic', helpers + '''
unfunction compdef
cd "$2"; prompt; show failed
prompt; prompt; show repeated
''', 'startup', str(first), str(broken)])
        self.assertEqual(result.stdout.splitlines(), [
            'start: active /user/man:zig/1.0/share/man: info:1 _zig 1 [zig] _mise 1 _files _native_native-tool',
            'failed: failed /user/man: info:0 none 0 [] _mise 1 _files _native_native-tool',
            'repeated: failed /user/man: info:0 none 0 [] _mise 1 _files _native_native-tool',
        ], result.stderr)

        # Scenario B: compdef disappears and completions are turned off. The
        # owned mapping and the unused bootstrap go, and the earlier mapping
        # cannot generate anything. A _mise that another command uses stays
        # but generates nothing either.
        for shared in ('', 'compdef _mise custom-mise; '):
            with self.subTest(shared=bool(shared)):
                self.mise_log.unlink()
                result = self.run_command([self.zsh, '-dic', helpers + shared + '''
unfunction compdef
DOTFILES_MISE_COMPLETIONS=off; refresh-mise >/dev/null; print -r -- "refresh $?"; show off
complete=_mise; (( ! $+functions[_mise] )) || $complete
print -r -- "self: $_dotfiles_mise[self_map] ${_comps[custom-mise]-none} $(calls completion)"
''', 'startup', str(first)])
                self.assertEqual(result.stdout.splitlines(), [
                    'start: active /user/man:zig/1.0/share/man: info:1 _zig 1 [zig] _mise 1 _files _native_native-tool',
                    'refresh 0',
                    f'off: active /user/man:zig/1.0/share/man: info:1 none 0 [] none {1 if shared else 0} _files '
                    '_native_native-tool',
                    f'self: 0 {"_mise" if shared else "none"} 0'], result.stderr)
        (self.home / '.zshenv.local').unlink()

    def test_mise_force_without_compdef_keeps_valid_completions(self):
        # R70: without compdef, refresh-mise --force cannot register anything
        # again, so it keeps the completions that still pass their checks and
        # removes only stale ones. With compdef back, --force works as before.
        self.mise_fixture()
        project = self.mise_project(self.work / 'project', self.mise_install('zig', '1.0'))
        (project / '.fixture-native-comp').write_text('native-tool')
        other = self.mise_copy(self.work / 'other mise/mise')
        helpers = PROMPT + r'''
show() { print -r -- "$1: $(show-mise-status | sed -n 's/^mise integration: //p;s/^last discovery: //p;s/^mise completion: //p' | tr '\n' '|')${_comps[mise]-none} ${${functions[_mise]-none}//[[:space:]]/} ${_comps[zig]-none} ${${functions[_zig]-none}//[[:space:]]/} ${_comps[custom-mise]-none} ${_comps[user-cmd]-none} ${_comps[native-tool]-none} $(calls completion)"; }
activate() { eval "$(MISE_ACTIVATE_SHIMS=false "$1" activate zsh)"; prompt; }
compdef _files user-cmd; compdef _mise custom-mise
cd "$1"; prompt; _zig; '''
        bootstrap = '__dotfiles_mise_complete"$@"'
        for name, before, body, generated in (
            ('lazy', '', bootstrap, 0), ('generated', '_mise; ', 'REPLY=mise-ok', 1),
        ):
            with self.subTest(mise=name):
                self.mise_log.unlink(missing_ok=True)
                result = self.run_command([self.zsh, '-dic', helpers + before + r'''show start
functions[test_compdef]=$functions[compdef]; unfunction compdef
refresh-mise --force >/dev/null 2>&1; print -r -- "force $?"; show kept
show-mise-status | sed -n 's/^last refresh: //p'
# The same environment and executable keep their completions after a failed query.
touch .fixture-fail; refresh-mise --force >/dev/null 2>&1; show failed
command rm .fixture-fail
# Another executable: its completion for mise cannot be kept, a shared _mise stays.
activate "$2"; show changed
functions[compdef]=$functions[test_compdef]; refresh-mise --force >/dev/null; print -r -- "force $?"; show restored
''', 'startup', str(project), str(other)])
                kept = f'_mise {body} _zig REPLY=zig-1.0 _mise _files _native_native-tool {generated}'
                self.assertEqual(result.stdout.splitlines(), [
                    f'start: active|valid|dotfiles|{kept}',
                    'force 1', f'kept: degraded|valid|dotfiles|{kept}',
                    'refresh-mise --force without compdef, so nothing was registered again: valid',
                    f'failed: failed|failed|dotfiles|{kept}',
                    # The shared _mise stays, for no file, until compdef can replace it.
                    f'changed: degraded|valid|unmapped|none {body} _zig REPLY=zig-1.0 _mise _files _native_native-tool '
                    f'{generated}',
                    'force 0',
                    f'restored: active|valid|dotfiles|_mise {bootstrap} _zig builtinautoload-XU _mise _files '
                    f'_native_native-tool {generated}'], result.stderr)

    def test_mise_native_completions_take_precedence(self):
        self.mise_fixture()
        old, new = self.mise_install('zig', '1.0'), self.mise_install('zig', '2.0')
        plain = self.mise_project(self.work / 'plain', old)
        native = self.mise_project(self.work / 'native', new)
        # mise registers this completion itself, as for packslip tools.
        (native / '.fixture-native-comp').write_text('zig')
        script = PROMPT + """
show() { print -r -- "$1: ${_comps[zig]-none} ${(k)_dotfiles_mise_comps}"; }
cd "$1"; prompt; show plain
cd "$2"; prompt; show native
refresh-mise --force >/dev/null; show forced
"""
        result = self.run_command([self.zsh, '-dic', script, 'startup', str(plain), str(native)])
        self.assertEqual(result.stdout.splitlines(), [
            'plain: _zig zig', 'native: _native_zig ', 'forced: _native_zig '])

        # When the order of mise's own registrations cannot be confirmed, no
        # package completion is added, and mise still gets its own.
        (self.home / '.zshenv.local').write_text(
            '[[ ! -o interactive ]] || eval "$(MISE_ACTIVATE_SHIMS=false mise activate zsh)"\n')
        self.env['TEST_MISE_LAYOUT'] = 'nohooks'
        result = self.run_command([self.zsh, '-dic', PROMPT + """
cd "$1"; refresh-mise >/dev/null; print -r -- "refresh $? ${_comps[zig]-none} ${_comps[mise]-none}"
""", 'startup', str(plain)])
        self.assertEqual(result.stdout, 'refresh 1 none _mise\n')
        self.assertIn('native mise completions cannot be confirmed first, so package completions are off',
                      result.stderr)

    def test_mise_static_completions_are_validated_and_owned(self):
        self.mise_fixture()
        zig1, zig2 = self.mise_install('zig', '0.1.0'), self.mise_install('zig', '0.2.0')
        multi = self.mise_install('multi', '1.0', 'alpha', 'beta', completion=False)
        (multi / 'completions').mkdir()
        (multi / 'completions/_multi').write_text('#compdef alpha beta\nREPLY=multi\n')
        solo, eps = self.mise_install('solo', '1.0'), self.mise_install('eps', '1.0')
        # Existing registrations and functions belong to others.
        gamma, kappa = self.mise_install('gamma', '1.0'), self.mise_install('kappa', '1.0')
        user = self.work / 'user completions'
        user.mkdir()
        (user / '_kappa').write_text('#compdef kappa\nREPLY=user-kappa\n')
        (self.home / '.zshenv.local').write_text(
            f'fpath+=({shlex.quote(str(user))})\n_gamma() {{ REPLY=user-gamma; }}\n')
        # Unexpected declarations, insecure or foreign files and helpers are skipped.
        bad = self.mise_install('bad', '1.0', completion=False)
        site = bad / 'share/zsh/site-functions'
        site.mkdir(parents=True)
        for name, header in (('_bad1', "#compdef -p 'bad*'"), ('_bad2', '#compdef bad;touch "$HOME/pwned"'),
                             ('_bad3', '#compdef $(touch "$HOME/pwned")'), ('_bad4', '#compdef -k complete-word ^X^C'),
                             ('_bad5', '#compdef bad=other')):
            (site / name).write_text(f'{header}\ntouch "$HOME/pwned"\n')
        open_dir = self.mise_install('worldw', '1.0')
        (open_dir / 'share/zsh/site-functions').chmod(0o777)
        writable = self.mise_install('writable', '1.0')
        (writable / 'share/zsh/site-functions/_writable').chmod(0o666)
        outside = self.mise_install('outside', '1.0', completion=False)
        (outside / 'share/zsh/site-functions').mkdir(parents=True)
        (self.work / '_outside').write_text('#compdef outside\nREPLY=outside\n')
        (outside / 'share/zsh/site-functions/_outside').symlink_to(self.work / '_outside')
        helper = self.mise_install('helper', '1.0')
        (helper / 'share/zsh/site-functions/_helper_util').write_text('#autoload\n')
        # The command must run this installation's executable.
        ghost = self.mise_install('ghost', '1.0', 'ghostbin')
        (ghost / 'share/zsh/site-functions/_ghost').write_text('#compdef ghost\nREPLY=ghost\n')
        self.mock_command('ghost', ':')
        first = self.mise_project(self.work / 'first', zig1, multi, gamma, kappa, bad, open_dir, writable,
                                  outside, helper, ghost)
        second = self.mise_project(self.work / 'second', zig2, multi, solo, eps)
        third = self.mise_project(self.work / 'third')
        script = PROMPT + '''
owned() { print -r -- "$1: ${(j: :)${(@ok)_dotfiles_mise_comps}}"; }
cd "$1"; prompt; owned first
print -r -- "fpath: ${#${(M)fpath:#$TEST_MISE_ROOT*}} gamma: ${_comps[gamma]-none} kappa: ${_comps[kappa]}"
_gamma; print -r -- "$REPLY ${+_comps[bad]} ${+_comps[worldw]} ${+_comps[writable]} ${+_comps[outside]} ${+_comps[helper]} ${+_comps[ghost]}"
show-mise-status | sed -n '/^skipped:/,$p' | sed "s#$TEST_MISE_ROOT/installs/##"
_zig; print -r -- "loaded $REPLY"
cd "$2"; prompt; owned second
_zig; print -r -- "switched $REPLY"
# Others change registrations after dotfiles made them.
compdef _multi omega; compdef _files zig; functions[_eps]='REPLY=native'
cd "$3"; prompt; owned third
print -r -- "zig: $_comps[zig] ${+functions[_zig]} omega: $_comps[omega] ${+functions[_multi]} alpha: ${+_comps[alpha]} beta: ${+_comps[beta]}"
print -r -- "eps: $_comps[eps] ${functions[_eps]//[[:space:]]} solo: ${+_comps[solo]} ${+functions[_solo]}"
'''
        result = self.run_command([self.zsh, '-dic', script, 'startup', str(first), str(second), str(third)])
        self.maxDiff = None
        self.assertEqual(result.stdout.splitlines(), [
            'first: alpha beta ghostbin zig',
            'fpath: 0 gamma: none kappa: _kappa',
            'user-gamma 0 0 0 0 0 0',
            'skipped:',
            '  unsupported completion declaration in bad/1.0/share/zsh/site-functions/_bad1',
            '  unsupported completion declaration in bad/1.0/share/zsh/site-functions/_bad2',
            '  unsupported completion declaration in bad/1.0/share/zsh/site-functions/_bad3',
            '  unsupported completion declaration in bad/1.0/share/zsh/site-functions/_bad4',
            '  unsupported completion declaration in bad/1.0/share/zsh/site-functions/_bad5',
            '  insecure completion directory worldw/1.0/share/zsh/site-functions',
            # Files that are skipped for security are reported too.
            '  insecure, unreadable or outside completion file writable/1.0/share/zsh/site-functions/_writable',
            '  insecure, unreadable or outside completion file outside/1.0/share/zsh/site-functions/_outside',
            '  helper/1.0/share/zsh/site-functions, which needs completion helpers',
            '  the gamma completion, because _gamma already exists',
            'loaded zig-0.1.0',
            'second: alpha beta eps solo zig',
            'switched zig-0.2.0',
            'third: ',
            # Your mapping stays, and the function that dotfiles loaded and nothing uses goes.
            'zig: _files 0 omega: _multi 1 alpha: 0 beta: 0',
            'eps: _eps REPLY=native solo: 0 0',
        ])
        self.assertFalse((self.home / 'pwned').exists())

    def test_mise_package_completion_mapping_must_name_a_function(self):
        self.mise_fixture()
        self.mise_parser(log=True)
        direct = self.mise_install('demo', '1.0', 'demo', 'shadowed')
        (direct / 'share/zsh/site-functions/_zz_duplicate').write_text('#compdef demo\nREPLY=duplicate\n')
        shimmed = self.mise_install('shimmed', '1.0')
        shims = self.mise_root / 'shims'
        shims.mkdir()
        (shims / 'shimmed').symlink_to(self.mise)
        (shims / 'shadowed').symlink_to(self.mock_command('shadowed', ':'))
        project = self.mise_project(self.work / 'project', extra_path=(shims, direct / 'bin'), data={
            'demo': [self.mise_entry(direct)], 'shimmed': [self.mise_entry(shimmed)]})
        user = self.work / 'user completions'
        user.mkdir()
        (user / '_user_auto').write_text('REPLY=user-auto\n')
        (self.home / '.zshenv.local').write_text(f'fpath=({shlex.quote(str(user))} $fpath)\n')
        result = self.run_command([self.zsh, '-dic', PROMPT + r'''
show() {
    local state=$(show-mise-status | sed -n 's/^mise integration: //p')
    print -r -- "$1: $state ${_comps[demo]-none} ${+_dotfiles_mise_comps[demo]}"
}
compdef _missing_shim shimmed; compdef _missing_unrelated unrelated; compdef _missing_shadowed shadowed
cd "$1"; prompt; _demo; show automatic
print -r -- "$REPLY $_comps[shimmed] $_comps[unrelated] $_comps[shadowed]"
compdef _demo shared-demo
_user_demo() { REPLY=user; }; compdef _user_demo demo
refresh-mise >/dev/null; show defined
_demo; print -r -- "shared: $_comps[shared-demo] $REPLY"
unfunction _user_demo; refresh-mise >/dev/null 2>&1; show removed-function
show-mise-status | grep -F 'demo is mapped to _user_demo, which is not defined'
autoload -Uz _user_auto; compdef _user_auto demo
refresh-mise >/dev/null; show autoloaded
[[ $functions[_user_auto] == *'autoload -XU'* ]] && print -r -- 'still not loaded'
compdef _missing_package demo
refresh-mise >/dev/null 2>&1; print -r -- "refresh $?"; show missing
show-mise-status | grep -F 'demo is mapped to _missing_package, which is not defined'

# Status uses the recorded reconciliation. Neither it nor an unchanged
# prompt should rescan candidates or run a supplemental process.
snapshot() { typeset -p _comps _dotfiles_mise _dotfiles_mise_comps _dotfiles_mise_notes; }
typeset -A saved_checks
for check in identity trusted scan static audit; do
    saved_checks[$check]=$functions[__dotfiles_mise_$check]
    functions[__dotfiles_mise_$check]='print -r -- unexpected >> "$TEST_MISE_LOG"; return 1'
done
before=$(snapshot)
print -r -- '-- quiet start' >> "$TEST_MISE_LOG"
show-mise-status >| "$HOME/status-before"
PATH= show-mise-status >| "$HOME/status-no-path"
[[ $before == "$(snapshot)" && $(<$HOME/status-before) == "$(<$HOME/status-no-path)" ]] && print -r -- 'read-only'
prompt; prompt
print -r -- '-- quiet end' >> "$TEST_MISE_LOG"
for check in ${(k)saved_checks}; do functions[__dotfiles_mise_$check]=$saved_checks[$check]; done

_missing_package() { REPLY=fixed; }; refresh-mise >/dev/null; show fixed
unfunction _missing_package
DOTFILES_MISE_COMPLETIONS=off; refresh-mise >/dev/null; show off
DOTFILES_MISE_COMPLETIONS=on; compdef -d demo; refresh-mise >/dev/null; show unmapped
unfunction _demo; refresh-mise >/dev/null; _demo; show reloaded
print -r -- "shared: $_comps[shared-demo] $REPLY"
''', 'startup', str(project)])
        self.assertEqual(result.stdout.splitlines(), [
            'automatic: active _demo 1', 'demo-1.0 _missing_shim _missing_unrelated _missing_shadowed',
            'defined: active _user_demo 0', 'shared: _demo demo-1.0', 'removed-function: degraded _user_demo 0',
            '  demo is mapped to _user_demo, which is not defined, so its package completion was skipped',
            'autoloaded: active _user_auto 0', 'still not loaded', 'refresh 1', 'missing: degraded _missing_package 0',
            '  demo is mapped to _missing_package, which is not defined, so its package completion was skipped',
            'read-only', 'fixed: active _missing_package 0', 'off: active _missing_package 0',
            'unmapped: active _demo 1', 'reloaded: active _demo 1', 'shared: _demo demo-1.0',
        ], result.stderr)
        quiet = self.mise_log.read_text().split('-- quiet start\n')[1].split('-- quiet end\n')[0]
        self.assertEqual(quiet.splitlines(), ['mise <hook-env>'] * 2)

    def test_mise_own_completion_is_generated_on_first_use(self):
        self.mise_fixture()
        script = '''
complete() { _mise 2>/dev/null; print -r -- "$1: $? ${REPLY:-none} ${_comps[mise]-none} $(show-mise-status | sed -n 's/^mise completion: //p')"; }
print -r -- "registered: ${_comps[mise]-none} $(calls completion)"
complete first; complete second
print -r -- "generated: $(calls completion)"
'''
        result = self.run_command([self.zsh, '-dic', PROMPT + script])
        self.assertEqual(result.stdout.splitlines(), [
            'registered: _mise 0', 'first: 0 mise-ok _mise dotfiles', 'second: 0 mise-ok _mise dotfiles',
            'generated: 1'])

        # A failed command, also with a valid script, output with another header
        # or a syntax error, empty or header-only output, and a script that
        # defines no real _mise remove the completion until refresh-mise
        # --force. Failed output never runs.
        for mode in ('fail', 'failcode', 'other', 'syntax', 'vanish', 'empty', 'header', 'noop', 'bootstrap'):
            with self.subTest(mode=mode):
                self.env['TEST_MISE_COMPLETION'] = mode
                result = self.run_command([self.zsh, '-dic', PROMPT + '''
complete() { REPLY=; _mise 2>/dev/null; print -r -- "$1: $? ${REPLY:-none} ${_comps[mise]-none} $(show-mise-status | sed -n 's/^mise completion: //p')"; }
complete first; prompt; complete later
refresh-mise >/dev/null 2>&1; print -r -- "refresh $? $(show-mise-status | sed -n 1p)"
TEST_MISE_COMPLETION=ok; refresh-mise --force >/dev/null 2>&1; complete forced
'''])
                self.assertEqual(result.stdout.splitlines(), [
                    'first: 1 none none failed', 'later: 127 none none failed',
                    'refresh 1 mise integration: degraded', 'forced: 0 mise-ok _mise dotfiles'])
                self.assertFalse((self.home / 'failed-code-ran').exists())

        # A completion that finds nothing, or returns nonzero, is no failure.
        self.env['TEST_MISE_COMPLETION'] = 'nocandidates'
        self.mise_log.unlink()
        result = self.run_command([self.zsh, '-dic', PROMPT + '''
complete() { REPLY=; _mise 2>/dev/null; print -r -- "$1: $? ${REPLY:-none} ${_comps[mise]-none} $(show-mise-status | sed -n 's/^mise completion: //p') $(calls completion)"; }
complete first; complete second
'''])
        self.assertEqual(result.stdout.splitlines(), [
            'first: 1 none _mise dotfiles 1', 'second: 1 none _mise dotfiles 1'])

        # DR02: an alias for a word of the generated script changes neither the
        # checked nor the real definition, and your aliases and options stay.
        self.env['TEST_MISE_COMPLETION'] = 'words'
        (self.home / '.zshenv.local').write_text("alias fixture_word='REPLY=aliased; :'\n")
        result = self.run_command([self.zsh, '-dic', '''
before=$(setopt; alias)
complete=_mise; REPLY=; $complete 2>/dev/null; print -r -- "first: $? $REPLY"
REPLY=; $complete; print -r -- "second: $? $REPLY $(show-mise-status | sed -n 's/^mise completion: //p')"
[[ $before == "$(setopt; alias)" && $aliases[fixture_word] == 'REPLY=aliased; :' ]] && print -r -- kept
'''])
        self.assertEqual(result.stdout.splitlines(), ['first: 0 mise-words', 'second: 0 mise-words dotfiles', 'kept'])
        (self.home / '.zshenv.local').unlink()

        # A _mise that another command uses stays when dotfiles releases mise,
        # after a failure, an opt-out and --force alike.
        self.env['TEST_MISE_COMPLETION'] = 'fail'
        result = self.run_command([self.zsh, '-dic', PROMPT + '''
show() { print -r -- "$1: ${_comps[mise]-none} ${_comps[custom-mise]-none} ${+functions[_mise]} $(show-mise-status | sed -n 's/^mise completion: //p')"; }
compdef _mise custom-mise; _mise 2>/dev/null; show failed
TEST_MISE_COMPLETION=ok; refresh-mise --force >/dev/null 2>&1; _mise; show forced
DOTFILES_MISE_COMPLETIONS=off; refresh-mise >/dev/null; show off
DOTFILES_MISE_COMPLETIONS=on; refresh-mise --force >/dev/null; show on
'''])
        self.assertEqual(result.stdout.splitlines(), [
            'failed: none _mise 1 failed', 'forced: _mise _mise 1 dotfiles', 'off: none _mise 1 none',
            # R63: the shared _mise that dotfiles no longer owns keeps mise without completion.
            'on: none _mise 1 blocked'])
        # DR03: the function and the mapping have separate owners. A mapping
        # that you registered again after dotfiles released its own, a mapping
        # to another function and a function that you replaced stay, also when
        # the executable changes.
        other = self.mise_copy(self.work / 'other mise/mise', completion='other-file')
        result = self.run_command([self.zsh, '-dic', PROMPT + '''
show() { print -r -- "$1: ${_comps[mise]-none} ${_comps[custom-mise]-none} ${+functions[_mise]} ${functions[_mise]//[[:space:]]/} $(show-mise-status | sed -n 's/^mise completion: //p')"; }
activate() { eval "$(MISE_ACTIVATE_SHIMS=false "$1" activate zsh)"; prompt; }
compdef _mise custom-mise; _mise 2>/dev/null; compdef _mise mise; show remapped
DOTFILES_MISE_COMPLETIONS=off; refresh-mise >/dev/null; show off
'''])
        bootstrap = '__dotfiles_mise_complete"$@"'
        self.assertEqual(result.stdout.splitlines(), [
            f'remapped: _mise _mise 1 {bootstrap} failed', f'off: _mise _mise 1 {bootstrap} existing (_mise)'])
        del self.env['TEST_MISE_COMPLETION']
        for setup, expected in (
            ('_other() { :; }; compdef _other mise', 'executable: _other none 0  existing (_other)'),
            ("functions[_mise]='REPLY=replaced'", 'executable: _mise none 1 REPLY=replaced existing (_mise)'),
        ):
            with self.subTest(setup=setup):
                result = self.run_command([self.zsh, '-dic', PROMPT + '''
show() { print -r -- "$1: ${_comps[mise]-none} ${_comps[custom-mise]-none} ${+functions[_mise]} ${functions[_mise]//[[:space:]]/} $(show-mise-status | sed -n 's/^mise completion: //p')"; }
activate() { eval "$(MISE_ACTIVATE_SHIMS=false "$1" activate zsh)"; prompt; }
eval "$2"; activate "$1"; show executable
''', 'startup', str(other), setup])
                self.assertEqual(result.stdout.splitlines(), [expected])

        # Existing completions and _mise functions are kept, also on --force.
        user = self.work / 'user completions'
        user.mkdir()
        (user / '_mise').write_text('#compdef mise\nREPLY=user-mise\n')
        calls = len(self.mise_calls('completion'))
        for setup, expected in (
            (f'fpath+=({shlex.quote(str(user))})\n', 'user-mise _mise existing (_mise)'),
            # R63: a _mise of yours without a mapping leaves mise without completion.
            ('_mise() { REPLY=user-function; }\n', 'user-function none blocked'),
        ):
            with self.subTest(setup=setup):
                (self.home / '.zshenv.local').write_text(setup)
                result = self.run_command([self.zsh, '-dic', '''
refresh-mise --force >/dev/null 2>&1; _mise
print -r -- "$REPLY ${_comps[mise]-none} $(show-mise-status | sed -n 's/^mise completion: //p')"
'''])
                self.assertEqual(result.stdout, expected + '\n')
        (self.home / '.zshenv.local').unlink()
        result = self.run_command([self.zsh, '-dic', '''
functions[_mise]='REPLY=replaced'; refresh-mise --force >/dev/null 2>&1; _mise
print -r -- "$REPLY $_comps[mise] $(show-mise-status | sed -n 's/^mise completion: //p')"
DOTFILES_MISE_COMPLETIONS=off; refresh-mise >/dev/null 2>&1
print -r -- "${_comps[mise]-none} ${+functions[_mise]}"
'''])
        self.assertEqual(result.stdout.splitlines(), ['replaced _mise existing (_mise)', '_mise 1'])
        # Another mapping for mise stays, and the unused _mise goes.
        result = self.run_command([self.zsh, '-dic', '''
_other() { :; }; compdef _other mise; DOTFILES_MISE_COMPLETIONS=off; refresh-mise >/dev/null
print -r -- "${_comps[mise]-none} ${+functions[_mise]}"
'''])
        self.assertEqual(result.stdout, '_other 0\n')
        self.assertEqual(len(self.mise_calls('completion')), calls)

        # The completion opt-out removes an owned completion and makes no other.
        self.env['DOTFILES_MISE_COMPLETIONS'] = 'false'
        result = self.run_command([self.zsh, '-dic', '''
print -r -- "${_comps[mise]-none}"
DOTFILES_MISE_COMPLETIONS=true; refresh-mise >/dev/null; print -r -- "$_comps[mise]"
DOTFILES_MISE_COMPLETIONS=0; refresh-mise >/dev/null 2>&1; print -r -- "${_comps[mise]-none} ${+functions[_mise]}"
'''])
        self.assertEqual(result.stdout.splitlines(), ['none', '_mise', 'none 0'])

    def test_mise_status_reports_real_limits_and_pending_discovery(self):
        self.mise_fixture()
        healthy = self.mise_project(self.work / 'healthy', self.mise_install('zig', '1.0'))
        open_dir = self.mise_install('zig', '2.0')
        (open_dir / 'share/zsh/site-functions').chmod(0o777)
        insecure = self.mise_project(self.work / 'insecure', open_dir)
        bad = self.mise_install('bad', '1.0', completion=False)
        (bad / 'share/zsh/site-functions').mkdir(parents=True)
        (bad / 'share/zsh/site-functions/_bad').write_text("#compdef -p 'bad*'\n")
        unsupported = self.mise_project(self.work / 'unsupported', bad)
        helper = self.mise_install('helper', '1.0')
        (helper / 'share/zsh/site-functions/_helper_util').write_text('#autoload\n')
        helpers = self.mise_project(self.work / 'helpers', helper)
        plain = self.mise_project(self.work / 'plain', self.mise_install('plain', '1.0', completion=False))
        # A tool that runs through a shim gets no package completion, so its
        # insecure completion directory is not read.
        shims = self.mise_root / 'shims'
        shims.mkdir()
        (shims / 'shimmed').symlink_to(self.mise)
        shimmed = self.mise_install('shimmed', '1.0')
        (shimmed / 'share/zsh/site-functions').chmod(0o777)
        through = self.mise_project(self.work / 'through shims', extra_path=(shims,),
                                    data={'shimmed': [self.mise_entry(shimmed)]})
        state = PROMPT + '''
state() { print -r -- "$1: $(show-mise-status | sed -n 's/^mise integration: //p') $_dotfiles_mise[limits] ${(j:,:)${(@)_dotfiles_mise_notes//$TEST_MISE_ROOT\\/installs\\//}}"; }
'''
        result = self.run_command([self.zsh, '-dic', state + '''
for name in healthy insecure unsupported helpers plain through; do cd "$1"; shift; prompt; state $name; done
command chmod 755 "$TEST_MISE_ROOT/installs/zig/2.0/share/zsh/site-functions"; cd ../insecure; prompt
refresh-mise >/dev/null; state fixed
''', 'startup', *map(str, (healthy, insecure, unsupported, helpers, plain, through))])
        self.assertEqual(result.stdout.splitlines(), [
            'healthy: active 0 ',
            'insecure: degraded 1 insecure completion directory zig/2.0/share/zsh/site-functions',
            'unsupported: degraded 1 unsupported completion declaration in bad/1.0/share/zsh/site-functions/_bad',
            'helpers: degraded 1 helper/1.0/share/zsh/site-functions, which needs completion helpers',
            'plain: active 0 ', 'through: active 0 ', 'fixed: active 0 '], result.stderr)

        # A function-name conflict without another completion, a failed
        # autoload or compdef, and a missing compdef limit what was requested.
        # Your own mapping, turned-off completions and the fix are no limit.
        result = self.run_command([self.zsh, '-dic', state + '''
cd "$1"; prompt; state start
compdef -d zig; _zig() { REPLY=user; }; refresh-mise --force >/dev/null 2>&1; state conflict
unfunction _zig; refresh-mise >/dev/null; state fixed
autoload() { [[ ${@[-1]} == */_zig ]] && return 1; builtin autoload "$@"; }
refresh-mise --force >/dev/null 2>&1; state autoload
unfunction autoload; refresh-mise >/dev/null; state fixed
functions[test_compdef]=$functions[compdef]
compdef() { [[ $1 == (_zig|_mise) ]] && return 1; test_compdef "$@"; }
refresh-mise --force >/dev/null 2>&1; state compdef
functions[compdef]=$functions[test_compdef]; refresh-mise --force >/dev/null; state fixed
unfunction compdef; refresh-mise >/dev/null 2>&1; state missing
DOTFILES_MISE_COMPLETIONS=off; prompt; state off
functions[compdef]=$functions[test_compdef]; DOTFILES_MISE_COMPLETIONS=on; prompt; state on
compdef _files zig; refresh-mise --force >/dev/null; state precedence
''', 'startup', str(healthy)])
        self.assertEqual(result.stdout.splitlines(), [
            'start: active 0 ',
            'conflict: degraded 1 the zig completion, because _zig already exists',
            'fixed: active 0 ',
            f'autoload: degraded 1 the zig completion, because {self.mise_root}/installs/zig/1.0/share/zsh/'
            'site-functions/_zig could not be autoloaded'.replace(f'{self.mise_root}/installs/', ''),
            'fixed: active 0 ',
            'compdef: degraded 2 the completion for mise, because compdef failed,'
            'the zig completion, because compdef failed',
            'fixed: active 0 ',
            # R65: a missing compdef is read from the shell, not recorded at a refresh.
            'missing: degraded 0 ',
            'off: active 0 ', 'on: active 0 ', 'precedence: active 0 '], result.stderr)

        # A missing parser or hook boundary matters only while a feature is on,
        # but an unverified executable stays a limitation.
        (self.home / '.local/bin/python3').unlink()
        result = self.run_command([self.zsh, '-dic', state + '''
cd "$1"; prompt; state parser
DOTFILES_MISE_MANPATH=off DOTFILES_MISE_INFOPATH=off DOTFILES_MISE_COMPLETIONS=off; prompt; state off
''', 'startup', str(healthy)])
        self.assertEqual(result.stdout.splitlines(), ['parser: degraded 0 ', 'off: active 0 '])
        self.mise_parser(log=True)
        self.env['TEST_MISE_LAYOUT'] = 'nohooks'
        result = self.run_command([self.zsh, '-dic', state + '''
state hooks
DOTFILES_MISE_MANPATH=off DOTFILES_MISE_INFOPATH=off DOTFILES_MISE_COMPLETIONS=off; refresh-mise >/dev/null; state off
'''])
        self.assertEqual(result.stdout.splitlines(), ['hooks: degraded 0 ', 'off: active 0 '])
        (self.home / '.zshenv.local').write_text(
            '[[ ! -o interactive ]] || eval "$(MISE_ACTIVATE_SHIMS=false mise activate zsh)"\n'
            'DOTFILES_MISE_MANPATH=off DOTFILES_MISE_INFOPATH=off DOTFILES_MISE_COMPLETIONS=off\n')
        self.env['DOTFILES_MISE_BIN'] = str(self.mise_copy(self.work / 'other/mise'))
        self.env['TEST_MISE_LAYOUT'] = 'modern'
        result = self.run_command([self.zsh, '-dic', state + 'prompt; state unverified'])
        self.assertEqual(result.stdout.splitlines(), ['unverified: degraded 0 '])
        del self.env['DOTFILES_MISE_BIN']
        (self.home / '.zshenv.local').unlink()

        # DR09: the initial pending discovery shows only for an otherwise
        # healthy integration. One classifier decides, and show-mise-status starts
        # no process and changes nothing.
        self.env['TEST_MISE_LAYOUT'] = 'legacy'
        self.mise_log.unlink()
        result = self.run_command([self.zsh, '-dic', state + '''
snapshot() { typeset -p _dotfiles_mise _dotfiles_mise_notes _dotfiles_mise_installs; print -r -- $MANPATH $INFOPATH; }
check() {
    local before=$(snapshot) calls=$(wc -l < "$TEST_MISE_LOG")
    print -r -- "$1: $(show-mise-status | sed -n 's/^mise integration: //p;s/^last discovery: //p' | tr '\\n' ' ')"
    [[ $before == "$(snapshot)" && $calls == "$(wc -l < "$TEST_MISE_LOG")" ]] || print -r -- "$1 changed"
}
check healthy
_dotfiles_mise[limits]=1; check limited; _dotfiles_mise[limits]=0
_dotfiles_mise[self_failed]=1; check completion; _dotfiles_mise[self_failed]=0
exe=$_dotfiles_mise[exe]; _dotfiles_mise[exe]='' _dotfiles_mise[note]=unverified; check identity; _dotfiles_mise[exe]=$exe
saved_precmd=("${precmd_functions[@]}"); saved_chpwd=("${chpwd_functions[@]}")
precmd_functions=() chpwd_functions=(); check boundary
precmd_functions=("${saved_precmd[@]}") chpwd_functions=("${saved_chpwd[@]}")
_dotfiles_mise[activation]=failed; check failed; _dotfiles_mise[activation]=dotfiles
_dotfiles_mise[activation]=inactive; check inactive; _dotfiles_mise[activation]=dotfiles
check restored
prompt; check discovered
'''])
        self.assertEqual(result.stdout.splitlines(), [
            'healthy: active (initial discovery pending) pending ', 'limited: degraded pending ',
            'completion: degraded pending ', 'identity: degraded pending ', 'boundary: degraded pending ',
            'failed: failed pending ', 'inactive: inactive pending ',
            'restored: active (initial discovery pending) pending ', 'discovered: active empty '], result.stderr)
        self.assertEqual(self.mise_calls('ls'), ['mise <--dry-run> <ls> <--current> <--installed> <--json>'])
        # show-mise-status runs only builtins, also without PATH.
        result = self.run_command([self.zsh, '-dic', '''
expected=$(show-mise-status); path=(); hash -r
[[ $(show-mise-status) == "$expected" ]] && print -r -- same
'''])
        self.assertEqual(result.stdout, 'same\n')

    def test_mise_completion_status_follows_the_current_mapping(self):
        self.mise_fixture()
        status = PROMPT + r'''
show() { print -r -- "$1: $(show-mise-status | sed -n 's/^mise integration: //p;s/^mise completion: //p' | tr '\n' '|')${_comps[mise]-none} $(calls completion)"; }
'''
        # R63: your _mise without a mapping for mise is kept and blocks the
        # completion for mise; with a mapping of yours it is no limitation.
        (self.home / '.zshenv.local').write_text('_mise() { REPLY=user-function; }\n')
        result = self.run_command([self.zsh, '-dic', status + '''
body=$functions[_mise]
check() { show "$1"; [[ $functions[_mise] == "$body" ]] || print -r -- "$1 changed"; }
check alone
compdef _mise mise; refresh-mise >/dev/null; print -r -- "refresh $?"; check mapped
compdef _files mise; refresh-mise >/dev/null; check other
compdef -d mise; DOTFILES_MISE_COMPLETIONS=off; refresh-mise >/dev/null; check off
DOTFILES_MISE_COMPLETIONS=on; unfunction _mise; refresh-mise >/dev/null; print -r -- "refresh $?"; show resolved
'''])
        self.assertEqual(result.stdout.splitlines(), [
            'alone: degraded|blocked|none 0', 'refresh 0', 'mapped: active|existing (_mise)|_mise 0',
            'other: active|existing (_files)|_files 0', 'off: active|none|none 0', 'refresh 0',
            'resolved: active|dotfiles|_mise 0'], result.stderr)
        (self.home / '.zshenv.local').unlink()

        # R64: after a failed generation, a mapping of yours serves mise, so the
        # failure limits nothing, but the same file is not run again.
        self.env['TEST_MISE_COMPLETION'] = 'fail'
        self.mise_log.unlink()
        result = self.run_command([self.zsh, '-dic', status + '''
_other() { :; }
_mise 2>/dev/null; show failed
compdef _files mise; refresh-mise >/dev/null; print -r -- "refresh $?"; show user
prompt; refresh-mise >/dev/null; show repeated
compdef _other mise; show remapped
compdef -d mise; refresh-mise >/dev/null 2>&1; print -r -- "refresh $?"; show removed
TEST_MISE_COMPLETION=ok; refresh-mise --force >/dev/null; _mise; show forced
# The owned _mise stays, but the mapping that you set is what mise uses.
compdef _other mise; show yours
refresh-mise >/dev/null; show refreshed
'''])
        self.assertEqual(result.stdout.splitlines(), [
            'failed: degraded|failed|none 1', 'refresh 0', 'user: active|existing (_files)|_files 1',
            'repeated: active|existing (_files)|_files 1', 'remapped: active|existing (_other)|_other 1',
            'refresh 1', 'removed: degraded|failed|none 1', 'forced: active|dotfiles|_mise 2',
            'yours: active|existing (_other)|_other 2', 'refreshed: active|existing (_other)|_other 2'], result.stderr)
        del self.env['TEST_MISE_COMPLETION']

    def test_mise_completion_mapping_must_name_a_function(self):
        # R69: a mapping counts only while it names a function that the shell
        # defines or autoloads. Such a mapping is left alone either way.
        self.mise_fixture()
        user = self.work / 'user completions'
        user.mkdir()
        (user / '_userauto').write_text('REPLY=user-auto\n')
        (self.home / '.zshenv.local').write_text(f'fpath=({shlex.quote(str(user))} $fpath)\n')
        script = PROMPT + r'''
autoload -Uz _userauto
snapshot() { typeset -p _comps _dotfiles_mise _dotfiles_mise_notes; print -r -- ${(k)functions} $functions[_userauto]; }
show() {
    local before=$(snapshot) calls=$(wc -l < "$TEST_MISE_LOG")
    print -r -- "$1: $(show-mise-status | sed -n 's/^mise integration: //p;s/^mise completion: //p' | tr '\n' '|')${_comps[mise]-none}"
    [[ $before == "$(snapshot)" && $calls == "$(wc -l < "$TEST_MISE_LOG")" ]] || print -r -- "$1 changed"
}
_userm() { REPLY=user; }; _gone() { REPLY=gone; }
compdef _userm mise; refresh-mise >/dev/null; show defined
compdef _userauto mise; refresh-mise >/dev/null; show autoloaded
[[ $functions[_userauto] == *'autoload -XU'* ]] && print -r -- 'still not loaded'
compdef _missing_for_review_xyz mise; refresh-mise >/dev/null 2>&1; print -r -- "refresh $?"; show missing
show-mise-status | grep -F '_missing_for_review_xyz, which is not defined'
compdef _gone mise; unfunction _gone; show removed
_missing_for_review_xyz() { REPLY=fixed; }; compdef _missing_for_review_xyz mise; refresh-mise >/dev/null; show fixed
compdef _gone mise; DOTFILES_MISE_COMPLETIONS=off; refresh-mise >/dev/null; show off
expected=$(show-mise-status); path=(); hash -r; [[ $(show-mise-status) == "$expected" ]] && print -r -- 'no commands'
'''
        result = self.run_command([self.zsh, '-dic', script])
        self.assertEqual(result.stdout.splitlines(), [
            'defined: active|existing (_userm)|_userm', 'autoloaded: active|existing (_userauto)|_userauto',
            'still not loaded', 'refresh 1', 'missing: degraded|invalid (_missing_for_review_xyz)|_missing_for_review_xyz',
            '  mise is mapped to _missing_for_review_xyz, which is not defined, so mise has no completion',
            'removed: degraded|invalid (_gone)|_gone', 'fixed: active|existing (_missing_for_review_xyz)|_missing_for_review_xyz',
            'off: active|invalid (_gone)|_gone', 'no commands'], result.stderr)

        # After a failed generation, an invalid mapping does not hide the
        # failure, while a valid one serves mise.
        self.env['TEST_MISE_COMPLETION'] = 'fail'
        result = self.run_command([self.zsh, '-dic', script.split('_userm() {')[0] + r'''
_mise 2>/dev/null
compdef _missing_for_review_xyz mise; refresh-mise >/dev/null 2>&1; show invalid
_userm() { REPLY=user; }; compdef _userm mise; refresh-mise >/dev/null; show valid
'''])
        self.assertEqual(result.stdout.splitlines(), [
            'invalid: degraded|invalid (_missing_for_review_xyz)|_missing_for_review_xyz',
            'valid: active|existing (_userm)|_userm'], result.stderr)
        del self.env['TEST_MISE_COMPLETION']
        (self.home / '.zshenv.local').unlink()

    def test_mise_owned_completion_is_mapped_again(self):
        # R68: function and mapping are separate facts. When the owned _mise is
        # still valid but nothing maps mise, the next refresh maps it again
        # without generating, and your mappings and functions stay.
        self.mise_fixture()
        status = PROMPT + r'''
show() { print -r -- "$1: $(show-mise-status | sed -n 's/^mise integration: //p;s/^mise completion: //p' | tr '\n' '|')${_comps[mise]-none} ${_comps[custom-mise]-none} $(calls completion)"; }
'''
        for name, before in (('lazy', ''), ('generated', '_mise 2>/dev/null; ')):
            with self.subTest(owned=name):
                self.mise_log.unlink(missing_ok=True)
                result = self.run_command([self.zsh, '-dic', status + before + '''
body=$functions[_mise]
compdef _files mise; refresh-mise >/dev/null; show yours
compdef -d mise; show removed
refresh-mise >/dev/null; print -r -- "refresh $?"; show restored
[[ $functions[_mise] == "$body" ]] && print -r -- 'same function'
compdef -d mise; DOTFILES_MISE_INFOPATH=yes; prompt; show prompt
'''])
                generated = '1' if name == 'generated' else '0'
                self.assertEqual(result.stdout.splitlines(), [
                    f'yours: active|existing (_files)|_files none {generated}',
                    f'removed: degraded|unmapped|none none {generated}', 'refresh 0',
                    f'restored: active|dotfiles|_mise none {generated}', 'same function',
                    f'prompt: active|dotfiles|_mise none {generated}'], result.stderr)

        # A _mise of yours, also one that another command uses, is never mapped
        # for mise, and a failed generation is not retried by a refresh.
        (self.home / '.zshenv.local').write_text('_mise() { REPLY=user-function; }\n')
        self.mise_log.unlink()
        result = self.run_command([self.zsh, '-dic', status + '''
compdef _mise custom-mise; refresh-mise >/dev/null 2>&1; show yours
'''])
        self.assertEqual(result.stdout.splitlines(), ['yours: degraded|blocked|none _mise 0'])
        (self.home / '.zshenv.local').unlink()
        self.env['TEST_MISE_COMPLETION'] = 'fail'
        self.mise_log.unlink()
        result = self.run_command([self.zsh, '-dic', status + '''
compdef _mise custom-mise; _mise 2>/dev/null
compdef -d mise; refresh-mise >/dev/null 2>&1; show failed
TEST_MISE_COMPLETION=ok; refresh-mise --force >/dev/null; _mise; show forced
DOTFILES_MISE_COMPLETIONS=off; refresh-mise >/dev/null; show off
DOTFILES_MISE_COMPLETIONS=on; refresh-mise >/dev/null 2>&1; show on
'''])
        self.assertEqual(result.stdout.splitlines(), [
            'failed: degraded|failed|none _mise 1', 'forced: active|dotfiles|_mise _mise 2',
            'off: active|none|none _mise 2', 'on: degraded|blocked|none _mise 2'], result.stderr)
        del self.env['TEST_MISE_COMPLETION']

    def test_mise_pending_discovery_shows_real_limits(self):
        # R65: while the initial discovery waits for the first prompt, limits
        # that the shell already shows count, and nothing runs for the check.
        self.mise_fixture('legacy')
        script = PROMPT + '''
snapshot() { typeset -p _dotfiles_mise _dotfiles_mise_notes _dotfiles_mise_installs; print -r -- $MANPATH $INFOPATH; }
show() {
    local before=$(snapshot) calls=$(wc -l < "$TEST_MISE_LOG")
    print -r -- "$1: $(show-mise-status | sed -n 's/^mise integration: //p;s/^last discovery: //p' | tr '\\n' '|')"
    [[ $before == "$(snapshot)" && $calls == "$(wc -l < "$TEST_MISE_LOG")" ]] || print -r -- "$1 changed"
}
show startup; prompt; show prompt
'''
        for name, setup, settings, expected in (
            ('healthy', '', {}, ['startup: active (initial discovery pending)|pending|', 'prompt: active|empty|']),
            ('no compdef', 'compinit() { return 27; }\n', {},
             ['startup: degraded|pending|', 'prompt: degraded|empty|']),
            ('no compdef, completions off', 'compinit() { return 27; }\n', {'DOTFILES_MISE_COMPLETIONS': 'off'},
             ['startup: active (initial discovery pending)|pending|', 'prompt: active|empty|']),
        ):
            with self.subTest(name=name):
                (self.home / '.zshenv.local').write_text(setup)
                self.env.pop('DOTFILES_MISE_COMPLETIONS', None)
                self.env.update(settings)
                self.mise_log.unlink(missing_ok=True)
                result = self.run_command([self.zsh, '-dic', script])
                self.assertEqual(result.stdout.splitlines(), expected, result.stderr)
                self.assertEqual(len(self.mise_calls('ls')), 1)
                if setup and not settings:
                    self.assertIn('compinit did not define compdef', self.run_command(
                        [self.zsh, '-dic', 'show-mise-status']).stdout)
        self.env.pop('DOTFILES_MISE_COMPLETIONS', None)
        (self.home / '.zshenv.local').unlink()

    def test_mise_completion_directories_without_candidates_are_no_limit(self):
        # R66: a completion directory that lists no file with a completion name
        # offers nothing, so its permissions are no limitation. Directories with
        # candidates keep every check, and one that cannot be listed is a limit.
        self.mise_fixture()

        def install(name, mode=None, files=()):
            root = self.mise_install(name, '1.0', completion=False)
            site = root / 'share/zsh/site-functions'
            site.mkdir(parents=True)
            for file, text in files:
                (site / file).write_text(text)
            if mode is not None:
                site.chmod(mode)
            return root

        cases = [
            ('empty', install('empty'), 'active 0 '),
            ('open empty', install('open', 0o777), 'active 0 '),
            ('open other names', install('other', 0o777, [('README', 'text\n'), ('_bad name', 'x\n')]), 'active 0 '),
            ('regular', install('regular', None, [('_regular', '#compdef regular\nREPLY=regular\n')]), 'active 0 '),
            ('open candidate', install('candidate', 0o777, [('_candidate', '#compdef candidate\n')]),
             'degraded 1 insecure completion directory candidate/1.0/share/zsh/site-functions'),
        ]
        unreadable = install('unreadable', None, [('_unreadable', '#compdef unreadable\n')])
        (unreadable / 'share/zsh/site-functions').chmod(0o311)
        self.addCleanup((unreadable / 'share/zsh/site-functions').chmod, 0o755)
        if not os.access(unreadable / 'share/zsh/site-functions', os.R_OK):
            cases.append(('unreadable', unreadable,
                          'degraded 1 unreadable completion directory unreadable/1.0/share/zsh/site-functions'))
        # A tool that runs through a shim gets no package completion, and its
        # directory is not read.
        shims = self.mise_root / 'shims'
        shims.mkdir()
        (shims / 'shimmed').symlink_to(self.mise)
        shimmed = install('shimmed', 0o777, [('_shimmed', '#compdef shimmed\n')])
        projects = []
        for name, root, _ in cases:
            projects.append(self.mise_project(self.work / name, root))
        projects.append(self.mise_project(self.work / 'through shims', extra_path=(shims,),
                                          data={'shimmed': [self.mise_entry(shimmed)]}))
        cases.append(('through shims', shimmed, 'active 0 '))
        script = PROMPT + r'''
state() { print -r -- "$1: $(show-mise-status | sed -n 's/^mise integration: //p') $_dotfiles_mise[limits] ${(j:,:)${(@)_dotfiles_mise_notes//$TEST_MISE_ROOT\/installs\//}}"; }
for name in "$@"; do cd "$name"; prompt; state "${name:t}"; done
DOTFILES_MISE_COMPLETIONS=off
for name in "$@"; do cd "$name"; prompt; state "off ${name:t}"; done
'''
        result = self.run_command([self.zsh, '-dic', script, 'startup', *map(str, projects)])
        self.assertEqual(result.stdout.splitlines(),
                         [f'{name}: {expected}' for name, _, expected in cases] +
                         [f'off {name}: active 0 ' for name, _, _ in cases], result.stderr)

    def test_mise_drops_deleted_resources_without_repeated_queries(self):
        self.mise_fixture()
        zig, fd = self.mise_install('zig', '1.0'), self.mise_install('fd', '1.0', completion=False)
        project = self.mise_project(self.work / 'project', zig, fd)
        other = self.mise_project(self.work / 'other', zig)
        # Your own search path and completion stay throughout.
        (self.home / '.zshenv.local').write_text('MANPATH=/user/man:\n')
        script = PROMPT + r'''
compdef _files user-cmd
show() { print -r -- "$1: ${MANPATH//$TEST_MISE_ROOT\/installs\//} ${INFOPATH//$TEST_MISE_ROOT\/installs\//} ${_comps[zig]-none} $_comps[user-cmd] $(calls ls)"; }
state() { show-mise-status | sed -n '1p;6p;/^last refresh/p'; }
cd "$1"; prompt; show start; state
# Only an Info directory disappears: one query, and none at later prompts.
command rm -r $TEST_MISE_ROOT/installs/zig/1.0/share/info
prompt; prompt; prompt; show partial
# An installation disappears while mise cannot list the tools: the
# remaining verified installation stays, and the failure is queried once.
touch .fixture-fail; command rm -r $TEST_MISE_ROOT/installs/fd/1.0
prompt; show failed; prompt; prompt; prompt; show repeated; state
# A completion file disappears.
command rm $TEST_MISE_ROOT/installs/zig/1.0/share/zsh/site-functions/_zig
prompt; prompt; show completion; state
# A changed environment queries again, and when the query fails there,
# nothing of the earlier environment is kept.
cd "$2"; prompt; show elsewhere; state
cd "$1"; prompt; prompt; show back; state
# Once mise works again, refresh-mise --force recovers.
command rm .fixture-fail; print -r -- '{"zig": [{"version": "1.0", "install_path": "'$TEST_MISE_ROOT/installs/zig/1.0'", "installed": true, "active": true}]}' >| .fixture-json
refresh-mise --force >/dev/null; show forced; state
'''
        result = self.run_command([self.zsh, '-dic', script, 'startup', str(project), str(other)])
        output = result.stdout.replace(f'{self.mise_root}/installs/', '')
        info = f'{self.home}/.local/share/info'
        self.maxDiff = None
        self.assertEqual(output.splitlines(), [
            f'start: /user/man:zig/1.0/share/man:fd/1.0/share/man: {info}:zig/1.0/share/info:fd/1.0/share/info: '
            '_zig _files 2',
            'mise integration: active', 'last discovery: valid', 'last refresh: prompt: valid',
            f'partial: /user/man:zig/1.0/share/man:fd/1.0/share/man: {info}:fd/1.0/share/info: _zig _files 3',
            f'failed: /user/man:zig/1.0/share/man: {info}: _zig _files 4',
            f'repeated: /user/man:zig/1.0/share/man: {info}: _zig _files 4',
            'mise integration: failed', 'last discovery: failed',
            'last refresh: prompt: failed, kept 1 of 2 verified installations',
            f'completion: /user/man:zig/1.0/share/man: {info}: none _files 5',
            'mise integration: failed', 'last discovery: failed',
            'last refresh: prompt: failed, kept 1 of 1 verified installations',
            f'elsewhere: /user/man:zig/1.0/share/man: {info}: none _files 6',
            'mise integration: active', 'last discovery: valid', 'last refresh: prompt: valid',
            f'back: /user/man: {info}: none _files 7',
            'mise integration: failed', 'last discovery: failed', 'last refresh: prompt: failed',
            f'forced: /user/man:zig/1.0/share/man: {info}: none _files 8',
            'mise integration: active', 'last discovery: valid', 'last refresh: refresh-mise --force: valid',
        ])
        self.assertEqual(result.stderr.count('mise could not list the active tools'), 1, result.stderr)

    def test_mise_prompts_start_no_processes_and_deactivation_cleans_up(self):
        self.mise_fixture()
        # Record every parser run as well.
        self.mise_parser(log=True)
        one = self.mise_project(self.work / 'one', self.mise_install('zig', '1.0'))
        two = self.mise_project(self.work / 'two', self.mise_install('zig', '2.0'))
        script = PROMPT + '''
mark() { print -r -- "-- $1" >> "$TEST_MISE_LOG"; }
mark startup
prompt; prompt; prompt
mark unchanged
cd "$1"
mark chpwd
prompt
mark prompt
prompt
mark repeated
cd "$2"; prompt
mark switched
# What mise deactivate removes.
add-zsh-hook -d precmd _mise_hook_precmd; add-zsh-hook -d chpwd _mise_hook_chpwd
unfunction _mise_hook _mise_hook_precmd _mise_hook_chpwd
prompt; prompt
mark deactivated
print -r -- "$MANPATH ${+_comps[zig]} ${+_comps[mise]} ${(j: :)${(@M)precmd_functions:#*mise*}}"
show-mise-status | sed -n 1p
refresh-mise; print -r -- "refresh $?"
'''
        result = self.run_command([self.zsh, '-dic', script, 'startup', str(one), str(two)])
        self.assertEqual(result.stdout.splitlines(), [
            f'{self.home}/.local/share/man: 0 1 ', 'mise integration: inactive', 'refresh 1'])
        self.assertIn('mise is not active in this shell', result.stderr)
        # Each marker names the calls made since the previous one.
        sections = {name: body for body, name in re.findall(r'(.*?)-- (\w+)\n', self.mise_log.read_text(), re.S)}
        hook, discovery = 'mise <hook-env>\n', 'mise <--dry-run> <ls> <--current> <--installed> <--json>\nparser\n'
        self.assertEqual(sections['startup'], f'mise <activate> <zsh>\n{hook}{discovery}')
        self.assertEqual(sections['unchanged'], hook * 3)
        self.assertEqual(sections['chpwd'], hook + discovery)
        self.assertEqual(sections['prompt'], hook)
        self.assertEqual(sections['repeated'], hook)
        self.assertEqual(sections['switched'], hook + discovery + hook)
        self.assertEqual(sections['deactivated'], '')

    def test_mise_management_commands(self):
        self.mise_fixture()
        root = self.mise_install('zig', '1.0')
        project = self.mise_project(self.work / 'project', root)
        script = PROMPT + '''
cd "$1"; prompt
refresh-mise extra; print -r -- "usage $?"
refresh-mise --bad; print -r -- "usage $?"
show-mise-status extra; print -r -- "usage $?"
state() { typeset -x; print -r -- $fpath $precmd_functions $chpwd_functions; typeset -p _comps _dotfiles_mise _dotfiles_mise_comps; }
before=$(state) calls=$(wc -l < "$TEST_MISE_LOG")
show-mise-status > "$HOME/status"
[[ $before == "$(state)" && $calls == "$(wc -l < "$TEST_MISE_LOG")" ]] && print -r -- read-only
_zig; print -r -- "$REPLY ${functions[_zig]//[[:space:]]}"
refresh-mise; print -r -- "refresh $? ${functions[_zig]//[[:space:]]}"
refresh-mise --force; print -r -- "force $? ${functions[_zig]//[[:space:]]}"
'''
        result = self.run_command([self.zsh, '-dic', script, 'startup', str(project)])
        summary = ('refresh-mise: active (active installations: 1, manual directories added: 1, '
                   'Info directories added: 1, package completions added: 1)')
        # --force registers the owned completion again, so its file loads anew.
        self.assertEqual(result.stdout.splitlines(), [
            'usage 2', 'usage 2', 'usage 2', 'read-only', 'zig-1.0 REPLY=zig-1.0',
            summary, 'refresh 0 REPLY=zig-1.0', summary, 'force 0 builtinautoload-XU'])
        self.assertEqual(result.stderr.count('Usage:'), 3)
        status = (self.home / 'status').read_text().replace(str(root), 'ROOT').replace(str(self.home), 'HOME')
        self.assertEqual(status.splitlines(), [
            'mise integration: active', f'executable: {self.mise} (from PATH)',
            'activation: dotfiles, initial environment: verified, MISE_ACTIVATE_SHIMS=false',
            'update boundary: verified', 'JSON parser: HOME/.local/bin/python3', 'last discovery: valid',
            'active installations: 1', '  zig 1.0: ROOT (PATH rank 1)',
            'MANPATH entries added: 1', '  ROOT/share/man', 'INFOPATH entries added: 1', '  ROOT/share/info',
            'mise completion: dotfiles', 'package completions added: 1',
            '  zig: _zig from ROOT/share/zsh/site-functions/_zig',
            'settings:', '  DOTFILES_MISE_BIN unset', '  DOTFILES_MISE_MANPATH unset (on)',
            '  DOTFILES_MISE_INFOPATH unset (on)', '  DOTFILES_MISE_COMPLETIONS unset (on)',
            'last refresh: prompt: valid', 'limitations and events: none'])

        # Existing commands, aliases and functions with these names stay unchanged.
        (self.home / '.zshenv.local').write_text(
            "refresh-mise() { print -r -- user-refresh; }\nalias show-mise-status='print -r -- user-status'\n")
        result = self.run_command([self.zsh, '-dic', 'refresh-mise; show-mise-status; print -rl -- $_dotfiles_mise_events'])
        self.assertEqual(result.stdout.splitlines(), [
            'user-refresh', 'user-status', 'refresh-mise already exists and was left unchanged',
            'show-mise-status already exists and was left unchanged'])

        local_env = self.home / '.zshenv.local'
        local_env.write_text("function mise-status() { print -r -- user-status; }\n")
        result = self.run_command([self.zsh, '-dic', 'mise-status; show-mise-status'])
        self.assertEqual(result.stdout.splitlines()[:2], ['user-status', 'mise integration: active'])

        for definition in ('function show-mise-status() { print -r -- user-function; }', ''):
            local_env.write_text(definition)
            if not definition:
                self.mock_command('show-mise-status', 'echo user-command')
            result = self.run_command([self.zsh, '-dic', 'show-mise-status; print -rl -- $_dotfiles_mise_events'])
            self.assertEqual(result.stdout.splitlines()[0], 'user-function' if definition else 'user-command')
            self.assertIn('show-mise-status already exists and was left unchanged', result.stdout.splitlines())

    def test_mise_cli_and_python_follow_the_initial_tools(self):
        self.mise_fixture()
        for command in ('ls', 'cat'):
            self.add_command(command)
        tools = self.mise_install('cli', '1.0', 'eza', 'bat', 'fzf', 'python3', completion=False, man=False, info=False)
        (tools / 'bin/fzf').write_text('''#!/bin/sh
[ "$*" = --zsh ] || exit 1
printf '%s\\n' 'fzf_fixture() { :; }'
for key in completion file-widget cd-widget history-widget; do printf 'zle -N fzf-%s fzf_fixture\\n' "$key"; done
''')
        late = self.mise_install('late', '1.0', 'atuin', completion=False, man=False, info=False)
        (late / 'bin/atuin').write_text("#!/bin/sh\nprintf '%s\\n' 'fixture_search() { :; }' 'zle -N atuin-search fixture_search'\n")
        self.mise_project(self.work, tools)
        later = self.mise_project(self.work / 'later', late)
        (later / 'note').write_text('plain text\n')
        wrapper = self.home / '.local/bin/virtualenvwrapper.sh'
        wrapper.write_text('print -r -- "$VIRTUALENVWRAPPER_PYTHON" >>| "$HOME/wrapper-trace"\n')
        script = PROMPT + '''
# Before any prompt, the integrations see the tools that mise selected.
print -r -- "$VIRTUALENV_PYTHON ${aliases[ell]} ${aliases[bcat]} ${widgets[fzf-history-widget]}"
keys=$(bindkey -L; bindkey -M viins -L) zle=$(zle -l)
# Another project drops eza, bat, fzf and python3 and adds atuin.
cd "$1"; prompt; prompt
print -r -- "${+commands[eza]} ${+commands[bat]} ${+widgets[atuin-search]} $VIRTUALENV_PYTHON"
ls -d . && cat note
[[ $keys == "$(bindkey -L; bindkey -M viins -L)" && $zle == "$(zle -l)" ]] && print -r -- 'keys and widgets unchanged'
'''
        result = self.run_command([self.zsh, '-dic', script, 'startup', str(later)])
        python = f'{tools}/bin/python3'
        self.assertEqual(result.stdout.splitlines(), [
            f'{python} eza -lh --group-directories-first bat --paging=never user:fzf_fixture',
            f'0 0 0 {python}', './', 'plain text', 'keys and widgets unchanged'])
        self.assertEqual((self.home / 'wrapper-trace').read_text(), f'{python}\n')
        trace = (self.home / 'startup-trace').read_text().split()
        self.assertEqual(trace[-2:], ['autosuggestions', 'highlighting'])

    def test_mise_fzf_from_the_initial_tools_gets_ctrl_x_d(self):
        self.mise_fixture()
        fzf = '''#!/bin/sh
[ "$*" = --zsh ] || exit 1
printf '%s\\n' 'fzf_fixture() { :; }'
for key in completion file-widget cd-widget history-widget; do printf 'zle -N fzf-%s fzf_fixture\\n' "$key"; done
'''
        tools = self.mise_install('fzf', '1.0', man=False, info=False, completion=False)
        (tools / 'bin/fzf').write_text(fzf)
        script = 'for keymap in emacs viins vicmd; do bindkey -M $keymap "^Xd"; done; bindkey -M emacs "^Xdx"'
        # fzf from the initial mise tools, which appears after compinit, gets
        # the same keys as fzf already on PATH: with free keys, an existing
        # binding of the key, and a longer sequence.
        vi = ['"^Xd" fzf-cd-widget'] * 2
        for setup, expected in (
            ('', ['"^Xd" fzf-cd-widget', *vi, '"^Xdx" undefined-key']),
            ("bindkey -M emacs '^Xd' backward-char\n", ['"^Xd" backward-char', *vi, '"^Xdx" undefined-key']),
            ("bindkey -M emacs '^Xdx' forward-char\n", ['"^Xd" undefined-key', *vi, '"^Xdx" forward-char']),
        ):
            for source in ('path', 'mise'):
                with self.subTest(setup=setup, source=source):
                    (self.home / '.zshenv.local').write_text(setup)
                    if source == 'mise':
                        self.mise_project(self.work, tools)
                        (self.bin / 'fzf').unlink(missing_ok=True)
                    else:
                        self.mise_project(self.work)
                        self.mock_command('fzf', fzf.split('\n', 1)[1])
                    result = self.run_command([self.zsh, '-dic', script])
                    self.assertEqual(result.stdout.splitlines(), expected)

    def test_mise_shims_provide_documentation_paths(self):
        self.mise_fixture()
        # Like mise's, each shim is a link to the mise executable, which runs
        # the version that is active in the current directory.
        shims = self.mise_root / 'shims'
        shims.mkdir(parents=True)
        for command in ('zig', 'fd'):
            (shims / command).symlink_to(self.mise)
        old, new, fd = self.mise_install('zig', '1.0'), self.mise_install('zig', '2.0'), self.mise_install('fd', '1.0')
        entry = self.mise_entry
        # Only the shims are on PATH, and mise lists an inactive version too.
        one = self.mise_project(self.work / 'one', extra_path=(shims,), data={
            'zig': [entry(old), entry(new, active=False)]})
        two = self.mise_project(self.work / 'two', extra_path=(shims,), data={'zig': [entry(new)]})
        # zig 1.0 is on PATH and fd runs through its shim, as when mise adds the
        # shims during activation.
        both = self.mise_project(self.work / 'both', extra_path=(old / 'bin', shims), data={
            'zig': [entry(old)], 'fd': [entry(fd)]})
        # mise lists zig 2.0, but the shell still runs zig 1.0, before the shims.
        stale = self.mise_project(self.work / 'stale', extra_path=(old / 'bin', shims), data={'zig': [entry(new)]})
        script = PROMPT + '''
show() { print -r -- "$1: $MANPATH $INFOPATH ${_comps[zig]-none} ${_comps[fd]-none} $(calls ls)"; }
installs() { show-mise-status | sed -n '/^  [a-z]* [0-9.]*: /p'; }
cd "$1"; prompt; show one; installs
prompt; prompt; show unchanged
cd "$2"; prompt; show two; installs
cd "$3"; prompt; show both; installs
cd "$4"; prompt; show stale; installs
show-mise-status | sed -n '1p;/^  mise lists/p'
# A refresh after a configuration change in the same directory.
cd "$1"; prompt
print -r -- '{"zig": [{"version": "2.0", "install_path": "'$TEST_MISE_ROOT/installs/zig/2.0'", "installed": true, "active": true}]}' >| .fixture-json
prompt; show same; refresh-mise >/dev/null; show refreshed
'''
        result = self.run_command([self.zsh, '-dic', script, 'startup', *map(str, (one, two, both, stale))])
        output = result.stdout.replace(f'{self.mise_root}/installs/', '')
        man, info = f'{self.home}/.local/share/man', f'{self.home}/.local/share/info'
        self.maxDiff = None
        self.assertEqual(output.splitlines(), [
            f'one: {man}:zig/1.0/share/man: {info}:zig/1.0/share/info: none none 2',
            '  zig 1.0: zig/1.0 (mise shims, PATH rank 1)',
            f'unchanged: {man}:zig/1.0/share/man: {info}:zig/1.0/share/info: none none 2',
            f'two: {man}:zig/2.0/share/man: {info}:zig/2.0/share/info: none none 3',
            '  zig 2.0: zig/2.0 (mise shims, PATH rank 1)',
            # Only the installation on PATH gets its package completion.
            f'both: {man}:zig/1.0/share/man:fd/1.0/share/man: {info}:zig/1.0/share/info:fd/1.0/share/info: '
            '_zig none 4',
            '  zig 1.0: zig/1.0 (PATH rank 1)', '  fd 1.0: fd/1.0 (mise shims, PATH rank 2)',
            f'stale: {man}: {info}: none none 5',
            '  zig 2.0: zig/2.0 (not run by the shell)',
            'mise integration: degraded',
            '  mise lists zig 2.0 as active, but the shell does not run it from PATH or through mise shims, '
            'so its resources are not used',
            f'same: {man}:zig/1.0/share/man: {info}:zig/1.0/share/info: none none 6',
            f'refreshed: {man}:zig/2.0/share/man: {info}:zig/2.0/share/info: none none 7',
        ])

        # With mise's shims directory on PATH, the directory counts also where
        # no tool is active, so the shell can start there or pass through such
        # a directory, and next to installations that run from PATH: a
        # directory change queries once, also within the same tools, and finds
        # a tool that starts to run through the shims there. Without the shims
        # on PATH, a directory change within the same tools queries nothing.
        # Your own entries stay.
        self.env['MISE_DATA_DIR'] = str(self.mise_root)
        (self.home / '.zshenv.local').write_text('MANPATH=/user/man:\n')
        empty = self.mise_project(self.work / 'empty', extra_path=(shims,), data={})
        one = self.mise_project(self.work / 'one', extra_path=(shims,), data={'zig': [entry(old)]})
        active = self.mise_project(self.work / 'active', extra_path=(old / 'bin', shims), data={'zig': [entry(old)]})
        self.mise_project(active / 'sub', extra_path=(old / 'bin', shims), data={'zig': [entry(old)]})
        # The same PATH, but fd now runs through its shim.
        self.mise_project(active / 'fd', extra_path=(old / 'bin', shims), data={'zig': [entry(old)], 'fd': [entry(fd)]})
        direct = self.mise_project(self.work / 'direct', extra_path=(old / 'bin',), data={'zig': [entry(old)]})
        self.mise_project(direct / 'sub', extra_path=(old / 'bin',), data={'zig': [entry(old)]})
        self.mise_log.unlink()
        result = self.run_command([self.zsh, '-dic', PROMPT + '''
show() { print -r -- "$1: $MANPATH $INFOPATH $(calls ls)"; }
cd "$1"; prompt; show empty
prompt; prompt; show unchanged
cd "$2"; prompt; show one
cd "$1"; prompt; show left
cd "$3"; prompt; show two
cd "$4"; prompt; show active
cd sub; prompt; prompt; show sub
cd ../fd; prompt; show fd
cd ..; prompt; prompt; show without
cd "$5"; prompt; show direct
cd sub; prompt; prompt; show direct-sub
cd "$1"; prompt; show back
''', 'startup', *map(str, (empty, one, two, active, direct))])
        zig1 = f'/user/man:zig/1.0/share/man: {info}:zig/1.0/share/info:'
        self.assertEqual(result.stdout.replace(f'{self.mise_root}/installs/', '').splitlines(), [
            f'empty: /user/man: {info}: 2', f'unchanged: /user/man: {info}: 2',
            f'one: {zig1} 3',
            f'left: /user/man: {info}: 4',
            f'two: /user/man:zig/2.0/share/man: {info}:zig/2.0/share/info: 5',
            f'active: {zig1} 6',
            f'sub: {zig1} 7',
            f'fd: /user/man:zig/1.0/share/man:fd/1.0/share/man: {info}:zig/1.0/share/info:fd/1.0/share/info: 8',
            f'without: {zig1} 9',
            f'direct: {zig1} 10',
            f'direct-sub: {zig1} 10',
            f'back: /user/man: {info}: 11',
        ])
        (self.home / '.zshenv.local').unlink()

    def mise_due_fixture(self, *, clean=False):
        real = self.require_command('mise')
        self.isolate_startup()
        self.mise_parser()
        mise = self.bin / 'mise'
        shutil.copy2(real, mise)
        config, data, state, cache = (self.root / name for name in ('mise-config', 'mise-data',
                                                                   'mise-state', 'mise-cache'))
        system = self.root / 'mise-system'
        config.mkdir()
        system.mkdir()
        global_config = config / 'config.toml'
        global_config.write_text('[tools]\nzig = "0.1.0"\n')
        system_config = system / 'config.toml'
        system_config.write_text('')
        paths = dict(MISE_CONFIG_DIR=config, MISE_DATA_DIR=data, MISE_STATE_DIR=state,
                     MISE_CACHE_DIR=cache, MISE_SYSTEM_CONFIG_DIR=system,
                     MISE_SYSTEM_DATA_DIR=system, MISE_SYSTEM_PLUGINS_DIRS=system / 'plugins',
                     MISE_SHARED_INSTALL_DIRS=system / 'shared', MISE_TMP_DIR=self.tmp / 'mise',
                     XDG_CONFIG_HOME=self.xdg / 'config', MISE_GLOBAL_CONFIG_FILE=global_config,
                     MISE_SYSTEM_CONFIG_FILE=system_config)
        self.env.update({name: str(path) for name, path in paths.items()})
        redirect = self.work / 'redirect'
        redirect.mkdir()
        (redirect / 'mise.toml').write_text('[tools]\nzig = "0.2.0"\n')
        self.env['TEST_MISE_REDIRECT'] = str(redirect)
        self.env.update(MISE_AUTO_INSTALL='false', MISE_OFFLINE='true', MISE_YES='false',
                        MISE_SELF_UPDATE_AUTO='false', MISE_SYSTEM_DEPS='warn',
                        MISE_SYSTEM_PACKAGES_SUDO='false')
        active = data / 'installs/zig/0.1.0'
        overdue = (data / 'installs/zig/0.2.0', system / 'installs/zig/0.3.0')
        for install in (active, *overdue):
            tool = install / 'bin/zig'
            tool.parent.mkdir(parents=True)
            tool.write_text('#!/bin/sh\nexit 0\n')
            tool.chmod(0o755)
            self.assertTrue(tool.resolve().is_relative_to(self.root), tool)

        # Verify the isolated executable and resolved paths before seeding a
        # receipt. The probe itself is offline with no receipt to process.
        version = self.run_command([str(mise), '--version']).stdout.split()[0]
        match = re.fullmatch(r'(\d+)\.(\d+)\.(\d+)', version)
        self.assertIsNotNone(match, version)
        if tuple(map(int, match.groups())) < (2026, 12, 7):
            self.skipTest(f'Protected query tests require mise 2026.12.7 or later ({version})')
        if clean and tuple(map(int, match.groups())) < (2026, 12, 14):
            self.skipTest(f'The native cleanup fixture requires mise 2026.12.14 or later ({version})')
        doctor = self.run_command([str(mise), '--dry-run', 'doctor', '--json'])
        report = json.loads(doctor.stdout)
        self.assertEqual(set(report['config_files']), {str(global_config), str(system_config)})
        self.assertEqual({key: report['dirs'][key] for key in ('config', 'data', 'state', 'cache', 'shims', 'system_shims')},
                         dict(config=str(config), data=str(data), state=str(state), cache=str(cache),
                              shims=str(data / 'shims'), system_shims=str(system / 'shims')))
        for path in (*paths.values(), *map(Path, report['dirs'].values()), self.home, self.tmp, mise):
            self.assertTrue(path.resolve().is_relative_to(self.root), path)
        self.assertEqual(report['paths'], [str(active / 'bin'), str(self.bin)])
        self.assertFalse(mise.is_symlink())
        state.mkdir(exist_ok=True)
        receipt = state / 'tool-purgatory.json'
        reservation = json.dumps({'schema_version': 1, 'entries': {
            hashlib.sha256(os.fsencode(install)).hexdigest():
                dict(install_path=str(install), display=f'zig@{install.name}', remove_after=0)
            for install in overdue
        }})
        return mise, data, system, active, overdue, receipt, reservation, global_config, version

    def query_fixture(self):
        mise, data, system, active, overdue, receipt, reservation, config, _ = self.mise_due_fixture()
        for name in ('share/man', 'share/info', 'share/zsh/site-functions'):
            (active / name).mkdir(parents=True)
        (active / 'share/zsh/site-functions/_zig').write_text('#compdef zig\n_arguments --fixture\n')
        (config.parent / 'mise.lock').write_text('# fixture\n')
        # Only a tracked-config scan sees this file outside the project.
        ignored = self.root / 'prune-sentinel/mise.toml'
        ignored.parent.mkdir()
        ignored.touch()
        tracked = receipt.parent / 'tracked-configs'
        self.assertEqual(tracked.resolve(strict=True), tracked)
        link = tracked / 'prune-sentinel'
        link.symlink_to(ignored)
        self.assertEqual(link.resolve(strict=True), ignored)
        # Global hooks are trusted and run from this fixture's home.
        config.write_text(config.read_text() + '''[hooks]
preuninstall = 'pwd >> "$HOME/preuninstall"'
postuninstall = 'pwd >> "$HOME/postuninstall"'
''')
        log = self.root / 'native.log'
        self.env.update(MISE_LOG_FILE=str(log), MISE_LOG_LEVEL='debug',
                        MISE_IGNORED_CONFIG_PATHS=str(ignored))
        for hook in ('preuninstall', 'postuninstall'):
            self.assertFalse(os.path.lexists(self.home / hook))
        return mise, data, system, active, overdue, receipt, reservation, config, log

    def check_pruning(self, trace, *, expected):
        signal = 'skipping ignored tracked config: ' + self.env['MISE_IGNORED_CONFIG_PATHS']
        self.assertEqual(signal in trace, expected, signal)
        for hook in ('preuninstall', 'postuninstall'):
            marker = self.home / hook
            self.assertEqual(marker.resolve(), marker)
            self.assertEqual(marker.exists(), expected, hook)
            if expected:
                self.assertEqual(set(marker.read_text().splitlines()), {str(self.home)})

    def test_mise_native_startup_and_protected_queries(self):
        mise, data, system, active, overdue, receipt, reservation, config, log = self.query_fixture()
        queries = (['ls', '--current', '--installed', '--json'], ['completion', 'zsh'])

        def protected(args):
            return self.run_command([str(mise), '--dry-run', *args]).stdout

        def snapshot():
            return ([snapshot_tree(path) for path in (config.parent, data / 'installs', system)],
                    hashlib.sha256(mise.read_bytes()).digest(), receipt.read_bytes())

        listing, script = map(protected, queries)
        self.assertEqual(json.loads(listing)['zig'][0]['install_path'], str(active))
        self.assertEqual(script.splitlines()[0], '#compdef mise')
        receipt.write_text(reservation)
        before = snapshot()
        for args, output in zip(queries, (listing, script)):
            self.assertEqual(protected(args), output)
            self.assertEqual(snapshot(), before)
        self.check_pruning(log.read_text(), expected=False)
        log.write_text('')
        self.env.update(TEST_QUERY_CONFIG=config.read_text().rstrip(), TEST_RECEIPT=str(receipt), TEST_RESERVED=reservation,
                        TEST_DUE_USER=str(overdue[0]), TEST_DUE_SYSTEM=str(overdue[1]))
        # T23. The receipt already exists at activation. Capture each
        # boundary without calling mise to inspect its own state.
        result = self.run_command([self.zsh, '-dixc', PROMPT + r'''
check() {
    [[ -x $TEST_DUE_USER/bin/zig && -x $TEST_DUE_SYSTEM/bin/zig &&
       $(<"$TEST_RECEIPT") == "$TEST_RESERVED" && -x $MISE_DATA_DIR/installs/zig/0.1.0/bin/zig &&
       $(<"$MISE_CONFIG_DIR/mise.lock") == '# fixture' &&
       $(<"$MISE_GLOBAL_CONFIG_FILE") == "$TEST_QUERY_CONFIG" &&
       ! -e $HOME/preuninstall && ! -e $HOME/postuninstall ]] || exit 70
    [[ $_dotfiles_mise[discovery] == valid && $MANPATH == *zig/0.1.0/share/man* &&
       $INFOPATH == *zig/0.1.0/share/info* && $_comps[zig] == _zig ]] || exit 71
    print -r -- "$1" >> "$MISE_LOG_FILE"
}
check initialized
prompt; check first
prompt; prompt; prompt; check unchanged
refresh-mise >/dev/null || exit 72
refresh-mise --force >/dev/null || exit 73
check refreshed
export MISE_ENV=fixture
prompt; check changed
unset MISE_ENV
builtin cd "$HOME" || exit 74
prompt; check moved
BUFFER='mise completion z' CURSOR=17
_mise >/dev/null 2>&1
[[ $_comps[mise] == _mise && $_dotfiles_mise[self_failed] == 0 ]] || exit 75
_mise >/dev/null 2>&1
check completed
'''], code=None)
        self.assertEqual(result.returncode, 0, result.stderr[-1500:])
        self.assertEqual(snapshot(), before)
        trace = log.read_text()
        self.check_pruning(trace, expected=False)
        self.assertNotRegex(trace, r'(?i)pruning tool|uninstalling|self-update|auto.installing|scanning tracked config')
        boundaries = 'initialized|first|unchanged|refreshed|changed|moved|completed'
        phases = re.split(rf'(?m)^(?:{boundaries})$', trace)
        self.assertEqual(len(phases), 8)
        for phase, expected in zip(phases, (1, 0, 0, 2, 1, 1, 0)):
            self.assertEqual(phase.count('--dry-run ls --current --installed --json'), expected, phase[:1200])
        # Native hooks may return before mise initializes debug logging.
        shell = re.split(rf'> check (?:{boundaries})\n', result.stderr)
        self.assertEqual(len(shell), 8)
        self.assertEqual([part.count(f'> {mise} hook-env ') for part in shell[:3]], [1, 0, 3])
        self.assertNotIn('__dotfiles_mise_run ', shell[1] + shell[2])
        self.assertEqual(trace.count('--dry-run completion zsh'), 1)
        self.assertNotIn('mise ls --current', trace)
        self.assertNotIn('mise completion zsh', trace)
        self.assertNotIn('could not list', result.stderr)

    def check_bare_query(self, *args):
        # Both arms start with a fresh home, identical doctor history,
        # resources, logging, cwd and I/O. Neither arm warms the other.
        for protected in (False, True):
            case = type(self)() if protected else self
            try:
                if case is not self:
                    case.setUp()
                mise, data, system, active, overdue, receipt, reservation, config, log = case.query_fixture()
                control = case.run_command([str(mise), '--dry-run', *args])
                case.check_pruning(log.read_text(), expected=False)
                log.write_text('')
                receipt.write_text(reservation)
                configs = snapshot_tree(config.parent), (system / 'config.toml').read_bytes()
                installs = [snapshot_tree(root / 'installs') for root in (data, system)]
                self.assertTrue(all((path / 'bin/zig').is_file() for path in overdue))
                flags = ['--dry-run'] if protected else []
                result = case.run_command([str(mise), *flags, *args])
                trace = log.read_text()
                self.assertIn(' '.join([*flags, *args]), trace)
                case.check_pruning(trace, expected=not protected)
                self.assertTrue(active.is_dir())
                self.assertEqual((snapshot_tree(config.parent), (system / 'config.toml').read_bytes()), configs)
                if args[0] == 'ls':
                    self.assertEqual(json.loads(result.stdout)['zig'][0]['install_path'], str(active))
                else:
                    self.assertEqual(result.stdout.splitlines()[0], '#compdef mise')
                if protected:
                    self.assertEqual(result.stdout, control.stdout)
                    self.assertEqual(receipt.read_bytes(), reservation.encode())
                    self.assertEqual([snapshot_tree(root / 'installs') for root in (data, system)], installs)
                else:
                    self.assertFalse(any(path.exists() for path in overdue), result.stderr)
                    self.assertFalse(receipt.exists())
            finally:
                if case is not self:
                    self.assertTrue(case.doCleanups())

    def test_mise_native_bare_listing_consumes_receipt(self):
        self.check_bare_query('ls', '--current', '--installed', '--json')

    def test_mise_native_bare_completion_consumes_receipt(self):
        self.check_bare_query('completion', 'zsh')

    def test_bun_tab_in_private_terminal(self):
        """Issue #81 / T10, T20. Exercise the actual ZLE mapping twice."""
        self.isolate_startup()
        self.add_command('uniq')
        (self.home / '.zshenv.local').write_text('path=("$HOME/.bun/bin" $path)\n')
        bun = self.home / '.bun/bin/bun'
        bun.parent.mkdir(parents=True)
        bun.write_text(r'''#!/bin/sh
echo "$*" >> "$HOME/bun-trace"
if [ "$*" = "completions zsh" ]; then
    printf '%s\n' '#compdef bun' '_bun() { bun getcompletes; compadd fixture; }' 'compdef _bun bun'
fi
''')
        bun.chmod(0o755)
        tmux = self.tmux_server('bun-tab')
        self.run_command(tmux + ['new-session', '-d', '-s', 'tab', '-x', '160', '-y', '40', self.zsh, '-di'])
        self.run_command(tmux + ['send-keys', '-t', 'tab', 'print BUN_"READY"', 'Enter'])
        self.tmux_wait(tmux, 'tab', '\nBUN_READY')
        trace = self.home / 'bun-trace'
        self.assertFalse(trace.exists())
        self.tmux_complete(tmux, 'tab', 'bun fix', 'bun fixture')
        self.tmux_complete(tmux, 'tab', 'bun run fix', 'bun run fixture')
        self.assertEqual(trace.read_text().splitlines(), ['completions zsh', 'getcompletes', 'getcompletes'])

    def test_mise_native_tab_boundary(self):
        _, _, _, active, overdue, receipt, reservation, _, _ = self.mise_due_fixture()
        self.add_command('uniq')
        log = self.root / 'tab.log'
        self.env.update(MISE_LOG_FILE=str(log), MISE_LOG_LEVEL='debug')
        tmux = self.tmux_server('mise-tab')
        receipt.write_text(reservation)
        self.run_command(tmux + ['new-session', '-d', '-s', 'tab', '-x', '160', '-y', '40', self.zsh, '-di'])
        self.tmux_complete(tmux, 'tab', 'mise completion z', 'mise completion zsh')
        self.assertEqual(receipt.read_text(), reservation)
        self.assertTrue(all(path.is_dir() for path in overdue))
        self.run_command(tmux + ['send-keys', '-t', 'tab', 'C-u',
                                 'print -r -- "$functions[_mise]" >| "$HOME/completer"; print TAB_"READY"', 'Enter'])
        self.tmux_wait(tmux, 'tab', '\nTAB_READY')
        self.assertIn('__complete_word__', (self.home / 'completer').read_text())
        self.tmux_complete(tmux, 'tab', 'mise uninstall zi', 'mise uninstall zig')
        trace = log.read_text()
        self.assertEqual(trace.count('--dry-run completion zsh'), 1)
        self.assertRegex(trace, r'mise (ls (-i|--installed)|tasks --usage)')
        self.assertTrue(active.exists())
        self.assertFalse(any(path.exists() for path in overdue))
        self.assertFalse(receipt.exists())

    def test_mise_unsupported_dry_run_keeps_activation(self):
        self.mise_fixture()
        self.work = self.mise_project(self.work / 'project', self.mise_install('zig', '1.0'))
        self.env['TEST_NO_ROOT_FLAG'] = '1'
        result = self.run_command([self.zsh, '-dic', PROMPT + r'''
prompt; prompt
[[ ${commands[zig]} == */zig/1.0/bin/zig && $+functions[_mise_hook] == 1 ]] || exit 70
_mise 2>/dev/null
prompt; show-mise-status
unset TEST_NO_ROOT_FLAG
refresh-mise --force >/dev/null || exit 71
_mise || exit 72
[[ $_dotfiles_mise[discovery] == valid && $_comps[zig] == _zig ]] || exit 73
'''])
        self.assertIn('Manual pages, Info files and completions may be missing', result.stdout)
        self.assertIn('mise has no completion', result.stdout)
        self.assertEqual(result.stderr.count('could not list'), 1)
        self.assertEqual(self.mise_calls('ls'), ['mise <--dry-run> <ls> <--current> <--installed> <--json>'] * 2)
        self.assertEqual(self.mise_calls('completion'), ['mise <--dry-run> <completion> <zsh>'] * 2)
        self.assertFalse(self.mise_calls('--version'))

    def test_mise_native_clean_preview_preserves_due_removals(self):
        mise, data, system, active, overdue, receipt, reservation, global_config, version = self.mise_due_fixture(clean=True)
        # Independently seed after startup so this case isolates cleanup.
        pending = self.work / 'receipt'
        pending.write_text(reservation)
        self.env['TEST_MISE_RECEIPT'] = str(receipt)
        observed = [snapshot_tree(root / 'installs') for root in (data, system)]
        result = self.run_command([self.zsh, '-dic', r'''
[[ $_dotfiles_mise[discovery] == valid ]] || exit 60
command cp -- receipt "$TEST_MISE_RECEIPT" || exit 61
export MISE_CD=$TEST_MISE_REDIRECT
clean-mise --dry-run || exit 62
[[ $MISE_CD == "$TEST_MISE_REDIRECT" ]] || exit 63
'''])
        self.assertIn('zig@0.2.0', result.stderr)
        self.assertNotIn('zig@0.3.0', result.stderr)
        self.assertEqual(receipt.read_text(), reservation)
        self.assertEqual([snapshot_tree(root / 'installs') for root in (data, system)], observed)
        self.assertEqual(global_config.read_text(), '[tools]\nzig = "0.1.0"\n')

        # Positive control with the same paths, executable and overdue item.
        listing = self.run_command([str(mise), 'ls', '--current', '--installed', '--json'])
        self.assertEqual(json.loads(listing.stdout)['zig'][0]['install_path'], str(active))
        self.assertTrue(active.is_dir())
        self.assertFalse(any(install.exists() for install in overdue), listing.stderr)
        self.assertFalse(receipt.exists())

        # T32. Seed again after startup, with one additional user version
        # that can only be removed by the explicit confirmation.
        candidate = data / 'installs/zig/0.4.0'
        for install in (*overdue, candidate):
            shutil.copytree(active, install)
            self.assertTrue((install / 'bin/zig').resolve().is_relative_to(self.root))
        self.assertTrue(mise.resolve().is_relative_to(self.root))
        brew = self.work / 'arm'
        link = brew / 'bin/mise'
        link.parent.mkdir(parents=True)
        old = brew / 'Cellar/mise/1/bin/mise'
        old.parent.mkdir(parents=True)
        shutil.copy2(mise, old)
        link.symlink_to(old)
        self.redirect_fixture_paths('runtime/integrations/mise.zsh', (('/opt/homebrew', str(brew)),))
        self.env['DOTFILES_MISE_BIN'] = str(link)
        tmux = self.tmux_server('mise-prune')
        self.run_command(tmux + ['new-session', '-d', '-s', 'prune', '-x', '175', '-y', '40', self.zsh, '-d'])

        def send(command):
            self.run_command(tmux + ['send-keys', '-t', 'prune', '-l', command])
            self.run_command(tmux + ['send-keys', '-t', 'prune', 'Enter'])

        send('print -r -- "$functions[mise]" "$functions[_mise_hook]" >| "$HOME/activation"; '
             'command cp -- receipt "$TEST_MISE_RECEIPT" && clean-mise; print "prune-status=$?"')
        pane = self.tmux_wait(tmux, 'prune', 'zig@0.4.0')
        self.assertEqual(pane.count('mise may process scheduled removals'), 1)
        self.assertTrue(candidate.is_dir())
        self.assertFalse(any(install.exists() for install in overdue))
        self.run_command(tmux + ['send-keys', '-t', 'prune', 'n', 'Enter'])
        self.tmux_wait(tmux, 'prune', 'prune-status=0')
        self.assertTrue(candidate.is_dir())
        self.assertFalse(receipt.exists())
        # T08/R85. Check the generated functions themselves, then exercise
        # natural events after the simulated stable link moves.
        activation = (self.home / 'activation').read_text()
        self.assertIn(f'{link} hook-env', activation)
        self.assertIn(f'command {link}', activation)
        # A second session starts with the actual versioned executable.
        # Neither the old function nor its hooks should be rewritten.
        self.run_command(tmux + ['new-session', '-d', '-s', 'pinned', '-x', '175', '-y', '40',
                                 f'DOTFILES_MISE_BIN={old} {self.zsh} -d'])
        self.run_command(tmux + ['send-keys', '-t', 'pinned',
                                 'print -r -- "$functions[mise]" "$functions[_mise_hook]" >| "$HOME/pinned"; '
                                 'print pinned-"ready"', 'Enter'])
        self.tmux_wait(tmux, 'pinned', 'pinned-ready')
        pinned = (self.home / 'pinned').read_text()
        self.assertIn(f'{old} hook-env', pinned)
        self.assertIn(f'command {old}', pinned)
        new = brew / 'Cellar/mise/2/bin/mise'
        new.parent.mkdir(parents=True)
        shutil.copy2(mise, new)
        self.assertFalse(old.samefile(new))
        link.unlink()
        link.symlink_to(new)
        self.assertTrue(link.samefile(new))
        for removed in (False, True):
            if removed:
                old.unlink()
            status = 127 if removed else 0
            self.run_command(tmux + ['send-keys', '-t', 'pinned',
                                     'cd "$HOME"; mise --version; print pinned-status-$?', 'Enter'])
            self.tmux_wait(tmux, 'pinned', f'pinned-status-{status}')
            send(f'cd "$HOME"; mise --version && print current-{int(removed)}-$?')
            self.tmux_wait(tmux, 'prune', f'current-{int(removed)}-0')
        fresh = self.run_command([self.zsh, '-dic', 'print -r -- "$functions[mise]"; mise --version'])
        self.assertIn(f'command {link}', fresh.stdout)
        self.assertIn(version, fresh.stdout)


    def test_mise_real_binary_acceptance(self):
        # The real mise, man and tmux, and GNU info where available. Hosted CI
        # installs them. Tools are linked into isolated mise directories, so
        # mise neither installs nor downloads anything.
        real = self.require_command('mise')
        for command in ('man', 'tmux'):
            self.add_command(command)
        has_info = shutil.which('info') is not None
        if has_info:
            self.add_command('info')
        self.isolate_startup()
        state = self.root / 'mise state'
        self.env.update(MISE_DATA_DIR=str(state / 'data'), MISE_CONFIG_DIR=str(state / 'config'),
                        MISE_CACHE_DIR=str(state / 'cache'), MISE_STATE_DIR=str(state / 'state'))
        self.mise_parser()
        mise = self.add_command('mise')
        projects = []
        for version in ('0.1.0', '0.2.0'):
            tool = self.work / f'zig {version}'
            for directory in ('bin', 'share/man/man1', 'share/info', 'share/zsh/site-functions'):
                (tool / directory).mkdir(parents=True)
            (tool / 'bin/zig').write_text('#!/bin/sh\n')
            (tool / 'bin/zig').chmod(0o755)
            (tool / 'share/man/man1/zig.1').write_text(f'.TH ZIG 1\n.SH NAME\nzig \\- fixture {version}\n')
            (tool / 'share/info/zig.info').write_text(
                f'This is zig.info.\n\n\x1f\nFile: zig.info,  Node: Top,  Up: (dir)\n\nzig\n***\n\n'
                f'This is the zig {version} fixture manual.\n\n')
            (tool / 'share/zsh/site-functions/_zig').write_text(
                f"#compdef zig\n_arguments '--v{version}[fixture version]'\n")
            self.run_command([str(mise), 'link', f'zig@{version}', str(tool)])
            project = self.work / f'project {version}'
            project.mkdir()
            (project / 'mise.toml').write_text(f'[tools]\nzig = "{version}"\n')
            projects.append(str(project))
        # macOS man is a script that needs the system utilities, so the lookups
        # get the system directories after the shell's own PATH.
        script = PROMPT + '''
show() {
    local -x PATH=$PATH:/usr/bin:/bin:/usr/sbin:/sbin
    print -r -- "$1 man $(man -w zig 2>&1)"
    print -r -- "$1 manpath $MANPATH"
    (( ! $+commands[info] )) || print -r -- "$1 info $(info --file=zig --output=- 2>&1 | grep 'fixture manual')"
    print -r -- "$1 completion ${_comps[zig]-none} ${functions_source[_zig]-none}"
}
cd "$1"; prompt; show one
cd "$2"; prompt; show two
show-mise-status | sed -n 2p
'''
        explicit = self.work / 'explicit bin/mise'
        explicit.parent.mkdir()
        explicit.symlink_to(real)
        for name in ('PATH', 'DOTFILES_MISE_BIN'):
            with self.subTest(executable=name):
                if name == 'DOTFILES_MISE_BIN':
                    mise.unlink()
                    self.env['DOTFILES_MISE_BIN'] = str(explicit)
                result = self.run_command([self.zsh, '-dic', script, 'startup', *projects])
                lines = result.stdout.splitlines()
                self.assertEqual(lines[-1], f'executable: {explicit if name != "PATH" else mise} (from {name})',
                                 result.stderr)
                for label, version in (('one', '0.1.0'), ('two', '0.2.0')):
                    man = next(line for line in lines if line.startswith(f'{label} man '))
                    self.assertRegex(man, rf'{re.escape(version)}.*/man1/zig\.1$')
                    # man-db also derives directories from PATH, so check what dotfiles added.
                    manpath = next(line for line in lines if line.startswith(f'{label} manpath '))
                    self.assertIn(f'/installs/zig/{version}/share/man:', manpath)
                    self.assertNotIn(f'/installs/zig/{"0.2.0" if version == "0.1.0" else "0.1.0"}/', manpath)
                    completion = next(line for line in lines if line.startswith(f'{label} completion '))
                    self.assertRegex(completion, rf'^{label} completion _zig .*{re.escape(version)}.*/_zig$')
                    if has_info:
                        self.assertIn(f'{label} info This is the zig {version} fixture manual.', lines)
        if not has_info:
            with self.subTest(check='GNU info'):
                self.skipTest('GNU info is unavailable on this host')
        mise.symlink_to(real)
        del self.env['DOTFILES_MISE_BIN']

        # An earlier activation stays, and its mise function names the real
        # executable, which dotfiles then uses. Another file is not used.
        (self.home / '.zshenv.local').write_text('[[ ! -o interactive ]] || eval "$(mise activate zsh)"\n')
        result = self.run_command([self.zsh, '-dic', script, 'startup', *projects])
        lines = result.stdout.splitlines()
        selected = re.fullmatch(r'executable: (.*) \(from activation\)', lines[-1])
        self.assertTrue(selected and os.path.samefile(selected[1], real), (lines[-1], result.stderr))
        self.assertRegex(next(line for line in lines if line.startswith('two man ')), r'0\.2\.0.*/man1/zig\.1$')
        other = self.work / 'other bin/mise'
        other.parent.mkdir()
        other.write_text('#!/bin/sh\necho "1999.1.1 linux-x64 (1999-01-01)"\n')
        other.chmod(0o755)
        self.env['DOTFILES_MISE_BIN'] = str(other)
        result = self.run_command([self.zsh, '-dic', PROMPT + '''
cd "$1"; prompt; print -r -- "${+__DOTFILES_MISE_MANPATH} $(show-mise-status | sed -n 1p)"
''', 'startup', projects[0]])
        self.assertEqual(result.stdout, '0 mise integration: degraded\n')
        self.assertIn(f', which is not the file in DOTFILES_MISE_BIN={other}', result.stderr)
        del self.env['DOTFILES_MISE_BIN']
        (self.home / '.zshenv.local').unlink()

        # Real mise shims: with the installations off PATH, as when the shims
        # come first, the shims still select the documentation of the project.
        self.run_command([str(mise), 'reshim'])
        result = self.run_command([self.zsh, '-dic', script.replace('cd "$1"; prompt; show one', '''
cd "$1"; prompt
path=("$MISE_DATA_DIR/shims" ${path:#$MISE_DATA_DIR/installs/*}); refresh-mise >/dev/null
show-mise-status | sed -n '/^  zig /p'; show one''').replace('cd "$2"; prompt; show two\n', ''),
                                   'startup', *projects])
        lines = result.stdout.splitlines()
        self.assertRegex(lines[0], r'^  zig 0\.1\.0: .* \(mise shims, PATH rank 1\)$', result.stderr)
        self.assertIn('/installs/zig/0.1.0/share/man:', next(line for line in lines if line.startswith('one manpath ')))
        self.assertRegex(next(line for line in lines if line.startswith('one man ')), r'0\.1\.0.*/man1/zig\.1$')
        if has_info:
            self.assertIn('one info This is the zig 0.1.0 fixture manual.', lines)

        # Tab completion in a real terminal follows the project, and mise completes itself.
        tmux = self.tmux_server('mise')
        self.run_command(tmux + ['new-session', '-d', '-s', 'mise', '-x', '160', '-y', '40',
                                 '-c', projects[0], self.zsh, '-di'], timeout=5)
        self.tmux_complete(tmux, 'mise', 'zig --', 'zig --v0.1.0')
        self.run_command(tmux + ['send-keys', '-t', 'mise', 'C-u', f'cd {shlex.quote(projects[1])}', 'Enter'])
        self.tmux_complete(tmux, 'mise', 'zig --', 'zig --v0.2.0')
        self.tmux_complete(tmux, 'mise', 'mise completion z', 'mise completion zsh')
        self.run_command(tmux + ['send-keys', '-t', 'mise', 'C-u',
                                 f'eval "$(mise activate zsh)"; cd {shlex.quote(projects[0])}', 'Enter'])
        self.run_command(tmux + ['send-keys', '-t', 'mise', 'C-u',
                                 'print -rl -- "$(whence -p zig)" "$MANPATH" "$INFOPATH" '
                                 '"${functions_source[_zig]}" "$(show-mise-status)" >| "$HOME/real-reactivation"; '
                                 'print -r -- REAL_"REACTIVATION_CHECKED"', 'Enter'])
        self.tmux_wait(tmux, 'mise', '\nREAL_REACTIVATION_CHECKED')
        state = (self.home / 'real-reactivation').read_text().splitlines()
        self.assertRegex(state[0], r'0\.1\.0/bin/zig$')
        self.assertIn('/installs/zig/0.1.0/share/man', state[1])
        self.assertIn('/installs/zig/0.1.0/share/info', state[2])
        self.assertRegex(state[3], r'0\.1\.0/share/zsh/site-functions/_zig$')
        self.assertIn('update boundary: verified', state)

    def tmux_server(self, name, *, history=False):
        # A private tmux server identified by its own socket and owner token.
        # Return the tmux command that addresses it; cleanup confirms its exit.
        self.add_command('tmux')
        socket_dir = Path(tempfile.mkdtemp(dir='/tmp', prefix=f'df-{name}-'))
        socket, owner = socket_dir / 'socket', socket_dir.name
        tmux = [str(self.bin / 'tmux'), '-S', str(socket)]

        config = self.fixtures / f'{name}-tmux.conf'
        launch = tmux + ['-f', str(config)]
        writers = _HistoryWriters(self, launch, socket) if history else None

        def stop_server():
            try:
                pid = writers.server_pid if writers is not None else None
                if socket.exists():
                    run = writers.cleanup_command if writers is not None else self.run_command
                    if writers is not None:
                        writers.check_socket()
                    query = run(tmux + ['display-message', '-p', '#{@dotfiles-test-owner} #{pid}'],
                                timeout=4, cleanup=True)
                    token, server_pid = query.stdout.split()
                    self.assertEqual(token, owner)
                    pid = int(server_pid)
                    if writers is not None:
                        writers.check_server_pid(pid)
                        writers.server_pid = pid
                        writers.request_exit()
                        writers.check_socket()
                    run(tmux + ['kill-server'], timeout=4, cleanup=True)
                if pid is not None:
                    deadline = time.monotonic() + 4
                    while True:
                        try:
                            os.kill(pid, 0)
                        except ProcessLookupError:
                            break
                        limit = writers.cleanup_limit(deadline) if writers is not None else deadline
                        self.assertLess(time.monotonic(), limit, f'tmux PID {pid} did not exit')
                        time.sleep(0.05)
                    if writers is not None and socket.exists():
                        writers.check_socket()
                    socket.unlink(missing_ok=True)
                socket_dir.rmdir()
            except Exception as error:
                self.cleanup_error(f'tmux cleanup unconfirmed at {socket}: {error}')

        if writers is not None:
            # LIFO: stop the owned server, confirm pane exits even if that fails,
            # and only then let IsolatedTest remove the home.
            self.addCleanup(writers.confirm_exit)
        self.addCleanup(stop_server)
        config.write_text(f'set -s exit-empty off\nset -g @dotfiles-test-owner {owner}\n')
        return writers if writers is not None else launch

    def tmux_wait(self, tmux, target, expected, timeout=20):
        # Wait until the pane shows the text, and return the pane.
        deadline = time.monotonic() + timeout
        while True:
            pane = self.run_command(tmux + ['capture-pane', '-p', '-t', target]).stdout
            if expected in pane:
                return pane
            self.assertLess(time.monotonic(), deadline, f'{expected!r} not shown:\n{pane}')
            time.sleep(0.2)

    def tmux_complete(self, tmux, target, keys, expected):
        self.run_command(tmux + ['send-keys', '-t', target, 'C-u', keys])
        self.run_command(tmux + ['send-keys', '-t', target, 'Tab'])
        return self.tmux_wait(tmux, target, expected)

    def test_mc_sources_only_the_wrapper_of_the_selected_executable(self):
        self.isolate_startup()
        trace = self.home / 'mc-trace'
        start, target = self.work / 'start', self.work / 'mc target'
        start.mkdir()
        target.mkdir()
        self.env.update(TEST_MC_TARGET=str(target), TEST_START=str(start))
        # Both record the argument count and each argument, so boundaries stay visible.
        executable_source = r'''#!/bin/bash
mode=direct
if [[ ${1-} == -P ]]; then
    printf '%s' "$TEST_MC_TARGET" > "$2"
    shift 2
    mode=wrapped
fi
{
    printf 'exec LABEL|%s|%s|%s' "$mode" "${TERM-}" "$#"
    for argument in "$@"; do printf ' <%s>' "$argument"; done
    printf '\n'
} >> "$HOME/mc-trace"
exit "${TEST_MC_STATUS:-0}"
'''
        # Like the upstream wrapper, it runs its own absolute executable.
        wrapper_source = r'''MC_PWD_FILE="$HOME/mc-pwd"
EXECUTABLE -P "$MC_PWD_FILE" "$@"
MC_STATUS=$?
printf 'wrapper LABEL|%s' "$#" >> "$HOME/mc-trace"
for MC_ARGUMENT in "$@"; do printf ' <%s>' "$MC_ARGUMENT" >> "$HOME/mc-trace"; done
printf '\n' >> "$HOME/mc-trace"
unset MC_ARGUMENT
if test -r "$MC_PWD_FILE"; then
    MC_PWD="`cat "$MC_PWD_FILE"`"
    if test -n "$MC_PWD" && test -d "$MC_PWD"; then cd "$MC_PWD"; fi
    unset MC_PWD
fi
rm -f "$MC_PWD_FILE"
unset MC_PWD_FILE
return $MC_STATUS
'''

        def install(executable, label, wrapper=None):
            executable.parent.mkdir(parents=True, exist_ok=True)
            executable.write_text(executable_source.replace('LABEL', label))
            executable.chmod(0o755)
            if wrapper is not None:
                wrapper.parent.mkdir(parents=True, exist_ok=True)
                wrapper.write_text(wrapper_source.replace('LABEL', label)
                                   .replace('EXECUTABLE', shlex.quote(str(executable))))
                wrapper.chmod(0o644)

        store = self.work / 'kervlo store'
        kervlo = self.home / '.local/kervlo'
        for profile in ('A', 'B'):
            install(store / profile / 'bin/mc', f'kervlo-{profile}',
                    store / profile / 'share/kervlo/kervlo-mc-wrapper-path')
            (kervlo / 'profiles' / profile / 'bin').mkdir(parents=True)
            (kervlo / 'profiles' / profile / 'bin/mc').symlink_to(store / profile / 'bin/mc')
        # This wrapper calls mc by name, which must not recurse into the function.
        nested = store / 'A/share/kervlo/nested-wrapper'
        nested.write_text(wrapper_source.replace('LABEL', 'nested').replace('EXECUTABLE', 'mc'))
        nested.chmod(0o644)
        (kervlo / 'active').symlink_to('profiles/A')
        wrapper = store / 'A/share/kervlo/kervlo-mc-wrapper-path'
        helper = kervlo / 'profiles/A/bin/kervlo-mc-wrapper-path'
        helper.write_text(f'''#!/bin/bash
case ${{TEST_HELPER_MODE-valid}} in
    valid) printf '%s\\n' {shlex.quote(str(wrapper))} ;;
    nested) printf '%s\\n' {shlex.quote(str(store / 'A/share/kervlo/nested-wrapper'))} ;;
    relative) printf '%s\\n' relative/mc-wrapper.sh ;;
    lines) printf '%s\\n%s\\n' {shlex.quote(str(wrapper))} {shlex.quote(str(wrapper))} ;;
    missing) printf '%s\\n' {shlex.quote(str(wrapper) + '.missing')} ;;
    fail) printf '%s\\n' {shlex.quote(str(wrapper))}; exit 1 ;;
    switch)
        ln -sfn profiles/B "$HOME/.local/kervlo/active"
        printf '%s\\n' {shlex.quote(str(wrapper))}
        ;;
esac
''')
        helper.chmod(0o755)
        brew = self.work / 'brew'
        keg = brew / 'opt/midnight-commander'
        install(keg / 'bin/mc', 'brew', keg / 'libexec/mc/mc-wrapper.sh')
        (brew / 'bin').mkdir()
        (brew / 'bin/mc').symlink_to('../opt/midnight-commander/bin/mc')
        system = self.work / 'system'
        install(system / 'bin/mc', 'system', system / 'lib/mc-wrapper.sh')
        install(self.work / 'other/mc', 'other')
        # Point the distribution paths at the fixture package.
        self.redirect_fixture_paths('runtime/commands/mc.zsh', (
            ('/usr/bin/mc', str(system / 'bin/mc')),
            ('/usr/lib/mc/mc-wrapper.sh', str(system / 'lib/mc-wrapper.sh')),
            ('/usr/share/mc/bin/mc-wrapper.sh', str(system / 'share/mc-wrapper.sh')),
        ))

        script = '''
source "$HOME/.zshenv"
readonly _SYSENV_OS=linux _SYSENV_DIST=$1
test_mc_scope=$2
set --
source "$ZDOTDIR/.zshrc"
function test_mc_call() {
    cd "$TEST_START" || exit 10
    mc "$@"
    print -r -- "status $?|$PWD|$TERM"
}
test_mc_call first 'two words'
if [[ $test_mc_scope == all ]]; then
    test_mc_call first two words
    test_mc_call ''
    test_mc_call 'argument with spaces'
    test_mc_call '*'
    test_mc_call -a -x
fi
'''
        every = (('first', 'two words'), ('first', 'two', 'words'), ('',), ('argument with spaces',), ('*',),
                 ('-a', '-x'))

        def run(directory, dist='', scope='', **environment):
            trace.unlink(missing_ok=True)
            for name in ('TEST_HELPER_MODE', 'TEST_MC_STATUS', 'HOMEBREW_PREFIX'):
                self.env.pop(name, None)
            self.env.update(TERM='xterm-256color', PATH=f'{directory}:{self.bin}')
            self.env.update(environment)
            result = self.run_command([self.zsh, '-dfi', '-c', script, 'mc', dist, scope])
            count = len(every) if scope == 'all' else 1
            return result.stdout.splitlines()[-count:], trace.read_text().splitlines()

        def recorded(prefix, arguments):
            return f'{prefix}|{len(arguments)}' + ''.join(f' <{argument}>' for argument in arguments)

        active = str(kervlo / 'active/bin')
        sourced, direct = 'sourced', 'direct'
        # These paths run every argument list. The others run the first one.
        boundaries = {'Kervlo', 'Kervlo in screen', 'Kervlo status', 'helper failure', 'Homebrew', 'Ubuntu',
                      'unknown provenance', 'system on Raspbian'}
        cases = (
            ('Kervlo', active, '', {}, sourced, 'kervlo-A', 0),
            ('Kervlo in screen', active, '', dict(TERM='screen-256color'), sourced, 'kervlo-A', 0),
            ('Kervlo status', active, '', dict(TEST_MC_STATUS='7'), sourced, 'kervlo-A', 7),
            ('nested name', active, '', dict(TEST_HELPER_MODE='nested'), sourced, 'kervlo-A', 0),
            ('relative helper path', active, '', dict(TEST_HELPER_MODE='relative'), direct, 'kervlo-A', 0),
            ('multiple helper lines', active, '', dict(TEST_HELPER_MODE='lines'), direct, 'kervlo-A', 0),
            ('missing wrapper', active, '', dict(TEST_HELPER_MODE='missing'), direct, 'kervlo-A', 0),
            ('helper failure', active, '', dict(TEST_HELPER_MODE='fail', TEST_MC_STATUS='5'), direct, 'kervlo-A', 5),
            ('Homebrew', brew / 'bin', '', dict(HOMEBREW_PREFIX=str(brew)), sourced, 'brew', 0),
            ('unknown Homebrew prefix', brew / 'bin', '', {}, direct, 'brew', 0),
            ('Ubuntu', system / 'bin', 'ubuntu', {}, sourced, 'system', 0),
            ('system on DSM', system / 'bin', 'synologydsm', {}, direct, 'system', 0),
            # Other Linux distributions, including Raspbian, run the package's mc directly.
            ('system on Raspbian', system / 'bin', 'raspbian', dict(TEST_MC_STATUS='6'), direct, 'system', 6),
            ('system on Debian', system / 'bin', 'debian', {}, direct, 'system', 0),
            ('system on generic Linux', system / 'bin', '', {}, direct, 'system', 0),
            ('unknown provenance', self.work / 'other', 'ubuntu', {}, direct, 'other', 0),
            # The helper changes the active profile before its result can be used.
            ('profile switch', active, '', dict(TEST_HELPER_MODE='switch'), direct, 'kervlo-B', 0),
        )
        for name, directory, dist, environment, expected, label, status in cases:
            with self.subTest(name=name):
                scope = 'all' if name in boundaries else ''
                summaries, calls = run(directory, dist, scope, **environment)
                term = self.env['TERM']
                screen = term == 'screen-256color'
                # The function adds its options as separate arguments ahead of the user's arguments.
                flags = ('-a', '-x') if screen else ('-a',)
                wrapper_label = 'nested' if name == 'nested name' else label
                lines = []
                for arguments in every[:len(summaries)]:
                    if expected == sourced:
                        lines += [recorded(f'exec {label}|wrapped|{"screen" if screen else term}', flags + arguments),
                                  recorded(f'wrapper {wrapper_label}', flags + arguments)]
                    else:
                        lines.append(recorded(f'exec {label}|direct|{term}', arguments))
                # Each call runs mc once, also when the sourced wrapper returns a failure status.
                self.assertEqual(calls, lines)
                directory = target if expected == sourced else start
                self.assertEqual(summaries, [f'status {status}|{directory}|{term}'] * len(summaries))
                self.assertEqual(len(summaries), len(every) if scope else 1)
        (kervlo / 'active').unlink()
        (kervlo / 'active').symlink_to('profiles/A')

        # The function exists only for an external mc and never replaces a user definition.
        script = '''
source "$HOME/.zshenv"
readonly _SYSENV_OS=linux _SYSENV_DIST=ubuntu
source "$ZDOTDIR/.zshrc"
print -r -- "${aliases[mc]-none}|${+functions[mc]}|${functions[mc]//[[:space:]]/}"
'''
        override = self.home / '.zshenv.local'
        for name, directory, definition, expected in (
            ('absent', self.bin, None, 'none|0|'),
            ('user alias', self.work / 'other', "alias mc='print user-alias'", 'print user-alias|0|'),
            ('user function', self.work / 'other', 'mc() { print user-function; }', 'none|1|printuser-function'),
        ):
            with self.subTest(name=name):
                override.unlink(missing_ok=True)
                if definition is not None:
                    override.write_text(definition + '\n')
                self.env['PATH'] = f'{directory}:{self.bin}' if directory != self.bin else str(self.bin)
                result = self.run_command([self.zsh, '-dfi', '-c', script])
                self.assertEqual(result.stdout.splitlines()[-1], expected)


class _HistoryWriters:
    pane_format = '#{@dotfiles-test-owner} #{pid} #{session_name} #{pane_id} #{pane_pid}'
    exit_timeout = 4

    def __init__(self, case, tmux, socket):
        self.case = case
        self.tmux = tmux
        self.socket = socket
        self.owner = socket.parent.name
        self.server_pid = None
        self.socket_info = None
        self.panes = {}

    @staticmethod
    def cleanup_limit(deadline):
        cancellation()
        return min(deadline, cleanup_deadline())

    def cleanup_command(self, argv, *, timeout, cleanup=True, code=0):
        deadline = self.cleanup_limit(time.monotonic() + timeout)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(argv, timeout)
        return self.case.run_command(argv, timeout=remaining, cleanup=cleanup, code=code)

    def check_socket(self):
        info = self.socket.lstat()
        self.case.assertTrue(stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid(), self.socket)
        if self.socket_info is not None:
            self.case.assertTrue(os.path.samestat(info, self.socket_info), self.socket)
        self.socket_info = info

    def check_server_pid(self, pid):
        self.case.assertTrue(1 < pid <= 2**31 - 1, f'Invalid tmux server PID: {pid}')
        if self.server_pid is not None:
            self.case.assertEqual(pid, self.server_pid, 'Private tmux server PID changed')

    def _identify_pane(self, line):
        fields = line.split()
        self.case.assertEqual(len(fields), 5, f'Incomplete history pane identity: {line!r}')
        token, server, session, pane, pid = fields
        self.case.assertEqual(token, self.owner)
        self.case.assertRegex(server, r'^[0-9]+$')
        self.case.assertRegex(pane, r'^%[0-9]+$')
        self.case.assertRegex(pid, r'^[0-9]+$')
        server_pid, pid = int(server), int(pid)
        self.check_server_pid(server_pid)
        self.case.assertTrue(1 < pid <= 2**31 - 1 and pid != server_pid, f'Invalid {session} pane PID: {pid}')
        self.case.assertIn(session, self.panes)
        if self.panes[session] is not None:
            self.case.assertEqual((pane, pid), self.panes[session], f'{session} pane identity changed')
        return server_pid, session, pane, pid

    def start(self, session):
        self.case.assertNotIn(session, self.panes)
        self.panes[session] = None
        # A failed or interrupted new-session cannot start an unidentified
        # writer. Bash reads the gate on the pane PTY, then exec preserves PID.
        gate = 'IFS= read -r gate && [[ $gate == start-history ]] && exec "$@"'
        result = self.case.run_command(self.tmux + [
            'new-session', '-dP', '-F', self.pane_format, '-s', session, '-x', '160', '-y', '40',
            '/bin/bash', '-c', gate, 'history-pane', self.case.zsh, '-di',
        ], timeout=5)
        server, name, pane, pid = self._identify_pane(result.stdout)
        self.case.assertEqual(name, session)
        self._check_distinct(pane, pid, (entry for entry in self.panes.values() if entry is not None))
        self.check_socket()
        self.server_pid = server
        self.panes[session] = (pane, pid)
        self.case.run_command(self.tmux + ['send-keys', '-t', pane, 'start-history', 'Enter'], timeout=5)

    def request_exit(self):
        result = self.cleanup_command(self.tmux + ['list-panes', '-a', '-F', self.pane_format], timeout=4)
        current = {}
        for line in result.stdout.splitlines():
            _, session, pane, pid = self._identify_pane(line)
            self.case.assertNotIn(session, current)
            self._check_distinct(pane, pid, current.values())
            self._check_distinct(pane, pid, (entry for name, entry in self.panes.items()
                                             if name != session and entry is not None))
            current[session] = (pane, pid)
        # Include a still-gated pane whose creation reply was lost. Validate
        # the whole inventory before sending input to any pane.
        self.panes.update(current)
        for pane, _ in current.values():
            try:
                # Clear the line selected by Up before typing the exit command.
                self.cleanup_command(self.tmux + ['send-keys', '-t', pane, 'C-u', 'exit', 'Enter'],
                                     timeout=1, code=None)
            except (OSError, RuntimeError, subprocess.TimeoutExpired):
                # Server shutdown and the independent PID wait still follow.
                pass
        self._wait_for_exit(1)

    def _check_distinct(self, pane, pid, entries):
        self.case.assertFalse(any(pane == other_pane or pid == other_pid for other_pane, other_pid in entries),
                              f'Duplicate history pane identity: {pane}, PID {pid}')

    @staticmethod
    def _pending(writers):
        pending = {}
        for session, pid in writers:
            # Signal zero only observes the PID. Reuse can conservatively keep
            # the home, and never causes a signal to be sent to the new owner.
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                continue
            except OSError as error:
                pending[session, pid] = str(error)
            else:
                pending[session, pid] = 'still running'
        return pending

    def _wait_for_exit(self, timeout):
        deadline = time.monotonic() + timeout
        writers = [(session, entry[1]) for session, entry in self.panes.items() if entry is not None]
        while True:
            pending = self._pending(writers)
            if not pending or time.monotonic() >= self.cleanup_limit(deadline):
                return pending
            writers = pending
            time.sleep(0.05)

    def confirm_exit(self):
        pending = self._wait_for_exit(self.exit_timeout)
        if pending:
            detail = ', '.join(f'{session} PID {pid}: {reason}' for (session, pid), reason in pending.items())
            self.case.cleanup_error(f'Zsh history writer exit unconfirmed at {self.socket}: {detail}')


class ZshHistoryCleanup(unittest.TestCase):
    def test_removal_waits_for_a_delayed_history_writer(self):
        self._exercise_late_writer(stuck=False)

    def test_stuck_history_writer_preserves_recovery_directory(self):
        self._exercise_late_writer(stuck=True)

    def _exercise_late_writer(self, *, stuck):
        writers = gate = first_pid = None
        original_exit_timeout = None
        released = False
        expected_cleanup_error = False
        cleanup_messages = []
        events = []

        def release():
            nonlocal released
            if not released:
                os.write(gate, b'write\n')
                released = True

        class Fixture(ZshRegression):
            def runTest(fixture):
                nonlocal writers, gate, first_pid, original_exit_timeout
                fixture.isolate_startup()
                history = fixture.home / '.zsh_data/.zsh_history'
                fifo, ready = fixture.work / 'write-history', fixture.work / 'writer-ready'
                os.mkfifo(fifo)
                gate = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)

                def before_removal():
                    if first_pid is not None:
                        live = bool(_HistoryWriters._pending([('first', first_pid)]))
                        saved = history.exists() and any(line.endswith(';: late-history-entry')
                                                         for line in history.read_text().splitlines())
                        events.append(('before removal', live, saved))

                fixture.addCleanup(before_removal)
                writers = fixture.tmux_server('late-history', history=True)
                writers.start('first')
                writers.start('second')
                first_pane, first_pid = writers.panes['first']
                second_pane, second_pid = writers.panes['second']
                fixture.run_command(writers.tmux + ['send-keys', '-t', second_pane,
                                                    'print -r -- writer-$$', 'Enter'])
                fixture.tmux_wait(writers.tmux, second_pane, f'writer-{second_pid}')

                # Ignore the PTY hangup and delay a real history write until
                # Python releases the FIFO. The read is independently bounded.
                line = (f"trap '' HUP; exec {{gate}}< {shlex.quote(str(fifo))}; "
                        f'print -r -- $$ > {shlex.quote(str(ready))}; if read -rt 20 -u $gate reply; then '
                        "print -s -- ': late-history-entry'; fc -W; fi; exit")
                fixture.run_command(writers.tmux + ['send-keys', '-t', first_pane, line, 'Enter'])
                deadline = time.monotonic() + 5
                while True:
                    pid = ready.read_text().strip() if ready.exists() else ''
                    if pid:
                        fixture.assertEqual(pid, str(first_pid))
                        break
                    fixture.assertLess(time.monotonic(), deadline, 'History writer did not reach the FIFO')
                    time.sleep(0.05)

                pending = writers._pending

                def observe(panes):
                    live = pending(panes)
                    if (('first', first_pid) in live and not events
                            and not pending([('server', writers.server_pid)])):
                        fixture.assertTrue(fixture.home.is_dir(), 'Home removed while the writer was live')
                        events.append(('server exited', True, False))
                        if not stuck:
                            release()
                    return live

                writers._pending = observe
                if stuck:
                    original_exit_timeout = writers.exit_timeout
                    writers.exit_timeout = 0.2

        fixture = Fixture()
        try:
            with patch.object(support, 'cleanup_errors', cleanup_messages):
                result = fixture.run()
            self.assertEqual(result.failures, [])
            if result.skipped:
                self.assertEqual(result.errors, [])
                self.assertEqual(cleanup_messages, [])
                self.assertEqual(result.expectedFailures, [])
                self.assertEqual(result.unexpectedSuccesses, [])
                self.assertEqual(len(result.skipped), 1, result.skipped)
                skipped_test, reason = result.skipped[0]
                self.assertIs(skipped_test, fixture)
                self.skipTest(reason)
            if stuck:
                self.assertEqual(len(result.errors), 1, result.errors)
                self.assertIn(f'first PID {first_pid}: still running', result.errors[0][1])
                self.assertEqual(len(cleanup_messages), 1, cleanup_messages)
                self.assertIn('Zsh history writer exit unconfirmed', cleanup_messages[0])
                self.assertIn(f'Recovery directory: {fixture.root}', result.errors[0][1])
                self.assertTrue(fixture.home.is_dir())
                self.assertEqual(events, [('server exited', True, False), ('before removal', True, False)])
            else:
                self.assertEqual(result.errors, [])
                self.assertEqual(cleanup_messages, [])
                self.assertEqual(events, [('server exited', True, False), ('before removal', False, True)],
                                 'Cleanup must wait for the late history write and writer exit before removal')
                self.assertFalse(fixture.root.exists())
            self.assertFalse(writers.socket.parent.exists())
            expected_cleanup_error = stuck
        finally:
            # Release only this fixture's FIFO even if the regression fails.
            try:
                if original_exit_timeout is not None:
                    writers.exit_timeout = original_exit_timeout
                if not expected_cleanup_error:
                    support.cleanup_errors.extend(cleanup_messages)
                if gate is not None:
                    release()
                if writers is not None and fixture.root.exists():
                    writers.confirm_exit()
                if expected_cleanup_error:
                    fixture.cleanup_failed = False
                    fixture.remove_test_directory()
            finally:
                if gate is not None:
                    os.close(gate)


class MiseGlobal(IsolatedTest):
    """Only run global mutations in disposable CI accounts."""

    def plugin_scripts(self, data, name, scripts):
        directory = data / 'plugins' / name / 'bin'
        directory.mkdir(parents=True)
        for script, body in scripts.items():
            path = directory / script
            path.write_text('#!/bin/sh\nset -eu\n' + body + '\n')
            path.chmod(0o755)
            self.assertEqual(path.resolve(), path)

    def dotfixture(self, data, observe):
        self.plugin_scripts(data, 'asdf-dotfixture', {
            'list-all': 'echo 1.0.0 2.0.0',
            'install': observe + '''test "$ASDF_INSTALL_VERSION" = 2.0.0
mkdir -p "$ASDF_INSTALL_PATH/bin"
printf '#!/bin/sh\\nexit 0\\n' > "$ASDF_INSTALL_PATH/bin/dotfixture"
chmod +x "$ASDF_INSTALL_PATH/bin/dotfixture"''',
        })

    def test_native_macos_upgrade(self):
        if os.environ.get('DOTFILES_MISE_MAC') != '1':
            self.skipTest('Requires the dedicated hosted macOS account')
        import fcntl
        import platform
        import pwd

        home = Path('/Users/dotfilesfixture')
        self.assertEqual((sys.platform, platform.machine(), os.geteuid()), ('darwin', 'arm64', 59100))
        self.assertNotIn(80, os.getgroups())  # admin
        self.assertEqual(pwd.getpwuid(os.geteuid()).pw_dir, str(home))
        self.assertEqual(home.resolve(), home)
        # macOS can create Library before Python enters the test.
        # Only that account's OS state and the harness tmpdir may exist.
        self.assertLessEqual(set(home.iterdir()), {home / 'tmp', home / 'Library'})
        self.assertFalse(os.path.lexists(home / 'Library/Caches/mise'))
        for path in (home / 'Library', home / 'Library/Caches'):
            if os.path.lexists(path):
                self.assertEqual(path.resolve(strict=True), path)
                self.assertEqual(path.stat().st_uid, os.geteuid())
        self.assertTrue(self.root.is_relative_to(home / 'tmp'))
        self.assertFalse(os.access(ROOT, os.W_OK))
        for path in (home, home / 'tmp'):
            self.assertEqual(path.stat().st_uid, os.geteuid())
            self.assertEqual(path.stat().st_mode & 0o777, 0o700)
        for name in ('/etc/mise', '/usr/local/share/mise', '/.miserc.toml', '/.miserc.local.toml'):
            self.assertFalse(os.path.lexists(name), name)
        account = self.run_command(['/usr/bin/dscacheutil', '-q', 'user', '-a', 'uid', '59100']).stdout
        self.assertIn(f'dir: {home}', account.splitlines())
        self.assertIn('uid: 59100', account.splitlines())
        source = ROOT / 'mise'
        digest = '7c6b84b0b74f7533a48f46bec110ec9166da7fd06c884a62e95e0233cab1bf7c'
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), digest)
        mise = home / '.local/bin/mise'
        mise.parent.mkdir(parents=True)
        shutil.copyfile(source, mise)
        mise.chmod(0o755)
        self.assertEqual(mise.resolve(), mise)
        self.env = dict(HOME=str(home), PATH=f'{mise.parent}:/usr/bin:/bin', TERM='xterm', LANG='en_US.UTF-8')
        data = home / '.local/share/mise'
        cache = home / 'Library/Caches/mise'
        config = home / '.config/mise/config.toml'
        config.parent.mkdir(parents=True)
        config.write_text('[settings]\nself_update.auto = true\nsystem_deps = "auto"\n'
                          'system_packages.sudo = true\nupgrade.auto_prune = true\n')
        # The system ps observer is setuid and cannot run inside sandbox-exec.
        # Keep every mise invocation, including doctor and Zsh, confined.
        sandbox = ['/usr/bin/sandbox-exec', '-D', f'HOME={home}', '-p', r"""
              (version 1)
              (allow default)
              (deny network-outbound)
              (deny file-write*)
              (allow file-write* (subpath (param "HOME")) (literal "/dev/null"))
              (deny process-exec (regex #"/(sudo|su|doas|run0|brew|installer|port)$"))
        """]
        doctor = self.run_command([*sandbox, str(mise), '--dry-run', 'doctor', '--json'])
        report = json.loads(doctor.stdout)
        self.assertEqual(report['config_files'], [str(config)])
        for key, path in dict(config=config.parent, data=data, state=home / '.local/state/mise',
                              cache=cache, shims=data / 'shims', system_shims=Path('/usr/local/share/mise/shims')).items():
            self.assertEqual(report['dirs'][key], str(path))
            self.assertEqual(path.resolve(), path)
        for path in report['dirs'].values():
            self.assertTrue(Path(path).resolve().is_relative_to(home) or
                            Path(path).resolve().is_relative_to('/usr/local/share/mise'), path)
        for path in home.rglob('*'):
            if path.is_symlink():
                target = path.resolve(strict=True)
                if path.parent == self.bin:
                    # IsolatedTest links system utilities into its own PATH.
                    self.assertEqual(target, Path(shutil.which(path.name, path=os.defpath)).resolve(strict=True))
                else:
                    self.assertTrue(target.is_relative_to(home), path)

        # A real install blocks on a private FIFO while the controller checks
        # the owning descriptor. The preview must never enter this backend.
        ready, resume = home / 'installing', home / 'resume'
        os.mkfifo(resume, 0o600)
        gate = os.open(resume, os.O_RDWR | os.O_NONBLOCK)
        self.addCleanup(os.close, gate)
        self.dotfixture(data, '''printf 'ready' > "$HOME/installing"
read -r release < "$HOME/resume"
test "$release" = resume
''')
        config.write_text(config.read_text() + '\n[tools]\n"asdf:dotfixture" = "latest"\n')
        (config.parent / 'mise.lock').write_text('# global fixture\n')
        installs = data / 'installs'
        old, new = (installs / 'asdf-dotfixture' / version / 'bin/dotfixture' for version in ('1.0.0', '2.0.0'))
        due, kept = (installs / 'zig' / version for version in ('0.1.0', '0.2.0'))
        seed = home / 'seed'
        for binary in (old, seed / 'bin/zig', kept / 'bin/zig'):
            binary.parent.mkdir(parents=True)
            binary.write_text('#!/bin/sh\nexit 0\n')
            binary.chmod(0o755)
            self.assertEqual(binary.resolve(), binary)
        state = home / '.local/state/mise'
        state.mkdir(parents=True, exist_ok=True)
        lock = state / 'tool-update/update.lock'
        receipt = state / 'tool-purgatory.json'
        pending = home / 'pending'
        entries = {hashlib.sha256(os.fsencode(path)).hexdigest():
                   dict(install_path=str(path), display=f'zig@{path.name}', remove_after=when)
                   for path, when in ((due, 0), (kept, 4102444800))}
        pending.write_text(json.dumps({'schema_version': 1, 'entries': entries}))
        before = snapshot_tree(config.parent)
        protected = snapshot_tree(old.parent.parent), snapshot_tree(kept)
        seeded = snapshot_tree(seed)
        shell = r'''
source "$1/startup/zshenv.zsh"
_SYSENV_OS=macos _SYSENV_DIST=''
source "$1/runtime/commands/maintenance.zsh"
source "$1/runtime/integrations/mise.zsh"
# An absolute install path in a live process's argv protects it from pruning.
due=$HOME/$2
[[ -n ${__MISE_DIFF-} && ! -e $due && ! -e $3 ]] || exit 80
/bin/mv "$HOME/seed" "$due" && /bin/cp "$HOME/pending" "$3" || exit 81
[[ -x $due/bin/zig && $(<"$3") == $(<"$HOME/pending") ]] || exit 82
shift 3
XDG_CACHE_HOME=$HOME/Library/Caches update-mise "$@"
'''

        for preview in (True, False):
            args = ['--dry-run'] if preview else []
            # Preview may use cached versions without running the backend.
            # Observe the whole invocation, restricted to this disposable UID.
            proc = self.start_command([*sandbox, '/bin/zsh', '-dfic', shell, 'fixture', str(ROOT / 'zsh'),
                                       str(due.relative_to(home)), str(receipt), *args])
            processes = {}
            observed = set()
            deadline = time.monotonic() + 60
            while proc.poll() is None and time.monotonic() < deadline:
                sample = self.run_command(['/bin/ps', '-xEww', '-U', 'dotfilesfixture',
                                           '-o', 'pid=,ppid=,command='])
                # A fork can still show its parent's argv before exec.
                # Require both upgrade roles in the same live snapshot.
                processes.clear()
                for line in sample.stdout.splitlines():
                    fields = line.split()
                    if len(fields) < 4 or Path(fields[2]).name != 'mise':
                        continue
                    pid, parent, *words = fields
                    observed.add(tuple(words[:4]))
                    if words[1:3] == ['upgrade', '--global']:
                        processes[pid] = (parent, words)
                if len(processes) == 2 and (preview or ready.exists()) and any(
                        parent in processes and '__MISE_GLOBAL_SCOPE=1' in words
                        for parent, words in processes.values()):
                    break
            if not preview and ready.exists():
                try:
                    child, = [pid for pid, (parent, _) in processes.items() if parent in processes]
                    self.assertEqual(lock.resolve(strict=True), lock)
                    identity = lock.stat()
                    # Darwin lsof can leave its lock field blank. Require
                    # the global child to be the sole opener for this UID,
                    # then prove exclusivity with an independent shared try.
                    opened = self.run_command(['/usr/sbin/lsof', '-nP', '-a', '-u', str(os.geteuid()),
                                               '-FpfDin', str(lock)]).stdout
                    self.assertEqual(re.findall(r'(?m)^p(\d+)$', opened), [child], opened)
                    self.assertRegex(opened, r'(?m)^f\d+$')
                    self.assertIn(f'D{identity.st_dev:#x}', opened.splitlines())
                    self.assertIn(f'i{identity.st_ino}', opened.splitlines())
                    self.assertIn(f'n{lock}', opened.splitlines())
                    with lock.open('r+') as contender:
                        self.assertTrue(os.path.samestat(identity, os.fstat(contender.fileno())))
                        for mode in (fcntl.LOCK_SH, fcntl.LOCK_EX):
                            with self.assertRaises(BlockingIOError):
                                fcntl.flock(contender, mode | fcntl.LOCK_NB)
                    print(f'Global upgrade lock during install, parent {processes[child][0]}, '
                          f'child {child}, shared and exclusive attempts blocked\n{opened}', file=sys.stderr)
                finally:
                    os.write(gate, b'resume\n')
            out, err = self.wait_command(proc, 60)
            self.assertEqual(proc.returncode, 0, out + err)
            self.assertEqual(len(processes), 2, (observed, out, err))
            self.assertEqual(sum(parent in processes for parent, _ in processes.values()), 1)
            for parent, words in processes.values():
                self.assertEqual('--dry-run' in words, preview)
                self.assertEqual('__MISE_GLOBAL_SCOPE=1' in words, parent in processes)
                for value in (f'HOME={home}', 'MISE_SELF_UPDATE_AUTO=false', 'MISE_SYSTEM_DEPS=warn',
                              'MISE_SYSTEM_PACKAGES_SUDO=false'):
                    self.assertIn(value, words)
            self.assertEqual(ready.exists(), not preview)
            self.assertEqual((snapshot_tree(old.parent.parent), snapshot_tree(kept)), protected)
            self.assertTrue(old.is_file())
            self.assertTrue((kept / 'bin/zig').is_file())
            self.assertEqual(new.is_file(), not preview)
            self.assertEqual(hashlib.sha256(mise.read_bytes()).hexdigest(), digest)
            self.assertFalse((cache / 'auto-update-last-check').exists())
            if preview:
                self.assertEqual(snapshot_tree(config.parent), before)
                self.assertEqual(receipt.read_bytes(), pending.read_bytes())
                self.assertEqual(snapshot_tree(due), seeded)
                # Remove just the two verified preview fixtures before
                # reactivating so the real run has its own independent seed.
                receipt.unlink()
                due.rename(seed)
            else:
                self.assertTrue((data / 'shims/dotfixture').samefile(mise))
                self.assertFalse(due.exists(), (out, err, receipt.read_text()))
                scheduled = {entry['install_path']: entry['remove_after']
                             for entry in json.loads(receipt.read_text())['entries'].values()}
                self.assertNotIn(str(due), scheduled)
                self.assertEqual(scheduled[str(kept)], 4102444800)
                self.assertGreater(scheduled[str(old.parent.parent)], 0)
                with lock.open('r+') as released:
                    self.assertTrue(os.path.samestat(identity, os.fstat(released.fileno())))
                    fcntl.flock(released, fcntl.LOCK_EX | fcntl.LOCK_NB)
                print('Expired installation removed, future receipt retained, same lock acquired after exit',
                      file=sys.stderr)

    def test_native_upgrade(self):
        if os.environ.get('DOTFILES_MISE_CONTAINER') != '1':
            self.skipTest('Requires the dedicated read-only Ubuntu mise container')
        import pwd

        # T34. The wrapper drops path overrides before launching mise. Verify
        # the actual account, mount boundaries and executable before use.
        home = Path('/home/fixture')
        self.assertTrue(Path('/.dockerenv').is_file())
        self.assertEqual(os.geteuid(), 10001)
        self.assertEqual(pwd.getpwuid(os.geteuid()).pw_dir, str(home))
        self.assertEqual(list(home.iterdir()), [])
        self.assertEqual(home.stat().st_uid, os.geteuid())
        self.assertEqual(home.stat().st_mode & 0o777, 0o700)
        mounts = {row[1]: row[2:4] for row in (line.split() for line in Path('/proc/mounts').read_text().splitlines())}
        self.assertIn('ro', mounts['/'][1].split(','))
        for directory in (home, Path('/tmp')):
            self.assertEqual(mounts[str(directory)][0], 'tmpfs')
            self.assertEqual(directory.resolve(), directory)
        self.assertTrue(self.root.is_relative_to(Path('/tmp')))
        self.assertEqual(os.listdir('/sys/class/net'), ['lo'])
        process = Path('/proc/self/status').read_text()
        self.assertRegex(process, r'(?m)^CapEff:\s+0+$')
        self.assertRegex(process, r'(?m)^NoNewPrivs:\s+1$')
        for directory in (Path('/etc/mise'), Path('/usr/local/share/mise'), ROOT):
            self.assertEqual(directory.resolve(), directory)
            self.assertTrue(os.statvfs(directory).f_flag & os.ST_RDONLY)
        self.assertEqual(list(Path('/usr/local/share/mise').iterdir()), [])
        self.assertEqual(list(Path('/etc/mise').iterdir()), [Path('/etc/mise/config.toml')])
        source = Path('/opt/mise')
        self.assertEqual(source.resolve(), source)
        digest = hashlib.sha256(source.read_bytes()).digest()
        mise = home / '.local/bin/mise'
        mise.parent.mkdir(parents=True)
        shutil.copyfile(source, mise)
        mise.chmod(0o755)
        self.assertEqual(mise.resolve(), mise)
        self.assertEqual(hashlib.sha256(mise.read_bytes()).digest(), digest)
        self.env = dict(HOME=str(home), PATH=f'{mise.parent}:/usr/bin:/bin', TERM='xterm', LANG='C.UTF-8')
        data, state, cache = home / '.local/share/mise', home / '.local/state/mise', home / '.cache/mise'
        config = home / '.config/mise/config.toml'
        config.parent.mkdir(parents=True)
        config.write_text('[settings]\nself_update.auto = true\nself_update.check_duration = "0s"\n'
                          'system_deps = "auto"\nsystem_packages.sudo = true\n'
                          'upgrade.auto_prune = true\n')
        self.assertEqual(self.run_command([str(mise), '--version']).stdout.split()[0], '2026.12.14')
        report = json.loads(self.run_command([str(mise), '--dry-run', 'doctor', '--json']).stdout)
        self.assertEqual(set(report['config_files']), {str(config), '/etc/mise/config.toml'})
        for key, path in dict(config=config.parent, data=data, state=state, cache=cache,
                              shims=data / 'shims', system_shims=Path('/usr/local/share/mise/shims')).items():
            self.assertEqual(report['dirs'][key], str(path))
            self.assertEqual(path.resolve(), path)
        self.assertTrue(all(Path(path).resolve().is_relative_to(home) or
                            Path(path).resolve().is_relative_to('/usr/local/share/mise')
                            for path in report['dirs'].values()), report['dirs'])
        # Doctor can track the configs it loaded with symlinks. Follow
        # every link and forbid unresolved or out-of-fixture destinations.
        for path in home.rglob('*'):
            if path.is_symlink():
                target = path.resolve(strict=True)
                self.assertTrue(target.is_relative_to(home) or target == Path('/etc/mise/config.toml'),
                                (path, target))

        # The native throttle writes its due marker immediately before
        # looking for a release. Use an attended terminal without CI or
        # offline flags, but no network device or writable host filesystem.
        marker = cache / 'auto-update-last-check'
        trace = self.root / 'exec'

        def attended(argv, *, code=0):
            command = ['strace', '-f', '-yy', '-qq', '-v', '-s', '4096', '-o', str(trace),
                       '-e', 'trace=execve,chdir,flock,openat', *argv]
            result = self.run_command(['script', '-qec', shlex.join(command), '/dev/null'], code=None, timeout=75)
            if code is not None:
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
            log = trace.read_text()
            self.assertNotRegex(log, r'execve\("[^"]*/(sudo|doas|run0|apt|apt-get|brew)"')
            self.assertEqual(hashlib.sha256(mise.read_bytes()).digest(), digest)
            return log, result

        for args in (['upgrade', '--global'], ['prune', '--tools']):
            for options in (['--dry-run'], []):
                marker.unlink(missing_ok=True)
                control, _ = attended([str(mise), *args, *options])
                self.assertTrue(marker.is_file(), 'Automatic release check was not due or eligible')
                self.assertIn(str(marker), control)
                marker.unlink()

        # Use the same eligible terminal before adding any prune candidates.
        startup = r'''
source "$1/startup/zshenv.zsh"
_SYSENV_OS=linux _SYSENV_DIST=ubuntu
source "$1/runtime/commands/maintenance.zsh"
source "$1/runtime/integrations/mise.zsh"
'''
        clean, _ = attended(['zsh', '-dfic', startup + 'clean-mise', 'fixture', str(ROOT / 'zsh')])
        self.assertIn(f'["{mise}", "prune", "--tools"]', clean)
        self.assertNotIn(str(marker), clean)
        self.assertFalse(marker.exists())

        # Local asdf backend, with a real older installation and a pending
        # unrelated removal. Only the global request may select 2.0.0.
        # Mise uses the backend-qualified directory name for both
        # plugins and installs when the config names asdf:dotfixture.
        directory = 'asdf-dotfixture'
        self.dotfixture(data, """python3 - <<'PYTHON'
import fcntl
from pathlib import Path
with (Path.home() / '.local/state/mise/tool-update/update.lock').open() as lock:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        pass
    else:
        raise SystemExit('native upgrade lock not held')
PYTHON
""")
        config.write_text(config.read_text() + '\n[tools]\n"asdf:dotfixture" = "latest"\n')
        installs = data / 'installs'
        pinned, old, new = (installs / directory / v for v in ('0.9.0', '1.0.0', '2.0.0'))
        due = installs / 'zig/0.1.0'
        for path, name in ((old, 'dotfixture'), (pinned, 'dotfixture'), (due, 'zig')):
            (path / 'bin').mkdir(parents=True)
            (path / 'bin' / name).write_text('#!/bin/sh\nexit 0\n')
            (path / 'bin' / name).chmod(0o755)
            self.assertEqual((path / 'bin' / name).resolve(), path / 'bin' / name)
        project = self.work / 'project'
        project.mkdir()
        (project / 'mise.toml').write_text('[tools]\n"asdf:dotfixture" = "0.9.0"\n'
                                           '[env]\nMISE_SELF_UPDATE_AUTO = "false"\n')
        (project / 'mise.lock').write_text('# private fixture\n')
        self.run_command([str(mise), 'trust', str(project / 'mise.toml')])
        project_before = snapshot_tree(project)
        global_before = snapshot_tree(config.parent)
        receipt = state / 'tool-purgatory.json'
        state.mkdir(parents=True, exist_ok=True)
        pending = self.work / 'pending'
        pending.write_text(json.dumps({'schema_version': 1, 'entries': {
            hashlib.sha256(os.fsencode(due)).hexdigest():
                dict(install_path=str(due), display='zig@0.1.0', remove_after=0)}}))
        shell = r'''
source "$1/startup/zshenv.zsh"
_SYSENV_OS=linux _SYSENV_DIST=ubuntu
export MISE_SELF_UPDATE_AUTO=true MISE_SYSTEM_DEPS=auto MISE_SYSTEM_PACKAGES_SUDO=true
builtin cd -q project || exit 81
source "$1/runtime/commands/maintenance.zsh"
source "$1/runtime/integrations/mise.zsh"
[[ -n ${__MISE_DIFF-} && $MISE_SELF_UPDATE_AUTO == false ]] || exit 80
export MISE_CD=$PWD MISE_DOTFIXTURE_VERSION=1.0.0 VIRTUAL_ENV=$PWD
export PATH="$PWD:$PATH"
export HTTPS_PROXY=http://invalid.test:9 SSL_CERT_FILE=$PWD/missing MISE_EXTRA_CA_CERTS=$PWD/missing
# Seed after activation to attribute any change to maintenance alone.
command cp ../pending "$2" || exit 82
shift 2
update-mise --help >/dev/null || exit 83
MISE_DATA_DIR=$PWD/data update-mise --dry-run
[[ $? == 1 ]] || exit 84
MISE_STATE_DIR=$PWD/state update-mise
[[ $? == 1 ]] || exit 85
clean-mise --dry-run || exit 86
update-mise "$@"
'''
        for preview in (True, False):
            # No new shell startup between seeding and the operation.
            args = ['--dry-run'] if preview else []
            log, result = attended(['zsh', '-dfic', shell, 'fixture', str(ROOT / 'zsh'), str(receipt), *args])
            output = result.stdout
            self.assertFalse(marker.exists())
            self.assertNotIn(str(marker), log)
            calls = [line for line in log.splitlines() if f'execve("{mise}", ["{mise}", ' in line]
            upgrades = [line for line in calls if f'["{mise}", "upgrade", "--global"' in line]
            self.assertEqual(len(upgrades), 2, calls)
            probes = [line for line in calls if f'["{mise}", "--version"' in line]
            self.assertEqual(len(probes), 2, calls)
            self.assertIn('MISE_OFFLINE=true', probes[-1])
            self.assertIn('__MISE_GLOBAL_SCOPE=1', upgrades[1])
            self.assertIn('__MISE_TOOL_UPDATE=1', upgrades[1])
            for line in [probes[-1], *upgrades]:
                for value in (f'HOME={home}', 'MISE_SELF_UPDATE_AUTO=false', 'MISE_SYSTEM_DEPS=warn',
                              'MISE_SYSTEM_PACKAGES_SUDO=false'):
                    self.assertIn(f'"{value}"', line)
                self.assertNotRegex(line, r'"(MISE_CD|MISE_DOTFIXTURE_VERSION|__MISE_DIFF|VIRTUAL_ENV|MISE_DATA_DIR|MISE_STATE_DIR|HTTPS_PROXY|SSL_CERT_FILE|MISE_EXTRA_CA_CERTS)=')
                self.assertNotIn(str(project), line)
            for line in upgrades:
                self.assertNotRegex(line, r'"(MISE_OFFLINE|MISE_AUTO_INSTALL|MISE_YES)=')
            self.assertEqual(snapshot_tree(project), project_before)
            self.assertTrue(old.is_dir())
            self.assertTrue(pinned.is_dir())
            if preview:
                self.assertIn('36h', output, output)  # Read-only system retention policy.
                self.assertEqual(snapshot_tree(config.parent), global_before)
                self.assertEqual(receipt.read_bytes(), pending.read_bytes())
                self.assertTrue(due.is_dir())
                self.assertFalse(new.exists())
            else:
                lock = re.escape(str(state / 'tool-update/update.lock'))
                operations = [line for line in log.splitlines() if 'update.lock' in line]
                acquired = re.search(rf'(?m)^(\d+)\s+flock\((\d+)<{lock}>, LOCK_EX[^)]*\)\s+= 0', log)
                self.assertIsNotNone(acquired, operations)
                pid, fd = acquired.groups()
                self.assertRegex(log, rf'(?m)^{pid}\s+openat\(.*"{lock}".*= {fd}<{lock}>')
                import fcntl
                with (state / 'tool-update/update.lock').open() as released:
                    fcntl.flock(released, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertFalse(due.exists())
                self.assertTrue((new / 'bin/dotfixture').is_file())
                self.assertTrue((data / 'shims/dotfixture').samefile(mise))
                self.assertIn(str(old), receipt.read_text())

        # A second local plugin has no installed versions. Check the actual
        # native resolution of four requests, including an LTS alias, without
        # downloading a language distribution or changing the requests.
        self.plugin_scripts(data, 'asdf-series', {
            'list-all': 'echo 1.0.0 1.0.1 2.0.0 3.14.1 3.14.2 3.15.0',
            'list-aliases': 'echo lts 2.0.0',
            'install': '''mkdir -p "$ASDF_INSTALL_PATH/bin"
cp /bin/true "$ASDF_INSTALL_PATH/bin/series"''',
        })
        skill = home / 'example/SKILL.md'
        skill.parent.mkdir()
        skill.write_text('---\nname: example\ndescription: Local fixture\n---\n')
        requests = ('[settings]\nexperimental = true\n[tools]\n'
                    '"asdf:series" = ["latest", "3.14", "lts", "1.0.0"]\n'
                    f'[skills.example]\nsource = "path:{skill.parent}"\n')
        config.write_text(requests)
        before = snapshot_tree(skill.parent)
        versions = installs / 'asdf-series'
        self.assertFalse(versions.exists())
        _, result = attended(['zsh', '-dfic', startup + 'update-mise', 'fixture', str(ROOT / 'zsh')])
        output = result.stdout
        self.assertEqual(config.read_text(), requests)
        self.assertEqual(snapshot_tree(skill.parent), before)
        self.assertEqual({p.name for p in versions.iterdir() if p.is_dir() and not p.is_symlink()},
                         {'1.0.0', '2.0.0', '3.14.2', '3.15.0'}, output)
        self.assertFalse(marker.exists())

        # Two ordinary global names. A named request must leave the
        # second missing install untouched, even after the global re-exec.
        for name in ('fixtureone', 'fixturetwo'):
            self.plugin_scripts(data, name, {
                'list-all': 'echo 1.0.0',
                'install': f'''mkdir -p "$ASDF_INSTALL_PATH/bin"
cp /bin/true "$ASDF_INSTALL_PATH/bin/{name}"''',
            })
        named = '[tools]\nfixtureone = "latest"\nfixturetwo = "latest"\n'
        config.write_text(named)
        for target in ('--dry-run', '--dry-run fixtureone', 'fixtureone', 'undeclaredfixture'):
            before = snapshot_tree(installs)
            log, result = attended(['zsh', '-dfic', startup + 'update-mise ' + target,
                                    'fixture', str(ROOT / 'zsh')], code=None if target == 'undeclaredfixture' else 0)
            calls = [line for line in log.splitlines() if f'execve("{mise}", ["{mise}", "upgrade"' in line]
            self.assertEqual(len(calls), 2, calls)
            argv = json.dumps([str(mise), 'upgrade', '--global', *target.split()])
            for index, call in enumerate(calls):
                self.assertIn(f'execve("{mise}", {argv},', call)
                self.assertEqual('__MISE_GLOBAL_SCOPE=1' in call, index == 1)
            if target == 'fixtureone':
                self.assertTrue((installs / 'fixtureone/1.0.0/bin/fixtureone').is_file(), result.stdout)
            else:
                self.assertEqual(snapshot_tree(installs), before)
            if target.startswith('--dry-run'):
                plain = re.sub(r'\x1b\[[0-9;]*m|\r', '', result.stdout)
                candidates = re.findall(r'(?m)\bWould install ([^@\s]+)@\S+', plain)
                expected = ['fixtureone', 'fixturetwo'] if target == '--dry-run' else ['fixtureone']
                self.assertCountEqual(candidates, expected, plain)
            self.assertFalse((installs / 'fixturetwo').exists())
            self.assertFalse((installs / 'undeclaredfixture').exists())
            self.assertEqual(config.read_text(), named)

        # Clear activation effects before each call, then check the exact
        # same source under an allowed control and each policy refusal.
        script = home / 'source.sh'
        script.write_text('echo ran >> "$HOME/sourced"\n')
        config.write_text(f'[env]\n_.source = "{script}"\n[settings]\nminimum_release_age = "0d"\n')
        check = startup + r'''
__dotfiles_require_plugin_config() { return 0; }
__dotfiles_plugin_preflight() { return 0; }
__dotfiles_manager_missing() { return 1; }
__dotfiles_plugin_command() { print plugins >> "$HOME/steps"; }
update-themes() { print themes >> "$HOME/steps"; }
clean-system() { print cleanup >> "$HOME/steps"; }
: >| "$HOME/steps"
[[ ! -d $HOME/.vim_data/bundle ]] || exit 80
[[ -z $2 ]] || export "$2"
shift 2
snapshot() { typeset -p PATH PWD __MISE_DIFF; print -r -- "${MISE_SAFE-unset} ${MISE_NO_ENV-unset} ${MISE_PARANOID-unset}"; }
before=$(snapshot)
command rm -f "$HOME/sourced" || exit 81
"$@"
rc=$?
[[ $(snapshot) == "$before" ]] || exit 82
exit "$rc"
'''
        for command in ('update-mise', 'update-mise --dry-run', 'update-user'):
            for setting in ('', 'MISE_SAFE=true', 'MISE_NO_ENV=true', 'MISE_PARANOID=env_files'):
                with self.subTest(command=command, setting=setting):
                    log, result = attended(['zsh', '-dfic', check, 'fixture', str(ROOT / 'zsh'),
                                            setting, *command.split()], code=int(bool(setting)))
                    _, boundary, after = log.partition(f'["rm", "-f", "{home}/sourced"]')
                    self.assertTrue(boundary, 'missing post-activation marker reset')
                    self.assertEqual((home / 'sourced').exists(), not setting, result.stdout)
                    steps = []
                    if command == 'update-user':
                        steps = ['plugins'] if setting else ['plugins', 'themes']
                    self.assertEqual((home / 'steps').read_text().splitlines(), steps, result.stdout)
                    if setting:
                        self.assertNotIn(f'execve("{mise}"', after)
                        key, value = setting.split('=')
                        self.assertIn(f'{key} conflicts', result.stdout)
                        self.assertIn('Retry in a standard session', result.stdout)
                        self.assertNotIn(value, result.stdout)
                    else:
                        self.assertIn('"upgrade", "--global"', after)

        # A local backend models an endpoint requiring a proxy and a CA.
        # Compare actual mise diagnostics/status without either setting.
        config.write_text('[tools]\ntransportfixture = "1.0.0"\n')
        self.plugin_scripts(data, 'transportfixture', {
            'list-all': 'echo 1.0.0',
            'install': '''if [ -z "${HTTPS_PROXY-}" ] || [ -z "${SSL_CERT_FILE-}" ]; then
    echo "fixture requires proxy and CA" >&2
    exit 37
fi
mkdir -p "$ASDF_INSTALL_PATH/bin"
cp /bin/true "$ASDF_INSTALL_PATH/bin/transportfixture"''',
        })
        proxy = 'http://127.0.0.1:19876'
        cert = home / 'fixture-ca.pem'
        shutil.copyfile('/etc/ssl/certs/ca-certificates.crt', cert)
        settings = [f'HTTPS_PROXY={proxy}', f'SSL_CERT_FILE={cert}', f'MISE_EXTRA_CA_CERTS={cert}']
        direct = [str(mise), 'upgrade', '--global', 'transportfixture']
        _, control = attended(direct, code=None)
        self.assertIn('fixture requires proxy and CA', control.stdout)
        launch = startup + 'export "$2" "$3" "$4"\nupdate-mise transportfixture'
        log, result = attended(['zsh', '-dfic', launch, 'fixture', str(ROOT / 'zsh'), *settings],
                               code=control.returncode)
        self.assertIn('fixture requires proxy and CA', result.stdout)
        for setting in settings:
            self.assertNotIn(setting.split('=', 1)[1], result.stdout)
        for line in log.splitlines():
            if f'execve("{mise}"' in line:
                self.assertNotRegex(line, r'"(HTTPS_PROXY|SSL_CERT_FILE|MISE_EXTRA_CA_CERTS)=')
        installed = installs / 'transportfixture/1.0.0/bin/transportfixture'
        self.assertFalse(installed.exists())
        attended(['/usr/bin/env', *settings, *direct])
        self.assertTrue(installed.is_file())

        # A missing local archive makes the install fail after the native
        # dependency warning. A blocked escalation alone cannot pass.
        plugin = data / 'plugins/sysdeptest'
        hooks = plugin / 'hooks'
        hooks.mkdir(parents=True)
        (plugin / 'metadata.lua').write_text('''PLUGIN = {}
PLUGIN.name = "sysdeptest"
PLUGIN.version = "0.1.0"
PLUGIN.description = "Offline dependency fixture"
PLUGIN.systemDependencies = {
  { bin = "missing-fixture-xyz", packages = { apt = "missingpkg", brew = "missingpkg" } }
}
''')
        (hooks / 'available.lua').write_text('function PLUGIN:Available(ctx) return {{version="1.0.0"}} end\n')
        (hooks / 'pre_install.lua').write_text(
            'function PLUGIN:PreInstall(ctx) return {version=ctx.version,url="file:///home/fixture/missing.tgz"} end\n')
        config.write_text('[settings]\nsystem_deps = "auto"\nsystem_packages.sudo = true\n'
                          '[tools]\nsysdeptest = "1.0.0"\n')
        _, result = attended(['zsh', '-dfic', startup + 'update-mise', 'fixture', str(ROOT / 'zsh')], code=None)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        output = result.stdout
        self.assertIn('missing-fixture-xyz', output)
        self.assertIn('install with:', output)
