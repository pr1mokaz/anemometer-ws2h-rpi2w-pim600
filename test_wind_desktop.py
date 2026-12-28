import os
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt5.QtWidgets import QApplication, QLabel

from wind_remote import FetchResult, Record
from wind_desktop import (
    PERIODS,
    PST,
    Reading,
    WindChart,
    WindWindow,
    axis_ticks,
    average_for_display,
    demo_readings,
    period_start,
    readings_for_period,
    visible_records,
)


class DesktopDataTests(unittest.TestCase):
    def test_hourly_filter_includes_hour_start_and_excludes_next_hour_and_future(self):
        now = datetime(2026, 3, 2, 12, 30, tzinfo=PST)
        readings = [
            Reading(datetime(2026, 3, 2, 11, 59, tzinfo=PST), 1),
            Reading(datetime(2026, 3, 2, 12, 0, tzinfo=PST), 2),
            Reading(now, 3),
            Reading(now + timedelta(minutes=1), 4),
            Reading(datetime(2026, 3, 2, 13, 0, tzinfo=PST), 5),
        ]
        self.assertEqual(period_start('Hourly', now, readings[0].timestamp),
                         datetime(2026, 3, 2, 12, 0, tzinfo=PST))
        self.assertEqual([reading.mph for reading in readings_for_period(readings, 'Hourly', now)],
                         [2, 3])
        self.assertEqual([label for _, label in axis_ticks(
            'Hourly', datetime(2026, 3, 2, 12, tzinfo=PST),
            datetime(2026, 3, 2, 13, tzinfo=PST))],
            ['12:00', '12:15', '12:30', '12:45', '13:00'])

    def test_calendar_periods_and_year(self):
        now = datetime(2026, 3, 2, 12, 30, tzinfo=PST)
        first = datetime(2024, 1, 1, tzinfo=PST)
        self.assertEqual(period_start('Daily', now, first), datetime(2026, 3, 2, tzinfo=PST))
        self.assertEqual(period_start('Weekly', now, first), datetime(2026, 3, 1, tzinfo=PST))
        self.assertEqual(period_start('Monthly', now, first), datetime(2026, 3, 1, tzinfo=PST))
        self.assertEqual(period_start('YTD', now, first), datetime(2026, 1, 1, tzinfo=PST))
        self.assertEqual(period_start('Year', now, first), datetime(2026, 1, 1, tzinfo=PST))
        self.assertEqual(period_start('All-time', now, first), first)

    def test_calendar_year_handles_leap_day(self):
        now = datetime(2028, 2, 29, 12, tzinfo=PST)
        self.assertEqual(period_start('Year', now, now), datetime(2028, 1, 1, tzinfo=PST))

    def test_filter_includes_period_boundary_and_excludes_future(self):
        now = datetime(2026, 3, 2, 12, tzinfo=PST)
        readings = [
            Reading(datetime(2026, 3, 1, 23, 59, tzinfo=PST), 2),
            Reading(datetime(2026, 3, 2, tzinfo=PST), 3),
            Reading(now, 4),
            Reading(now + timedelta(hours=1), 5),
        ]
        self.assertEqual([reading.mph for reading in readings_for_period(readings, 'Daily', now)],
                         [3, 4])

    def test_demo_covers_all_periods_without_future_data(self):
        now = datetime(2026, 12, 27, 22, 21, tzinfo=PST)
        readings = demo_readings(now)
        self.assertEqual(readings[-1].timestamp, now)
        self.assertLess(readings[0].timestamp, period_start('Year', now, readings[0].timestamp))
        self.assertTrue(all(reading.mph >= 0 for reading in readings))
        self.assertTrue(all(readings_for_period(readings, period, now) for period in PERIODS))

    def test_long_graph_uses_time_bucket_averages(self):
        start = datetime(2026, 1, 1, tzinfo=PST)
        readings = [Reading(start + timedelta(hours=index), float(index)) for index in range(6)]
        result = average_for_display(readings, start, start + timedelta(hours=6), max_points=2)
        self.assertEqual([reading.mph for reading in result], [1.0, 4.0])
        self.assertEqual(result[0].timestamp, start + timedelta(hours=1))
        self.assertEqual(average_for_display(readings[:2], start, start + timedelta(hours=6)),
                         readings[:2])

    def test_daily_axis_ticks_cover_the_entire_day(self):
        start = datetime(2026, 12, 27, tzinfo=PST)
        end = start + timedelta(days=1)
        self.assertEqual([label for _, label in axis_ticks('Daily', start, end)],
                         ['00:00', '6:00', '12:00', '18:00', '24:00'])

    def test_weekly_axis_labels_all_seven_days(self):
        start = datetime(2026, 12, 27, tzinfo=PST)
        end = start + timedelta(days=7)
        ticks = axis_ticks('Weekly', start, end)
        self.assertEqual([label for _, label in ticks],
                         ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'])
        self.assertEqual([position for position, _ in ticks],
                         [(index + 0.5) / 7 for index in range(7)])

    def test_record_markers_respect_period_and_time_boundaries(self):
        now = datetime(2026, 5, 1, 18, tzinfo=PST)
        records = {
            'Daily': Reading(now - timedelta(hours=1), 5),
            'Weekly': Reading(datetime(2026, 4, 29, tzinfo=PST), 9),
            'Monthly': Reading(now - timedelta(hours=2), 8),
            'All-time': Reading(datetime(2025, 1, 1, tzinfo=PST), 20),
        }
        first = datetime(2025, 1, 1, tzinfo=PST)
        for period, expected in (
                ('Daily', {'Daily'}),
                ('Weekly', {'Daily', 'Weekly'}),
                ('Monthly', {'Daily', 'Monthly'}),
                ('YTD', {'Daily', 'Weekly', 'Monthly'}),
                ('Year', {'Daily', 'Weekly', 'Monthly'}),
                ('All-time', {'Daily', 'Weekly', 'Monthly', 'All-time'})):
            with self.subTest(period=period):
                start = period_start(period, now, first)
                self.assertEqual(set(visible_records(records, period, start, now)), expected)


class DesktopWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_buttons_select_period_and_render(self):
        now = datetime(2026, 12, 27, 22, 21, tzinfo=PST)
        window = WindWindow(demo_readings(now), now)
        self.addCleanup(window.close)
        window.show()
        self.app.processEvents()
        self.assertIn('SAMPLE DATA', window.findChild(QLabel, 'badge').text())
        counts = {}
        for period in PERIODS:
            window.buttons[period].click()
            self.app.processEvents()
            self.assertEqual(window.selected_period, period)
            self.assertEqual(window.chart.period, period)
            self.assertTrue(window.buttons[period].isChecked())
            self.assertIn('readings', window.summary.text())
            counts[period] = len(window.chart.readings)
            self.assertFalse(window.chart.grab().isNull())
            if period == 'Daily':
                self.assertEqual(window.chart.end - window.chart.start, timedelta(days=1))
                self.assertEqual(set(window.chart.markers), {'Daily'})
            if period == 'Weekly':
                self.assertEqual(window.chart.start.weekday(), 6)
                self.assertEqual(window.chart.end - window.chart.start, timedelta(days=7))
                self.assertTrue(all(reading.timestamp <= now for reading in window.chart.readings))
                self.assertEqual(set(window.chart.markers), {'Daily', 'Weekly'})
            if period == 'All-time':
                self.assertEqual(set(window.chart.markers), {'Daily', 'Weekly', 'Monthly', 'All-time'})
        self.assertGreater(counts['All-time'], counts['Year'])
        self.assertGreater(counts['Year'], counts['Daily'])
        self.assertLess(len(window.chart.plot_readings), counts['All-time'])
        self.assertIn('time-bucket averages', window.graph_note.text())

    def test_overlapping_records_remain_visible_in_both_colours(self):
        start = datetime(2026, 12, 27, tzinfo=PST)
        end = start + timedelta(days=1)
        peak = Reading(start + timedelta(hours=12), 7.0)
        chart = WindChart()
        self.addCleanup(chart.close)
        chart.resize(600, 300)
        chart.set_data([peak], start, end, 'Weekly',
                       {'Daily': Record(peak.mph, peak.timestamp, '2026-12-27'),
                        'Weekly': Record(peak.mph, peak.timestamp, '2026-12-21')})
        chart.show()
        self.app.processEvents()
        image = chart.grab().toImage()
        x = round(56 + (600 - 56 - 20) / 2)
        y = round(28 + (300 - 28 - 38) * (1 - 7 / 10))
        self.assertEqual(image.pixelColor(x, y).name(), '#1754ad')
        self.assertEqual(image.pixelColor(x + 7, y).name(), '#137747')

    def test_hourly_shows_every_sample_and_navigates_across_midnight(self):
        start = datetime(2026, 3, 1, 23, tzinfo=PST)
        readings = [Reading(start + timedelta(seconds=5 * index),
                            12 if index == 300 else 0)
                    for index in range(720)]
        now = start + timedelta(hours=1, minutes=10)
        readings.append(Reading(now, 1))
        window = WindWindow(readings, now)
        self.addCleanup(window.close)
        window.buttons['Hourly'].click()
        self.assertEqual(window.chart.start, start + timedelta(hours=1))
        self.assertFalse(window.next_button.isEnabled())
        window.previous_button.click()
        self.assertEqual(window.chart.start, start)
        self.assertEqual(window.chart.end, start + timedelta(hours=1))
        self.assertEqual(window.chart.plot_readings, readings[:720])
        self.assertEqual(window.chart.plot_readings[300].mph, 12)
        self.assertEqual(window.chart.markers['Daily'].mph, 12)
        self.assertIn('Individual readings', window.graph_note.text())
        self.assertIn('Mar 01, 2026', window.range_label.text())
        window.next_button.click()
        self.assertEqual(window.chart.start, start + timedelta(hours=1))
        self.assertFalse(window.next_button.isEnabled())

    def test_refresh_preserves_historical_hour_and_tracks_current_hour(self):
        now = datetime(2026, 3, 2, 12, 50, tzinfo=PST)
        later = now + timedelta(minutes=15)
        sample = Reading(now, 2)
        result = FetchResult([sample], sample, {}, Path('/cache'))
        window = WindWindow([sample], now)
        self.addCleanup(window.close)
        window.buttons['Hourly'].click()
        window.previous_button.click()
        window.buttons['Daily'].click()
        with patch('wind_desktop.datetime', wraps=datetime) as clock:
            clock.now.return_value = later
            window.refresh_succeeded(result)
        window.buttons['Hourly'].click()
        self.assertEqual(window.chart.start, datetime(2026, 3, 2, 11, tzinfo=PST))
        window.next_button.click()
        window.next_button.click()
        self.assertEqual(window.chart.start, datetime(2026, 3, 2, 13, tzinfo=PST))
        with patch('wind_desktop.datetime', wraps=datetime) as clock:
            clock.now.return_value = later + timedelta(hours=1)
            window.refresh_succeeded(result)
        self.assertEqual(window.chart.start, datetime(2026, 3, 2, 14, tzinfo=PST))

    def test_navigation_calendar_ranges_and_historical_cards(self):
        now = datetime(2026, 3, 31, 12, tzinfo=PST)
        readings = [
            Reading(datetime(2025, 6, 1, tzinfo=PST), 20),
            Reading(datetime(2026, 2, 28, 10, tzinfo=PST), 7),
            Reading(datetime(2026, 3, 31, 10, tzinfo=PST), 4),
        ]
        window = WindWindow(readings, now)
        self.addCleanup(window.close)
        self.assertFalse(window.next_button.isEnabled())
        window.buttons['Monthly'].click()
        window.previous_button.click()
        self.assertEqual(window.selected_date.date().isoformat(), '2026-02-28')
        self.assertEqual(window.cards['Monthly'].value_label.text(), '7')
        self.assertEqual(window.cards['All-time'].value_label.text(), '20')
        self.assertEqual(window.range_label.text(), 'February 2026')
        window.buttons['Year'].click()
        self.assertEqual(window.chart.start, datetime(2026, 1, 1, tzinfo=PST))
        self.assertEqual(window.chart.end, datetime(2027, 1, 1, tzinfo=PST))
        window.previous_button.click()
        self.assertEqual(window.chart.start, datetime(2025, 1, 1, tzinfo=PST))
        self.assertEqual(window.chart.end, datetime(2026, 1, 1, tzinfo=PST))
        self.assertEqual([reading.mph for reading in window.chart.readings], [20])
        window.buttons['YTD'].click()
        self.assertEqual(window.chart.start, datetime(2026, 1, 1, tzinfo=PST))
        self.assertEqual(window.chart.end, datetime(2026, 4, 1, tzinfo=PST))
        self.assertFalse(window.previous_button.isEnabled())
        self.assertFalse(window.next_button.isEnabled())
        window.buttons['Year'].click()
        self.assertEqual(window.chart.start, datetime(2025, 1, 1, tzinfo=PST))

    def test_returning_to_current_year_does_not_select_a_future_day(self):
        now = datetime(2026, 2, 1, 12, tzinfo=PST)
        window = WindWindow([Reading(now, 2)], now)
        self.addCleanup(window.close)
        window.selected_date = datetime(2025, 12, 31, 12, tzinfo=PST)
        window.select_period('Year')
        window.next_button.click()
        self.assertEqual(window.selected_date, now)
        window.buttons['Daily'].click()
        self.assertEqual(window.chart.start.date(), now.date())
        self.assertFalse(window.next_button.isEnabled())

    def test_live_records_are_authoritative_and_failure_is_visible(self):
        now = datetime.now(PST)
        old = Reading(now - timedelta(days=40), 30)
        current = Reading(now, 5)
        window = WindWindow(auto_refresh=False)
        self.addCleanup(window.close)
        records = {
            'Daily': Record(4, now, now.strftime('%Y-%m-%d')),
            'Weekly': Record(4, now, period_start('Weekly', now, now).strftime('%Y-%m-%d')),
            'Monthly': Record(4, now, now.strftime('%Y-%m-01')),
            'All-time': Record(4, now),
        }
        window.refresh_succeeded(FetchResult([old, current], current, records, Path('/cache')))
        self.assertEqual(window.cards['All-time'].value_label.text(), '4')
        self.assertEqual(window.cards['Daily'].value_label.text(), '4')
        self.assertEqual(window.current_value.text(), '5')
        window.refresh_failed('connection lost')
        self.assertIn('STALE', window.badge.text())
        self.assertIn('connection lost', window.status.text())
        self.assertEqual(window.cards['All-time'].value_label.text(), '4')
        window.selected_date = old.timestamp
        window.select_period('Daily')
        self.assertEqual(window.cards['Daily'].value_label.text(), '30')
        self.assertEqual(window.cards['All-time'].value_label.text(), '4')

    def test_background_refresh_does_not_overlap(self):
        window = WindWindow(auto_refresh=False)
        self.addCleanup(window.close)
        started = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        now = datetime.now(PST)
        sample = Reading(now, 3)

        def fetch(connection, password, cache_root):
            started.set()
            release.wait(5)
            return FetchResult([sample], sample, {}, Path('/cache'))

        with patch('wind_desktop.fetch_from_pi', side_effect=fetch) as mocked:
            window.refresh(manual=True)
            self.assertTrue(started.wait(2))
            window.refresh(manual=True)
            self.assertEqual(mocked.call_count, 1)
            release.set()
            deadline = time.monotonic() + 5
            while window.worker is not None and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            self.assertIsNone(window.worker)
            self.assertEqual(window.current_value.text(), '3')


if __name__ == '__main__':
    unittest.main()
