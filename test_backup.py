import gzip
import hashlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import backup as b
import export


class Test(unittest.TestCase):
    def test_policy(self):
        now = b.datetime(2026, 12, 15).date()
        for stamp, mac, drive in [('2026-11-09', False, True), ('2026-11-08', True, True),
                                  ('2024-01-01', True, True), ('2020-01-01', False, True),
                                  ('2023-03-01', False, False)]:
            key = f'daily/azerothcore-{stamp}_04-00-00.sql.gz'
            self.assertEqual([b.retain(key, x, now) for x in (False, True)], [mac, drive])
            self.assertTrue(b.retain(key.replace('daily', 'manual'), False, now))
        with self.assertRaises(ValueError):
            b.parse('daily/../../bad')

    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for group in ['daily', 'weekly', 'monthly', 'manual']:
                (root / group).mkdir()
            key = 'daily/azerothcore-2026-12-15_04-00-00.sql.gz'
            data = gzip.compress(b'SELECT 1;')
            sha = hashlib.sha256(data).hexdigest()
            (root / key).write_bytes(data)
            (root / (key + '.sha256')).write_text(sha + '  ' + Path(key).name)
            with self.assertRaises(ValueError):
                export.serve('get ../private', root, io.BytesIO())
            identity = root / 'test.key'
            subprocess.run(['age-keygen', '-o', identity], check=True, stderr=subprocess.PIPE)
            recipient = subprocess.check_output(['age-keygen', '-y', identity], text=True).strip()
            config = root / 'recipient.txt'
            config.write_text(recipient + '\n')
            self.assertEqual(b.read_recipient(config), recipient)
            config.write_text(recipient + '\n' + recipient)
            with self.assertRaises(ValueError):
                b.read_recipient(config)
            ssh = [sys.executable, '-B', '-c', 'import export,sys,pathlib; sys.tracebacklimit=0; export.serve(sys.argv[2],pathlib.Path(sys.argv[1]),sys.stdout.buffer)', temp]
            now = b.datetime(2026, 12, 15, 5, tzinfo=b.NY)
            with patch.multiple(b, SSH=ssh, BASE=root, CLOUD=root / 'drive'):
                items = b.inventory()
                self.assertEqual(items, {key: sha})
                with self.assertRaises(ValueError):
                    b.fetch(key, '0'*64, root / 'reject', recipient)
                (root / key).write_bytes(data[:-4])
                with self.assertRaises(RuntimeError):
                    b.sync(items, {}, recipient, now, True)
                self.assertFalse(b.archive(root, key).exists())
                (root / key).write_bytes(data)
                state = {}
                with self.assertRaisesRegex(RuntimeError, 'OneDrive'):
                    b.sync(items, state, recipient, now, False)
                (root / key).unlink()
                with self.assertRaisesRegex(RuntimeError, 'No daily'):
                    b.sync({}, state, recipient, now, True)
                cloud = b.archive(b.CLOUD, key)
                self.assertEqual(cloud.read_bytes(), b.archive(root, key).read_bytes())
                self.assertEqual(subprocess.check_output(['age', '-d', '-i', identity, cloud]), data)
                b.sync(items, state, recipient, now, True)
                with self.assertRaisesRegex(RuntimeError, 'changed'):
                    b.sync({key: '0'*64}, state, recipient, now, True)
