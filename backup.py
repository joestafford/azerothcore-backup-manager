"""Pull verified backups into independent encrypted archives. Python 3.9+."""
import argparse
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

HOME = Path.home()
BASE = HOME / 'Backups/Restwow/Managed'
DRIVE = HOME / 'Library/CloudStorage/OneDrive-Personal'
CLOUD = DRIVE / 'Backups/Restwow/Managed'
CONFIG = HOME / '.config/wow-backup/recipient.txt'
SSH = ['/usr/bin/ssh', '-T', '-oBatchMode=yes', '-oStrictHostKeyChecking=yes',
       '-oForwardAgent=no', '-oClearAllForwardings=yes', '-oConnectTimeout=20',
       '-oServerAliveInterval=30', '-oServerAliveCountMax=3', 'wow-backup']
NY = ZoneInfo('America/New_York')
KEY = re.compile(r'(daily|manual)/azerothcore-([0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}-[0-9]{2})\.(?:sql\.gz|config\.tar\.gz\.age)')


def parse(key):
    match = KEY.fullmatch(key)
    if not match:
        raise ValueError('Invalid archive name')
    return datetime.strptime(match[2], '%Y-%m-%d_%H-%M-%S').replace(tzinfo=NY)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    os.replace(f.name, path)


def fetch(key, expected, output, recipient):
    if key.endswith('.config.tar.gz.age'):
        # The server already encrypted this archive for the Mac recovery key.
        with output.open('xb') as target:
            subprocess.run(SSH + ['get ' + key], stdout=target, check=True)
        with output.open('rb') as source:
            if source.readline(64) != b'age-encryption.org/v1\n' or digest(output) != expected:
                raise ValueError('Invalid encrypted configuration backup')
        return
    # Stream plaintext directly into age. Validate gzip in parallel with encryption.
    with subprocess.Popen(SSH + ['get ' + key], stdout=subprocess.PIPE) as source, \
            output.open('xb') as target, \
            subprocess.Popen(['age', '-r', recipient], stdin=subprocess.PIPE, stdout=target) as age:
        h = hashlib.sha256()

        class Tee:
            def read(self, size):
                part = source.stdout.read(size)
                h.update(part)
                age.stdin.write(part)
                return part

        with gzip.GzipFile(fileobj=Tee(), mode='rb') as gz:
            if not gz.read(1):
                raise ValueError('Empty backup')
            while gz.read(1048576):
                pass
        age.stdin.close()
        if source.wait() or age.wait() or h.hexdigest() != expected:
            raise ValueError('Transfer, encryption or checksum failed')


def retain(key, cloud, today):
    if key.startswith('manual/'):
        return True
    date = parse(key).date()
    days = (today - date).days
    daily, weekly, monthly = (90, 26, 36) if cloud else (30, 12, 12)
    months = (today.year - date.year) * 12 + today.month - date.month
    return (days < daily or (date.weekday() == 6 and days < weekly * 7)
            or (date.day == 1 and months < monthly)
            or (date.month == date.day == 1 and (cloud or months < 36)))


def inventory():
    items = {}
    for line in subprocess.check_output(SSH + ['list'], text=True).splitlines():
        sha, key = line.split()
        parse(key)
        if key in items or not re.fullmatch('[a-f0-9]{64}', sha):
            raise ValueError('Bad inventory')
        items[key] = sha
    return items


def archive(folder, key):
    return folder / (key if key.endswith('.age') else key + '.age')


def sync(items, state, recipient, now, online):
    errors = []
    for key in sorted(set(items) | set(state), reverse=True):
        try:
            record = state.get(key)
            expected = items[key] if key in items else record['source']
            if record and record['source'] != expected:
                raise ValueError('Source checksum changed')
            local = archive(BASE, key)
            cloud = archive(CLOUD, key)
            need_mac = retain(key, False, now.date())
            need_drive = retain(key, True, now.date())
            if not need_mac and not need_drive:
                continue
            if not online and (not need_mac or (record and local.exists())):
                continue
            if online and need_drive and cloud.exists() and not (record and record.get('cloud')):
                raise ValueError('Untracked OneDrive file')
            if record and (not need_mac or local.exists()) and (
                    not need_drive or (online and cloud.exists())):
                continue
            with tempfile.TemporaryDirectory(dir=BASE) as work:
                encrypted = Path(work) / 'snapshot.age'
                if local.exists():
                    if not record or digest(local) != record['encrypted']:
                        raise ValueError('Unrecognized or damaged local file')
                    encrypted = local
                else:
                    fetch(key, expected, encrypted, recipient)
                    sha = digest(encrypted)
                    if need_mac:
                        local.parent.mkdir(parents=True, exist_ok=True)
                        os.link(encrypted, local)
                    record = dict(record or {}, source=expected, encrypted=sha)
                    state[key] = record
                    atomic(BASE / 'manifest.json', json.dumps(state, indent=2).encode())
                if online and need_drive and not cloud.exists():
                    cloud.parent.mkdir(parents=True, exist_ok=True)
                    with tempfile.TemporaryDirectory(dir=cloud.parent) as staging:
                        temp = Path(staging) / 'upload'
                        shutil.copyfile(encrypted, temp)
                        if digest(temp) != record['encrypted']:
                            raise ValueError('OneDrive staging mismatch')
                        temp.rename(cloud)
                    record['cloud'] = record['encrypted']
                    atomic(BASE / 'manifest.json', json.dumps(state, indent=2).encode())
                print('Processed', key, flush=True)
        except Exception as exc:
            errors.append(f'{key}: {exc}')
    if not online:
        errors.append('OneDrive folder unavailable')
    if not any(k.startswith('daily/') and k.endswith('.sql.gz') and now - timedelta(hours=36) <= parse(k) <= now for k in items):
        errors.append('No daily snapshot within 36 hours')
    if any(k.endswith('.config.tar.gz.age') for k in state) and not any(
            k.startswith('daily/') and k.endswith('.config.tar.gz.age')
            and now - timedelta(hours=36) <= parse(k) <= now for k in items):
        errors.append('No daily configuration snapshot within 36 hours')
    if errors:
        raise RuntimeError('\n'.join(errors))


def read_recipient(path):
    recipient = path.read_text().strip()
    if not re.fullmatch(r'age1(?:[a-z0-9]{58}|pq1[a-z0-9]+)', recipient):
        raise ValueError('Expected one public age recipient')
    # Validate the checksum and format before contacting the backup server.
    subprocess.run(['age', '-r', recipient], input=b'', stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, check=True)
    return recipient


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['fetch', 'verify', 'plan', 'prune', 'status'])
    action = parser.parse_args().action
    os.umask(0o077)
    BASE.mkdir(parents=True, exist_ok=True)
    with (BASE / '.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        now = datetime.now(NY)
        db = BASE / 'manifest.json'
        state = json.loads(db.read_text()) if db.exists() else {}
        online = DRIVE.is_dir()
        if online and (BASE.resolve().is_relative_to(DRIVE.resolve()) or
                       CLOUD.resolve().is_relative_to(BASE.resolve())):
            raise ValueError('Archives must be independent')
        if action == 'status':
            print('Last completed local staging:', (BASE / 'last-success').read_text()
                  if (BASE / 'last-success').exists() else 'never')
            print('Tracked snapshots:', len(state))
            return
        if action == 'fetch':
            recipient = read_recipient(CONFIG)
            sync(inventory(), state, recipient, now, online)
            atomic(BASE / 'last-success', now.isoformat().encode())
            print('Local staging completed', now.isoformat())
            return
        if not online or not state:
            raise ValueError('Both destinations and a manifest are required')
        pending = []
        for key, record in state.items():
            parse(key)
            for folder, field in [(BASE, 'encrypted'), (CLOUD, 'cloud')]:
                path = archive(folder, key)
                keep = retain(key, folder == CLOUD, now.date())
                if not path.exists():
                    if keep:
                        raise ValueError(f'Missing {path}')
                    continue
                if action != 'plan' and digest(path) != record.get(field):
                    raise ValueError(f'Checksum mismatch {path}')
                if not keep:
                    pending.append(path)
        if action == 'verify':
            print('Verified managed ciphertext against local manifest')
            return
        if action == 'prune':
            if not any(k.startswith('daily/') and k.endswith('.sql.gz') and now - timedelta(hours=36) <= parse(k) <= now
                       for k in state):
                raise ValueError('No recent daily backup')
        for path in pending:
            print('Expired', path)
            if action == 'prune':
                path.unlink()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(datetime.now(NY), error, file=sys.stderr)
        if sys.platform == 'darwin':
            subprocess.run(['/usr/bin/osascript', '-e',
                            'display notification "Check the retrieval log" with title "Backup failed"'],
                           check=False)
        sys.exit(1)
