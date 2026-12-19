"""Validate and publish the data consumed by Dotfiles' theme integrations."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import plistlib
import re
import secrets
import signal
import stat
import subprocess
import sys
import tempfile


MAX_BYTES = 131072
UPSTREAM = 'https://raw.githubusercontent.com/catppuccin/'
ITERM_FILENAME = 'catppuccin-mocha.itermcolors'
ITERM_URL = UPSTREAM + 'iterm/main/colors/' + ITERM_FILENAME
ATUIN_NAME = 'catppuccin-mocha-mauve'
ATUIN_MANAGED_NAME = 'dotfiles-' + ATUIN_NAME
ATUIN_FILENAME = ATUIN_MANAGED_NAME + '.toml'
ATUIN_URL = UPSTREAM + 'atuin/main/themes/mocha/' + ATUIN_NAME + '.toml'
DELTA_URL = UPSTREAM + 'delta/main/catppuccin.gitconfig'
DELTA_THEME = 'Catppuccin Mocha'
ITERM_CORE = {f'Ansi {index} Color' for index in range(16)} | {
    'Background Color', 'Foreground Color',
}
ITERM_OPTIONAL = {
    'Bold Color', 'Cursor Color', 'Cursor Text Color', 'Cursor Guide Color',
    'Link Color', 'Selection Color', 'Selected Text Color',
}


class ThemeError(ValueError):
    pass


class Unsupported(Exception):
    pass


def absolute(value):
    if not value.startswith('/') or value.startswith('//') or '..' in value.split('/') or any(
        ord(char) < 32 or ord(char) == 127 for char in value
    ):
        raise ThemeError(f'unsafe path: {value!r}')
    return Path(value)


@contextmanager
def directory(path, create=False):
    """Walk to a directory without following path components through links."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    uid = os.geteuid()
    fd = os.open('/', flags)
    try:
        for part in path.parts[1:]:
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            if (info.st_uid not in (0, uid) or
                    (info.st_mode & 0o022 and not (info.st_uid == 0 and info.st_mode & stat.S_ISVTX))):
                raise ThemeError(f'unsafe directory in {path}: {part}')
        info = os.fstat(fd)
        if info.st_uid != uid or info.st_mode & 0o022:
            raise ThemeError(f'directory must be user-owned and protected: {path}')
        yield fd
    finally:
        os.close(fd)


def fingerprint(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def read_file(parent, name):
    try:
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return None, None
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or
            stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1 or info.st_size > MAX_BYTES):
        raise ThemeError(f'unsafe existing file: {name}')
    identity = fingerprint(info)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=parent), 'rb') as stream:
        if fingerprint(os.fstat(stream.fileno())) != identity:
            raise ThemeError(f'file changed while opening: {name}')
        data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES or fingerprint(os.fstat(stream.fileno())) != identity:
            raise ThemeError(f'file changed while reading: {name}')
    return data, identity


def cached(path):
    try:
        with directory(path.parent) as parent:
            return read_file(parent, path.name)[0]
    except FileNotFoundError:
        return None


def publish(path, data, verify_existing=None):
    if not 0 < len(data) <= MAX_BYTES:
        raise ThemeError('invalid publication size')
    if not os.geteuid():
        raise ThemeError('theme publication requires a regular user')
    with directory(path.parent, create=True) as parent:
        # The advisory lock serializes publishers without persistent lock files.
        fcntl.flock(parent, fcntl.LOCK_EX)
        old, identity = read_file(parent, path.name)
        if old is not None and verify_existing is not None:
            verify_existing(old)
        if old == data:
            return 'unchanged'
        name = f'.dotfiles-theme-{secrets.token_hex(12)}'
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(name, flags, 0o600, dir_fd=parent), 'wb') as output:
            try:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
                # Reopen the directory chain before publication in case it moved.
                with directory(path.parent) as current:
                    before, now = os.fstat(parent), os.fstat(current)
                    if (before.st_dev, before.st_ino) != (now.st_dev, now.st_ino):
                        raise ThemeError(f'destination directory changed: {path.parent}')
                    if identity is None:
                        os.link(name, path.name, src_dir_fd=parent, dst_dir_fd=parent)
                    else:
                        info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                        if fingerprint(info) != identity:
                            raise ThemeError(f'destination changed: {path}')
                        os.replace(name, path.name, src_dir_fd=parent, dst_dir_fd=parent)
            finally:
                try:
                    os.unlink(name, dir_fd=parent)
                except FileNotFoundError:
                    pass
    return 'updated'


def download(curl, url):
    if not curl:
        raise Unsupported('an installed curl is required')
    # Disable user curlrc and redirects. The status suffix also rejects partial
    # and redirect responses on curl versions where --fail only rejects 4xx/5xx.
    arguments = [curl, '-q', '--silent', '--show-error', '--fail', '--proto', '=https',
                 '--connect-timeout', '8', '--max-time', '20', '--max-filesize', str(MAX_BYTES),
                 '--write-out', '\n%{http_code}', '--', url]
    with subprocess.Popen(arguments, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as transfer:
        output = None
        try:
            output = transfer.stdout.read(MAX_BYTES + 5)
        finally:
            if transfer.poll() is None and (output is None or len(output) > MAX_BYTES + 4):
                transfer.kill()
        status = transfer.wait()
    body, _, code = output.rpartition(b'\n')
    if status < 0 and len(output) <= MAX_BYTES + 4:
        raise SystemExit(128 - status)
    if status or code != b'200' or not body or len(body) > MAX_BYTES:
        raise ThemeError('official download failed, was incomplete, or exceeded the size limit')
    return body


def run_tool(arguments, **kwargs):
    result = subprocess.run(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=15, **kwargs)
    if result.returncode < 0:
        raise SystemExit(128 - result.returncode)
    return result


def refresh_ls_colors(args, cache):
    if not args.tool:
        raise Unsupported('vivid executable unavailable')
    with tempfile.TemporaryDirectory() as temporary:
        # Select vivid's built-in theme and built-in filetype database.
        env = dict(os.environ, HOME=temporary, XDG_CONFIG_HOME=temporary, XDG_DATA_HOME=temporary)
        help_text = run_tool([args.tool, '--help'], env=env, stdin=subprocess.DEVNULL)
        if help_text.returncode or not all(word in help_text.stdout
                                           for word in (b'--color-mode', b'24-bit', b'8-bit')):
            raise Unsupported('vivid does not advertise both color modes')
        themes = run_tool([args.tool, 'themes'], env=env, stdin=subprocess.DEVNULL)
        if themes.returncode:
            raise ThemeError('vivid failed to enumerate its built-in themes')
        if b'catppuccin-mocha' not in themes.stdout.splitlines():
            raise Unsupported('vivid has no built-in catppuccin-mocha')
        lines = [b'dotfiles vivid catppuccin-mocha v1']
        for mode, pattern, sgr in [('24-bit', args.rgb, b';38;2;'), ('8-bit', args.indexed, b';38;5;')]:
            result = run_tool([args.tool, '--color-mode', mode, 'generate', 'catppuccin-mocha'],
                              env=env, stdin=subprocess.DEVNULL)
            data = result.stdout.removesuffix(b'\n')
            if (result.returncode or len(data) > MAX_BYTES or sgr not in data or
                    not re.fullmatch(pattern.encode('ascii'), data)):
                raise ThemeError(f'vivid produced invalid {mode} LS_COLORS')
            lines.append(mode.encode('ascii') + b' ' + data)
    return publish(cache / 'ls-colors', b'\n'.join(lines) + b'\n')


def color_components(value):
    required = {'Red Component', 'Green Component', 'Blue Component'}
    if not isinstance(value, dict) or not required <= value.keys() or value.keys() - (
        required | {'Alpha Component', 'Color Space'}
    ):
        raise ThemeError('invalid iTerm2 color dictionary')
    space = value.get('Color Space', 'Calibrated')
    numbers = tuple(value.get(key, 1) for key in
                    ('Red Component', 'Green Component', 'Blue Component', 'Alpha Component'))
    if space not in ('sRGB', 'Calibrated', 'P3') or not all(
        type(number) in (int, float) and 0 <= number <= 1 for number in numbers
    ):
        raise ThemeError('invalid iTerm2 color components or color space')
    return space, numbers


def iterm_colors(data):
    class UniqueKeys(dict):
        def __setitem__(self, key, value):
            if key in self:
                raise ThemeError(f'duplicate iTerm2 key: {key!r}')
            super().__setitem__(key, value)

    if b'<!ENTITY' in data.upper():
        raise ThemeError('iTerm2 preset contains an entity declaration')
    try:
        colors = plistlib.loads(data, dict_type=UniqueKeys)
    except Exception as error:
        raise ThemeError('invalid iTerm2 preset plist') from error
    if (not isinstance(colors, dict) or not ITERM_CORE <= colors.keys() or
            colors.keys() - (ITERM_CORE | ITERM_OPTIONAL)):
        raise ThemeError('iTerm2 preset is missing core colors or contains unrelated settings')
    return {key: color_components(value) for key, value in colors.items()}


def prepare_iterm(cache, curl, refresh=False):
    path = cache / 'themes' / 'iterm2' / ITERM_FILENAME
    if not refresh:
        existing = cached(path)
        if existing is not None:
            try:
                return iterm_colors(existing), 'cached'
            except ThemeError:
                pass
    data = download(curl, ITERM_URL)
    colors = iterm_colors(data)
    return colors, publish(path, data)


def iterm_available(home):
    if sys.platform != 'darwin':
        return False
    if any((directory / name / 'Contents/Info.plist').is_file()
           for directory in (Path('/Applications'), home / 'Applications')
           for name in ('iTerm.app', 'iTerm2.app')):
        return True
    result = run_tool(['/usr/bin/pgrep', '-x', '-u', str(os.geteuid()), 'iTerm2'],
                      stdin=subprocess.DEVNULL)
    return result.returncode == 0


ATUIN_CORE_COLORS = {
    'AlertInfo', 'AlertWarn', 'AlertError', 'Annotation', 'Base', 'Guidance', 'Important', 'Title',
}
ATUIN_COLOR_KEYS = ATUIN_CORE_COLORS | {
    'Muted', 'SyntaxCommand', 'SyntaxFlag', 'SyntaxString', 'SyntaxVariable',
    'SyntaxOperator', 'SyntaxComment',
}
HEX_COLOR = r'#[0-9a-fA-F]{6}'


def atuin_theme(data, tomllib):
    theme = tomllib.loads(data.decode('utf-8'))
    if set(theme) != {'theme', 'colors'}:
        raise ThemeError('unexpected Atuin TOML sections')
    definition, colors = theme['theme'], theme['colors']
    if (not isinstance(definition, dict) or definition.get('name') != ATUIN_NAME or
            definition.keys() - {'name', 'parent'} or
            definition.get('parent', 'default') not in ('default', 'marine', 'autumn')):
        raise ThemeError('invalid Atuin theme name or unsupported parent')
    if (not isinstance(colors, dict) or not ATUIN_CORE_COLORS <= colors.keys() or
            colors.keys() - ATUIN_COLOR_KEYS or not all(
                isinstance(color, str) and re.fullmatch(HEX_COLOR, color) for color in colors.values()
            )):
        raise ThemeError('invalid Atuin theme colors')
    data = ['[theme]', f'name = "{ATUIN_MANAGED_NAME}"']
    if 'parent' in definition:
        data.append(f'parent = "{definition["parent"]}"')
    data.extend(('', '[colors]'))
    data.extend(f'{key} = "{value}"' for key, value in sorted(colors.items()))
    return ('\n'.join(data) + '\n').encode('ascii')


def atuin_theme_dir(home, modern):
    def override(name, *, allow_empty=False):
        value = os.environ.get(name)
        return absolute(value) if value is not None and (value or not allow_empty) else None

    def present(path):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise ThemeError(f'ambiguous Atuin theme directory: {path}')
        return path.is_dir()

    config = override('ATUIN_CONFIG_DIR')
    if not modern:
        theme = override('ATUIN_THEME_DIR')
        legacy = (override('XDG_CONFIG_HOME', allow_empty=True) or home / '.config') / 'atuin' / 'themes'
        return theme or (config / 'themes' if config else legacy)
    if custom_home := override('ATUIN_HOME'):
        return custom_home / 'themes'
    standard = home / '.atuin' / 'themes'
    if present(standard):
        return standard
    if theme := override('ATUIN_THEME_DIR', allow_empty=True):
        return theme
    legacy = (override('XDG_CONFIG_HOME', allow_empty=True) or home / '.config') / 'atuin' / 'themes'
    for candidate in (config / 'themes' if config else None, legacy):
        if candidate and present(candidate):
            return candidate
    return standard


def atuin_owned(content):
    marker, _, payload = content.partition(b'\n')
    if marker != b'# Dotfiles theme content: ' + hashlib.sha256(payload).hexdigest().encode('ascii'):
        raise ThemeError('existing Atuin theme was edited or has unknown ownership')


def refresh_atuin(args, home):
    if not args.tool:
        raise Unsupported('Atuin executable unavailable')
    try:
        import tomllib
    except ImportError as error:
        raise Unsupported('Python 3.11+ is required for Atuin TOML validation') from error
    version = run_tool([args.tool, '--version'], stdin=subprocess.DEVNULL)
    parsed = re.fullmatch(rb'atuin 18\.(\d+)\.\d+(?: \([a-zA-Z0-9_]+\))?\s*', version.stdout)
    if version.returncode or not parsed or not 18 <= (minor := int(parsed[1])) <= 29:
        raise Unsupported('Atuin version has no verified theme schema/search path')
    # Atuin 18.18–18.29 provides default, autumn and marine, with no built-in Mocha Mauve.
    path = atuin_theme_dir(home, minor >= 24) / ATUIN_FILENAME
    existing = cached(path)
    if existing is not None:
        atuin_owned(existing)
    data = atuin_theme(download(args.curl, ATUIN_URL), tomllib)
    # The local name avoids the official filename a user may already manage.
    # Keep ownership evidence in the same publication unit as the consumer data.
    payload = b'# Dotfiles theme content: ' + hashlib.sha256(data).hexdigest().encode() + b'\n' + data
    result = publish(path, payload, atuin_owned)
    return f'{result} {path} (theme name: {ATUIN_MANAGED_NAME})'


DELTA_FLAVORS = dict(latte='Latte', frappe='Frappe', macchiato='Macchiato', mocha='Mocha')
DELTA_STYLES = {
    'commit-decoration-style', 'file-decoration-style', 'file-style', 'hunk-header-decoration-style',
    'hunk-header-file-style', 'hunk-header-line-number-style', 'hunk-header-style',
    'line-numbers-left-style', 'line-numbers-minus-style', 'line-numbers-plus-style',
    'line-numbers-right-style', 'line-numbers-zero-style',
    'minus-emph-style', 'minus-style', 'plus-emph-style', 'plus-style',
}
DELTA_STYLE_WORDS = set(
    'bold box ul file line-number syntax black red green yellow blue purple magenta cyan white'.split()
)


def delta_style(value):
    tokens = value.split()
    return 0 < len(tokens) <= 8 and all(
        token in DELTA_STYLE_WORDS or re.fullmatch(HEX_COLOR, token) for token in tokens
    )


def delta_value(flavor, key, value):
    if not value or not value.replace('\t', ' ').isprintable():
        return False
    if key in DELTA_STYLES:
        return delta_style(value)
    if key == 'map-styles':
        pairs = [pair.split('=>') for pair in value.split(',')]
        return (1 <= len(pairs) <= 16 and all(
            len(pair) == 2 and all(delta_style(style) for style in pair) for pair in pairs
        ) and len({tuple(pair[0].split()) for pair in pairs}) == len(pairs))
    if key == 'syntax-theme':
        return value == f'Catppuccin {DELTA_FLAVORS[flavor]}'
    if key == 'blame-palette':
        colors = value.split()
        return 1 <= len(colors) <= 16 and all(re.fullmatch(HEX_COLOR, color) for color in colors)
    return key == ('light' if flavor == 'latte' else 'dark') and value == 'true'


def delta_entries(git, data):
    parsed = run_tool([git, 'config', '--no-includes', '--file', '-', '--null', '--list'],
                      input=data, cwd='/', env=git_environment())
    if parsed.returncode or not parsed.stdout.endswith(b'\0'):
        raise ThemeError('invalid Git config data')
    entries = {}
    for item in parsed.stdout[:-1].decode('utf-8').split('\0'):
        key, _, value = item.partition('\n')
        if key in entries:
            raise ThemeError(f'duplicate delta setting: {key!r}')
        entries[key] = value
    return entries


def git_environment():
    env = {name: value for name, value in os.environ.items()
           if not name.startswith(('GIT_', 'BAT_', 'DELTA_'))}
    return dict(env, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null')


def delta_feature(git, data):
    flavors = b'|'.join(name.encode() for name in DELTA_FLAVORS)
    header = rb'\[delta[ \t]+"catppuccin-(' + flavors + rb')"\][ \t]*(?:[#;].*)?'
    sections = set()
    for line in data.splitlines():
        line = line.strip()
        if line.startswith(b'['):
            match = re.fullmatch(header, line)
            if not match or match[1] in sections:
                raise ThemeError('forbidden or duplicate delta section')
            sections.add(match[1])
    if sections != set(flavors.split(b'|')):
        raise ThemeError('missing official delta flavors')
    entries = delta_entries(git, data)
    validated = {flavor: {} for flavor in DELTA_FLAVORS}
    for name, value in entries.items():
        match = re.fullmatch(r'delta\.catppuccin-([a-z]+)\.([a-z-]+)', name)
        if not match or match[1] not in validated or not delta_value(match[1], match[2], value):
            raise ThemeError(f'unsupported delta setting or value: {name!r}')
        validated[match[1]][match[2]] = ' '.join(value.split())
    for flavor, values in validated.items():
        required = {'syntax-theme', 'plus-style', 'minus-style',
                    'light' if flavor == 'latte' else 'dark'}
        if not required <= values.keys():
            raise ThemeError(f'delta theme has missing fields: {flavor}')
    mocha = validated['mocha']
    # The validated token grammar excludes quote, backslash, and control bytes.
    data = ('[delta "catppuccin-mocha"]\n' +
            ''.join(f'\t{key} = "{value}"\n' for key, value in sorted(mocha.items()))).encode()
    if delta_entries(git, data) != {f'delta.catppuccin-mocha.{key}': value
                                    for key, value in mocha.items()}:
        raise ThemeError('prepared delta feature did not round-trip through Git')
    return data


def refresh_delta(args, cache):
    if not args.tool or not args.git:
        raise Unsupported('installed delta and Git executables are required')
    with tempfile.TemporaryDirectory() as temporary:
        env = dict(git_environment(), HOME=temporary, XDG_CONFIG_HOME=temporary,
                   XDG_CACHE_HOME=temporary, XDG_DATA_HOME=temporary)
        themes = run_tool([args.tool, '--no-gitconfig', '--list-syntax-themes'],
                          stdin=subprocess.DEVNULL, cwd=temporary, env=env)
        if themes.returncode or not any(line.split(b'\t')[-1].strip() == DELTA_THEME.encode()
                                        for line in themes.stdout.splitlines()):
            raise Unsupported('delta has no verified built-in Catppuccin Mocha syntax theme')
        data = delta_feature(args.git, download(args.curl, DELTA_URL))
        config = Path(temporary) / 'config'
        config.write_bytes(data)
        env['GIT_CONFIG_GLOBAL'] = str(config)
        sample = b'diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-print(1)\n+print(2)\n'
        checked = run_tool([args.tool, '--paging=never', '--features=catppuccin-mocha',
                            '--color-only'], input=sample, cwd=temporary, env=env)
        if checked.returncode or checked.stderr or not all(
            fragment in checked.stdout for fragment in (b'print', b'@@')
        ):
            raise ThemeError('delta could not consume the prepared feature')
    path = cache / 'themes' / 'delta' / 'catppuccin-mocha.gitconfig'
    return f'{publish(path, data)} {path} (manual feature selection)'


def terminate(signum, _frame):
    raise SystemExit(128 + signum)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', choices=('lscolors', 'iterm2', 'atuin', 'delta'))
    parser.add_argument('data_dir')
    parser.add_argument('--tool', default='')
    parser.add_argument('--curl', default='')
    parser.add_argument('--git', default='')
    parser.add_argument('--rgb')
    parser.add_argument('--indexed')
    args = parser.parse_args()
    for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, terminate)
    try:
        home = absolute(os.environ['HOME'])
        cache = absolute(args.data_dir) / 'cache'
        if args.target == 'lscolors':
            result = refresh_ls_colors(args, cache)
        elif args.target == 'iterm2':
            if not iterm_available(home):
                raise Unsupported('an installed or running local iTerm2 could not be found')
            _, result = prepare_iterm(cache, args.curl, refresh=True)
        elif args.target == 'atuin':
            result = refresh_atuin(args, home)
        else:
            result = refresh_delta(args, cache)
    except Unsupported as error:
        print(f'{args.target}: skipped: {error}')
        return 0
    except (KeyError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(f'{args.target}: refresh failed: {error}', file=sys.stderr)
        return 1
    print(f'{args.target}: {result}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
