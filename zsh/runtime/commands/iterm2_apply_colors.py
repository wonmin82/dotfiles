# /// script
# requires-python = ">=3.9"
# dependencies = ["iterm2"]
# ///
"""Apply the Catppuccin Mocha preset to selected ordinary iTerm2 profiles."""

import argparse
import asyncio
import hashlib
from importlib.util import find_spec
import os
from pathlib import Path
import re
import signal
import subprocess
import sys

from theme_assets import (ITERM_CORE, ITERM_OPTIONAL, ITERM_URL, ThemeError, Unsupported,
                          cached, canonical_home, color_components, directory, iterm_colors,
                          prepare_iterm, probe, publish, read_file, run_tool,
                          terminate, theme_data, ITERM_PRESET_PATH)


SPLIT_COLORS = 'Use Separate Colors for Light and Dark Mode'
MANUAL = ('Import the official .itermcolors preset in iTerm2 Settings > Profiles > Colors > '
          f'Color Presets, then select it for the intended profile.\n{ITERM_URL}')
SETUP = 'Run iterm2-apply-colors --setup with uv 0.14+ and an installed compatible Python.'
ENV_ATTESTATION = '.dotfiles-iterm2-setup'
SETUP_IMPORT_FAILED = 3
SDK_TIMEOUT = 180
# uv opens its cache lock, a transient lock file and an existing Git cache
# sentinel during lookup. Deny cache creation, package and environment writes.
UV_LOOKUP_SANDBOX = r'''(version 1)
    (allow default)
    (deny network*)
    (deny file-write*)
    (allow file-write-data file-write-create file-write-unlink
        (literal (string-append (param "UV_CACHE") "/.lock"))
        (require-all (subpath (param "UV_CACHE")) (regex #"/[.]tmp[A-Za-z0-9]+$")))
    (allow file-write-data
        (require-all (subpath (param "UV_CACHE")) (regex #"/[.]git$")))'''


class SDKImportError(Unsupported):
    pass


def sdk(environment):
    try:
        spec = find_spec('iterm2')
        if spec is None or not spec.origin or not Path(spec.origin).resolve().is_relative_to(environment):
            raise ImportError('SDK package was not found in the prepared script environment')
        import iterm2

        if not all(callable(getattr(iterm2, name, None)) for name in ('Connection', 'Profile', 'Color')):
            raise ImportError('SDK profile API is unavailable')
        return iterm2
    except Exception as error:
        raise SDKImportError(f'iTerm2 SDK import failed ({error}). {SETUP}') from error


def sdk_environment(script, cache, *, setup=False):
    root = Path(sys.prefix).resolve()
    if sys.prefix == sys.base_prefix or root == cache or not root.is_relative_to(cache):
        raise Unsupported(f'PEP 723 script environment is unprepared. {SETUP}')
    base = Path(sys._base_executable).resolve(strict=True)
    info = base.stat()
    metadata = re.search(rb'^# /// script\n.*?^# ///$', script.read_bytes(), re.M | re.S)
    if metadata is None:
        raise Unsupported('PEP 723 metadata is missing. Restore the helper with the Dotfiles installer.')
    cfg = (root / 'pyvenv.cfg').read_text()
    if not re.search(r'^include-system-site-packages\s*=\s*false$', cfg, re.M | re.I):
        raise Unsupported(f'Python script environment is not isolated. {SETUP}')
    # Evidence stays in the uv-owned environment it describes. It carries no
    # interpreter location. uv still locates the environment on every call.
    identity = (str(script), str(base), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    evidence = hashlib.sha256(metadata[0] + repr(identity).encode()).hexdigest().encode()
    if setup:
        sdk(root)
        publish(root / ENV_ATTESTATION, evidence)
    elif cached(root / ENV_ATTESTATION) != evidence:
        raise Unsupported(f'PEP 723 environment is unprepared or Python or script requirements changed. {SETUP}')
    return root


def uv_environment(args, uv):
    if not uv:
        raise Unsupported(f'uv is unavailable. {SETUP}')
    if sys.version_info < (3, 9) or sys.prefix != sys.base_prefix:
        raise Unsupported(f'A direct Python 3.9+ is required. {SETUP}')
    home = canonical_home()
    script = Path(__file__).resolve(strict=True)
    python = Path(sys.executable).resolve(strict=True)
    # Discard project, active-venv and interpreter hints. Preserve explicit
    # user package sources and TLS settings only for the opt-in setup.
    allowed = {'UV_CACHE_DIR'}
    if args.setup:
        allowed.update(('UV_INDEX', 'UV_DEFAULT_INDEX', 'UV_INDEX_URL', 'UV_EXTRA_INDEX_URL',
                        'UV_FIND_LINKS', 'UV_NO_INDEX', 'UV_OFFLINE', 'UV_SYSTEM_CERTS',
                        'UV_TLS_CA_STORE', 'UV_KEYRING_PROVIDER'))
    env = {key: value for key, value in os.environ.items()
           if (not key.startswith('UV_') or key in allowed or
               args.setup and key.startswith('UV_INDEX_') and
               key.endswith(('_USERNAME', '_PASSWORD'))) and
           key not in ('VIRTUAL_ENV', 'CONDA_PREFIX', 'PYTHONHOME', 'PYTHONPATH', '__PYVENV_LAUNCHER__')}
    env['PATH'] = str(python.parent) + ':/usr/bin:/bin'
    env['UV_PYTHON_DOWNLOADS'] = 'never'
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    config = ['--no-config']
    xdg = os.environ.get('XDG_CONFIG_HOME', '')
    user_config = (Path(xdg) if xdg.startswith('/') else home / '.config') / 'uv/uv.toml'
    if user_config.exists():
        with directory(user_config.parent) as parent:
            read_file(parent, user_config.name, config=True)
        config = ['--config-file', str(user_config)]
    if env.get('UV_CACHE_DIR'):
        env['UV_CACHE_DIR'] = str(Path(env['UV_CACHE_DIR']).absolute())

    version = probe([uv, '--version'], cwd=home, env=env)
    parsed = re.match(rb'uv (\d+)\.(\d+)\.', version or b'')
    if parsed is None or tuple(map(int, parsed.groups())) < (0, 14):
        raise Unsupported(f'uv script environment lookup is unsupported. {SETUP}')
    raw_cache = probe([uv, 'cache', 'dir', *config], cwd=home, env=env)
    if not raw_cache:
        raise Unsupported(f'uv cache location is unavailable. {SETUP}')
    cache = Path(os.fsdecode(raw_cache.rstrip(b'\n')))
    if not cache.is_absolute():
        raise Unsupported(f'uv returned an invalid cache location. {SETUP}')
    sync = [uv, 'sync', '--script', str(script), '--no-python-downloads', '--python', str(python), *config]
    for repair in ((False, True) if args.setup else (False,)):
        if args.setup:
            command = [*sync, '--reinstall'] if repair else sync
            result = subprocess.run(command, cwd=home, env=env, stdin=subprocess.DEVNULL, timeout=300)
            if result.returncode:
                if result.returncode < 0:
                    raise SystemExit(128 - result.returncode)
                raise Unsupported(f'uv could not prepare the SDK. Check the package source and Python compatibility. {SETUP}')
        interpreter, cache = script_interpreter(uv, script, cache, home, env, setup=args.setup)
        child_env = dict(os.environ, DOTFILES_ITERM_ENVIRONMENT=str(cache))
        child_env.pop('DOTFILES_ITERM_UV', None)
        child_env.pop('__PYVENV_LAUNCHER__', None)
        argv = [str(interpreter), '-EBs', str(script), *sys.argv[1:]]
        if not args.setup:
            os.execve(interpreter, argv, child_env)

        result = run_tool(argv, env=child_env, stdin=subprocess.DEVNULL)
        if result.returncode == SETUP_IMPORT_FAILED and not repair:
            # uv can consider a package installed when its metadata survives
            # missing or damaged module files. Only explicit setup can repair it.
            continue
        sys.stdout.buffer.write(result.stdout)
        sys.stderr.buffer.write(result.stderr)
        return 1 if result.returncode == SETUP_IMPORT_FAILED else result.returncode


def script_interpreter(uv, script, cache, home, env, *, setup):
    if not cache.is_dir() or not os.access(cache / '.lock', os.F_OK):
        raise Unsupported(f'PEP 723 script environment is unprepared. {SETUP}')
    cache = cache.resolve(strict=True)
    find = [uv, 'python', 'find', '--script', str(script), '--offline',
            '--no-python-downloads', '--no-config']
    if not setup:
        find = ['/usr/bin/sandbox-exec', '-D', f'UV_CACHE={cache}', '-p', UV_LOOKUP_SANDBOX, *find]
    found = probe(find, cwd=home, env=dict(env, UV_CACHE_DIR=str(cache)))
    if not found:
        raise Unsupported(f'Could not verify the prepared PEP 723 environment with uv. {SETUP}')
    interpreter = Path(os.fsdecode(found.rstrip(b'\n')))
    root = interpreter.parent.parent
    if (not interpreter.is_absolute() or not root.resolve().is_relative_to(cache) or
            root.resolve() == cache or not (root / 'pyvenv.cfg').is_file() or
            not os.access(interpreter, os.X_OK)):
        raise Unsupported(f'uv did not find a prepared PEP 723 environment. {SETUP}')
    return interpreter, cache


def exclusion(profile):
    properties = profile.all_properties
    if not profile.guid or profile.session_id is not None or profile.original_guid is not None:
        return 'unknown saved profile type or session override'
    if profile.dynamic_profile_file_name or profile.dynamic_profile_parent_name:
        return 'Dynamic Profile'
    split_colors = properties.get(SPLIT_COLORS)
    if type(split_colors) is int and split_colors in (0, 1):
        split_colors = bool(split_colors)
    if split_colors is True:
        return 'separate light/dark colors'
    if split_colors is not False:
        return 'cannot verify light/dark configuration'
    if any(properties.get(key) for key in ('Read Only', 'Read-only', 'Managed Profile')):
        return 'read-only or managed profile'
    return None


def profile_list(profiles, default, selected):
    selected_names = {profile.name for profile in selected}
    default_selected = any(profile.guid == default for profile in selected)
    for profile in profiles:
        if not selected:
            print(f'{profile.guid!r} {profile.name!r} ({exclusion(profile) or "ordinary saved profile"})')
        if exclusion(profile) != 'Dynamic Profile':
            continue
        parent = profile.dynamic_profile_parent_name
        if parent:
            possible = sum(other.name == parent for other in profiles)
            chain = ' (relationship may be ambiguous)' if possible != 1 else ''
            print(f'Dynamic Profile {profile.name!r} may inherit colors through {parent!r}{chain}.')
        else:
            print(f'Dynamic Profile {profile.name!r} may inherit from the default profile; '
                  'the API did not report a parent.')
        if selected and (default_selected or parent in selected_names or not parent):
            print(f'  Applying to the selected profiles may affect {profile.name!r} indirectly.')
    if any(exclusion(profile) == 'Dynamic Profile' for profile in profiles):
        print('Parent/default colors can also affect descendants indirectly; '
              'the API does not establish every inheritance relationship.')


def select_profiles(profiles, args):
    if args.all:
        for profile in profiles:
            if reason := exclusion(profile):
                print(f'Excluded {profile.name!r} ({profile.guid!r}): {reason}')
        selected = [profile for profile in profiles if exclusion(profile) is None]
    else:
        selected = []
        for field, selectors in [('name', args.profile), ('guid', args.guid)]:
            for selector in selectors:
                matches = [profile for profile in profiles if getattr(profile, field) == selector]
                if not matches:
                    raise ThemeError(f'no saved profile has {field} {selector!r}')
                if len(matches) != 1:
                    raise ThemeError(f'ambiguous {field} {selector!r}; select by GUID')
                profile, = matches
                if reason := exclusion(profile):
                    raise ThemeError(f'{profile.name!r} is excluded: {reason}')
                if all(other.guid != profile.guid for other in selected):
                    selected.append(profile)
    if not selected:
        raise ThemeError('no eligible saved profiles')
    return selected


def fields(profile, keys):
    from iterm2 import Color

    properties = profile.all_properties
    result = {}
    for key in sorted(keys):
        setter = f'async_set_{key.lower().replace(" ", "_")}'
        try:
            components = color_components(properties.get(key))
            if not callable(getattr(profile, setter, None)):
                raise ThemeError('saved profile setter unavailable')
            color = Color()
            color.from_dict(properties[key])
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            if key in ITERM_CORE:
                raise ThemeError(f'{profile.name!r} cannot safely read/write {key}') from error
            print(f'{profile.name!r}: skipped optional {key} ({error})')
        else:
            result[key] = (components, color, setter)
    return result


def matches(color, expected):
    return color[0] == expected[0] and all(
        abs(left - right) <= 1 / 65535 for left, right in zip(color[1], expected[1])
    )


def sdk_color(color):
    from iterm2 import Color

    space, numbers = color
    value = dict(zip(('Red Component', 'Green Component', 'Blue Component', 'Alpha Component'),
                     numbers))
    value['Color Space'] = space
    result = Color()
    result.from_dict(value)
    return result


async def query(connection, guids=None):
    from iterm2 import Profile
    return await asyncio.wait_for(Profile.async_get(connection, guids), timeout=8)


async def current_profile(connection, guid):
    profiles = await query(connection, [guid])
    if len(profiles) != 1 or profiles[0].guid != guid or exclusion(profiles[0]):
        raise ThemeError(f'profile {guid!r} is no longer an eligible saved profile')
    return profiles[0]


async def apply(connection, changes):
    attempted = []
    try:
        for guid, colors in changes.items():
            profile = await current_profile(connection, guid)
            for key, old, previous, setter, desired, new in colors:
                if not matches(color_components(profile.all_properties.get(key)), old):
                    raise ThemeError(f'{profile.name!r} color settings changed during preflight')
                attempted.append((guid, key, old, previous, setter, desired))
                await asyncio.wait_for(getattr(profile, setter)(new), timeout=8)
            observed = (await current_profile(connection, guid)).all_properties
            for key, _, _, _, desired, _ in colors:
                if not matches(color_components(observed.get(key)), desired):
                    raise ThemeError(f'{profile.name!r} failed readback for {key}')
    except BaseException:
        if attempted:
            # The overall deadline or a signal can arrive during recovery
            # already in progress for an individual RPC failure.
            recovery = asyncio.create_task(restore(connection, attempted))
            try:
                await asyncio.shield(recovery)
            except asyncio.CancelledError:
                await recovery
        raise


async def restore(connection, attempted):
    failures = 0
    for guid, key, old, previous, setter, desired in reversed(attempted):
        try:
            profile = await current_profile(connection, guid)
            observed = color_components(profile.all_properties.get(key))
            if matches(observed, old):
                continue
            if not matches(observed, desired):
                raise ThemeError('color was concurrently changed')
            await asyncio.wait_for(getattr(profile, setter)(previous), timeout=8)
            observed = (await current_profile(connection, guid)).all_properties.get(key)
            if not matches(color_components(observed), old):
                raise ThemeError('restored color did not read back')
        except Exception as error:
            failures += 1
            print(f'Could not restore {guid!r} {key}: {error}', file=sys.stderr)
    print(f'Color recovery attempted for {len(attempted)} fields; '
          f'{failures} could not be verified. Check the selected profiles if concurrent '
          'changes or a connection failure occurred.', file=sys.stderr)


async def process(connection, args, themes, curl):
    from iterm2 import Profile

    profiles = await query(connection)
    if len({profile.guid for profile in profiles}) != len(profiles):
        raise ThemeError('iTerm2 returned ambiguous saved profile GUIDs')
    default = None
    try:
        default = (await asyncio.wait_for(Profile.async_get_default(connection), timeout=8)).guid
    except Exception:
        print('The default profile could not be determined through the API.')
    if args.list:
        profile_list(profiles, default, [])
        return
    selected = select_profiles(profiles, args)
    profile_list(profiles, default, selected)

    # Verify core capabilities before reusing or fetching a preset.
    snapshots = {profile.guid: fields(profile, ITERM_CORE) for profile in selected}
    if args.dry_run:
        try:
            data = cached(themes / ITERM_PRESET_PATH)
            if data is None:
                raise ThemeError('preset unavailable locally')
            iterm_colors(data)
            print('Local preset validated.')
        except (OSError, ThemeError) as error:
            print(f'Preset validation pending: {error}')
        for profile in selected:
            print(f'Would apply colors to {profile.name!r} ({profile.guid!r})')
        return

    preset, preset_status = prepare_iterm(themes, curl)
    changes = {}
    for profile in selected:
        snapshot = snapshots[profile.guid]
        snapshot.update(fields(profile, preset.keys() & ITERM_OPTIONAL))
        updates = []
        for key, (old, previous, setter) in snapshot.items():
            desired = preset[key]
            if key == 'Background Color':
                # Preserve alpha where a profile stores it with the background.
                desired = (desired[0], desired[1][:3] + (old[1][3],))
            if not matches(old, desired):
                updates.append((key, old, previous, setter, desired, sdk_color(desired)))
        if updates:
            changes[profile.guid] = updates
    await apply(connection, changes)
    print(f'Preset {preset_status}. Verified color changes in {len(changes)} of '
          f'{len(selected)} selected profiles.')


def run_sdk(connection, operation):
    class Interrupted(Exception):
        pass

    active = None
    interruption = None
    closing_loop = False

    def cancel_operation():
        if active is not None:
            active.cancel()

    def interrupt(signum, _frame):
        nonlocal interruption
        if interruption is not None:
            if interruption == signal.SIGALRM:
                interruption = signum
            return
        interruption = signum
        if active is not None:
            active.get_loop().call_soon_threadsafe(cancel_operation)
        elif not closing_loop:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                raise Interrupted from None
            # Wake a loop waiting for the handshake. Interrupt the SDK
            # directly if it is inside a synchronous authentication call.
            loop.call_soon_threadsafe(loop.stop)
            if asyncio.current_task(loop) is not None:
                raise Interrupted

    async def connected(api):
        nonlocal active
        try:
            active = asyncio.current_task()
            if interruption is None:
                return await operation(api)
        except asyncio.CancelledError:
            if interruption is None:
                raise
        except Interrupted:
            pass
        except KeyboardInterrupt:
            return 130
        except SystemExit as error:
            if isinstance(error.code, int) and error.code >= 128:
                return error.code
            raise
        finally:
            active = None

    # Before the callback, a wall timer also covers the SDK's synchronous
    # AppleScript authentication. In the callback, cancel cooperatively so
    # apply() can restore colors while the SDK dispatch loop is still running.
    asyncio.set_event_loop(None)
    handlers = {}
    result = 1
    try:
        for sig in (signal.SIGALRM, signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
            handlers[sig] = signal.signal(sig, interrupt)
        signal.setitimer(signal.ITIMER_REAL, SDK_TIMEOUT)
        result = connection.run_until_complete(connected, retry=False)
    except (Interrupted, RuntimeError):
        if interruption is None:
            raise
    finally:
        closing_loop = True
        signal.setitimer(signal.ITIMER_REAL, 0)
        try:
            close_sdk_loop()
        finally:
            for sig, handler in handlers.items():
                signal.signal(sig, handler)

    if interruption == signal.SIGALRM:
        raise asyncio.TimeoutError
    if interruption is not None:
        return 128 + interruption
    return result


def close_sdk_loop():
    # The SDK installs its event loop and owns the WebSocket context. It
    # leaves the loop open, including when the connection attempt fails.
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        return
    try:
        if not loop.is_closed():
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
    finally:
        asyncio.set_event_loop(None)
        loop.close()


def main():
    parser = argparse.ArgumentParser(prog='iterm2-apply-colors', description=__doc__, epilog=MANUAL)
    parser.add_argument('--setup', action='store_true', help='prepare and verify the isolated SDK environment')
    parser.add_argument('--list', action='store_true', help='list saved profiles and eligibility')
    parser.add_argument('--profile', action='append', default=[], metavar='NAME')
    parser.add_argument('--guid', action='append', default=[], metavar='GUID')
    parser.add_argument('--all', action='store_true', help='explicitly select all eligible profiles')
    parser.add_argument('--dry-run', action='store_true', help='verify selection and inspect local preset')
    args = parser.parse_args()
    explicit = bool(args.profile or args.guid)
    if args.setup and (args.list or explicit or args.all or args.dry_run):
        parser.error('--setup must be used by itself')
    if (args.all and explicit) or (args.list and (explicit or args.all or args.dry_run)):
        parser.error('use either --list, explicit selectors, or --all')
    if args.dry_run and not (explicit or args.all):
        parser.error('--dry-run requires a profile, GUID, or --all')
    if not (args.setup or args.list or explicit or args.all):
        parser.print_help()
        return 0
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, terminate)

    connected_to_api = False
    try:
        if sys.platform != 'darwin' or any(
            os.environ.get(key) for key in ('SSH_CONNECTION', 'SSH_CLIENT', 'SSH_TTY')
        ):
            raise Unsupported('requires a local macOS session')
        if 'DOTFILES_ITERM_UV' in os.environ:
            return uv_environment(args, os.environ['DOTFILES_ITERM_UV'])
        environment = os.environ.pop('DOTFILES_ITERM_ENVIRONMENT', '')
        if not environment:
            raise Unsupported(f'Use the Dotfiles command with a prepared PEP 723 environment. {SETUP}')
        try:
            prepared_root = sdk_environment(Path(__file__).resolve(), Path(environment), setup=args.setup)
        except (OSError, ValueError) as error:
            raise Unsupported(f'Could not verify the prepared PEP 723 environment ({error}). {SETUP}') from error
        if args.setup:
            print('iTerm2 SDK environment is ready.')
            return 0
        iterm2 = sdk(prepared_root)
        running = subprocess.run(['/usr/bin/pgrep', '-a', '-x', '-u', str(os.geteuid()), 'iTerm2'],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, timeout=5)
        if running.returncode:
            raise Unsupported('a running local iTerm2 instance could not be verified')
        themes = None if args.list else theme_data(canonical_home())
        curl = os.environ.get('DOTFILES_ITERM_CURL', '')

        async def connected(connection):
            nonlocal connected_to_api
            connected_to_api = True
            # Keep API failures in the command's diagnostic path.
            try:
                await process(connection, args, themes, curl)
            except asyncio.TimeoutError:
                print('iterm2-apply-colors: iTerm2 profile API timed out.', file=sys.stderr)
            except Exception as error:
                print(f'iterm2-apply-colors: {error}', file=sys.stderr)
            else:
                return 0
            return 1

        result = run_sdk(iterm2.Connection(), connected)
        if result == 1:
            print(MANUAL, file=sys.stderr)
        return result
    except KeyboardInterrupt:
        return 130
    except (Exception, SystemExit) as error:
        if isinstance(error, SystemExit) and isinstance(error.code, int) and error.code >= 128:
            return error.code
        response = getattr(error, 'response', None)
        status = getattr(error, 'status_code', getattr(response, 'status_code', None))
        if isinstance(error, Unsupported):
            message = str(error)
        elif isinstance(error, subprocess.TimeoutExpired) and args.setup:
            message = f'uv SDK preparation timed out. {SETUP}'
        elif isinstance(error, (asyncio.TimeoutError, TimeoutError, subprocess.TimeoutExpired)):
            message = 'iTerm2 connection or local process check timed out.'
        elif status in (401, 403) or type(error).__name__ == 'AuthenticationException':
            message = 'iTerm2 Python API permission was denied. Check Settings > General > Magic > Permissions.'
        elif isinstance(error, (ConnectionError, PermissionError)) and not connected_to_api:
            message = ('Could not connect to the local iTerm2 Python API. Verify Enable Python API '
                       'in Settings > General > Magic and check API permissions.')
        elif isinstance(error, OSError) and ('DOTFILES_ITERM_UV' in os.environ or args.setup):
            message = f'Python or uv could not open the prepared script environment ({error}). {SETUP}'
        else:
            message = f'iTerm2 command failed: {error}'
        print(f'iterm2-apply-colors: {message}\n{MANUAL}', file=sys.stderr)
        return SETUP_IMPORT_FAILED if args.setup and isinstance(error, SDKImportError) else 1


if __name__ == '__main__':
    sys.exit(main())
