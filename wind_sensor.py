#!/usr/bin/env python3
"""WS2H pulse acquisition and periodic Inky dashboard update."""
import argparse
import csv
import json
import math
import os
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from gpiozero import DigitalInputDevice

GPIO = 19  # BCM numbering, physical pin 35
SAMPLE_SECONDS = 5.0
DISPLAY_SECONDS = 60.0
DISPLAY_TIMEOUT = 120.0
# Inspeed D3 polycarbonate rotor calibration. Check rotor model before using.
MPH_PER_HZ = 2.73
OFFSET_MPH = 0.53
DATA_FILE = Path(__file__).resolve().parent / 'wind_live.json'
RECORDS_FILE = Path(__file__).resolve().parent / 'wind_records.json'
DASHBOARD = Path(__file__).resolve().parent / 'wind_dashboard.py'
LOG_DIR = Path(__file__).resolve().parent / 'wind_logs'
PST = timezone(timedelta(hours=-8), 'PST')

count = 0
lock = Lock()

def pulse():
    global count
    with lock:
        count += 1

def write_json(payload):
    tmp = DATA_FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps(payload, indent=2))
    os.replace(tmp, DATA_FILE)

def append_sample(stamp, pulses, elapsed, hz, mph):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    sample = {
        'timestamp': stamp.isoformat(),
        'gpio': GPIO,
        'pulse_count': pulses,
        'sample_seconds': elapsed,
        'frequency_hz': hz,
        'wind_speed_mph': mph,
    }
    base = LOG_DIR / f'wind_{stamp:%Y-%m-%d}'
    with base.with_suffix('.csv').open('a', encoding='utf-8', newline='') as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=sample.keys())
        if csv_file.tell() == 0:
            writer.writeheader()
        writer.writerow(sample)
    with base.with_suffix('.jsonl').open('a', encoding='utf-8') as json_file:
        json_file.write(json.dumps(sample) + '\n')

def period_starts(stamp):
    today = stamp.date()
    return {
        'max_1d': today.isoformat(),
        'max_1w': (today - timedelta(days=(today.weekday() + 1) % 7)).isoformat(),
        'max_1m': today.replace(day=1).isoformat(),
    }

def write_records(records):
    tmp = RECORDS_FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps(records, indent=2, allow_nan=False), encoding='utf-8')
    os.replace(tmp, RECORDS_FILE)

def update_records(records, stamp, mph):
    changed = False
    for key, start in period_starts(stamp).items():
        if records[key]['period_start'] != start:
            records[key] = {'mph': 0.0, 'when': '', 'period_start': start}
            changed = True
    for key in ('max_1d', 'max_1w', 'max_1m', 'max_alltime'):
        if mph > records[key]['mph']:
            records[key]['mph'] = mph
            records[key]['when'] = stamp.strftime('%m/%d/%Y %H:%M')
            changed = True
    if changed:
        write_records(records)

def load_records(stamp):
    try:
        text = RECORDS_FILE.read_text(encoding='utf-8')
    except FileNotFoundError:
        records = {'version': 1}
        for key, start in period_starts(stamp).items():
            records[key] = {'mph': 0.0, 'when': '', 'period_start': start}
        records['max_alltime'] = {'mph': 0.0, 'when': ''}
        write_records(records)
        return records

    records = json.loads(text)
    if not isinstance(records, dict) or records.get('version') != 1:
        raise ValueError(f'Invalid records file {RECORDS_FILE}: unsupported format')
    for key in ('max_1d', 'max_1w', 'max_1m', 'max_alltime'):
        record = records.get(key)
        if not isinstance(record, dict):
            raise ValueError(f'Invalid records file {RECORDS_FILE}: missing {key}')
        mph = record.get('mph')
        when = record.get('when')
        if (type(mph) not in (int, float) or not math.isfinite(mph) or mph < 0
                or not isinstance(when, str) or (mph > 0 and not when)):
            raise ValueError(f'Invalid records file {RECORDS_FILE}: invalid {key} value')
        if when:
            try:
                datetime.strptime(when, '%m/%d/%Y %H:%M')
            except ValueError as exc:
                raise ValueError(f'Invalid records file {RECORDS_FILE}: invalid {key} time') from exc
        if key != 'max_alltime':
            start = record.get('period_start')
            if not isinstance(start, str):
                raise ValueError(f'Invalid records file {RECORDS_FILE}: missing {key} period')
            try:
                date.fromisoformat(start)
            except ValueError as exc:
                raise ValueError(f'Invalid records file {RECORDS_FILE}: invalid {key} period') from exc
    update_records(records, stamp, 0.0)
    return records

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--no-display', action='store_true', help='Disable display updates')
    parser.add_argument('--display-interval', type=int, default=DISPLAY_SECONDS, metavar='SECONDS',
                        help='Seconds between display updates (minimum 60, default 60)')
    args = parser.parse_args()
    if args.display_interval < DISPLAY_SECONDS:
        parser.error('--display-interval must be at least 60 seconds')
    records = load_records(datetime.now(PST))
    # Active-low open-drain signal: falling edge generates one count.
    sensor = DigitalInputDevice(GPIO, pull_up=True)
    sensor.when_activated = pulse
    print(f'WS2H acquisition started: BCM GPIO{GPIO} (physical pin 35)', flush=True)
    print(f'5-second samples; display interval {args.display_interval:g}s', flush=True)
    last = time.monotonic()
    next_display = last + args.display_interval
    display_process = None
    display_started = 0.0
    display_timed_out = False
    try:
        while True:
            time.sleep(SAMPLE_SECONDS)
            now = time.monotonic()
            with lock:
                pulses = count
                globals()['count'] = 0
            elapsed = now - last
            last = now
            hz = pulses / elapsed
            # At zero pulses, report calm rather than applying calibration intercept.
            mph = max(0.0, MPH_PER_HZ * hz + OFFSET_MPH) if pulses else 0.0
            stamp = datetime.now(PST)
            print(f'{stamp.isoformat(timespec="seconds")} | GPIO{GPIO} | pulses={pulses:3d} | '
                  f'window={elapsed:.2f}s | frequency={hz:.2f} Hz | wind={mph:.2f} mph', flush=True)
            append_sample(stamp, pulses, elapsed, hz, mph)
            update_records(records, stamp, mph)
            payload = {'timestamp': stamp.isoformat(), 'current_speed': mph,
                       'pulse_count': pulses, 'frequency_hz': hz,
                       **{key: {'mph': records[key]['mph'], 'when': records[key]['when']}
                          for key in ('max_1d', 'max_1w', 'max_1m', 'max_alltime')}}
            write_json(payload)
            if display_process is not None:
                returncode = display_process.poll()
                if returncode is not None:
                    if returncode and not display_timed_out:
                        print(f'Display error (exit {returncode}); see output above.', flush=True)
                    display_process = None
                elif not display_timed_out and now - display_started >= DISPLAY_TIMEOUT:
                    print(f'Display update timed out after {DISPLAY_TIMEOUT:.0f}s; stopping it.', flush=True)
                    display_process.kill()
                    display_timed_out = True
            if not args.no_display and now >= next_display:
                next_display = now + args.display_interval
                if display_process is not None:
                    print('Display update skipped: previous update still running.', flush=True)
                    continue
                if not DASHBOARD.exists():
                    print('Display skipped: wind_dashboard.py not found.', flush=True)
                    continue
                print('Updating Inky display...', flush=True)
                try:
                    display_process = subprocess.Popen(
                        [sys.executable, '-u', str(DASHBOARD)],
                        cwd=str(DASHBOARD.parent), start_new_session=True)
                    display_started = time.monotonic()
                    next_display = display_started + args.display_interval
                    display_timed_out = False
                except OSError as exc:
                    print(f'Display update failed; sensor logging continues: {exc}', flush=True)
    except KeyboardInterrupt:
        print('Stopping sensor acquisition.', flush=True)
    finally:
        try:
            if display_process is not None and display_process.poll() is None:
                display_process.terminate()
                try:
                    display_process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    display_process.kill()
                    display_process.wait()
        finally:
            sensor.close()

if __name__ == '__main__':
    main()
