"""Validate and publish the data consumed by Dotfiles' theme integrations."""

from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import re
import secrets
import selectors
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import time


MAX_BYTES = 131072
UPSTREAM = 'https://raw.githubusercontent.com/catppuccin/'
ITERM_FILENAME = 'catppuccin-mocha.itermcolors'
ITERM_PRESET_PATH = Path('iterm2') / ITERM_FILENAME
ITERM_URL = UPSTREAM + 'iterm/main/colors/' + ITERM_FILENAME
ATUIN_NAME = 'catppuccin-mocha-mauve'
ATUIN_MANAGED_NAME = 'dotfiles-' + ATUIN_NAME
ATUIN_FILENAME = ATUIN_MANAGED_NAME + '.toml'
# Exact base template: common/.config/atuin/config.toml.
ATUIN_CONFIG_DIGEST = 'd038a8d968395beb57af7d3b2bcf1c486c4da364014ee5a28f7118a7305c5ebf'
ATUIN_SELECTION = f'\n[theme]\nname = "{ATUIN_MANAGED_NAME}"\n'.encode('ascii')
ATUIN_URL = UPSTREAM + 'atuin/main/themes/mocha/' + ATUIN_NAME + '.toml'
DELTA_URL = UPSTREAM + 'delta/main/catppuccin.gitconfig'
DELTA_THEME = 'Catppuccin Mocha'
MC_NAME = 'dotfiles-catppuccin'
MC_URL = UPSTREAM + 'mc/main/catppuccin.ini'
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


def protected_directory(info):
    return (info.st_uid in (0, os.geteuid()) and
            (not info.st_mode & 0o022 or info.st_uid == 0 and info.st_mode & stat.S_ISVTX))


def canonical_home():
    """Verify HOME's aliases; subsequent paths still use no-follow traversal."""
    home = absolute(os.environ['HOME'])
    pending = list(home.parts[1:])
    path = Path('/')
    links = []
    while pending:
        child = path / pending.pop(0)
        info = child.lstat()
        if stat.S_ISLNK(info.st_mode):
            if info.st_uid not in (0, os.geteuid()) or len(links) >= 16:
                raise ThemeError('untrusted HOME alias')
            links.append((child, fingerprint(info)))
            target = absolute(os.path.normpath(path / os.readlink(child)))
            pending = list(target.parts[1:]) + pending
            path = Path('/')
        elif stat.S_ISDIR(info.st_mode) and protected_directory(info):
            path = child
        else:
            raise ThemeError('untrusted HOME directory')
    with directory(path) as fd:
        if (fingerprint(home.stat()) != fingerprint(os.fstat(fd)) or
                any(fingerprint(link.lstat()) != identity for link, identity in links)):
            raise ThemeError('HOME changed during verification')
    return path


def home_relative(value, home):
    path = absolute(value)
    try:
        return home / path.relative_to(absolute(os.environ['HOME']))
    except ValueError:
        return path


def xdg_cache_home(home):
    value = os.environ.get('XDG_CACHE_HOME', '')
    return home_relative(value, home) if value.startswith('/') else home / '.cache'


def theme_cache(home):
    return xdg_cache_home(home) / 'dotfiles'


def theme_data(home):
    value = os.environ.get('XDG_DATA_HOME', '')
    root = home_relative(value, home) if value.startswith('/') else home / '.local/share'
    return root / 'dotfiles/themes'


@contextmanager
def directory(path, create=False, *, system=False):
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
            if not protected_directory(info):
                raise ThemeError(f'unsafe directory in {path}: {part}')
        info = os.fstat(fd)
        if info.st_uid not in ((0, uid) if system else (uid,)) or info.st_mode & 0o022:
            raise ThemeError(f'unsafe directory owner or permissions: {path}')
        yield fd
    finally:
        os.close(fd)


def fingerprint(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def read_file(parent, name, *, config=False, system=False):
    try:
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return None, None
    mode = stat.S_IMODE(info.st_mode)
    safe_mode = not mode & 0o7022 if config else mode == 0o600
    owners = (0, os.geteuid()) if system else (os.geteuid(),)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid not in owners or
            not safe_mode or info.st_nlink != 1 or info.st_size > MAX_BYTES):
        raise ThemeError(f'unsafe existing file: {name}')
    identity = fingerprint(info)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        with os.fdopen(os.open(name, flags, dir_fd=parent), 'rb') as stream:
            if fingerprint(os.fstat(stream.fileno())) != identity:
                raise ThemeError(f'file changed while opening: {name}')
            data = stream.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES or fingerprint(os.fstat(stream.fileno())) != identity:
                raise ThemeError(f'file changed while reading: {name}')
        if fingerprint(os.stat(name, dir_fd=parent, follow_symlinks=False)) != identity:
            raise ThemeError(f'file changed after reading: {name}')
    except FileNotFoundError as error:
        raise ThemeError(f'file disappeared while reading: {name}') from error
    return data, identity


def cached(path):
    try:
        with directory(path.parent) as parent:
            opened = os.fstat(parent)
            data, identity = read_file(parent, path.name)
    except FileNotFoundError:
        return None
    with directory(path.parent) as current:
        if not os.path.samestat(os.fstat(current), opened):
            raise ThemeError(f'directory changed while reading: {path.parent}')
        if identity is not None and fingerprint(os.stat(path.name, dir_fd=current,
                                                       follow_symlinks=False)) != identity:
            raise ThemeError(f'file changed after reading: {path}')
    return data


ANY_ASSET = object()


def publish(path, data, verify_existing=None, *, replace_config=ANY_ASSET, before_replace=None):
    if not 0 < len(data) <= MAX_BYTES:
        raise ThemeError('invalid publication size')
    if not os.geteuid():
        raise ThemeError('theme publication requires a regular user')
    config = replace_config is not ANY_ASSET
    with directory(path.parent, create=not config or replace_config is None) as parent:
        # The advisory lock serializes publishers without persistent lock files.
        fcntl.flock(parent, fcntl.LOCK_EX)
        old, identity = read_file(parent, path.name, config=config)
        if config and identity != replace_config:
            raise ThemeError(f'configuration changed: {path}')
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
                original = None
                if config and identity is not None:
                    original = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                    if fingerprint(original) != identity:
                        raise ThemeError(f'configuration changed: {path}')
                    os.fchown(output.fileno(), -1, original.st_gid)
                    os.fchmod(output.fileno(), stat.S_IMODE(original.st_mode))
                os.fsync(output.fileno())
                if before_replace is not None:
                    before_replace(original)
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


def probe(arguments, *, data=None, timeout=3, ok_statuses=(0,), propagate_signal=False, **kwargs):
    """Bound both streams and time without attaching to the caller's stdin."""
    deadline = time.monotonic() + timeout
    with subprocess.Popen(arguments, stdin=subprocess.PIPE if data else subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs) as process:
        try:
            if data:
                try:
                    process.stdin.write(data)
                    process.stdin.close()
                except BrokenPipeError:
                    return None
            outputs = {process.stdout: bytearray(), process.stderr: bytearray()}
            with selectors.DefaultSelector() as readers:
                for stream in outputs:
                    readers.register(stream, selectors.EVENT_READ)
                while readers.get_map():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return None
                    for key, _ in readers.select(remaining):
                        chunk = os.read(key.fd, 4096)
                        output = outputs[key.fileobj]
                        if not chunk:
                            readers.unregister(key.fileobj)
                        elif len(output) + len(chunk) > MAX_BYTES:
                            return None
                        else:
                            output.extend(chunk)
            status = process.wait(timeout=max(0, deadline - time.monotonic()))
            if status < 0 and propagate_signal:
                raise SystemExit(128 - status)
            if status not in ok_statuses:
                return None
            if outputs[process.stderr]:
                return None
            return bytes(outputs[process.stdout])
        except subprocess.TimeoutExpired:
            return None
        finally:
            if process.poll() is None:
                process.kill()


def refresh_ls_colors(args, themes):
    if not args.tool:
        raise Unsupported('vivid executable unavailable')
    with tempfile.TemporaryDirectory() as temporary:
        # Select vivid's built-in theme and built-in filetype database.
        env = dict(os.environ, HOME=temporary, XDG_CONFIG_HOME=temporary, XDG_DATA_HOME=temporary)
        help_text = run_tool([args.tool, '--help'], env=env, stdin=subprocess.DEVNULL)
        if help_text.returncode or not all(word in help_text.stdout
                                           for word in (b'--color-mode', b'24-bit', b'8-bit')):
            raise Unsupported('vivid does not advertise both color modes')
        theme_list = run_tool([args.tool, 'themes'], env=env, stdin=subprocess.DEVNULL)
        if theme_list.returncode:
            raise ThemeError('vivid failed to enumerate its built-in themes')
        if b'catppuccin-mocha' not in theme_list.stdout.splitlines():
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
    return publish(themes / 'vivid/ls-colors', b'\n'.join(lines) + b'\n')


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
    import plistlib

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


def prepare_iterm(themes, curl, refresh=False):
    path = themes / ITERM_PRESET_PATH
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
    result = run_tool(['/usr/bin/pgrep', '-a', '-x', '-u', str(os.geteuid()), 'iTerm2'],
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


def atuin_theme(data, tomllib, name=ATUIN_NAME):
    theme = tomllib.loads(data.decode('utf-8'))
    if set(theme) != {'theme', 'colors'}:
        raise ThemeError('unexpected Atuin TOML sections')
    definition, colors = theme['theme'], theme['colors']
    if (not isinstance(definition, dict) or definition.get('name') != name or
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
        return home_relative(value, home) if value is not None and (value or not allow_empty) else None

    def present(path):
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise ThemeError(f'ambiguous Atuin theme directory: {path}')
        return path.is_dir()

    if not modern:
        if theme := override('ATUIN_THEME_DIR'):
            return theme
        if config := override('ATUIN_CONFIG_DIR'):
            return config / 'themes'
        return (override('XDG_CONFIG_HOME', allow_empty=True) or home / '.config') / 'atuin' / 'themes'
    if custom_home := override('ATUIN_HOME', allow_empty=True):
        return custom_home / 'themes'
    standard = home / '.atuin' / 'themes'
    if present(standard):
        return standard
    if theme := override('ATUIN_THEME_DIR', allow_empty=True):
        return theme
    if (config := override('ATUIN_CONFIG_DIR', allow_empty=True)) and present(config / 'themes'):
        return config / 'themes'
    legacy = (override('XDG_CONFIG_HOME', allow_empty=True) or home / '.config') / 'atuin' / 'themes'
    return legacy if present(legacy) else standard


def atuin_owned(content):
    marker, _, payload = content.partition(b'\n')
    if marker != b'# Dotfiles theme content: ' + hashlib.sha256(payload).hexdigest().encode('ascii'):
        raise ThemeError('existing Atuin theme was edited or has unknown ownership')


def atuin_config_path(home, modern):
    def override(name):
        value = os.environ.get(name)
        return home_relative(value, home) if value is not None else None

    def exists(path):
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ThemeError(f'ambiguous Atuin configuration: {path}')
        return path.is_file()

    if config := override('ATUIN_CONFIG_DIR'):
        return config / 'config.toml'
    default_legacy = home / '.config/atuin/config.toml'
    if modern:
        if custom := override('ATUIN_HOME'):
            return custom / 'config.toml'
        standard = home / '.atuin/config.toml'
        if exists(standard):
            return standard
    xdg = os.environ.get('XDG_CONFIG_HOME')
    legacy = home_relative(xdg, home) / 'atuin/config.toml' if xdg else default_legacy
    if not modern or exists(legacy) or exists(default_legacy):
        return legacy
    return standard


def validated_atuin_asset(path, tomllib):
    data = cached(path)
    if data is None:
        raise ThemeError('managed Atuin theme is missing')
    atuin_owned(data)
    payload = data.partition(b'\n')[2]
    if atuin_theme(payload, tomllib, ATUIN_MANAGED_NAME) != payload:
        raise ThemeError('managed Atuin theme does not match its validated format')


def installed_atuin_selection(args, home):
    target = home_relative(args.install_atuin_config, home)
    selected = False
    try:
        with directory(target.parent) as parent:
            content, _ = read_file(parent, target.name, config=True)
        selected = bool(content and content.endswith(ATUIN_SELECTION) and
                        hashlib.sha256(content[:-len(ATUIN_SELECTION)]).hexdigest() == ATUIN_CONFIG_DIGEST)
    except FileNotFoundError:
        pass
    except (OSError, ThemeError):
        return 1

    try:
        import tomllib

        modern = get_atuin_family(args.tool) == 'modern'
        if target != atuin_config_path(home, modern) or (
            'ATUIN_THEME__NAME' in os.environ and not selected
        ):
            raise Unsupported('Atuin selection is inapplicable')
        validated_atuin_asset(atuin_theme_dir(home, modern) / ATUIN_FILENAME, tomllib)
    except (ImportError, OSError, Unsupported, ValueError, subprocess.TimeoutExpired):
        if selected:
            sys.stdout.buffer.write(ATUIN_SELECTION)
            return 3
        return 1
    sys.stdout.buffer.write(ATUIN_SELECTION)
    return 0


def backup_theme_config(home, path, data, original):
    root = home / '.dotfiles-backup'
    with directory(root, create=True) as parent:
        if stat.S_IMODE(os.fstat(parent).st_mode) != 0o700:
            raise ThemeError(f'backup directory must have mode 0700: {root}')
        run = 'run.' + secrets.token_hex(12)
        os.mkdir(run, 0o700, dir_fd=parent)
        fd = os.open(run, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            flags = os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            with os.fdopen(os.open(path.name, os.O_RDWR | flags, 0o600, dir_fd=fd), 'w+b') as copy:
                copy.write(data)
                copy.flush()
                os.fchown(copy.fileno(), -1, original.st_gid)
                os.fchmod(copy.fileno(), stat.S_IMODE(original.st_mode))
                os.utime(copy.fileno(), ns=(original.st_atime_ns, original.st_mtime_ns))
                os.fsync(copy.fileno())
                copy.seek(0)
                info = os.fstat(copy.fileno())
                if (copy.read() != data or info.st_uid != original.st_uid or
                        info.st_gid != original.st_gid or info.st_mode != original.st_mode or
                        info.st_mtime_ns != original.st_mtime_ns):
                    raise ThemeError(f'could not verify configuration backup in {root / run}')
            with os.fdopen(os.open('manifest.txt', os.O_WRONLY | flags, 0o600, dir_fd=fd), 'w') as manifest:
                location = root / run / path.name
                manifest.write('type\toriginal (shell quoted)\tbackup (shell quoted)\n')
                manifest.write(f'file\t{shlex.quote(str(path))}\t{shlex.quote(str(location))}\n')
                manifest.flush()
                os.fsync(manifest.fileno())
        finally:
            os.close(fd)
    return location


def activate_atuin(home, modern, theme, payload):
    if 'ATUIN_THEME__NAME' in os.environ:
        return 'ATUIN_THEME__NAME preserved', False
    try:
        path = atuin_config_path(home, modern)
        with directory(path.parent) as parent:
            config, identity = read_file(parent, path.name, config=True)
    except (OSError, ThemeError) as error:
        return f'configuration was not eligible for automatic selection ({error})', False
    if config is None:
        return 'configuration missing', False
    base = config[:-len(ATUIN_SELECTION)] if config.endswith(ATUIN_SELECTION) else config
    if hashlib.sha256(base).hexdigest() != ATUIN_CONFIG_DIGEST:
        return 'existing user configuration preserved', False
    if base != config:
        return 'managed theme already selected', False

    def prepare_replacement(original):
        location = backup_theme_config(home, path, config, original)
        print(f'atuin: verified configuration backup: {location}', flush=True)
        if (atuin_config_path(home, modern) != path or
                atuin_theme_dir(home, modern) / ATUIN_FILENAME != theme or cached(theme) != payload):
            raise ThemeError('active configuration path or verified theme changed')

    publish(path, base + ATUIN_SELECTION, replace_config=identity, before_replace=prepare_replacement)
    return f'managed theme activated in {path}', True


def atuin_theme_family(version):
    # Match the numeric components and suffixes in the Bash installer.
    parsed = re.fullmatch(
        rb'atuin[ \t]+([0-9]{1,9})\.([0-9]{1,9})\.[0-9]{1,9}'
        rb'(-[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?(\+[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?'
        rb'([ \t]+\(([0-9a-fA-F]+|NO_GIT)\))?[ \t]*', version.rstrip(b'\n'))
    if not parsed or (family := (int(parsed[1]), int(parsed[2]))) < (18, 18):
        raise Unsupported('Atuin version has no verified theme schema/search path')
    return 'modern' if family >= (18, 24) else 'legacy'


def get_atuin_family(tool):
    if not tool:
        raise Unsupported('Atuin executable unavailable')
    version = run_tool([tool, '--version'], stdin=subprocess.DEVNULL)
    if version.returncode:
        raise Unsupported('Atuin version query failed')
    return atuin_theme_family(version.stdout)


def refresh_atuin(args, home):
    try:
        import tomllib
    except ImportError as error:
        raise Unsupported('Python 3.11+ is required for Atuin TOML validation') from error
    modern = get_atuin_family(args.tool) == 'modern'
    path = atuin_theme_dir(home, modern) / ATUIN_FILENAME
    existing = cached(path)
    if existing is not None:
        atuin_owned(existing)
    data = atuin_theme(download(args.curl, ATUIN_URL), tomllib)
    # The local name avoids the official filename a user may already manage.
    # Keep ownership evidence in the same publication unit as the consumer data.
    payload = b'# Dotfiles theme content: ' + hashlib.sha256(data).hexdigest().encode() + b'\n' + data
    result = publish(path, payload, atuin_owned)
    prepared = f'theme asset {result} {path}'
    try:
        selection, changed = activate_atuin(home, modern, path, payload)
    except (OSError, ThemeError) as error:
        raise ThemeError(f'{prepared}; configuration activation failed: {error}') from error
    args.outcome = 'updated' if changed else result
    return f'{prepared}; {selection}'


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


DELTA_FEATURE_PATH = Path('delta/catppuccin-mocha.gitconfig')
DELTA_SAMPLE = (b'diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n'
                b'@@ -1,2 +1,2 @@\n-print(1)\n+print(2)\n x = 3\n'
                b'@@ -9 +9 @@\n-print(4)\n+print(5)\n')
DELTA_FILTER_STYLES = {'minus-style', 'minus-emph-style', 'plus-style', 'plus-emph-style',
                       'syntax-theme', 'dark'}


def delta_arguments(data, color_only=False):
    # Runtime accepts the exact, quoted format generated by delta_feature.
    header, *lines = data.decode('ascii').split('\n')
    settings = {}
    if header != '[delta "catppuccin-mocha"]' or not lines or lines.pop() != '':
        raise ThemeError('invalid prepared delta feature section')
    for line in lines:
        entry = re.fullmatch(r'\t([a-z-]+) = "([^"]+)"', line)
        if not entry or entry[1] in settings or not delta_value('mocha', entry[1], entry[2]):
            raise ThemeError('invalid prepared delta feature entry')
        settings[entry[1]] = ' '.join(entry[2].split())
    if not {'dark', 'syntax-theme', 'plus-style', 'minus-style'} <= settings.keys():
        raise ThemeError('incomplete prepared delta feature')
    return [f'--{key}' if key == 'dark' else f'--{key}={value}'
            for key, value in settings.items() if not color_only or key in DELTA_FILTER_STYLES]


def delta_has_mocha(tool, env, directory):
    themes = probe([tool, '--no-gitconfig', '--list-syntax-themes'], cwd=directory, env=env)
    return themes is not None and any(line.split(b'\t')[-1].strip() == DELTA_THEME.encode()
                                      for line in themes.splitlines())


def delta_accepts(tool, arguments, color_only, env, directory, functional=()):
    argv = [tool, '--no-gitconfig', '--paging=never', '--true-color=always',
            *functional, *arguments]
    if color_only:
        argv.append('--color-only')
    output = probe(argv, data=DELTA_SAMPLE, cwd=directory, env=env)
    if output is None or b'\x1b[' not in output:
        return False
    if color_only:
        return re.sub(rb'\x1b\[(?:[0-9;]*m|0K)', b'', output) == DELTA_SAMPLE
    return b'print(1)' in re.sub(rb'\x1b\[[0-9;]*m', b'', output)


def isolated_probe_env(temporary):
    env = {key: value for key, value in git_environment().items()
           if not key.startswith(('XDG_', 'ATUIN_'))}
    return dict(env, HOME=temporary, XDG_CONFIG_HOME=temporary, XDG_CACHE_HOME=temporary,
                XDG_DATA_HOME=temporary, MISE_AUTO_INSTALL='false', MISE_OFFLINE='true')


def refresh_delta(args, themes):
    if not args.tool or not args.git:
        raise Unsupported('installed delta and Git executables are required')
    with tempfile.TemporaryDirectory() as temporary:
        env = isolated_probe_env(temporary)
        if not delta_has_mocha(args.tool, env, temporary):
            raise Unsupported('delta has no verified built-in Catppuccin Mocha syntax theme')
        data = delta_feature(args.git, download(args.curl, DELTA_URL))
        if not delta_accepts(args.tool, delta_arguments(data), False, env, temporary):
            raise ThemeError('delta could not consume the prepared color options')
        # A failed filter proof is independent of pager preparation.
        filter_ready = delta_accepts(args.tool, delta_arguments(data, True), True, env, temporary)
    path = themes / DELTA_FEATURE_PATH
    filter_status = 'filter sample verified' if filter_ready else 'filter retains its original behavior'
    args.outcome = publish(path, data)
    return f'{args.outcome} {path} ({filter_status})'


MC_SKIN_KEYS = {
    'skin': 'description',
    'Lines': ('horiz vert lefttop righttop leftbottom rightbottom topmiddle bottommiddle '
              'leftmiddle rightmiddle cross dhoriz dvert dlefttop drighttop dleftbottom '
              'drightbottom dtopmiddle dbottommiddle dleftmiddle drightmiddle'),
    'filehighlight': ('directory executable symlink hardlink stalelink device special core '
                      'temp archive doc source media graph database'),
    'core': ('_default_ selected marked markselect gauge input inputmark inputunchanged '
             'commandlinemark reverse header'),
    'dialog': '_default_ dfocus dhotnormal dhotfocus dtitle',
    'error': '_default_ errdfocus errdhotnormal errdhotfocus errdtitle',
    'menu': '_default_ menusel menuhot menuhotsel menuinactive',
    'help': '_default_ helpitalic helpbold helplink helpslink helptitle',
    'editor': ('_default_ editbold editmarked editwhitespace editlinestate bookmark '
               'bookmarkfound editrightmargin editframe editframeactive editframedrag'),
    'viewer': '_default_ viewbold viewunderline viewselected',
    'popupmenu': '_default_ menusel menutitle',
    'buttonbar': 'hotkey button',
    'statusbar': '_default_',
    'diffviewer': 'added changedline changednew changed removed error',
    'widget-common': 'sort-sign-up sort-sign-down',
    'widget-panel': ('hiddenfiles-sign-show hiddenfiles-sign-hide history-prev-item-sign '
                     'history-next-item-sign history-show-list-sign filename-scroll-left-char '
                     'filename-scroll-right-char'),
    'widget-editor': 'window-state-char window-close-char',
}
MC_COLOR = r'(?:default|black|gray|white|lightgray|(?:bright)?(?:red|green|yellow|blue|magenta|cyan)|brown)'
MC_COLOR_PAIR = re.compile(rf'{MC_COLOR}(?:;(?:{MC_COLOR}(?:;(?:bold|italic|underline))?)?)?')
MC_SECTION = b'Midnight-Commander'


def mc_ini(data):
    """Validate an unambiguous GLib key file and keep each entry's byte offsets."""
    if len(data) > MAX_BYTES or re.search(rb'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\r(?!\n)', data):
        raise ThemeError('invalid MC INI bytes or size')
    data.decode('utf-8')
    sections = {}
    position = 0
    keys = None
    for raw in data.splitlines(keepends=True):
        offset, position = position, position + len(raw)
        line = raw.rstrip(b'\r\n')
        if not line.strip(b' \t') or line.lstrip(b' \t').startswith(b'#'):
            continue
        group = re.fullmatch(rb'[ \t]*\[([^\[\]]+)\][ \t]*', line)
        if group:
            section = group[1]
            if section in sections:
                raise ThemeError('duplicate MC INI section')
            keys = {}
            sections[section] = (position, raw[len(line):], keys)
            continue
        key, equals, value = line.partition(b'=')
        key = key.strip(b' \t')
        if (keys is None or not equals or key in keys or
                not re.fullmatch(rb'[^\[\]]+(?:\[[A-Za-z0-9_.@-]+\])?', key)):
            raise ThemeError('invalid or duplicate MC INI entry')
        value = value.lstrip(b' \t')
        start = offset + len(line) - len(value)
        value = value.rstrip(b' \t')
        keys[key] = (value, start, start + len(value))
    return sections


def mc_skin(data):
    sections = mc_ini(data)
    if not {'skin', 'Lines', 'core'} <= {name.decode() for name in sections}:
        raise ThemeError('MC skin is missing required sections')
    for raw_name, (_, _, keys) in sections.items():
        name = raw_name.decode()
        allowed = MC_SKIN_KEYS.get(name, '').split()
        if not keys or any(key.decode() not in allowed for key in keys):
            raise ThemeError(f'unsupported MC skin keys in [{name}]')
        for key, (raw_value, _, _) in keys.items():
            value = raw_value.decode()
            if name == 'skin':
                valid = re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 ._()-]{0,79}', value)
            elif name == 'Lines':
                valid = re.fullmatch(r'[\u2500-\u257f]', value)
            elif name.startswith('widget-'):
                valid = re.fullmatch(r'[↑↓•○«»^↕✕]', value)
            else:
                valid = MC_COLOR_PAIR.fullmatch(value)
                if name == 'core' and key == b'_default_':
                    valid = valid and len(value.split(';')) >= 2 and bool(value.split(';')[1])
            if not valid:
                raise ThemeError(f'invalid MC skin value in [{name}] for {key.decode()}')
    if (not {b'horiz', b'vert', b'lefttop', b'righttop', b'leftbottom', b'rightbottom'} <=
            sections[b'Lines'][2].keys() or b'_default_' not in sections[b'core'][2]):
        raise ThemeError('MC skin is missing essential lines or core colors')


def mc_owned(data):
    marker, _, payload = data.partition(b'\n')
    if marker != b'# Dotfiles theme content: ' + hashlib.sha256(payload).hexdigest().encode('ascii'):
        raise ThemeError('existing MC skin was edited or has unknown ownership')
    mc_skin(payload)


def mc_executable(tool):
    selected = absolute(tool)
    path = selected.resolve(strict=True)
    info = path.stat()
    # A direct package launcher can itself be a script (for example Homebrew).
    if ('shims' in selected.parts or 'shims' in path.parts or path.name == 'mise' or
            path.name.startswith('mise-') or not os.access(path, os.X_OK) or
            not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid()) or info.st_mode & 0o7022):
        raise Unsupported('a direct MC executable is required')
    return path, fingerprint(info)


def mc_report(tool, home):
    # MC creates its native directories even for -F. Let it resolve the
    # same environment pattern in isolation and map the reported paths back.
    with tempfile.TemporaryDirectory(prefix='dotfiles-mc-') as temporary:
        root = Path(temporary).resolve()
        env = dict(os.environ, LC_ALL='C', LANG='C', TERM=os.environ.get('TERM') or 'dumb')
        anchors = {}
        for name in ('HOME', 'MC_HOME', 'MC_PROFILE_ROOT', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME'):
            if value := env.get(name):
                env[name] = str(anchors.setdefault(value, root / name))
        for flag in ('--datadir-info', '-F'):
            report = probe([str(tool), flag], env=env, cwd=root, propagate_signal=True)
            if report:
                break
        else:
            raise Unsupported('MC native directory query failed or timed out')
        fields = {}
        section = ''
        for line in os.fsdecode(report).split('\n'):
            if line.startswith('['):
                section = line
            label, _, value = line.lstrip(' \t').partition(':')
            if section in ('[User data]', '[System data]') and label in (
                    'Config directory', 'Data directory', 'skins'):
                item = (section, label)
                if item in fields:
                    raise Unsupported('MC reported ambiguous native directories')
                fields[item] = value.lstrip(' \t')

        def user_path(label):
            try:
                path = absolute(fields['[User data]', label])
                for original, anchor in anchors.items():
                    if path != anchor and path.is_relative_to(anchor):
                        return home_relative(original, home) / path.relative_to(anchor)
            except (KeyError, ThemeError):
                pass
            raise Unsupported(f'MC did not report a verifiable user {label.lower()}')

        skin_dir = user_path('skins')
        if skin_dir != user_path('Data directory') / 'skins':
            raise Unsupported('MC reported an ambiguous skin directory')
        config_dir = user_path('Config directory')
        # Keep system defaults optional. They are needed only for a missing ini.
        system = [fields.get(('[System data]', label), '') for label in
                  ('Config directory', 'Data directory')]
        version = probe([str(tool), '--version'], env=env, cwd=root, propagate_signal=True)
        known_defaults = version and re.match(rb'GNU Midnight Commander 4\.8\.(?:2[4-9]|3[0-3])\n', version)
        if not known_defaults or any(not path or path.startswith(temporary + '/') or
                                     path.startswith(str(root) + '/') for path in system):
            system = []
    return config_dir / 'ini', skin_dir / (MC_NAME + '.ini'), system


def mc_default_config(system):
    if not system:
        raise Unsupported('effective MC system defaults are unverified')
    # These MC releases check the native sysconfig dir first, then shared data.
    for base in system:
        path = absolute(base)
        try:
            with directory(path, system=True) as parent:
                data, identity = read_file(parent, 'mc.ini', config=True, system=True)
        except FileNotFoundError:
            continue
        if data is not None:
            return data, path, identity
    return b'', None, None


def mc_skin_selection(data, *, initialize=False):
    sections = mc_ini(data)
    if any(name.lower() == MC_SECTION.lower() and name != MC_SECTION for name in sections):
        raise ThemeError('ambiguous MC settings section')
    name = MC_NAME.encode('ascii')
    newline = b'\r\n' if b'\r\n' in data else b'\n'
    if MC_SECTION not in sections:
        separator = newline if data and not data.endswith(b'\n') else b''
        return data + separator + b'[' + MC_SECTION + b']' + newline + b'skin=' + name + newline
    offset, ending, keys = sections[MC_SECTION]
    if any(key.lower().split(b'[')[0] == b'skin' and key != b'skin' for key in keys):
        raise ThemeError('ambiguous MC skin entry')
    if b'skin' in keys:
        value, start, end = keys[b'skin']
        if initialize or value == b'default':
            return data[:start] + name + data[end:]
        return None
    return data[:offset] + (b'' if ending else newline) + b'skin=' + name + (ending or newline) + data[offset:]


def mc_closed(tool):
    # Linux process-name matching only sees the first 15 bytes of the name.
    if sys.platform == 'linux' and len(os.fsencode(tool.name)) > 15:
        raise Unsupported('MC process state could not be verified: executable name exceeds the Linux '
                          '15-byte process name limit; use native skin selection')
    pgrep = next((path for path in ('/usr/bin/pgrep', '/bin/pgrep') if os.access(path, os.X_OK)), None)
    names = 'mc|mcedit|mcview|mcdiff|' + re.escape(tool.name)
    if pgrep:
        options = ['-a'] if sys.platform == 'darwin' else []
        try:
            result = probe([pgrep, *options, '-x', '-u', str(os.geteuid()), names],
                           ok_statuses=(0, 1), propagate_signal=True)
        except OSError:
            result = None
        if result == b'':
            return
        if result:
            raise Unsupported('MC is running; exit MC and refresh again')
    raise Unsupported('MC process state could not be verified; close MC and use native skin selection')


def mc_skin_unshadowed(path):
    try:
        with directory(path.parent) as parent:
            os.stat(MC_NAME, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise ThemeError('an extensionless MC skin shadows the managed name')


def activate_mc(home, path, theme, payload, tool, system, verify_tool):
    if 'MC_SKIN' in os.environ:
        return 'MC_SKIN selection preserved', False
    try:
        with directory(path.parent) as parent:
            config, identity = read_file(parent, path.name, config=True)
    except FileNotFoundError:
        config, identity = None, None
    defaults = None
    if config is None:
        try:
            defaults = mc_default_config(system)
        except (OSError, ThemeError) as error:
            raise Unsupported(f'effective MC system defaults could not be verified ({error})') from error
    updated = mc_skin_selection(defaults[0] if defaults else config, initialize=defaults is not None)
    if updated is None:
        return 'existing skin selection preserved', False
    mc_closed(tool)

    def prepare_replacement(original):
        if original is not None:
            location = backup_theme_config(home, path, config, original)
            print(f'mc: verified configuration backup: {location}', flush=True)
        if defaults is not None and mc_default_config(system) != defaults:
            raise ThemeError('effective MC system defaults changed')
        verify_tool()
        mc_skin_unshadowed(theme)
        if cached(theme) != payload:
            raise ThemeError('verified MC skin changed')
        mc_closed(tool)

    publish(path, updated, replace_config=identity, before_replace=prepare_replacement)
    return f'managed skin activated in {path}', True


def refresh_mc(args, home):
    if not args.tool:
        raise Unsupported('MC executable unavailable')
    tool, identity = mc_executable(args.tool)
    path, theme, system = mc_report(tool, home)

    def verify_tool():
        if mc_executable(args.tool) != (tool, identity):
            raise ThemeError('MC executable changed during refresh')

    mc_skin_unshadowed(theme)
    data = download(args.curl, MC_URL)
    mc_skin(data)
    payload = b'# Dotfiles theme content: ' + hashlib.sha256(data).hexdigest().encode('ascii') + b'\n' + data

    def verify_skin_destination(_original):
        verify_tool()
        mc_skin_unshadowed(theme)

    verify_tool()
    status = publish(theme, payload, mc_owned, before_replace=verify_skin_destination)
    print(f'mc: skin {status} {theme}', flush=True)
    args.outcome = status
    try:
        selection, changed = activate_mc(home, path, theme, payload, tool, system, verify_tool)
        if changed:
            args.outcome = 'updated'
        return selection
    except Unsupported as error:
        return f'activation deferred: {error}'
    except (OSError, ValueError) as error:
        raise ThemeError(f'activation failed: {error}') from error


def terminate(signum, _frame):
    raise SystemExit(128 + signum)


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', choices=('lscolors', 'iterm2', 'atuin', 'delta', 'mc'))
    parser.add_argument('--tool', default='')
    parser.add_argument('--curl', default='')
    parser.add_argument('--git', default='')
    parser.add_argument('--rgb')
    parser.add_argument('--indexed')
    parser.add_argument('--install-atuin-config', help=argparse.SUPPRESS)
    parser.add_argument('--batch', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.batch:
        os.set_inheritable(3, False)
    for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, terminate)
    try:
        home = canonical_home()
        if args.target == 'atuin' and args.install_atuin_config:
            return installed_atuin_selection(args, home)
        elif args.target == 'atuin':
            result = refresh_atuin(args, home)
        elif args.target == 'lscolors':
            result = args.outcome = refresh_ls_colors(args, theme_data(home))
        elif args.target == 'mc':
            result = refresh_mc(args, home)
        elif args.target == 'iterm2':
            if not iterm_available(home):
                raise Unsupported('an installed or running local iTerm2 could not be found')
            _, result = prepare_iterm(theme_data(home), args.curl, refresh=True)
            args.outcome = result
        else:
            result = refresh_delta(args, theme_data(home))
    except Unsupported as error:
        if not args.install_atuin_config:
            print(f'{args.target}: skipped: {error}')
        if args.batch:
            os.write(3, b'skipped')
        return int(bool(args.install_atuin_config))
    except (ImportError, KeyError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(f'{args.target}: refresh failed: {error}', file=sys.stderr)
        return 1
    print(f'{args.target}: {result}')
    if args.batch:
        os.write(3, args.outcome.encode('ascii'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
