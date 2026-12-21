"""Select Mocha for the managed Git filter/pager and interactive bat calls."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time

from theme_assets import (DELTA_FEATURE_PATH, DELTA_THEME, MAX_BYTES, ThemeError, absolute,
                          cached, canonical_home, delta_accepts, delta_arguments, delta_has_mocha,
                          fingerprint, home_relative, isolated_probe_env, probe, publish, theme_cache,
                          theme_data, xdg_cache_home)


CAPABILITY_SCHEMA = 2
BAT_DIAGNOSTIC_RETRY = 300
FUNCTIONAL_DELTA = {'navigate', 'line-numbers', 'side-by-side'}
RENDERING_BAT_OPTIONS = {
    '--binary', '--chop-long-lines', '--color', '--decorations', '--diff', '--diff-context',
    '--file-name', '--force-colorization', '--highlight-line', '--italic-text', '--language',
    '--line-range', '--map-syntax', '--nonprintable-notation', '--number', '--pager', '--paging',
    '--plain', '--show-all', '--squeeze-blank', '--strip-ansi', '--style', '--tabs',
    '--terminal-width', '--wrap',
}
BAT_VALUE_OPTIONS = RENDERING_BAT_OPTIONS - {
    '--chop-long-lines', '--diff', '--force-colorization', '--number', '--plain', '--show-all',
    '--squeeze-blank',
}


def installed_executable(name):
    """Return the identity of the first native executable, without testing shims."""
    selected = shutil.which(name)
    if not selected or not os.path.isabs(selected):
        return None
    path = Path(selected)
    real = path.resolve(strict=True)
    home = Path(os.environ['HOME'])
    user_shims = Path(os.environ.get('MISE_SHIMS_DIR') or
                      Path(os.environ.get('MISE_DATA_DIR') or
                           Path(os.environ.get('XDG_DATA_HOME') or home / '.local/share') / 'mise') / 'shims')
    system_shims = Path(os.environ.get('MISE_SYSTEM_DATA_DIR') or '/usr/local/share/mise') / 'shims'
    if ('shims' in path.parts or 'shims' in real.parts or real.name == 'mise' or
            real.name.startswith('mise-') or
            any(parent.resolve() in (path.parent.resolve(), real.parent)
                for parent in (user_shims, system_shims))):
        return None
    info = real.stat()
    mise = shutil.which('mise')
    if mise and os.path.samestat(info, os.stat(mise)):
        return None
    if (not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid()) or
            info.st_mode & 0o7022):
        return None
    # Script wrappers can dispatch to another binary or run an installer.
    with real.open('rb') as binary:
        magic = binary.read(4)
        if not (magic == b'\x7fELF' or magic.hex() in
                {'feedface', 'feedfacf', 'cefaedfe', 'cffaedfe', 'cafebabe', 'cafebabf'}):
            return None
        if fingerprint(os.fstat(binary.fileno())) != fingerprint(info):
            return None
    return (str(path), str(real), fingerprint(info))


def capability_signature(context):
    return hashlib.sha256(repr((CAPABILITY_SCHEMA, context)).encode()).hexdigest()


def read_capability(path):
    existing = cached(path)
    if existing is not None:
        try:
            record = json.loads(existing)
            if (isinstance(record, dict) and type(record.get('compatible')) is bool and
                    isinstance(record.get('identity'), str) and
                    re.fullmatch('[0-9a-f]{64}', record['identity'])):
                fields = set(record) - {'identity', 'compatible'}
                if not fields:
                    return record
                if (fields in ({'binary', 'system_config'}, {'binary', 'system_config', 'checked_at'}) and
                        isinstance(record['binary'], str) and re.fullmatch('[0-9a-f]{64}', record['binary'])):
                    if record['system_config'] is None:
                        checked_at = record.get('checked_at', 0)
                        if not record['compatible'] and type(checked_at) is int and checked_at >= 0:
                            return record
                    elif 'checked_at' not in fields and isinstance(record['system_config'], str):
                        if str(bat_system_path(record['system_config'])) == record['system_config']:
                            return record
        except (ValueError, UnicodeError, RecursionError):
            pass
        return None
    return {}


def save_capability(path, record):
    publish(path, (json.dumps(record, sort_keys=True) + '\n').encode('ascii'))


def capability(path, context, check):
    """Keep one positive or negative observation for each entry point."""
    signature = capability_signature(context)
    existing = read_capability(path)
    if existing and existing.get('identity') == signature:
        return existing['compatible']
    supported = check()
    save_capability(path, {'identity': signature, 'compatible': bool(supported)})
    return existing is not None and supported


def delta_functional():
    # Git and delta need not interpret injected config variables identically.
    # In particular, delta can use a different Git config reader.
    if any(key.startswith(('GIT_CONFIG', 'DELTA_', 'BAT_THEME')) or
           key in ('BAT_OPTS', 'GIT_COMMON_DIR', 'GIT_WORK_TREE') for key in os.environ):
        return None
    git = installed_executable('git')
    if git is None:
        return None
    config = probe([git[1], 'config', '--includes', '--null', '--list'],
                   env=dict(os.environ, MISE_AUTO_INSTALL='false', MISE_OFFLINE='true'))
    if config is None or config and not config.endswith(b'\0'):
        return None
    flags = {}
    for item in config.split(b'\0'):
        key, _, value = item.partition(b'\n')
        if not key.startswith(b'delta.'):
            continue
        name = key.removeprefix(b'delta.').decode('ascii')
        if name not in FUNCTIONAL_DELTA:
            return None
        if value.lower() in (b'', b'true', b'yes', b'on', b'1'):
            flags[name] = True
        elif value.lower() in (b'false', b'no', b'off', b'0'):
            flags[name] = False
        else:
            return None
    return tuple(f'--{name}' if value else f'--{name}=false' for name, value in sorted(flags.items()))


def delta_colors(target, arguments, home):
    if arguments not in ([], ['--color-only']):
        return []
    functional = delta_functional()
    if functional is None:
        return []
    asset = cached(theme_data(home) / DELTA_FEATURE_PATH)
    if asset is None:
        return []
    color_only = bool(arguments)
    options = delta_arguments(asset, color_only)

    def check():
        with tempfile.TemporaryDirectory() as temporary:
            env = isolated_probe_env(temporary)
            return (delta_has_mocha(target[1], env, temporary) and
                    delta_accepts(target[1], options, color_only, env, temporary, functional))

    mode = 'delta-filter' if color_only else 'delta-pager'
    context = (target, hashlib.sha256(asset).hexdigest(), functional)
    path = theme_cache(home) / 'capabilities' / (mode + '.json')
    return options if capability(path, context, check) else []


def bat_rendering(arguments):
    index = 0
    while index < len(arguments):
        value = arguments[index]
        if value == '--':
            return True
        option, equals, _ = value.partition('=')
        if value == 'cache' or value.startswith('-') and value != '-':
            if value in ('-l', '-r'):
                index += 1
                if index >= len(arguments) or arguments[index].startswith('-'):
                    return False
                index += 1
                continue
            if option in BAT_VALUE_OPTIONS:
                if not equals:
                    index += 1
                    if index >= len(arguments) or arguments[index].startswith('-'):
                        return False
            elif option not in RENDERING_BAT_OPTIONS and not re.fullmatch(r'-[nAp]+', value):
                return False
        index += 1
    return True


def bat_config_identity(path):
    # Detect an ambiguous or broken parent even when the leaf is absent.
    for parent in path.parents:
        try:
            info = parent.stat()
        except FileNotFoundError:
            if parent.is_symlink():
                return None
            continue
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.geteuid()) or
                info.st_mode & 0o022 and not (info.st_uid == 0 and info.st_mode & stat.S_ISVTX)):
            return None
    try:
        info = path.lstat()
    except FileNotFoundError:
        return ()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid()) or
            info.st_mode & 0o7022 or info.st_nlink != 1):
        return None
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        if fingerprint(os.fstat(fd)) != fingerprint(info):
            return None
        content = stream.read(MAX_BYTES + 1)
        if len(content) > MAX_BYTES or fingerprint(os.fstat(fd)) != fingerprint(info):
            return None
    for line in content.decode('utf-8').splitlines():
        line = line.strip()
        if line and not line.startswith('#'):
            # These settings are independent of theme selection. Unknown or
            # ambiguous syntax can include a new theme or override mechanism.
            if not re.fullmatch(r'--(?:style|tabs|paging|color|decorations|wrap|italic-text)='
                                r'(?:[-\w,.]+|"[-\w,.]+")', line, flags=re.ASCII):
                return None
    return fingerprint(info)


def bat_system_path(value):
    path = absolute(value)
    if path.name == 'config' and path.parent.name == 'bat':
        return path
    raise ThemeError('invalid system bat configuration path')


def bat_system_config(tool):
    # The bugreport names an absent system file. For a readable file it
    # displays only contents, so that report cannot establish its location.
    with tempfile.TemporaryDirectory() as temporary:
        output = probe([tool, '--no-config', '--diagnostic'], cwd=temporary,
                       env=dict(isolated_probe_env(temporary), LC_ALL='C', PATH=temporary))
    if output is None or output.count(b'\n#### System Config file\n\n') != 1:
        return None
    report = output.split(b'\n#### System Config file\n\n', 1)[1]
    match = re.match(rb"Could not read contents of '(/[^'\r\n]+)': "
                     rb"No such file or directory \(os error 2\)\.\n\n#### Config file\n", report)
    if match:
        try:
            return bat_system_path(os.fsdecode(match[1]))
        except ThemeError:
            return None
    return None


def bat_colors(name, target, arguments, home, cache):
    if (any(key.startswith('BAT_THEME') or key in ('BAT_OPTS', 'BAT_SYNTAXES')
            for key in os.environ) or not bat_rendering(arguments)):
        return []
    config_dir = home_relative(os.environ.get('BAT_CONFIG_DIR') or
                               str(absolute(os.environ.get('XDG_CONFIG_HOME') or str(home / '.config')) / 'bat'),
                               home)
    config_path = home_relative(os.environ.get('BAT_CONFIG_PATH') or str(config_dir / 'config'), home)
    cache_dir = (home_relative(os.environ['BAT_CACHE_PATH'], home)
                 if os.environ.get('BAT_CACHE_PATH') else xdg_cache_home(home) / 'bat')
    if any(key in os.environ and not os.environ[key] for key in ('BAT_CONFIG_DIR', 'BAT_CONFIG_PATH',
                                                                 'BAT_CACHE_PATH')):
        return []
    user_config = bat_config_identity(config_path)
    if user_config is None:
        return []
    # A built custom cache can shadow built-ins. Keep the user's normal
    # resolution when it exists, including an unrecognized custom cache.
    watched = (config_dir / 'themes', cache_dir / 'themes.bin')
    if any(os.path.lexists(path) for path in watched):
        return []

    def check():
        local_env = dict(os.environ, MISE_AUTO_INSTALL='false', MISE_OFFLINE='true')
        configured = probe([target[1], '--config-file'], env=local_env)
        cached_at = probe([target[1], '--cache-dir'], env=local_env)
        if (configured is None or cached_at is None or
                home_relative(os.fsdecode(configured.removesuffix(b'\n')), home) != config_path or
                home_relative(os.fsdecode(cached_at.removesuffix(b'\n')), home) != cache_dir):
            return False
        with tempfile.TemporaryDirectory() as temporary:
            env = isolated_probe_env(temporary)
            themes = probe([target[1], '--no-config', '--list-themes'], env=env, cwd=temporary)
            if themes is None or DELTA_THEME.encode() not in themes.splitlines():
                return False
            sample = b'print("dotfiles")\n'
            output = probe([target[1], '--no-config', '--theme=' + DELTA_THEME, '--color=always',
                            '--paging=never', '--plain', '--language=Python', '-'],
                           env=env, cwd=temporary, data=sample)
            return bool(output and b'\x1b[' in output and
                        re.sub(rb'\x1b\[[0-9;]*m', b'', output) == sample)

    path = cache / 'capabilities' / (name + '.json')
    record = read_capability(path)
    existing = record or {}
    binary = capability_signature(target)
    same_binary = existing.get('binary') == binary
    if same_binary and existing.get('system_config'):
        system_path = Path(existing['system_config'])
    else:
        now = int(time.time())
        if (same_binary and 'checked_at' in existing and
                0 <= now - existing['checked_at'] < BAT_DIAGNOSTIC_RETRY):
            return []
        system_path = bat_system_config(target[1])
        if system_path is None:
            save_capability(path, {'binary': binary, 'system_config': None, 'checked_at': now,
                                   'identity': capability_signature((binary, None)), 'compatible': False})
            return []
    system_config = bat_config_identity(system_path)
    context = (binary, str(config_path), str(cache_dir), user_config, str(system_path), system_config)
    signature = capability_signature(context)
    if existing.get('identity') == signature:
        supported = existing['compatible'] and system_config is not None
    else:
        supported = system_config is not None and check()
        save_capability(path, {'binary': binary, 'system_config': str(system_path),
                               'identity': signature, 'compatible': supported})
    return ['--theme=' + DELTA_THEME] if record is not None and supported else []


def plan(argv):
    selected, name, *arguments = argv
    try:
        target = installed_executable(name)
        if target is None or target[0] != selected:
            return 1
        home = canonical_home()
        options = (delta_colors(target, arguments, home) if name == 'delta' else
                   bat_colors(name, target, arguments, home, theme_cache(home)))
        if not options or installed_executable(name) != target:
            return 1
    except (KeyError, OSError, ValueError, RuntimeError):
        return 1
    print('dotfiles-mocha-v1', *options, 'end', sep='\n')
    return 0
