"""Apply the Catppuccin Mocha preset to selected ordinary iTerm2 profiles."""

import argparse
import asyncio
import os
import signal
import subprocess
import sys

from theme_assets import (ITERM_CORE, ITERM_OPTIONAL, ITERM_URL, ThemeError, Unsupported,
                          cached, canonical_home, color_components, iterm_colors, prepare_iterm,
                          terminate, theme_cache, ITERM_FILENAME)


SPLIT_COLORS = 'Use Separate Colors for Light and Dark Mode'
MANUAL = ('Import the official .itermcolors preset in iTerm2 Settings > Profiles > Colors > '
          f'Color Presets, then select it for the intended profile.\n{ITERM_URL}')


def exclusion(profile):
    properties = profile.all_properties
    if not profile.guid or profile.session_id is not None or profile.original_guid is not None:
        return 'unknown saved profile type or session override'
    if profile.dynamic_profile_file_name or profile.dynamic_profile_parent_name:
        return 'Dynamic Profile'
    if properties.get(SPLIT_COLORS) is True:
        return 'separate light/dark colors'
    if properties.get(SPLIT_COLORS) is not False:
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
        if attempted:
            print(f'Color recovery attempted for {len(attempted)} fields; '
                  f'{failures} could not be verified. Check the selected profiles if concurrent '
                  'changes or a connection failure occurred.', file=sys.stderr)
        raise


async def process(connection, args, cache, curl):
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
            data = cached(cache / 'themes' / 'iterm2' / ITERM_FILENAME)
            if data is None:
                raise ThemeError('preset unavailable locally')
            iterm_colors(data)
            print('Local preset validated.')
        except (OSError, ThemeError) as error:
            print(f'Preset validation pending: {error}')
        for profile in selected:
            print(f'Would apply colors to {profile.name!r} ({profile.guid!r})')
        return

    preset, cache_status = prepare_iterm(cache, curl)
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
    print(f'Preset {cache_status}. Verified color changes in {len(changes)} of '
          f'{len(selected)} selected profiles.')


def main():
    parser = argparse.ArgumentParser(prog='iterm2-apply-colors', description=__doc__, epilog=MANUAL)
    parser.add_argument('--list', action='store_true', help='list saved profiles and eligibility')
    parser.add_argument('--profile', action='append', default=[], metavar='NAME')
    parser.add_argument('--guid', action='append', default=[], metavar='GUID')
    parser.add_argument('--all', action='store_true', help='explicitly select all eligible profiles')
    parser.add_argument('--dry-run', action='store_true', help='verify selection and inspect local preset')
    args = parser.parse_args()
    explicit = bool(args.profile or args.guid)
    if (args.all and explicit) or (args.list and (explicit or args.all or args.dry_run)):
        parser.error('use either --list, explicit selectors, or --all')
    if not (args.list or explicit or args.all):
        parser.print_help()
        return 0
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, terminate)

    try:
        if sys.platform != 'darwin' or any(
            os.environ.get(key) for key in ('SSH_CONNECTION', 'SSH_CLIENT', 'SSH_TTY')
        ):
            raise Unsupported('requires a local macOS session')
        running = subprocess.run(['/usr/bin/pgrep', '-x', '-u', str(os.geteuid()), 'iTerm2'],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, timeout=5)
        if running.returncode:
            raise Unsupported('a running local iTerm2 instance could not be verified')
        import iterm2
        cache = theme_cache(canonical_home(), os.environ['DOTFILES_ITERM_DATA_DIR'])
        curl = os.environ.get('DOTFILES_ITERM_CURL', '')
        result = 1

        async def connected(connection):
            nonlocal result
            # Keep API failures in the command's diagnostic path.
            try:
                await process(connection, args, cache, curl)
            except Exception as error:
                print(f'iterm2-apply-colors: {error}', file=sys.stderr)
            else:
                result = 0

        async def connect():
            await asyncio.wait_for(iterm2.Connection().async_connect(connected, retry=False),
                                   timeout=180)

        asyncio.run(connect())
        if result:
            print(MANUAL, file=sys.stderr)
        return result
    except KeyboardInterrupt:
        return 130
    except (asyncio.TimeoutError, ImportError, AttributeError, KeyError, OSError, ValueError,
            Unsupported, RuntimeError, SystemExit, subprocess.TimeoutExpired) as error:
        if isinstance(error, SystemExit) and isinstance(error.code, int) and error.code >= 128:
            return error.code
        print(f'iterm2-apply-colors: {error}\n{MANUAL}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
