#!/usr/bin/python3 -I
"""Read-only forced-command endpoint. Install root-owned outside the checkout."""
import hashlib
import re
import sys
from pathlib import Path

ROOT = Path('/var/backups/azerothcore')
NAME = re.compile(r'azerothcore-[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}-[0-9]{2}\.(?:sql\.gz|config\.tar\.gz\.age)')


def inventory(root):
    items = {}
    for group in ('daily', 'weekly', 'monthly', 'manual'):
        folder = root / group
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError('Invalid backup directory')
        for path in folder.glob('azerothcore-*'):
            if not NAME.fullmatch(path.name):
                continue
            side = folder / (path.name + '.sha256')
            if any(f.is_symlink() or not f.is_file() for f in (path, side)):
                raise ValueError('Missing or unsafe backup pair')
            digest, name = side.read_text().split()
            if name != path.name or not re.fullmatch('[a-f0-9]{64}', digest):
                raise ValueError('Invalid checksum record')
            key = ('manual/' if group == 'manual' else 'daily/') + name
            if key in items and items[key][1] != digest:
                raise ValueError('Conflicting backup copies')
            items[key] = (path, digest)
    return items


def serve(command, root, out):
    items = inventory(root)
    if command == 'list':
        for key, (_, digest) in sorted(items.items()):
            out.write(f'{digest} {key}\n'.encode())
    elif command.startswith('get ') and command[4:] in items:
        path, expected = items[command[4:]]
        h = hashlib.sha256()
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1048576), b''):
                h.update(chunk)
                out.write(chunk)
        if h.hexdigest() != expected:
            raise ValueError('Source checksum mismatch')
    else:
        raise ValueError('Unsupported request')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(2)
    serve(sys.argv[1], ROOT, sys.stdout.buffer)
