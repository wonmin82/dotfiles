"""Compare a baseline revision with the checked-out Zsh startup."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import statistics
import subprocess
import sys

from support import ROOT
from test_zsh import ZshRegression


WARMUPS = 4
SAMPLES = 24
LOADER_SAMPLES = 36
LOADER_REPEATS = 40
COMPATIBILITY = r'''
if [[ ${TEST_BENCH_LEGACY-} == 1 ]]; then
    zmodload zsh/system
    sysopen() {
        [[ $* != *nonblock* ]] && builtin sysopen "$@"
    }
fi
'''
TRACE = r'''
    print -r -- "$$" > "$HOME/zsh-pid"
    exec 9>&2
    # Xtrace substitutes ARGV0 for the program name. Read the actual
    # operand before expansion, without evaluating the command again.
    TRAPDEBUG() {
        setopt localoptions noxtrace extendedglob
        [[ $ZSH_DEBUG_CMD == (*ARGV0=*|*mise*|*'command '*) ]] || return 0
        # Keep trap locals out of the caller's common command variable names.
        set -- "${(@z)ZSH_DEBUG_CMD}"
        local -i _trace_argv0=0 _trace_external=0 _trace_path=0
        [[ $1 != '!' ]] || shift
        while [[ $1 == [a-zA-Z_][a-zA-Z0-9_]#=* ]]; do
            [[ $1 != ARGV0=* ]] || _trace_argv0=1
            [[ $1 != PATH=* ]] || _trace_path=1
            shift
        done
        if [[ $1 == command ]]; then
            _trace_external=1
            shift
            [[ $1 != -- ]] || shift
        fi
        local _trace_operand=${(Q)1}
        if (( _trace_external || _trace_argv0 )) && [[ $1 == ('$'*|'"$'*'"') ]]; then
            local _trace_name=${_trace_operand#\$}
            [[ $_trace_name != '{'*'}' ]] || _trace_name=${_trace_name[2,-2]}
            if [[ $_trace_name == [a-zA-Z_][a-zA-Z0-9_]# ]]; then
                _trace_operand=${(P)_trace_name}
            fi
        fi
        if (( ! _trace_argv0 )); then
            [[ $_trace_operand == mise && $2 != '()' ]] || return 0
            (( _trace_external || ! $+functions[mise] )) || return 0
        fi
        # DEBUG runs before command-local assignments affect lookup.
        if [[ $_trace_operand == [a-zA-Z0-9_.-]## ]]; then
            if (( _trace_path )); then
                _trace_operand="command-local PATH for $_trace_operand"
            else
                _trace_operand=${commands[$_trace_operand]-}
            fi
        fi
        print -ru9 -- "exec-target $_trace_operand"
    }
    setopt xtrace
'''
STARTUP = r'''
zmodload zsh/datetime
PS4='+ %N:%i> '
if [[ -n ${TEST_BENCH_COLORS-} ]]; then
    builtin zmodload -Fa zsh/terminfo -p:terminfo
    zmodload() {
        if [[ $# == 1 && $1 == zsh/terminfo ]]; then
            typeset -gA terminfo=(colors "$TEST_BENCH_COLORS")
        else
            builtin zmodload "$@"
        fi
    }
fi
''' + COMPATIBILITY + r'''
if [[ $1 == trace ]]; then
    # Make the stock compdump scratch name deterministic in this private
    # fixture. Preserve and compare the complete mv argv without masking PIDs.
    autoload -Uz +X compdump || exit 78
    functions[compdump]=${functions[compdump]//'$HOST.$$'/'$HOST.benchmark'}
''' + TRACE + r'''
fi
typeset -F 9 start=$EPOCHREALTIME
builtin source "$HOME/.zshenv"
readonly _SYSENV_OS=$TEST_BENCH_OS _SYSENV_DIST=''
builtin source "$ZDOTDIR/.zshrc"
(( $? == 0 )) || exit 70
typeset -F 9 startup=$EPOCHREALTIME
[[ $1 != trace ]] || print -r -- '-- first precmd' >>| "$TEST_MISE_LOG"
prompt() { local hook; for hook in $precmd_functions; do $hook; done; }
prompt
typeset -F 9 first=$EPOCHREALTIME
[[ $1 != trace ]] || print -r -- '-- later precmd' >>| "$TEST_MISE_LOG"
for (( step=0; step<10; ++step )); do prompt; done
typeset -F 9 later=$EPOCHREALTIME
[[ $1 != trace ]] || print -r -- '-- changed precmd' >>| "$TEST_MISE_LOG"
typeset -F 9 change_start=$EPOCHREALTIME
export MISE_ENV=benchmark
prompt
typeset -F 9 changed=$EPOCHREALTIME
[[ $1 != trace ]] || print -r -- '-- directory transition' >>| "$TEST_MISE_LOG"
typeset -F 9 cd_start=$EPOCHREALTIME
builtin cd -- "$TEST_BENCH_NEXT_PROJECT" || exit 77
prompt
typeset -F 9 transitioned=$EPOCHREALTIME
if [[ $1 == trace ]]; then
    print -r -- '-- source startup again' >>| "$TEST_MISE_LOG"
    builtin source "$ZDOTDIR/.zshrc"
    (( $? == 0 )) || exit 71
    if [[ $TEST_BENCH_MISE != absent ]]; then
        print -r -- '-- first completion' >>| "$TEST_MISE_LOG"
        _mise >/dev/null
    fi
    unsetopt xtrace
fi
case $TEST_BENCH_MISE in
    absent) (( ! ${+_dotfiles_mise} )) || exit 72 ;;
    native|shims) [[ $_dotfiles_mise[discovery] == valid ]] || { show-mise-status >&2; exit 72; } ;;
    legacy) [[ ${_comps[uv]} == _files && ${_comps[uvx]} == _files ]] || exit 72 ;;
esac
case ${TEST_BENCH_MODE-} in
    rgb) [[ $LS_COLORS == *";38;2;"* ]] || exit 73 ;;
    indexed) [[ $LS_COLORS == *";38;5;"* && $LS_COLORS != *";38;2;"* ]] || exit 74 ;;
    fallback) [[ ${LS_COLORS-} != *"di=0;38;"* ]] || exit 75 ;;
esac
print -r -- "$((1000*(startup-start))) $((1000*(first-start))) $((100*(later-first)))" \
    "$((1000*(changed-change_start))) $((1000*(transitioned-cd_start)))"
print -rl -- "${(j: :)precmd_functions}" "${(j: :)chpwd_functions}"
'''
LOADER = COMPATIBILITY + r'''
zmodload zsh/datetime
builtin source "$HOME/.zshenv"
builtin source "$ZDOTDIR/runtime/terminal/colors.zsh"
builtin zmodload -Fa zsh/terminfo -p:terminfo
typeset -gA terminfo=(colors "$TEST_BENCH_COLORS")
typeset -F 9 start=$EPOCHREALTIME
for (( step=0; step<$2; ++step )); do
    __dotfiles_read_ls_colors "$1"
    (( $? == $3 )) || exit 76
done
typeset -F 9 elapsed=$((1000*(EPOCHREALTIME-start)/$2))
case $TEST_BENCH_MODE in
    rgb) [[ $LS_COLORS == *";38;2;"* ]] || exit 73 ;;
    indexed) [[ $LS_COLORS == *";38;5;"* && $LS_COLORS != *";38;2;"* ]] || exit 74 ;;
esac
print -r -- "$elapsed"
'''


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, text=True).strip()


def summary(samples):
    for values in zip(*samples):
        p95 = sorted(values)[(95 * len(values) + 99) // 100 - 1]
        yield statistics.median(values), (min(values), max(values)), p95


QUERIES = (['ls', '--current', '--installed', '--json'], ['completion', 'zsh'])


def record_commands(fixture, paths):
    """Log fixture PATH launches on fd 9, outside all timed samples."""
    recorded = set()
    for path in paths:
        if not path.is_file() or not os.access(path, os.X_OK):
            continue
        if fixture.mise.exists() and path.samefile(fixture.mise):
            continue
        original = fixture.fixtures / f'exec-{len(recorded)}-{path.name}'
        path.rename(original)
        path.write_text(f'#!{sys.executable} -IB\nimport json, os, sys\n'
                        'os.write(9, ("\\nexec-json " + json.dumps(sys.argv) + "\\n").encode())\n'
                        f'os.execv({str(original)!r}, sys.argv)\n')
        path.chmod(0o755)
        recorded.add(str(path))
    return recorded


def comparable_trace(trace, pid, *, expect_pid, baseline=False, mise=None, parser=None, uv_bin=None):
    """Keep [executable, argv0, ...] records distinct from phase markers."""
    result = []
    for row in trace:
        args = list(row)
        if baseline and args[0] == mise and args[2:] in QUERIES:
            args.insert(2, '--dry-run')
        # Upgrade only the old fixture invocations. Candidate paths, script
        # contents, arguments, phase markers and counts must still match.
        if baseline and len(args) == 6 and args[:5] == [parser, parser, '-I', '-S', '-c']:
            args.insert(4, '-B')
        if baseline and uv_bin is not None and args[1:] in (
                ['uv', 'generate-shell-completion', 'zsh'], ['uvx', '--generate-shell-completion', 'zsh']):
            if args[0] == str(uv_bin / args[1]):
                args[1] = args[0]
        if args[2:3] == ['hook-env'] and (mise is None or args[0] == mise):
            indices = [i for i, word in enumerate(args) if word == '--shell-pid']
            if len(indices) != int(expect_pid):
                raise ValueError(f'Unexpected shell PID options: {row}')
            if indices:
                index = indices[0] + 1
                if not pid.isdecimal() or int(pid) <= 0 or args[index:index + 1] != [pid]:
                    raise ValueError(f'Unverified shell PID: {row}')
                args[index] = '<verified Zsh PID>'
        result.append(args)
    return result


def executions(stderr, recorded):
    """Pair each PATH record with its shell spelling. Keep absolute calls too."""
    target = None
    names = {Path(path).name for path in recorded}
    spellings = {}
    for line in stderr.splitlines():
        if line.startswith('exec-target '):
            target = line[len('exec-target '):]
            if not target.startswith('/'):
                raise ValueError(f'Unresolved external target: {target}')
            continue
        if line.startswith('exec-json '):
            argv = json.loads(line[10:])
            executable = argv[0]
            argv[0] = spellings.pop(Path(executable).name, executable)
            yield [executable, *argv]
            continue
        match = re.match(r'^\++ [^>]+> (.*)', line)
        if not match:
            continue
        command = re.split(r'\++ [^> ]+:\d+> ', match[1])[-1]
        if command.startswith("print -r -- '-- "):
            yield [command]
        elif command.startswith("print -r -- 'mise <hook-env>'"):
            yield ['mock hook-env']
        else:
            # Only parse the command word here. Recorded arguments can
            # include a multiline Python program and come from exec-json.
            first = command.partition(' ')[0]
            if first.endswith('=('):  # Array assignment, not an invocation.
                continue
            if not target and first not in names and not first.startswith(('/', "'/")) and '=' not in first:
                continue
            lexer = shlex.shlex(command, posix=True)
            lexer.whitespace_split = True
            lexer.commenters = ''
            try:
                word = next(lexer, '')
                while re.match(r'^[A-Za-z_]\w*=', word):
                    word = next(lexer, '')
            except ValueError:
                continue
            actual = target or word
            if target is not None:
                if 'ARGV0=' not in command and word != 'mise':
                    continue
                target = None
            if actual in recorded:
                spellings[Path(actual).name] = word
            elif actual.startswith('/'):
                yield [actual, word, *lexer]
            elif actual in names:
                spellings[actual] = word
    if target is not None:
        raise ValueError('Missing traced external invocation')


def work_counts(fixture, result, recorded):
    commands = [match[1] for line in result.stderr.splitlines()
                if (match := re.match(r'^\+ [^>]+> (.*)', line))]
    patterns = {
        'compinit': r'compinit -i\b',
        'bindkey': r'bindkey\b',
        'widgets_and_keypad': r'(?:add-zle-hook-widget |zle -(?:N|C) )',
        'hook_registrations': r'add-zsh-hook (?:precmd|chpwd) ',
        'maintenance_or_external_changes': r'(?:command )?(?:zsh -df|curl |wget |git |sudo |brew |vivid |delta |bat |batcat )',
        'theme_capability_probes': r'(?:command )?(?:(?:/bin/sh )?[^ ]*pager-colors\.sh |'
                                   r'(?:vivid|delta|bat|batcat) .*--(?:version|list-themes|diagnostic)\b)',
    }
    counts = {key: sum(bool(re.match(pattern, command)) for command in commands)
              for key, pattern in patterns.items()}
    counts['mise_and_deferred_work'] = fixture.mise_log.read_text().splitlines()
    # Keep argv boundaries and phase order from Zsh's execution trace.
    # The independently recorded PID never comes from a hook argument.
    counts['pid'] = (fixture.home / 'zsh-pid').read_text().strip()
    counts['argv'] = list(executions(result.stderr, recorded))
    counts['external_commands'] = Counter(Path(row[0]).name for row in counts['argv'] if len(row) > 1)
    counts['precmd'], counts['chpwd'] = result.stdout.splitlines()[1:]
    return counts


def compare(fixture, baseline, args):
    fixture.setUp()
    fixture.isolate_startup()
    fixture.env['TEST_BENCH_OS'] = args.os
    if args.os == 'macos':
        if platform.system() != 'Darwin':
            raise ValueError('macOS branch measurements require macOS')
        prefix = fixture.work / 'arm'
        brew = prefix / 'bin/brew'
        brew.parent.mkdir(parents=True)
        brew.write_text(f'#!/bin/sh\necho "export HOMEBREW_PREFIX={prefix} HOMEBREW_REPOSITORY={prefix} '
                        f'HOMEBREW_CELLAR={prefix}/Cellar"\n')
        brew.chmod(0o755)
        fixture.env['PATH'] += ':' + str(brew.parent)
    fixture.mise_fixture('legacy', startup=False)
    parser = fixture.mise_parser(log=True)
    tool = fixture.mise_install('uv', '1.0', 'uv', 'uvx', man=False, info=False, completion=False)
    for command in ('uv', 'uvx'):
        (tool / 'bin' / command).write_text(
            f'#!/bin/sh\nprintf "%s\\n" "{command} completion" >> "$TEST_MISE_LOG"\n'
            f'printf "%s\\n" "compdef _files {command}"\n')
    next_tool = fixture.mise_install('uv', '2.0', 'uv', 'uvx', man=False, info=False, completion=False)
    populated = [fixture.mise_install(name, '1.0', name) for name in ('zig', 'node', 'go')]
    project = fixture.mise_project(fixture.work / 'project', tool)
    populated_project = fixture.mise_project(fixture.work / 'populated', tool, *populated)
    next_project = fixture.mise_project(fixture.work / 'next project', next_tool, *populated)
    fixture.env['TEST_BENCH_NEXT_PROJECT'] = str(next_project)
    fixture.env['TEST_BENCH_MISE'] = args.mise
    if args.mise == 'absent':
        fixture.mise.unlink()
    elif args.mise == 'shims':
        shims = fixture.mise_root / 'shims'
        shims.mkdir()
        for command in ('uv', 'uvx'):
            (shims / command).symlink_to(fixture.mise)
        for directory in (project, populated_project, next_project):
            (directory / '.fixture-tools').write_text(f'{shims}\n')
        fixture.env.update(MISE_DATA_DIR=str(fixture.mise_root), MISE_ACTIVATE_SHIMS='true', TEST_MISE_SHIMS='true')
    elif args.mise == 'native':
        if not args.binary:
            raise ValueError('Supply a verified --binary for native measurements')
        shutil.copy2(Path(args.binary).resolve(strict=True), fixture.mise)
        system = fixture.root / 'system'
        system.mkdir()
        fixture.env.update(MISE_DATA_DIR=str(fixture.mise_root), MISE_STATE_DIR=str(fixture.root / 'state'),
                           MISE_CONFIG_DIR=str(fixture.root / 'config'), MISE_CACHE_DIR=str(fixture.root / 'cache'),
                           MISE_SYSTEM_CONFIG_DIR=str(system), MISE_SYSTEM_DATA_DIR=str(system),
                           MISE_TMP_DIR=str(fixture.tmp), MISE_OFFLINE='true', MISE_AUTO_INSTALL='false',
                           MISE_SELF_UPDATE_AUTO='false', MISE_YES='false')
        for directory in (project, populated_project, next_project):
            tools = json.loads((directory / '.fixture-json').read_text())
            (directory / 'mise.toml').write_text('[tools]\n' + ''.join(
                f'{name} = "{entries[0]["version"]}"\n' for name, entries in tools.items()))
            fixture.work = directory
            fixture.run_command([str(fixture.mise), 'trust', str(directory / 'mise.toml')])
    fixture.work = project.parent
    startup_paths = fixture.shell_dir, fixture.home / '.zshenv'
    slots = {name: fixture.fixtures / name for name in ('baseline', 'candidate')}
    for slot in slots.values():
        slot.mkdir()

    def park(name):
        for path in startup_paths:
            path.rename(slots[name] / path.name)

    park('candidate')
    archive = fixture.fixtures / 'baseline.tar'
    subprocess.run(['git', 'archive', '-o', str(archive), baseline], cwd=ROOT, check=True)
    fixture.checkout = fixture.fixtures / 'baseline-source'
    fixture.checkout.mkdir()
    subprocess.run(['tar', '-xf', str(archive), '-C', str(fixture.checkout)], check=True)
    fixture.run_installer('zsh')
    # Older baselines kept completion styles in the startup entry point.
    styles = 'runtime/completion/styles.zsh'
    if not (fixture.shell_dir / styles).is_file():
        styles = '.zshrc'
    fixture.redirect_fixture_paths(styles, (('/etc/X11/rgb.txt', f'{fixture.etc}/X11/rgb.txt'),))
    # Isolate the same Homebrew layout in the archived revision as in
    # isolate_startup. Restore the actual macOS architecture probe in both.
    brew_module = 'runtime/integrations/homebrew.zsh'
    fixture.redirect_fixture_paths(brew_module, (('/opt/homebrew', str(fixture.work / 'arm')),
                                                 ('/usr/local', str(fixture.work / 'intel'))))
    candidate_brew = slots['candidate'] / fixture.shell_dir.name / brew_module
    candidate_brew.write_text(candidate_brew.read_text().replace('$(uname -m)', '$(/usr/bin/uname -m)'))
    park('baseline')

    def sample(name, cold=False, trace=False, loader_path=None, expected='0'):
        cache = fixture.plugin_root.parent
        if cold:
            for dump in cache.glob('.zcompdump-dotfiles.*'):
                dump.unlink()
        fixture.mise_log.unlink(missing_ok=True)
        loader_trace = fixture.home / 'startup-trace'
        loader_trace.unlink(missing_ok=True)
        for path in startup_paths:
            (slots[name] / path.name).rename(path)
        try:
            if loader_path is None:
                command = [fixture.zsh, '-dfic', STARTUP, 'benchmark', 'trace' if trace else 'measure']
            else:
                command = [fixture.zsh, '-dfic', LOADER, 'benchmark', str(loader_path),
                           str(LOADER_REPEATS), expected]
            result = fixture.run_command(command)
        finally:
            park(name)
        if loader_path is not None:
            fixture.assertEqual(result.stderr, '')
            return float(result.stdout)
        fixture.assertEqual(loader_trace.read_text().splitlines(),
                            ['paths', 'plugins', 'liquidprompt', 'autosuggestions', 'highlighting'])
        fixture.assertEqual(len(list(cache.glob('.zcompdump-dotfiles.*'))), 1)
        if trace:
            return work_counts(fixture, result, recorded)
        fixture.assertEqual(result.stderr, '')
        return [float(value) for value in result.stdout.splitlines()[0].split()]

    scenarios = {'no-vivid': (False, None, '', ''), 'populated': (False, None, '', '')}
    if args.vivid:
        vivid = Path(args.vivid).resolve(strict=True)
        results = []
        for mode in ('24-bit', '8-bit'):
            data = fixture.run_command([str(vivid), '--color-mode', mode,
                                        'generate', 'catppuccin-mocha']).stdout.rstrip('\n')
            results.append(f'{mode} {data}\n')
        data = ('dotfiles vivid catppuccin-mocha v1\n' + ''.join(results)).encode()
        scenarios.update({
            'vivid-uncached': (True, None, '256', 'fallback'),
            'vivid-indexed': (True, data, '256', 'indexed'),
            'vivid-rgb': (True, data, '16777216', 'rgb'),
            'vivid-corrupt': (True, data + b'corrupt\n', '256', 'fallback'),
        })

    cache_key = {'candidate': 'XDG_DATA_HOME', 'baseline': 'XDG_CACHE_HOME'}
    baseline_colors = git('show', f'{baseline}:zsh/runtime/terminal/colors.zsh') if args.vivid else ''
    if 'XDG_DATA_HOME == /*' in baseline_colors:
        cache_key['baseline'] = 'XDG_DATA_HOME'
    if args.default_paths:
        fixture.env.pop('XDG_CACHE_HOME', None)
        fixture.env.pop('XDG_DATA_HOME', None)
    else:
        fixture.env['XDG_DATA_HOME'] = str(fixture.xdg / 'custom data')
    fixture.env['TEST_BENCH_LEGACY'] = str(int(args.compatibility))

    def prepare(scenario):
        fixture.work = populated_project if scenario == 'populated' else project
        installed, data, colors, mode = scenarios[scenario]
        tool = fixture.bin / 'vivid'
        tool.unlink(missing_ok=True)
        if installed:
            tool.symlink_to(vivid)
        defaults = {'XDG_CACHE_HOME': fixture.home / '.cache', 'XDG_DATA_HOME': fixture.home / '.local/share'}
        paths = {name: Path(fixture.env.get(key, defaults[key])) / 'dotfiles/themes/vivid/ls-colors'
                 for name, key in cache_key.items()}
        for cache in set(paths.values()):
            cache.unlink(missing_ok=True)
            if data:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_bytes(data)
                cache.chmod(0o600)
        fixture.env.update(TEST_BENCH_COLORS=colors, TEST_BENCH_MODE=mode)
        return paths

    version = fixture.run_command([fixture.zsh, '--version']).stdout.strip()
    print(f'{platform.platform()} / {args.os} branch / {version} / {WARMUPS} warm-ups / {SAMPLES} samples per case', flush=True)
    if args.vivid:
        print(f"{fixture.run_command([str(vivid), '--version']).stdout.strip()} / "
              f"{len(scenarios['vivid-rgb'][1])} valid bytes / {len(scenarios['vivid-corrupt'][1])} corrupt bytes / "
              f"{'default' if args.default_paths else 'custom'} XDG paths / "
              f"{'simulated option rejection' if args.compatibility else 'native sysopen'}", flush=True)
    conditions = ('warm', 'cold')
    for scenario in scenarios:
        paths = prepare(scenario)

        def snapshot():
            return {path: (path.read_bytes(), path.stat().st_mtime_ns)
                    for path in set(paths.values()) if path.exists()}

        before = snapshot()
        for condition in conditions:
            samples = {name: [] for name in slots}
            for index in range(WARMUPS + SAMPLES):
                order = tuple(slots) if index % 2 == 0 else tuple(reversed(slots))
                for name in order:
                    measurement = sample(name, cold=condition == 'cold')
                    if index >= WARMUPS:
                        samples[name].append(measurement)
            for phase, base, candidate in zip(('startup', 'first_precmd', 'later_precmd', 'changed_precmd', 'cd_precmd'),
                                              summary(samples['baseline']), summary(samples['candidate'])):
                delta = candidate[0] - base[0]
                print(f'{scenario} {condition} {phase}: '
                      f'{base[0]:.3f} [{base[1][0]:.3f}, {base[1][1]:.3f}] -> '
                      f'{candidate[0]:.3f} [{candidate[1][0]:.3f}, {candidate[1][1]:.3f}] ms '
                      f'({delta:+.3f} ms, {100 * delta / base[0]:+.2f}%, '
                      f'p95 {base[2]:.3f} -> {candidate[2]:.3f} ms)', flush=True)
        if args.loader and scenario != 'no-vivid':
            loader = {name: [] for name in slots}
            expected = '1' if scenarios[scenario][3] == 'fallback' else '0'
            for index in range(LOADER_SAMPLES + WARMUPS):
                order = tuple(slots) if index % 2 == 0 else tuple(reversed(slots))
                for name in order:
                    measurement = sample(name, loader_path=paths[name], expected=expected)
                    if index >= WARMUPS:
                        loader[name].append((measurement,))
            base, = summary(loader['baseline'])
            candidate, = summary(loader['candidate'])
            print(f'{scenario} loader ({LOADER_SAMPLES} × {LOADER_REPEATS}, ms per call): '
                  f'{base[0]:.4f} [{base[1][0]:.4f}, {base[1][1]:.4f}] -> '
                  f'{candidate[0]:.4f} [{candidate[1][0]:.4f}, {candidate[1][1]:.4f}] '
                  f'({candidate[0] - base[0]:+.4f} ms)', flush=True)
        fixture.assertEqual(snapshot(), before)

    # Emit complete argv to the same pipe as xtrace, including arguments
    # containing newlines. Do not wrap mise itself or change its argv[0].
    paths = [path for path in fixture.bin.iterdir() if path.name != 'vivid']
    paths.extend((fixture.home / '.local/bin').iterdir())
    paths.extend(fixture.mise_root.glob('installs/*/*/bin/*'))
    if args.os == 'macos':
        paths.append(brew)
    recorded = record_commands(fixture, paths)
    for scenario in scenarios:
        prepare(scenario)
        recorded.update(record_commands(fixture, [fixture.bin / 'vivid']))
        for condition in conditions:
            counts = {}
            for name in slots:
                counts[name] = sample(name, cold=condition == 'cold', trace=True)
                print(f'{scenario} {condition} {name} work: {json.dumps(counts[name], sort_keys=True)}',
                      flush=True)
                pid = counts[name].pop('pid')
                raw = counts[name]['argv']
                if args.mise != 'absent':
                    fixture.assertTrue(any(row[2:3] == ['hook-env'] for row in raw) or
                                       'mise <hook-env>' in counts[name]['mise_and_deferred_work'])
                counts[name]['argv'] = comparable_trace(raw, pid, expect_pid=args.mise == 'native',
                                                        baseline=name == 'baseline', mise=str(fixture.mise),
                                                        parser=str(parser), uv_bin=tool / 'bin')
                if name == 'baseline':
                    changes = {'mise' + ''.join(f' <{arg}>' for arg in query) for query in QUERIES}
                    counts[name]['mise_and_deferred_work'] = [
                        row.replace('mise ', 'mise <--dry-run> ', 1) if row in changes else row
                        for row in counts[name]['mise_and_deferred_work']]
            fixture.assertEqual(counts['baseline'], counts['candidate'])
            print(f'{scenario} {condition} verified trace: {json.dumps(counts["candidate"]["argv"])}', flush=True)
            fixture.assertEqual(counts['candidate']['compinit'], 1)
            fixture.assertEqual(counts['candidate']['external_commands']['cksum'], 1)
            fixture.assertEqual(counts['candidate']['maintenance_or_external_changes'], 0)
            fixture.assertEqual(counts['candidate']['theme_capability_probes'], 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', help='the revision to compare with HEAD')
    parser.add_argument('--os', choices=('linux', 'macos'), default='linux')
    parser.add_argument('--mise', choices=('legacy', 'absent', 'shims', 'native'), default='legacy')
    parser.add_argument('--binary', help='verified standalone mise 2026.12.14 for --mise native')
    parser.add_argument('--vivid', help='installed vivid binary for real-cache comparisons')
    parser.add_argument('--default-paths', action='store_true', help='use each revision’s default XDG paths')
    parser.add_argument('--compatibility', action='store_true', help='simulate sysopen rejecting nonblock')
    parser.add_argument('--loader', action='store_true', help='also time the vivid file loader in isolation')
    args = parser.parse_args()
    baseline = git('rev-parse', '--verify', '--end-of-options', f'{args.baseline}^{{commit}}')
    candidate = git('rev-parse', 'HEAD')
    if git('status', '--porcelain'):
        parser.error('run from a clean checkout of the candidate commit')
    print(f'baseline {baseline}\ncandidate {candidate}', flush=True)
    fixture = ZshRegression()
    try:
        compare(fixture, baseline, args)
    finally:
        if not fixture.doCleanups():
            raise RuntimeError('benchmark fixture cleanup failed')


if __name__ == '__main__':
    main()
