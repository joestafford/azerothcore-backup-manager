#!/usr/bin/python3 -I
"""Stream an allowlisted tarball as the game account. Never log contents."""
from datetime import datetime, timezone
import hashlib
import io
import json
import os
import re
import subprocess
from pathlib import Path
import stat
import sys
import tarfile

UNITS = ('ac-authserver.service', 'ac-worldserver.service', 'wow-backup.service',
         'wow-backup.timer', 'wow-config.service', 'wow-config.timer')


def public_url(raw):
    # Keep only GitHub repository coordinates. Drop userinfo, query and fragment.
    match = re.fullmatch(r'(?:https?://(?:[^/]*@)?|ssh://git@|git@|git://)github\.com[/:]'
                         r'([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)/?(?:[?#].*)?', raw, re.I)
    if match and match[2] not in ('.', '..'):
        return f'https://github.com/{match[1]}/{match[2].removesuffix(".git")}.git'
    return None


def repository(path):
    result = {'name': path.name, 'commit': None, 'origin': None, 'dirty': None}
    if not (path / '.git').exists():
        return result

    def git(*args):
        return subprocess.check_output(
            ['/usr/bin/git', '--no-optional-locks', '-c', 'core.fsmonitor=false',
             '-C', str(path), *args], stderr=subprocess.DEVNULL, timeout=12
        ).decode(errors='replace').strip()

    try:
        result['commit'] = git('rev-parse', '--verify', 'HEAD^{commit}')
        result['dirty'] = bool(git('status', '--porcelain', '--untracked-files=normal',
                                   '--ignore-submodules=all'))
        result['origin'] = public_url(git('remote', 'get-url', 'origin'))
    except (OSError, subprocess.SubprocessError):
        pass
    return result


def build_info(build):
    cache = {}
    for line in (build / 'CMakeCache.txt').read_text(errors='replace').splitlines():
        key, sep, value = line.partition('=')
        if sep and ':' in key and not key.startswith(('/', '#')):
            cache[key.split(':')[0]] = value
    options = {}
    for key, value in cache.items():
        if re.fullmatch(r'MODULES|MODULE_[A-Z0-9_-]+|SCRIPTS(?:_[A-Z0-9_]+)?|APPS_BUILD|'
                        r'TOOLS_BUILD|BUILD_TESTING|USE_(?:CORE|SCRIPT)PCH|WITH_(?:COREDEBUG|DETAILED_METRICS|DYNAMIC_LINKING|'
                        r'PERFTOOLS|SOURCE_TREE|STRICT_DATABASE_TYPE_CHECKS|WARNINGS)|'
                        r'CMAKE_(?:BUILD_TYPE|GENERATOR|CXX_STANDARD)', key) and re.fullmatch(
                            r'[a-zA-Z0-9_ +.-]{0,60}', value):
            if key.startswith(('MODULE_', 'SCRIPTS_')) and value not in (
                    'default', 'disabled', 'static', 'dynamic'):
                continue
            options[key] = value
    version = '.'.join(cache.get('CMAKE_CACHE_' + part + '_VERSION', '')
                       for part in ('MAJOR', 'MINOR', 'PATCH'))
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        return {'settings': options, 'cmake': None, 'compilers': {}}
    compilers = {}
    for language in ('C', 'CXX'):
        metadata = build / 'CMakeFiles' / version / f'CMake{language}Compiler.cmake'
        if metadata.is_file():
            compilers[language] = dict(re.findall(
                rf'^set\(CMAKE_{language}_COMPILER_(ID|VERSION) "([A-Za-z0-9.]+)"\)',
                metadata.read_text(errors='replace'), re.M))
    return {'settings': options, 'cmake': version, 'compilers': compilers}


def fingerprint(path):
    sha = hashlib.sha256()
    revision = None
    previous = b''
    with path.open('rb') as binary:
        info = os.fstat(binary.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError('Invalid executable')
        for chunk in iter(lambda: binary.read(1024 * 1024), b''):
            sha.update(chunk)
            if not revision:
                match = re.search(rb'AzerothCore rev\. ([0-9a-f]{7,40})(?![0-9a-f])(?=.)',
                                  previous + chunk)
                if match:
                    revision = match[1].decode()
                previous = chunk[-80:]
        if info.st_mtime_ns != os.fstat(binary.fileno()).st_mtime_ns:
            raise ValueError('Executable changed')
    return {'sha256': sha.hexdigest(), 'embedded_revision': revision}


def installation(root, proc=Path('/proc')):
    result = {'schema': 1, 'captured_utc': datetime.now(timezone.utc).isoformat(),
              'core': repository(root), 'modules': [], 'executables': {}, 'warnings': []}
    warnings = result['warnings']
    modules = root / 'modules'
    if modules.is_dir():
        for path in sorted(modules.iterdir()):
            if path.is_dir() and not path.name.startswith('.'):
                result['modules'].append(repository(path))
    else:
        warnings.append('missing modules directory')
    for repo in [result['core'], *result['modules']]:
        if None in repo.values():
            warnings.append('incomplete checkout metadata: ' + repo['name'])
        if repo['dirty']:
            warnings.append('uncommitted changes: ' + repo['name'])
    try:
        result['build'] = build_info(root / 'build')
        if not result['build']['compilers'].get('CXX', {}).get('VERSION'):
            warnings.append('missing compiler version')
    except OSError:
        warnings.append('missing build cache')
    for name in ('authserver', 'worldserver'):
        path = root / 'env/dist/bin' / name
        record = {'installed': None, 'running': []}
        result['executables'][name] = record
        try:
            record['installed'] = fingerprint(path)
            rev = record['installed']['embedded_revision']
            if not rev or not (result['core']['commit'] or '').startswith(rev):
                warnings.append(name + ': embedded revision missing or differs from checkout')
        except (OSError, ValueError):
            warnings.append(name + ': installed binary unavailable')
        for pid in proc.glob('[0-9]*'):
            try:
                if (pid / 'comm').read_bytes().strip() != name.encode():
                    continue
                exe = pid / 'exe'
                same = record['installed'] is not None and exe.samefile(path)
                record['running'].append(record['installed'] if same else fingerprint(exe))
                if not same:
                    warnings.append(name + ': running executable differs from installed file')
            except (OSError, ValueError):
                continue
        if not record['running']:
            warnings.append(name + ': no readable running executable')
    return result


def capture(etc, units, stream):
    modules = etc / 'modules'
    files = [(etc / name, 'etc/' + name) for name in ('authserver.conf', 'worldserver.conf')]
    configs = sorted(modules.glob('*.conf'))
    if modules.is_symlink() or not configs:
        raise ValueError('Missing or unsafe module configuration directory')
    files.extend((p, 'etc/modules/' + p.name) for p in configs)
    for unit in UNITS:
        files.append((units / unit, 'systemd/' + unit))
        dropins = units / (unit + '.d')
        if dropins.is_symlink():
            raise ValueError('Unexpected symlink in unit overrides')
        files.extend((p, 'systemd/' + dropins.name + '/' + p.name)
                     for p in sorted(dropins.glob('*.conf')))
    with tarfile.open(fileobj=stream, mode='w|gz') as archive:
        try:
            manifest = installation(etc.parent.parent.parent)
        except Exception:
            # Preserve configuration recovery even during an interrupted upgrade.
            manifest = {'schema': 1, 'warnings': ['installation metadata unavailable']}
        if manifest['warnings']:
            print('Installation manifest has warnings. Review the encrypted archive.', file=sys.stderr)
        data = json.dumps(manifest, indent=2, sort_keys=True).encode()
        entry = tarfile.TarInfo('installation.json')
        entry.size = len(data)
        entry.mode = 0o600
        archive.addfile(entry, io.BytesIO(data))
        for path, name in files:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as f:
                before = os.fstat(fd)
                if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= 16777216:
                    raise ValueError(f'Invalid configuration file: {name}')
                entry = tarfile.TarInfo(name)
                entry.size = before.st_size
                entry.mtime = int(before.st_mtime)
                entry.mode = 0o600
                archive.addfile(entry, f)
                if os.fstat(fd).st_ctime_ns != before.st_ctime_ns:
                    raise ValueError(f'File changed during capture: {name}')


if __name__ == '__main__':
    if os.geteuid() == 0:
        sys.exit('Run capture as the game account')
    capture(Path(sys.argv[1]), Path('/etc/systemd/system'), sys.stdout.buffer)
