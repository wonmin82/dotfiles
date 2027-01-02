"""Read one package metadata file. Emit only validated fields for Zsh."""

import json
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


def records(kind, stream):
    if kind in ('dependencies', 'bin'):
        data = json.load(stream, object_pairs_hook=unique)
        if kind == 'dependencies':
            if any(data.get(key) for key in ('devDependencies', 'optionalDependencies', 'peerDependencies')):
                raise ValueError
            for name, request in data.get('dependencies', {}).items():
                field(request)
                yield field(name)
        else:
            bins = data.get('bin', {})
            if isinstance(bins, str):
                bins = {field(data['name']).split('/')[-1]: bins}
            for name, target in bins.items():
                yield field(name) + '\t' + field(target)
        return

    import tomllib

    data = tomllib.load(stream)
    if kind == 'receipt':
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
    except (ImportError, ValueError, KeyError, TypeError, AttributeError, OSError):
        sys.exit(1)
