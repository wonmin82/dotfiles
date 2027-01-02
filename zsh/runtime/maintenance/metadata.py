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


# Accept a conservative subset of PEP 440/508 without importing project
# packages, evaluating markers or guessing at unsupported syntax.
RELEASE = r'[0-9]{1,9}(?:\.[0-9]{1,9}){0,7}'
SPECIFIER = re.compile(rf'(?:==|!=|<=|>=|<|>)\s*{RELEASE}')
VERSION_MARKER = re.compile(
    rf"""(?:python_version|python_full_version|implementation_version)\s*"""
    rf"""(?:==|!=|<=|>=|<|>)\s*(['"]){RELEASE}\1""")


def check_constraints(requirement):
    if 'specifier' in requirement:
        for clause in field(requirement['specifier']).split(','):
            if not SPECIFIER.fullmatch(clause.strip()):
                raise ValueError
    if 'marker' in requirement and not VERSION_MARKER.fullmatch(field(requirement['marker']).strip()):
        raise ValueError


# Validate a version request without resolving a project interpreter.
PYTHON_VERSION = r'[23](?:\.[0-9]{1,2}){0,2}'
PYTHON_SELECTOR = re.compile(
    rf'(?:(?:cpython|pypy)@)?{PYTHON_VERSION}|'
    rf'(?:(?:/(?!\.{{1,2}}/)[^/]+)*/)?(?:python|pypy)(?:{PYTHON_VERSION})?')


def requirement_names(requirements):
    if not isinstance(requirements, list):
        raise ValueError
    names = set()
    for requirement in requirements:
        if not isinstance(requirement, dict):
            raise ValueError
        names.add(package_name(requirement['name']))
        check_constraints(requirement)
        for key in ('path', 'url', 'git', 'directory', 'index'):
            if key in requirement:
                field(requirement[key])
        for key in ('extras', 'groups'):
            values = requirement.get(key, [])
            if not isinstance(values, list):
                raise ValueError
            for value in values:
                package_name(value)
    return names


def records(kind, stream):
    if kind in ('dependencies', 'bin'):
        data = json.load(stream, object_pairs_hook=unique)
        if kind == 'dependencies':
            if any(key in data and data[key] != {}
                   for key in ('devDependencies', 'optionalDependencies', 'peerDependencies')):
                raise ValueError
            for name, request in data.get('dependencies', {}).items():
                field(request)
                if request.startswith('npm:'):
                    # Never emit raw URLs or arbitrary request strings.
                    source = request if re.fullmatch(r'npm:[A-Za-z0-9@_./+~^*-]+', request) else 'invalid'
                else:
                    source = 'archive' if request.endswith(('.tgz', '.tar.gz')) else 'registry'
                yield field(name) + '\t' + source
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
        tool = data['tool']
        names = requirement_names(tool['requirements'])
        if package_name(sys.argv[2]) not in names:
            raise ValueError
        for key in ('constraints', 'overrides'):
            if key in tool:
                requirement_names(tool[key])
        if 'python' in tool and not PYTHON_SELECTOR.fullmatch(field(tool['python'])):
            raise ValueError
        entries = data['tool']['entrypoints']
        if not isinstance(entries, list) or not entries:
            raise ValueError
        for entry in entries:
            yield field(entry['name']) + '\t' + field(entry['install-path'])
    elif kind == 'uv':
        if any(key in data for key in ('tool-dir', 'tool-bin-dir', 'python-install-dir')):
            raise ValueError
        no_cache = data.get('no-cache', False)
        if not isinstance(no_cache, bool):
            raise ValueError
        yield 'temporary' if no_cache else 'fixed'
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
