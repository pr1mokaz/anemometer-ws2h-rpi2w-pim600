#!/usr/bin/env python3
"""WS2H pulse acquisition and periodic Inky dashboard update."""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from threading import Lock
from gpiozero import DigitalInputDevice

GPIO = 19  # BCM numbering, physical pin 35
SAMPLE_SECONDS = 5.0
DISPLAY_SECONDS = 60.0
# Inspeed D3 polycarbonate rotor calibration. Check rotor model before using.
MPH_PER_HZ = 2.73
OFFSET_MPH = 0.53
DATA_FILE = Path(__file__).resolve().parent / 'wind_live.json'
DASHBOARD = Path(__file__).resolve().parent / 'wind_dashboard.py'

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

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--no-display', action='store_true', help='Only log to console')
    args = parser.parse_args()
    # Active-low open-drain signal: falling edge generates one count.
    sensor = DigitalInputDevice(GPIO, pull_up=True)
    sensor.when_activated = pulse
    print(f'WS2H acquisition started: BCM GPIO{GPIO} (physical pin 35)', flush=True)
    print(f'5-second samples; display interval {DISPLAY_SECONDS:.0f}s', flush=True)
    history = {'max_1d': (0.0, ''), 'max_1w': (0.0, ''), 'max_1m': (0.0, ''), 'max_alltime': (0.0, '')}
    last = time.monotonic()
    next_display = last + DISPLAY_SECONDS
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
            stamp = datetime.now().astimezone()
            print(f'{stamp.isoformat(timespec="seconds")} | GPIO{GPIO} | pulses={pulses:3d} | '
                  f'window={elapsed:.2f}s | frequency={hz:.2f} Hz | wind={mph:.2f} mph', flush=True)
            # Prototype-only maxima. Restart resets them; long-term persistence comes later.
            for key in history:
                if mph > history[key][0]:
                    history[key] = (mph, stamp.strftime('%m/%d/%Y %H:%M'))
            payload = {'timestamp': stamp.isoformat(), 'current_speed': mph,
                       'pulse_count': pulses, 'frequency_hz': hz,
                       **{key: {'mph': value[0], 'when': value[1]} for key, value in history.items()}}
            write_json(payload)
            if not args.no_display and now >= next_display:
                next_display = now + DISPLAY_SECONDS
                if not DASHBOARD.exists():
                    print('Display skipped: wind_dashboard.py not found.', flush=True)
                    continue
                print('Updating Inky display...', flush=True)
                try:
                    result = subprocess.run([sys.executable, str(DASHBOARD)],
                                            cwd=str(DASHBOARD.parent), timeout=120,
                                            capture_output=True, text=True)
                    if result.stdout:
                        print(result.stdout, end='', flush=True)
                    if result.returncode:
                        print(f'Display error (exit {result.returncode}): {result.stderr}', flush=True)
                except Exception as exc:
                    print(f'Display update failed; sensor logging continues: {exc}', flush=True)
    except KeyboardInterrupt:
        print('Stopping sensor acquisition.', flush=True)
    finally:
        sensor.close()

if __name__ == '__main__':
    main()
