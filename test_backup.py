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

    def test_config(self):
        import config_capture
        import tarfile
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for folder in ['daily', 'manual', 'weekly', 'monthly', 'modules']:
                (root / folder).mkdir()
            for name in (*config_capture.UNITS, 'worldserver.conf', 'authserver.conf',
                         'modules/demo.conf', 'modules/skip.conf.dist', 'private.key'):
                (root / name).write_text('synthetic')
            buf = io.BytesIO()
            config_capture.capture(root, root, buf)
            identity = root / 'identity'
            subprocess.run(['age-keygen', '-o', identity], check=True, stderr=subprocess.PIPE)
            recipient = subprocess.check_output(['age-keygen', '-y', identity], text=True).strip()
            key = 'daily/azerothcore-2026-12-15_04-05-00.config.tar.gz.age'
            data = subprocess.check_output(['age', '-r', recipient], input=buf.getvalue())
            sha = hashlib.sha256(data).hexdigest()
            (root / key).write_bytes(data)
            (root / (key + '.sha256')).write_text(sha + '  ' + Path(key).name)
            ssh = [sys.executable, '-B', '-c', 'import export,sys,pathlib; export.serve(sys.argv[2],pathlib.Path(sys.argv[1]),sys.stdout.buffer)', temp]
            now = b.datetime(2026, 12, 15, 5, tzinfo=b.NY)
            with patch.multiple(b, SSH=ssh, BASE=root / 'mac', CLOUD=root / 'drive'):
                b.BASE.mkdir()
                self.assertEqual(b.inventory(), {key: sha})
                with self.assertRaisesRegex(RuntimeError, 'No daily snapshot'):
                    b.sync(b.inventory(), {}, recipient, now, True)
                self.assertEqual((b.BASE / key).read_bytes(), data)
                clear = subprocess.check_output(['age', '-d', '-i', identity, b.CLOUD / key])
                with tarfile.open(fileobj=io.BytesIO(clear)) as tar:
                    self.assertEqual(set(tar.getnames()), {'installation.json', 'etc/authserver.conf', 'etc/worldserver.conf',
                        'etc/modules/demo.conf'} | {'systemd/' + x for x in config_capture.UNITS})
                with self.assertRaises(ValueError):
                    b.fetch(key, '0' * 64, root / 'reject', recipient)
            (root / 'modules/bad.conf').symlink_to(root / 'private.key')
            with self.assertRaises(OSError):
                config_capture.capture(root, root, io.BytesIO())

    def test_manifest(self):
        import config_capture as c
        self.assertEqual(c.public_url('https://user:secret@github.com/org/repo.git?token=x'),
                         'https://github.com/org/repo.git')
        self.assertEqual(c.public_url('git@github.com:org/repo.git'), 'https://github.com/org/repo.git')
        self.assertIsNone(c.public_url('https://private.invalid/org/repo.git'))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'modules/mod-local').mkdir(parents=True)
            cmake = root / 'build/CMakeFiles/3.30.1'
            cmake.mkdir(parents=True)
            (cmake / 'CMakeCXXCompiler.cmake').write_text('set(CMAKE_CXX_COMPILER_VERSION "21.1.8")')
            (root / 'build/CMakeCache.txt').write_text(
                'CMAKE_CACHE_MAJOR_VERSION:INTERNAL=3\nCMAKE_CACHE_MINOR_VERSION:INTERNAL=30\n'
                'CMAKE_CACHE_PATCH_VERSION:INTERNAL=1\nMODULES:STRING=static\n'
                'WITH_PASSWORD:STRING=hidden\nCMAKE_CXX_FLAGS:STRING=-DSECRET=hidden\n')
            binary = root / 'env/dist/bin/worldserver'
            binary.parent.mkdir(parents=True)
            binary.write_bytes(b'AzerothCore rev. abcdef012345 (test)')
            pid = root / 'proc/42'
            pid.mkdir(parents=True)
            (pid / 'comm').write_text('worldserver\n')
            (pid / 'exe').symlink_to(binary)
            record = c.installation(root, root / 'proc')
            self.assertEqual(record['build']['settings'], {'MODULES': 'static'})
            self.assertEqual(record['build']['compilers']['CXX']['VERSION'], '21.1.8')
            self.assertIsNone(record['modules'][0]['commit'])
            self.assertEqual(record['executables']['worldserver']['running'][0]['embedded_revision'],
                             'abcdef012345')
