"""Read one package metadata file. Emit only validated fields for Zsh."""

import json
import re
import sys


def field(value):
    if not isinstance(value, str) or not value or not value.isprintable():
        raise ValueError
    return value


def location(table, key):
    if key not in table:
        return '-'
    value = field(table[key])
    if value == '-':
        raise ValueError
    return value


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def package_name(value):
    if not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?', field(value)):
        raise ValueError
    return re.sub(r'[-_.]+', '-', value).lower()


def records(kind, stream):
    if kind in ('dependencies', 'bin'):
        data = json.load(stream, object_pairs_hook=unique)
        if kind == 'dependencies':
            if any(data.get(key) for key in ('devDependencies', 'optionalDependencies', 'peerDependencies')):
                raise ValueError
            for name, request in data.get('dependencies', {}).items():
                archive = field(request).endswith(('.tgz', '.tar.gz'))
                yield field(name) + '\t' + ('archive' if archive else 'registry')
        else:
            yield field(data.get('name', '-')) + '\t' + field(data.get('version', '-'))
            bins = data.get('bin', {})
            if isinstance(bins, str):
                bins = {field(data['name']).split('/')[-1]: bins}
            for name, target in bins.items():
                yield field(name) + '\t' + field(target)
        return

    import tomllib

    data = tomllib.load(stream)
    if kind == 'receipt':
        requirements = data['tool']['requirements']
        if not isinstance(requirements, list) or not requirements:
            raise ValueError
        names = set()
        for requirement in requirements:
            names.add(package_name(requirement['name']))
            for key in ('specifier', 'path', 'url', 'git', 'directory', 'marker', 'index'):
                if key in requirement:
                    field(requirement[key])
            for key in ('extras', 'groups'):
                values = requirement.get(key, [])
                if not isinstance(values, list):
                    raise ValueError
                for value in values:
                    package_name(value)
        if package_name(sys.argv[2]) not in names:
            raise ValueError
        entries = data['tool']['entrypoints']
        if not isinstance(entries, list) or not entries:
            raise ValueError
        for entry in entries:
            yield field(entry['name']) + '\t' + field(entry['install-path'])
    elif kind == 'uv':
        if any(key in data for key in ('tool-dir', 'tool-bin-dir', 'python-install-dir')):
            raise ValueError
        yield location(data, 'cache-dir')
        yield field(data.get('python-preference', 'default'))
    elif kind == 'bun':
        install = data.get('install', {})
        yield location(install, 'globalDir')
        yield location(install, 'globalBinDir')
        yield location(install.get('cache', {}), 'dir')
    else:
        raise ValueError


if __name__ == '__main__':
    try:
        for row in records(sys.argv[1], sys.stdin.buffer):
            print(row)
    except (ImportError, IndexError, ValueError, KeyError, TypeError, AttributeError, OSError):
        sys.exit(1)
