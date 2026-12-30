"""Securely retrieve wind readings and retain an incremental local cache."""

import hashlib
import json
import math
import os
import posixpath
import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import paramiko


PST = timezone(timedelta(hours=-8), 'PST')
LOG_NAME = re.compile(r'^wind_\d{4}-\d{2}-\d{2}\.jsonl$')
CACHE_NAME = re.compile(r'^[0-9a-f]{64}$')
RECORD_KEYS = {
    'Daily': 'max_1d',
    'Weekly': 'max_1w',
    'Monthly': 'max_1m',
    'All-time': 'max_alltime',
}


@dataclass(frozen=True)
class Reading:
    timestamp: datetime
    mph: float


@dataclass(frozen=True)
class Record:
    mph: float
    timestamp: Optional[datetime]
    period_start: Optional[str] = None


@dataclass(frozen=True)
class Connection:
    host: str
    username: str
    remote_directory: str
    authentication: str


@dataclass(frozen=True)
class FetchResult:
    readings: list
    current: Reading
    records: dict
    cache_directory: Path


def parse_speed(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError('Wind speed must be a number')
    if not math.isfinite(value) or value < 0:
        raise ValueError('Wind speed must be finite and non-negative')
    return float(value)


def parse_timestamp(value):
    if not isinstance(value, str):
        raise ValueError('Timestamp must be a string')
    timestamp = datetime.fromisoformat(value)
    if timestamp.utcoffset() is None:
        raise ValueError('Timestamp must include a UTC offset')
    return timestamp.astimezone(PST)


def parse_log_line(line):
    payload = json.loads(line)
    if not isinstance(payload, dict):
        raise ValueError('Log entry must be an object')
    return Reading(parse_timestamp(payload['timestamp']), parse_speed(payload['wind_speed_mph']))


def read_remote_json(sftp, path):
    with sftp.open(path, 'rb') as remote:
        data = remote.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise ValueError(f'Remote JSON file is too large: {path}')
    payload = json.loads(data)
    if not isinstance(payload, dict):
        raise ValueError(f'Remote JSON file must contain an object: {path}')
    return payload


def sync_log(sftp, remote_path, remote_size, local_path):
    """Sync complete validated lines, replacing the cache if the log changed."""
    local_size = local_path.stat().st_size if local_path.exists() else 0
    replacing = remote_size < local_size

    temp_path = local_path.with_suffix('.part')
    try:
        with sftp.open(remote_path, 'rb') as remote:
            if local_size and not replacing:
                tail_size = min(local_size, 4096)
                with local_path.open('rb') as cached:
                    cached.seek(local_size - tail_size)
                    tail = cached.read(tail_size)
                remote.seek(local_size - tail_size)
                if remote.read(tail_size) != tail:
                    replacing = True
            if replacing:
                local_size = 0
            elif remote_size == local_size:
                return

            remote.seek(local_size)
            remaining = remote_size - local_size
            pending = b''
            added = False
            with temp_path.open('wb') as temporary:
                if local_size:
                    with local_path.open('rb') as cached:
                        shutil.copyfileobj(cached, temporary)
                while remaining:
                    chunk = remote.read(min(65536, remaining))
                    if not chunk:
                        raise OSError(f'Remote log changed during download: {remote_path}')
                    remaining -= len(chunk)
                    pending += chunk
                    lines = pending.split(b'\n')
                    pending = lines.pop()
                    for line in lines:
                        try:
                            parse_log_line(line)
                        except (KeyError, TypeError, UnicodeError, ValueError) as exc:
                            raise ValueError(f'Invalid record in remote log: {remote_path}') from exc
                        temporary.write(line + b'\n')
                        added = True
                    if len(pending) > 1024 * 1024:
                        raise ValueError(f'Incomplete remote log line is too large: {remote_path}')
            if added or replacing:
                os.replace(temp_path, local_path)
    finally:
        if temp_path.exists():
            temp_path.unlink()


def sync_logs(sftp, remote_directory, cache_directory):
    cache_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    remote_logs = posixpath.join(remote_directory, 'wind_logs')
    for entry in sorted(sftp.listdir_attr(remote_logs), key=lambda item: item.filename):
        if LOG_NAME.fullmatch(entry.filename):
            sync_log(sftp, posixpath.join(remote_logs, entry.filename), entry.st_size,
                     cache_directory / entry.filename)

    readings = []
    for local_path in sorted(cache_directory.glob('wind_*.jsonl')):
        readings.extend(read_log(local_path))
    readings.sort(key=lambda reading: reading.timestamp)
    return readings


def read_log(path, skip_partial=False):
    readings = []
    with path.open('rb') as log:
        for line_number, line in enumerate(log, 1):
            if skip_partial and not line.endswith(b'\n'):
                break
            try:
                readings.append(parse_log_line(line))
            except (KeyError, TypeError, UnicodeError, ValueError) as exc:
                raise ValueError(f'Invalid cached log {path.name}, line {line_number}') from exc
    return readings


def load_local_logs(folder):
    """Read saved logs without connecting to the Pi or writing to the folder.

    Logs may be in the folder itself or in its per-connection cache subfolders.
    """
    folder = Path(folder)
    if not folder.is_dir():
        raise ValueError(f'The data folder is unavailable: {folder}')
    directories = [folder] + [path for path in folder.iterdir()
                              if CACHE_NAME.fullmatch(path.name) and path.is_dir()]
    readings = set()
    for directory in directories:
        for path in directory.iterdir():
            if LOG_NAME.fullmatch(path.name) and path.is_file():
                # A log still being copied or synced can end mid-line.
                readings.update(read_log(path, skip_partial=True))
    return sorted(readings, key=lambda reading: (reading.timestamp, reading.mph))


def parse_records(payload, readings):
    if payload.get('version') != 1:
        raise ValueError('Unsupported wind records file format')
    result = {}
    for name, key in RECORD_KEYS.items():
        record = payload[key]
        if not isinstance(record, dict):
            raise ValueError(f'Invalid wind record: {key}')
        mph = parse_speed(record['mph'])
        when = record['when']
        if not isinstance(when, str) or (mph > 0 and not when):
            raise ValueError(f'Invalid wind record time: {key}')
        timestamp = datetime.strptime(when, '%m/%d/%Y %H:%M').replace(tzinfo=PST) if when else None
        if timestamp is not None:
            for reading in readings:
                if (reading.mph == mph
                        and reading.timestamp.replace(second=0, microsecond=0) == timestamp):
                    timestamp = reading.timestamp
                    break
        period_start = record.get('period_start')
        if name != 'All-time':
            if not isinstance(period_start, str):
                raise ValueError(f'Missing wind record period: {key}')
            datetime.strptime(period_start, '%Y-%m-%d')
        result[name] = Record(mph, timestamp, period_start)
    return result


def fetch_from_pi(connection, password, cache_root):
    if not connection.host or not connection.username or not connection.remote_directory:
        raise ValueError('Address, username, and remote directory are required')
    if connection.authentication not in ('key', 'password'):
        raise ValueError('Unsupported SSH authentication method')
    if connection.authentication == 'password' and not password:
        raise ValueError('A password is required for password authentication')

    client = paramiko.SSHClient()
    client.load_system_host_keys()
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    try:
        client.connect(
            connection.host, username=connection.username,
            password=password if connection.authentication == 'password' else None,
            allow_agent=connection.authentication == 'key',
            look_for_keys=connection.authentication == 'key',
            timeout=10, banner_timeout=10, auth_timeout=10,
        )
        transport = client.get_transport()
        if transport is None or not transport.is_active():
            raise ConnectionError('SSH connection is not active')
        key = transport.get_remote_server_key().asbytes()
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(20)
            directory = connection.remote_directory
            if directory == '~':
                directory = sftp.normalize('.')
            elif directory.startswith('~/'):
                directory = posixpath.join(sftp.normalize('.'), directory[2:])
            if not directory.startswith('/'):
                raise ValueError('Remote directory must be absolute or start with ~/')
            directory = posixpath.normpath(directory)
            identity = hashlib.sha256(
                key + b'\0' + connection.username.encode() + b'\0' + directory.encode()
            ).hexdigest()
            cache_directory = Path(cache_root) / identity
            live = read_remote_json(sftp, posixpath.join(directory, 'wind_live.json'))
            record_payload = read_remote_json(sftp, posixpath.join(directory, 'wind_records.json'))
            current = Reading(parse_timestamp(live['timestamp']), parse_speed(live['current_speed']))
            readings = sync_logs(sftp, directory, cache_directory)
            records = parse_records(record_payload, readings)
            return FetchResult(readings, current, records, cache_directory)
    except paramiko.BadHostKeyException as exc:
        raise ValueError('The Pi SSH host key has changed. Verify its identity before reconnecting.') from exc
    except paramiko.AuthenticationException as exc:
        raise ValueError('SSH authentication failed. Check the username and selected authentication method.') from exc
    except paramiko.SSHException as exc:
        if 'not found in known_hosts' in str(exc):
            raise ValueError(
                'The Pi SSH host key is not trusted. Verify it and connect once using your SSH client.'
            ) from exc
        raise
    finally:
        client.close()
