import contextlib
import csv
import importlib.util
import io
import json
import sys
import tempfile
import time
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch


gpiozero = types.ModuleType('gpiozero')
gpiozero.DigitalInputDevice = Mock()
spec = importlib.util.spec_from_file_location('wind_sensor', Path(__file__).with_name('wind_sensor.py'))
wind_sensor = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {'gpiozero': gpiozero}):
    spec.loader.exec_module(wind_sensor)


class WindLoggingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        patcher = patch.object(wind_sensor, 'LOG_DIR', self.root / 'wind_logs')
        patcher.start()
        self.addCleanup(patcher.stop)
        records_patcher = patch.object(wind_sensor, 'RECORDS_FILE', self.root / 'wind_records.json')
        records_patcher.start()
        self.addCleanup(records_patcher.stop)

    def test_append_and_daily_rollover(self):
        before_midnight = datetime(2026, 12, 31, 23, 59, 59, tzinfo=wind_sensor.PST)
        after_midnight = before_midnight + timedelta(seconds=5)
        wind_sensor.append_sample(before_midnight, 2, 5.1, 2 / 5.1, 1.6)
        wind_sensor.append_sample(before_midnight, 0, 5.0, 0.0, 0.0)
        wind_sensor.append_sample(after_midnight, 1, 5.0, 0.2, 1.08)

        csv_path = wind_sensor.LOG_DIR / 'wind_2026-12-31.csv'
        json_path = wind_sensor.LOG_DIR / 'wind_2026-12-31.jsonl'
        with csv_path.open(newline='', encoding='utf-8') as csv_file:
            rows = list(csv.DictReader(csv_file))
        json_rows = [json.loads(line) for line in json_path.read_text(encoding='utf-8').splitlines()]
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(json_rows), 2)
        self.assertEqual(rows[0]['timestamp'], '2026-12-31T23:59:59-08:00')
        self.assertEqual(set(rows[0]), set(json_rows[0]))
        for key in ('gpio', 'pulse_count'):
            self.assertEqual(int(rows[0][key]), json_rows[0][key])
        for key in ('sample_seconds', 'frequency_hz', 'wind_speed_mph'):
            self.assertEqual(float(rows[0][key]), json_rows[0][key])
        self.assertEqual(rows[0]['timestamp'], json_rows[0]['timestamp'])
        self.assertEqual(json_rows[1]['wind_speed_mph'], 0.0)
        self.assertTrue((wind_sensor.LOG_DIR / 'wind_2027-01-01.csv').exists())
        next_day = wind_sensor.LOG_DIR / 'wind_2027-01-01.jsonl'
        self.assertEqual(json.loads(next_day.read_text(encoding='utf-8'))['pulse_count'], 1)
        summer = datetime(2026, 7, 1, tzinfo=timezone.utc).astimezone(wind_sensor.PST)
        self.assertEqual(summer.utcoffset(), timedelta(hours=-8))

    def test_no_display_logs_sample_with_fixed_pst(self):
        clock = [0.0]

        def sleep(seconds):
            if clock[0]:
                raise KeyboardInterrupt
            clock[0] += seconds
            wind_sensor.pulse()
            wind_sensor.pulse()

        device = Mock()
        wind_sensor.count = 0
        fake_time = types.SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep)
        with patch.object(wind_sensor, 'time', fake_time), \
             patch.object(wind_sensor, 'DATA_FILE', self.root / 'wind_live.json'), \
             patch.object(wind_sensor, 'DigitalInputDevice', return_value=device), \
             patch.object(sys, 'argv', ['wind_sensor.py', '--no-display']), \
             contextlib.redirect_stdout(io.StringIO()):
            wind_sensor.main()

        logs = list(wind_sensor.LOG_DIR.glob('*.jsonl'))
        self.assertEqual(len(logs), 1)
        sample = json.loads(logs[0].read_text(encoding='utf-8'))
        timestamp = datetime.fromisoformat(sample['timestamp'])
        self.assertEqual(timestamp.utcoffset(), timedelta(hours=-8))
        self.assertEqual(sample['pulse_count'], 2)
        self.assertEqual(sample['sample_seconds'], 5.0)
        self.assertAlmostEqual(sample['frequency_hz'], 0.4)
        self.assertAlmostEqual(sample['wind_speed_mph'], 1.622)
        live = json.loads((self.root / 'wind_live.json').read_text(encoding='utf-8'))
        self.assertEqual(datetime.fromisoformat(live['timestamp']).utcoffset(), timedelta(hours=-8))
        records = json.loads(wind_sensor.RECORDS_FILE.read_text(encoding='utf-8'))
        self.assertAlmostEqual(records['max_alltime']['mph'], 1.622)
        self.assertEqual(live['max_alltime']['mph'], records['max_alltime']['mph'])
        device.close.assert_called_once()

    def test_records_persist_and_reset_by_calendar_period(self):
        saturday = datetime(2027, 1, 30, 23, 59, tzinfo=wind_sensor.PST)
        records = wind_sensor.load_records(saturday)
        wind_sensor.update_records(records, saturday, 12.0)
        wind_sensor.update_records(records, saturday, 4.0)
        self.assertEqual(wind_sensor.load_records(saturday)['max_alltime']['mph'], 12.0)

        sunday = datetime(2027, 1, 31, 0, 0, tzinfo=wind_sensor.PST)
        records = wind_sensor.load_records(sunday)
        self.assertEqual(records['max_1d']['mph'], 0.0)
        self.assertEqual(records['max_1w']['mph'], 0.0)
        self.assertEqual(records['max_1m']['mph'], 12.0)
        self.assertEqual(records['max_alltime']['mph'], 12.0)
        wind_sensor.update_records(records, sunday, 3.0)

        monday = datetime(2027, 2, 1, 0, 0, tzinfo=wind_sensor.PST)
        wind_sensor.update_records(records, monday, 0.0)
        records = wind_sensor.load_records(monday)
        self.assertEqual(records['max_1d']['mph'], 0.0)
        self.assertEqual(records['max_1w']['mph'], 3.0)
        self.assertEqual(records['max_1m']['mph'], 0.0)
        self.assertEqual(records['max_alltime']['mph'], 12.0)
        self.assertEqual(records['max_alltime']['when'], '01/30/2027 23:59')

    def test_acquisition_restores_saved_records(self):
        stamp = datetime.now(wind_sensor.PST)
        records = wind_sensor.load_records(stamp)
        wind_sensor.update_records(records, stamp, 25.0)
        clock = [0.0]

        def sleep(seconds):
            if clock[0]:
                raise KeyboardInterrupt
            clock[0] += seconds
            wind_sensor.pulse()

        fake_time = types.SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep)
        wind_sensor.count = 0
        with patch.object(wind_sensor, 'time', fake_time), \
             patch.object(wind_sensor, 'DATA_FILE', self.root / 'wind_live.json'), \
             patch.object(wind_sensor, 'DigitalInputDevice', return_value=Mock()), \
             patch.object(sys, 'argv', ['wind_sensor.py', '--no-display']), \
             contextlib.redirect_stdout(io.StringIO()):
            wind_sensor.main()

        live = json.loads((self.root / 'wind_live.json').read_text(encoding='utf-8'))
        self.assertEqual(live['max_alltime']['mph'], 25.0)
        self.assertEqual(live['max_1d']['mph'], 25.0)
        self.assertEqual(wind_sensor.load_records(stamp)['max_alltime']['mph'], 25.0)

    def test_deleting_records_resets_all_without_importing_logs(self):
        stamp = datetime(2026, 12, 27, tzinfo=wind_sensor.PST)
        records = wind_sensor.load_records(stamp)
        wind_sensor.update_records(records, stamp, 10.0)
        wind_sensor.append_sample(stamp, 10, 5.0, 2.0, 10.0)
        wind_sensor.RECORDS_FILE.unlink()
        reset = wind_sensor.load_records(stamp)
        self.assertEqual(reset['max_alltime']['mph'], 0.0)
        self.assertEqual(reset['max_1d']['mph'], 0.0)
        self.assertTrue((wind_sensor.LOG_DIR / 'wind_2026-12-27.jsonl').exists())

    def test_invalid_records_are_not_silently_reset(self):
        wind_sensor.RECORDS_FILE.write_text('{"version": 1}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'missing max_1d'):
            wind_sensor.load_records(datetime.now(wind_sensor.PST))
        self.assertEqual(wind_sensor.RECORDS_FILE.read_text(encoding='utf-8'), '{"version": 1}')

    def test_logging_failure_is_not_silenced(self):
        wind_sensor.LOG_DIR.write_text('not a directory', encoding='utf-8')
        with self.assertRaises(OSError):
            wind_sensor.append_sample(datetime.now(timezone.utc), 0, 5.0, 0.0, 0.0)

    def run_display_simulation(self, duration, display_duration, returncode=0, args=(), launch_delays=()):
        clock = [0.0]
        processes = []

        class FakeProcess:
            def __init__(self, *args, **kwargs):
                if len(processes) < len(launch_delays):
                    clock[0] += launch_delays[len(processes)]
                self.started = clock[0]
                self.stopped = None
                self.terminated = False
                self.killed = False
                processes.append(self)

            def poll(self):
                if self.stopped is not None:
                    return self.stopped
                if clock[0] - self.started >= display_duration:
                    return returncode
                return None

            def terminate(self):
                self.terminated = True
                self.stopped = -15

            def kill(self):
                self.killed = True
                self.stopped = -9

            def wait(self, timeout=None):
                return self.poll()

        def sleep(seconds):
            if clock[0] >= duration:
                raise KeyboardInterrupt
            clock[0] += seconds
            wind_sensor.pulse()

        wind_sensor.count = 0
        device = Mock()
        output = io.StringIO()
        fake_time = types.SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep)
        with patch.object(wind_sensor, 'time', fake_time), \
             patch.object(wind_sensor, 'DATA_FILE', self.root / 'wind_live.json'), \
             patch.object(wind_sensor, 'DigitalInputDevice', return_value=device), \
             patch.object(wind_sensor.subprocess, 'Popen', FakeProcess), \
             patch.object(sys, 'argv', ['wind_sensor.py', *args]), \
             contextlib.redirect_stdout(output):
            wind_sensor.main()
        device.close.assert_called_once()
        path = next(wind_sensor.LOG_DIR.glob('*.jsonl'))
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
        return processes, rows, output.getvalue()

    def test_background_display_does_not_block_or_overlap(self):
        processes, rows, output = self.run_display_simulation(195, 80)
        self.assertEqual(len(rows), 39)
        self.assertTrue(all(row['sample_seconds'] == 5.0 for row in rows))
        self.assertTrue(all(row['pulse_count'] == 1 for row in rows))
        self.assertEqual([process.started for process in processes], [60, 180])
        self.assertIn('previous update still running', output)
        self.assertTrue(processes[1].terminated)

    def test_custom_display_interval_controls_schedule(self):
        processes, rows, output = self.run_display_simulation(
            245, 5, args=('--display-interval', '120'))
        self.assertEqual([process.started for process in processes], [120, 240])
        self.assertEqual(len(rows), 49)
        self.assertIn('display interval 120s', output)

    def test_display_interval_is_at_least_60_seconds(self):
        for value in ('59', '0', '-1', 'invalid'):
            with self.subTest(value=value), \
                 patch.object(sys, 'argv', ['wind_sensor.py', '--display-interval', value]), \
                 patch.object(wind_sensor, 'load_records') as load_records, \
                 patch.object(wind_sensor, 'DigitalInputDevice') as device, \
                 contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as exc:
                    wind_sensor.main()
                self.assertEqual(exc.exception.code, 2)
                load_records.assert_not_called()
                device.assert_not_called()

    def test_interval_is_measured_from_actual_display_start(self):
        processes, _, _ = self.run_display_simulation(
            260, 5, args=('--display-interval', '120'), launch_delays=(7, 0))
        self.assertEqual([process.started for process in processes], [127, 247])

    def test_60_second_display_interval_is_accepted(self):
        processes, _, _ = self.run_display_simulation(
            65, 5, args=('--display-interval', '60'))
        self.assertEqual([process.started for process in processes], [60])

    def test_timeout_stops_display_without_stopping_sampling(self):
        processes, rows, output = self.run_display_simulation(190, 300)
        self.assertEqual(len(rows), 38)
        self.assertTrue(all(row['sample_seconds'] == 5.0 for row in rows))
        self.assertEqual(len(processes), 1)
        self.assertTrue(processes[0].killed)
        self.assertIn('Display update timed out', output)

    def test_display_failure_is_reported(self):
        _, rows, output = self.run_display_simulation(70, 5, returncode=1)
        self.assertEqual(len(rows), 14)
        self.assertIn('Display error (exit 1)', output)

    def test_real_background_process_preserves_sampling(self):
        dashboard = self.root / 'dashboard.py'
        marker = self.root / 'completed'
        dashboard.write_text(
            'import time\nfrom pathlib import Path\n'
            f'time.sleep(0.65)\nPath({str(marker)!r}).touch()\n',
            encoding='utf-8')
        samples = [0]

        def sleep(seconds):
            if samples[0] == 10:
                raise KeyboardInterrupt
            time.sleep(seconds)
            samples[0] += 1
            wind_sensor.pulse()

        fake_time = types.SimpleNamespace(monotonic=time.monotonic, sleep=sleep)
        wind_sensor.count = 0
        with patch.object(wind_sensor, 'time', fake_time), \
             patch.object(wind_sensor, 'SAMPLE_SECONDS', 0.1), \
             patch.object(wind_sensor, 'DISPLAY_SECONDS', 0.2), \
             patch.object(wind_sensor, 'DASHBOARD', dashboard), \
             patch.object(wind_sensor, 'DATA_FILE', self.root / 'wind_live.json'), \
             patch.object(wind_sensor, 'DigitalInputDevice', return_value=Mock()), \
             patch.object(sys, 'argv', ['wind_sensor.py']), \
             contextlib.redirect_stdout(io.StringIO()):
            wind_sensor.main()

        path = next(wind_sensor.LOG_DIR.glob('*.jsonl'))
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
        self.assertTrue(marker.exists())
        self.assertEqual(len(rows), 10)
        self.assertLess(max(row['sample_seconds'] for row in rows), 0.5)


if __name__ == '__main__':
    unittest.main()
