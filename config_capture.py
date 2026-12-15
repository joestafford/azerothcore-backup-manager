#!/usr/bin/python3 -I
"""Stream an allowlisted tarball as the game account. Never log contents."""
import os
from pathlib import Path
import stat
import sys
import tarfile

UNITS = ('ac-authserver.service', 'ac-worldserver.service', 'wow-backup.service',
         'wow-backup.timer', 'wow-config.service', 'wow-config.timer')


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
