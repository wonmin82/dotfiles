"""Compare a baseline revision with the checked-out Zsh startup."""

import argparse
from collections import Counter
import json
from pathlib import Path
import platform
import re
import shlex
import statistics
import subprocess

from support import ROOT
from test_zsh import ZshRegression


WARMUPS = 4
SAMPLES = 24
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
[[ $1 != trace ]] || setopt xtrace
typeset -F 9 start=$EPOCHREALTIME
builtin source "$HOME/.zshenv"
readonly _SYSENV_OS=linux _SYSENV_DIST=''
builtin source "$ZDOTDIR/.zshrc"
(( $? == 0 )) || exit 70
typeset -F 9 startup=$EPOCHREALTIME
prompt() { local hook; for hook in $precmd_functions; do $hook; done; }
prompt
typeset -F 9 first=$EPOCHREALTIME
for (( step=0; step<10; ++step )); do prompt; done
typeset -F 9 later=$EPOCHREALTIME
if [[ $1 == trace ]]; then
    builtin source "$ZDOTDIR/.zshrc"
    (( $? == 0 )) || exit 71
    unsetopt xtrace
fi
[[ ${_comps[uv]} == _files && ${_comps[uvx]} == _files ]] || exit 72
case ${TEST_BENCH_MODE-} in
    rgb) [[ $LS_COLORS == *";38;2;"* ]] || exit 73 ;;
    indexed) [[ $LS_COLORS == *";38;5;"* && $LS_COLORS != *";38;2;"* ]] || exit 74 ;;
    fallback) [[ ${LS_COLORS-} != *"di=0;38;"* ]] || exit 75 ;;
esac
print -r -- "$((1000*(startup-start))) $((1000*(first-start))) $((100*(later-first)))"
print -rl -- "${(j: :)precmd_functions}" "${(j: :)chpwd_functions}"
'''


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, text=True).strip()


def summary(samples):
    for values in zip(*samples):
        yield statistics.median(values), statistics.quantiles(values, n=4)[::2]


def work_counts(fixture, result):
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
    counts['external_commands'] = Counter((fixture.home / 'process-trace').read_text().splitlines())
    counts['mise_and_deferred_work'] = Counter(fixture.mise_log.read_text().splitlines())
    counts['precmd'], counts['chpwd'] = result.stdout.splitlines()[1:]
    return counts


def compare(fixture, baseline, vivid=None):
    fixture.setUp()
    fixture.isolate_startup()
    fixture.mise_fixture('legacy', startup=False)
    fixture.mise_parser(log=True)
    tool = fixture.mise_install('uv', '1.0', 'uv', 'uvx', man=False, info=False, completion=False)
    for command in ('uv', 'uvx'):
        (tool / 'bin' / command).write_text(
            f'#!/bin/sh\nprintf "%s\\n" "{command} completion" >> "$TEST_MISE_LOG"\n'
            f'printf "%s\\n" "compdef _files {command}"\n')
    fixture.work = fixture.mise_project(fixture.work / 'project', tool)
    paths = fixture.shell_dir, fixture.home / '.zshenv'
    slots = {name: fixture.fixtures / name for name in ('baseline', 'candidate')}
    for slot in slots.values():
        slot.mkdir()

    def park(name):
        for path in paths:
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
    park('baseline')

    def sample(name, cold=False, trace=False):
        cache = fixture.plugin_root.parent
        if cold:
            for dump in cache.glob('.zcompdump-dotfiles.*'):
                dump.unlink()
        fixture.mise_log.unlink(missing_ok=True)
        loader_trace = fixture.home / 'startup-trace'
        loader_trace.unlink(missing_ok=True)
        for path in paths:
            (slots[name] / path.name).rename(path)
        try:
            result = fixture.run_command([fixture.zsh, '-dfic', STARTUP, 'benchmark',
                                          'trace' if trace else 'measure'])
        finally:
            park(name)
        fixture.assertEqual(loader_trace.read_text().splitlines(),
                            ['paths', 'plugins', 'liquidprompt', 'autosuggestions', 'highlighting'])
        fixture.assertEqual(len(list(cache.glob('.zcompdump-dotfiles.*'))), 1)
        if trace:
            return work_counts(fixture, result)
        fixture.assertEqual(result.stderr, '')
        return [float(value) for value in result.stdout.splitlines()[0].split()]

    scenarios = {'no-vivid': (False, None, '', '')}
    if vivid:
        vivid = Path(vivid).resolve(strict=True)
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

    def prepare(scenario):
        installed, data, colors, mode = scenarios[scenario]
        tool = fixture.bin / 'vivid'
        tool.unlink(missing_ok=True)
        if installed:
            tool.symlink_to(vivid)
        cache = fixture.xdg / 'cache/dotfiles/themes/vivid/ls-colors'
        cache.unlink(missing_ok=True)
        if data:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_bytes(data)
            cache.chmod(0o600)
        fixture.env.update(TEST_BENCH_COLORS=colors, TEST_BENCH_MODE=mode)
        return cache

    version = fixture.run_command([fixture.zsh, '--version']).stdout.strip()
    print(f'{platform.platform()} / {version} / {WARMUPS} warm-ups / {SAMPLES} samples per case', flush=True)
    conditions = ('warm', 'cold')
    for scenario in scenarios:
        cache = prepare(scenario)
        before = (cache.read_bytes(), cache.stat().st_mtime_ns) if cache.exists() else None
        for _ in range(WARMUPS):
            for name in slots:
                sample(name)
        for condition in conditions:
            samples = {name: [] for name in slots}
            for index in range(SAMPLES):
                order = tuple(slots) if index % 2 == 0 else tuple(reversed(slots))
                for name in order:
                    samples[name].append(sample(name, cold=condition == 'cold'))
            for phase, base, candidate in zip(('startup', 'first_precmd', 'later_precmd'),
                                              summary(samples['baseline']), summary(samples['candidate'])):
                delta = candidate[0] - base[0]
                print(f'{scenario} {condition} {phase}: '
                      f'{base[0]:.3f} [{base[1][0]:.3f}, {base[1][1]:.3f}] -> '
                      f'{candidate[0]:.3f} [{candidate[1][0]:.3f}, {candidate[1][1]:.3f}] ms '
                      f'({delta:+.3f} ms, {100 * delta / base[0]:+.2f}%)', flush=True)
        fixture.assertEqual((cache.read_bytes(), cache.stat().st_mtime_ns) if cache.exists() else None, before)

    # Count external commands in separate traced samples so the wrappers and
    # tracing stay out of the timing samples.
    for command in ('cksum', 'cat', 'mkdir', 'uname', 'stty', 'ps', 'grep', 'wc'):
        path = fixture.bin / command
        if path.is_symlink():
            executable = shlex.quote(str(path.readlink()))
            fixture.mock_command(command, f'printf "%s\\n" {command} >> "$HOME/process-trace"\n'
                                          f'exec {executable} "$@"')
    for scenario in scenarios:
        prepare(scenario)
        for condition in conditions:
            counts = {}
            for name in slots:
                (fixture.home / 'process-trace').unlink(missing_ok=True)
                counts[name] = sample(name, cold=condition == 'cold', trace=True)
                print(f'{scenario} {condition} {name} work: {json.dumps(counts[name], sort_keys=True)}',
                      flush=True)
            fixture.assertEqual(counts['baseline'], counts['candidate'])
            fixture.assertEqual(counts['candidate']['compinit'], 1)
            fixture.assertEqual(counts['candidate']['external_commands']['cksum'], 1)
            fixture.assertEqual(counts['candidate']['maintenance_or_external_changes'], 0)
            fixture.assertEqual(counts['candidate']['theme_capability_probes'], 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', help='the revision to compare with HEAD')
    parser.add_argument('--vivid', help='installed vivid binary for real-cache comparisons')
    args = parser.parse_args()
    baseline = git('rev-parse', '--verify', '--end-of-options', f'{args.baseline}^{{commit}}')
    candidate = git('rev-parse', 'HEAD')
    if git('status', '--porcelain'):
        parser.error('run from a clean checkout of the candidate commit')
    print(f'baseline {baseline}\ncandidate {candidate}', flush=True)
    fixture = ZshRegression()
    try:
        compare(fixture, baseline, args.vivid)
    finally:
        if not fixture.doCleanups():
            raise RuntimeError('benchmark fixture cleanup failed')


if __name__ == '__main__':
    main()
