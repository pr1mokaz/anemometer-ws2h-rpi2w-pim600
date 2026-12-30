import io
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import paramiko

from wind_remote import (Connection, PST, Reading, fetch_from_pi, load_local_logs, parse_records,
                         sync_logs)


class LocalSFTP:
    def __init__(self, root):
        self.root = root

    def path(self, remote_path):
        return self.root / remote_path.lstrip('/')

    def listdir_attr(self, remote_path):
        return [SimpleNamespace(filename=path.name, st_size=path.stat().st_size)
                for path in self.path(remote_path).iterdir()]

    def open(self, remote_path, mode):
        return self.path(remote_path).open(mode)


def log_line(timestamp, mph):
    return json.dumps({'timestamp': timestamp, 'wind_speed_mph': mph}).encode() + b'\n'


class LocalLogTests(unittest.TestCase):
    def test_merges_folders_and_skips_partial_line(self):
        line = b'{"timestamp": "2026-12-27T10:00:00-08:00", "wind_speed_mph": 2}\n'
        other = b'{"timestamp": "2026-12-26T10:00:00-08:00", "wind_speed_mph": 5}\n'
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name, data in (('a' * 64, line + b'{"timest'), ('b' * 64, line + other),
                               ('unrelated', b'not a log\n')):
                (root / name).mkdir()
                (root / name / 'wind_2026-12-27.jsonl').write_bytes(data)
            self.assertEqual([reading.mph for reading in load_local_logs(root)], [5, 2])
            self.assertEqual([reading.mph for reading in load_local_logs(root / ('a' * 64))], [2])
            with self.assertRaises(ValueError):
                load_local_logs(root / 'missing')


class RemoteCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.remote = root / 'remote' / 'pi' / 'wind_logs'
        self.remote.mkdir(parents=True)
        self.cache = root / 'cache'
        self.sftp = LocalSFTP(root / 'remote')
        self.file = self.remote / 'wind_2026-12-27.jsonl'

    def test_incremental_sync_keeps_complete_lines_and_retains_deleted_remote_file(self):
        first = log_line('2026-12-27T12:00:00-08:00', 2)
        second = log_line('2026-12-27T12:00:05-08:00', 3)
        self.file.write_bytes(first + second[:15])
        readings = sync_logs(self.sftp, '/pi', self.cache)
        self.assertEqual([reading.mph for reading in readings], [2])
        self.assertEqual((self.cache / self.file.name).read_bytes(), first)

        with self.file.open('ab') as remote:
            remote.write(second[15:])
        readings = sync_logs(self.sftp, '/pi', self.cache)
        self.assertEqual([reading.mph for reading in readings], [2, 3])
        self.assertEqual((self.cache / self.file.name).read_bytes(), first + second)

        self.file.unlink()
        self.assertEqual([reading.mph for reading in sync_logs(self.sftp, '/pi', self.cache)],
                         [2, 3])

    def test_changed_remote_log_replaces_only_affected_cache(self):
        original = log_line('2026-12-27T12:00:00-08:00', 2)
        self.file.write_bytes(original)
        sync_logs(self.sftp, '/pi', self.cache)
        other = self.cache / 'wind_2026-12-26.jsonl'
        other.write_bytes(log_line('2026-12-26T12:00:00-08:00', 1))
        replacement = log_line('2026-12-27T12:00:00-08:00', 9)
        self.file.write_bytes(replacement)
        readings = sync_logs(self.sftp, '/pi', self.cache)
        self.assertEqual([reading.mph for reading in readings], [1, 9])
        self.assertEqual((self.cache / self.file.name).read_bytes(), replacement)
        self.assertTrue(other.exists())

    def test_invalid_new_line_does_not_change_cache(self):
        original = log_line('2026-12-27T12:00:00-08:00', 2)
        self.file.write_bytes(original)
        sync_logs(self.sftp, '/pi', self.cache)
        with self.file.open('ab') as remote:
            remote.write(b'not json\n')
        with self.assertRaisesRegex(ValueError, 'Invalid record in remote log'):
            sync_logs(self.sftp, '/pi', self.cache)
        self.assertEqual((self.cache / self.file.name).read_bytes(), original)

    def test_truncated_remote_log_is_resynced_including_when_empty(self):
        first = log_line('2026-12-27T12:00:00-08:00', 2)
        second = log_line('2026-12-27T12:00:05-08:00', 3)
        self.file.write_bytes(first + second)
        sync_logs(self.sftp, '/pi', self.cache)
        self.file.write_bytes(second)
        self.assertEqual([reading.mph for reading in sync_logs(self.sftp, '/pi', self.cache)], [3])
        self.assertEqual((self.cache / self.file.name).read_bytes(), second)

        self.file.write_bytes(b'')
        self.assertEqual(sync_logs(self.sftp, '/pi', self.cache), [])
        self.assertEqual((self.cache / self.file.name).read_bytes(), b'')

        self.file.write_bytes(first)
        self.assertEqual([reading.mph for reading in sync_logs(self.sftp, '/pi', self.cache)], [2])

    def test_invalid_replacement_does_not_change_cache(self):
        original = log_line('2026-12-27T12:00:00-08:00', 2)
        self.file.write_bytes(original)
        sync_logs(self.sftp, '/pi', self.cache)
        self.file.write_bytes(b'not json\n')
        with self.assertRaisesRegex(ValueError, 'Invalid record in remote log'):
            sync_logs(self.sftp, '/pi', self.cache)
        self.assertEqual((self.cache / self.file.name).read_bytes(), original)

    def test_interrupted_replacement_does_not_change_cache(self):
        original = log_line('2026-12-27T12:00:00-08:00', 2)
        self.file.write_bytes(original)
        sync_logs(self.sftp, '/pi', self.cache)
        self.file.write_bytes(b'partial')
        with patch.object(self.sftp, 'open', return_value=io.BytesIO(b'')):
            with self.assertRaisesRegex(OSError, 'changed during download'):
                sync_logs(self.sftp, '/pi', self.cache)
        self.assertEqual((self.cache / self.file.name).read_bytes(), original)

    def test_record_timestamp_matches_exact_logged_sample(self):
        sample = Reading(datetime(2026, 12, 27, 12, 34, 52, tzinfo=PST), 7.25)
        entry = {'mph': 7.25, 'when': '12/27/2026 12:34', 'period_start': '2026-12-27'}
        payload = {
            'version': 1,
            'max_1d': entry,
            'max_1w': entry,
            'max_1m': entry,
            'max_alltime': {'mph': 7.25, 'when': '12/27/2026 12:34'},
        }
        records = parse_records(payload, [sample])
        self.assertEqual(records['Daily'].timestamp, sample.timestamp)
        self.assertEqual(records['All-time'].mph, sample.mph)

    def test_untrusted_host_and_failed_authentication_are_reported(self):
        connection = Connection('pi.example', 'user', '~/project', 'key')
        for error, message in (
                (paramiko.SSHException("Server 'pi.example' not found in known_hosts"),
                 'host key is not trusted'),
                (paramiko.AuthenticationException('bad credentials'), 'authentication failed')):
            with self.subTest(message=message), patch('wind_remote.paramiko.SSHClient') as client:
                client.return_value.connect.side_effect = error
                with self.assertRaisesRegex(ValueError, message):
                    fetch_from_pi(connection, None, self.cache)
                client.return_value.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
