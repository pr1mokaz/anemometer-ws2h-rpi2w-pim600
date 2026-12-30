#!/usr/bin/env python3
"""Desktop wind dashboard with SSH synchronization."""

import argparse
import calendar
import math
import random
import sys
from datetime import datetime, timedelta

from PyQt5.QtCore import QPointF, QRectF, QSettings, QStandardPaths, QThread, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from wind_remote import Connection, PST, Reading, fetch_from_pi, load_local_logs


PERIODS = ('Hourly', 'Daily', 'Weekly', 'Monthly', 'YTD', 'Year', 'All-time')
RECORD_COLOURS = {
    'Daily': '#1754ad',
    'Weekly': '#137747',
    'Monthly': '#bd5d0c',
    'All-time': '#b52d36',
}
PERIOD_RECORDS = {
    'Hourly': ('Daily',),
    'Daily': ('Daily',),
    'Weekly': ('Daily', 'Weekly'),
    'Monthly': ('Daily', 'Weekly', 'Monthly'),
    'YTD': ('Daily', 'Weekly', 'Monthly'),
    'Year': ('Daily', 'Weekly', 'Monthly'),
    'All-time': ('Daily', 'Weekly', 'Monthly', 'All-time'),
}


def demo_readings(now):
    """Create an hourly simulated history ending at now."""
    rng = random.Random(42)
    hours = 800 * 24
    readings = []
    for index in range(hours + 1):
        stamp = now - timedelta(hours=hours - index)
        daily = 2.8 * math.sin((stamp.hour - 8) * math.tau / 24)
        seasonal = 1.7 * math.sin(stamp.timetuple().tm_yday * math.tau / 365)
        gust = rng.uniform(4, 12) if rng.random() < 0.025 else 0
        mph = max(0.0, 8.0 + daily + seasonal + rng.gauss(0, 1.4) + gust)
        readings.append(Reading(stamp, mph))
    return readings


def period_start(period, now, first_timestamp):
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == 'Hourly':
        return now.replace(minute=0, second=0, microsecond=0)
    if period == 'Daily':
        return midnight
    if period == 'Weekly':
        return midnight - timedelta(days=(now.weekday() + 1) % 7)
    if period == 'Monthly':
        return midnight.replace(day=1)
    if period == 'YTD':
        return midnight.replace(month=1, day=1)
    if period == 'Year':
        return midnight.replace(month=1, day=1)
    if period == 'All-time':
        return first_timestamp
    raise ValueError(f'Unknown period: {period}')


def period_end(period, start, now):
    if period == 'Hourly':
        return start + timedelta(hours=1)
    if period == 'Daily':
        return start + timedelta(days=1)
    if period == 'Weekly':
        return start + timedelta(days=7)
    if period == 'Monthly':
        return start.replace(year=start.year + (start.month == 12),
                             month=start.month % 12 + 1)
    if period == 'Year':
        return start.replace(year=start.year + 1)
    if period == 'YTD':
        return now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    if period == 'All-time':
        return max(now + timedelta(microseconds=1), start + timedelta(seconds=1))
    raise ValueError(f'Unknown period: {period}')


def readings_for_period(readings, period, now, selected=None):
    if not readings:
        return []
    anchor = now if period in ('YTD', 'All-time') else (selected or now)
    start = period_start(period, anchor, readings[0].timestamp)
    end = period_end(period, start, now)
    return [reading for reading in readings
            if start <= reading.timestamp < end and reading.timestamp <= now]


def shift_period(selected, period, direction):
    if period == 'Hourly':
        return selected + timedelta(hours=direction)
    if period == 'Daily':
        return selected + timedelta(days=direction)
    if period == 'Weekly':
        return selected + timedelta(weeks=direction)
    if period in ('Monthly', 'Year'):
        months = selected.year * 12 + selected.month - 1
        months += direction * (12 if period == 'Year' else 1)
        year, month = divmod(months, 12)
        month += 1
        day = min(selected.day, calendar.monthrange(year, month)[1])
        return selected.replace(year=year, month=month, day=day)
    raise ValueError(f'Cannot navigate period: {period}')


def axis_ticks(period, start, end):
    if period == 'Hourly':
        return [(index / 4, (start + timedelta(minutes=15 * index)).strftime('%H:%M'))
                for index in range(5)]
    if period == 'Daily':
        labels = ('00:00', '6:00', '12:00', '18:00', '24:00')
        return [(index / 4, label) for index, label in enumerate(labels)]
    if period == 'Weekly':
        labels = ('Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat')
        return [((index + 0.5) / 7, label) for index, label in enumerate(labels)]
    if end - start < timedelta(days=3):
        date_format = '%a %H:%M'
    elif period == 'Monthly':
        date_format = '%b %d'
    else:
        date_format = '%b %Y'
    return [(index / 4, (start + (end - start) * (index / 4)).strftime(date_format))
            for index in range(5)]


def visible_records(records, period, start, now):
    return {name: records[name] for name in PERIOD_RECORDS[period]
            if name in records and records[name].timestamp is not None
            and start <= records[name].timestamp <= now}


def average_for_display(readings, start, end, max_points=240):
    if len(readings) <= max_points:
        return readings
    span = max((end - start).total_seconds(), 1)
    buckets = {}
    for reading in readings:
        offset = (reading.timestamp - start).total_seconds()
        index = min(max_points - 1, int(offset * max_points / span))
        total_mph, total_offset, count = buckets.get(index, (0.0, 0.0, 0))
        buckets[index] = (total_mph + reading.mph, total_offset + offset, count + 1)
    return [Reading(start + timedelta(seconds=offset / count), mph / count)
            for mph, offset, count in buckets.values()]


class WindChart(QWidget):
    def __init__(self):
        super().__init__()
        self.readings = []
        self.plot_readings = []
        self.start = None
        self.end = None
        self.period = 'Daily'
        self.markers = {}
        self.maximum = 0.0
        self.setMinimumHeight(190)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_data(self, readings, start, end, period, markers):
        self.readings = readings
        self.plot_readings = readings if period == 'Hourly' else average_for_display(readings, start, end)
        self.start = start
        self.end = end
        self.period = period
        self.markers = markers
        self.maximum = max(max((reading.mph for reading in readings), default=0.0),
                           max((record.mph for record in markers.values()), default=0.0))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor('#ffffff'))

        font = QFont(self.font())
        font.setPointSize(11 if sys.platform == 'win32' else 9)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        y_max = max(5, math.ceil(self.maximum * 1.15 / 5) * 5)
        ticks = axis_ticks(self.period, self.start, self.end) if self.start and self.end else []
        label_width = max([90] + [metrics.horizontalAdvance(label) + 12 for _, label in ticks])
        left = max(56, metrics.horizontalAdvance(f'{y_max:.0f}') + 16)
        top = max(28, metrics.height() + 8)
        right = 20
        bottom = max(38, metrics.height() + 16)
        width = self.width() - left - right
        height = self.height() - top - bottom
        if width <= 0 or height <= 0:
            return

        for index in range(5):
            fraction = index / 4
            y = top + height * (1 - fraction)
            painter.setPen(QPen(QColor('#e5ebf1'), 1))
            painter.drawLine(QPointF(left, y), QPointF(left + width, y))
            painter.setPen(QColor('#6c7d8f'))
            painter.drawText(QRectF(0, y - metrics.height() / 2, left - 10, metrics.height()),
                             Qt.AlignRight | Qt.AlignVCenter, f'{y_max * fraction:.0f}')

        painter.setPen(QColor('#6c7d8f'))
        painter.drawText(QRectF(4, 0, left - 8, metrics.height()), Qt.AlignRight, 'mph')
        if self.start is None or self.end is None:
            return
        if not self.readings:
            painter.drawText(QRectF(left, top, width, height), Qt.AlignCenter,
                             'No readings in this period')

        span = max((self.end - self.start).total_seconds(), 1)
        for fraction, label in ticks:
            x = left + width * fraction
            label_x = max(0, min(x - label_width / 2, self.width() - label_width))
            painter.drawText(QRectF(label_x, top + height + 10, label_width, metrics.height()),
                             Qt.AlignHCenter | Qt.AlignTop, label)

        path = QPainterPath()
        for index, reading in enumerate(self.plot_readings):
            x = left + width * (reading.timestamp - self.start).total_seconds() / span
            y = top + height * (1 - reading.mph / y_max)
            if index == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        painter.setPen(QPen(QColor('#1965bd'), 2))
        painter.drawPath(path)
        if len(self.plot_readings) == 1:
            painter.setBrush(QColor('#1965bd'))
            painter.drawEllipse(path.currentPosition(), 3, 3)

        grouped = {}
        for name, reading in self.markers.items():
            grouped.setdefault((reading.timestamp, reading.mph), []).append(name)
        for (timestamp, mph), names in grouped.items():
            x = left + width * (timestamp - self.start).total_seconds() / span
            y = top + height * (1 - mph / y_max)
            for index, name in enumerate(reversed(names)):
                radius = 5 + 4 * (len(names) - index - 1)
                painter.setPen(QPen(QColor('white'), 1.5))
                painter.setBrush(QColor(RECORD_COLOURS[name]))
                painter.drawEllipse(QPointF(x, y), radius, radius)


def record_card(title, reading, colour):
    card = QFrame()
    card.setStyleSheet(f'QFrame {{ background: {colour}; border-radius: 6px; }} '
                       'QLabel { color: white; background: transparent; }')
    layout = QVBoxLayout(card)
    layout.setContentsMargins(8, 9, 8, 9)
    layout.setSpacing(1)
    value = QLabel(f'{reading.mph:.0f}' if reading is not None else '--')
    value.setAlignment(Qt.AlignCenter)
    value.setStyleSheet(f"font-size: {40 if sys.platform == 'win32' else 30}px; font-weight: 700;")
    heading = QLabel(title)
    heading.setAlignment(Qt.AlignCenter)
    heading.setStyleSheet(f"font-size: {15 if sys.platform == 'win32' else 12}px; font-weight: 600;")
    when = QLabel(reading.timestamp.strftime('%m/%d/%Y %H:%M')
                  if reading is not None and reading.timestamp is not None else '--')
    when.setAlignment(Qt.AlignCenter)
    when.setStyleSheet(f"font-size: {13 if sys.platform == 'win32' else 10}px;")
    layout.addWidget(value)
    layout.addWidget(heading)
    layout.addWidget(when)
    card.value_label = value
    card.when_label = when
    return card


class FetchWorker(QThread):
    fetched = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, connection, password, cache_root):
        super().__init__()
        self.connection = connection
        self.password = password
        self.cache_root = cache_root

    def run(self):
        try:
            self.fetched.emit(fetch_from_pi(self.connection, self.password, self.cache_root))
        except Exception as exc:
            self.failed.emit(f'{type(exc).__name__}: {exc}')
        finally:
            self.password = None


class LoadWorker(QThread):
    loaded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, folder):
        super().__init__()
        self.folder = folder

    def run(self):
        try:
            self.loaded.emit(load_local_logs(self.folder))
        except (OSError, RuntimeError, ValueError) as exc:
            self.failed.emit(f'{type(exc).__name__}: {exc}')


class WindWindow(QMainWindow):
    def __init__(self, readings=None, now=None, auto_refresh=True):
        super().__init__()
        self.preview = readings is not None
        self.readings = readings or []
        self.now = now or datetime.now(PST)
        self.selected_date = self.now
        self.current = self.readings[-1] if self.readings else None
        self.remote_records = {}
        self.records = {}
        self.password = None
        self.worker = None
        self.closing = False
        self.last_success = None
        self.settings = QSettings('WindMonitor', 'WindMonitor')
        self.data_folder_path = self.settings.value('data_folder', '', type=str)
        if not self.data_folder_path:
            self.data_folder_path = QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)
        self.view_only = not self.preview and self.settings.value('view_only', False, type=bool)
        # True while the readings shown came from the data folder rather than the Pi.
        self.local_data = False
        self.selected_period = 'Daily'
        self.setWindowTitle('Wind Monitor' + (' - Sample Data' if self.preview else ''))
        self.resize(1100, 980)
        self.setMinimumSize(740, 760)

        root = QWidget()
        root.setObjectName('root')
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(root)
        self.setCentralWidget(scroll)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel('WIND MONITOR')
        title.setObjectName('title')
        subtitle = QLabel('WS2H  /  RASPBERRY PI WIND STATION')
        subtitle.setObjectName('subtitle')
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header.addLayout(title_box)
        header.addStretch()
        self.badge = QLabel('SAMPLE DATA  |  NOT CONNECTED' if self.preview else 'NOT CONNECTED')
        self.badge.setObjectName('badge')
        header.addWidget(self.badge)
        layout.addLayout(header)

        connection_panel = QFrame()
        connection_panel.setObjectName('panel')
        connection_layout = QVBoxLayout(connection_panel)
        connection_row = QHBoxLayout()
        self.host = QLineEdit('192.168.3.50')
        self.username = QLineEdit('jeff')
        self.remote_directory = QLineEdit('~/anemometer-ws2h-rpi2w-pim600')
        self.auth = QComboBox()
        self.auth.addItem('SSH key / agent', 'key')
        self.auth.addItem('Password', 'password')
        self.refresh_button = QPushButton('Refresh')
        self.refresh_button.clicked.connect(lambda: self.refresh(manual=True))
        for label, widget in (('Address', self.host), ('User', self.username),
                              ('Authentication', self.auth)):
            connection_row.addWidget(QLabel(label))
            connection_row.addWidget(widget)
        connection_row.addWidget(self.refresh_button)
        connection_layout.addLayout(connection_row)
        directory_row = QHBoxLayout()
        directory_row.addWidget(QLabel('Pi directory'))
        directory_row.addWidget(self.remote_directory)
        connection_layout.addLayout(directory_row)
        data_row = QHBoxLayout()
        data_row.addWidget(QLabel('Data folder'))
        self.data_folder = QLineEdit(self.data_folder_path)
        self.data_folder.setReadOnly(True)
        data_row.addWidget(self.data_folder)
        self.browse_button = QPushButton('Browse')
        self.browse_button.clicked.connect(self.browse_data_folder)
        data_row.addWidget(self.browse_button)
        self.view_only_box = QCheckBox('View only')
        self.view_only_box.setToolTip('Show saved data without connecting to the Pi or writing to the folder')
        self.view_only_box.setChecked(self.view_only)
        self.view_only_box.toggled.connect(self.set_view_only)
        data_row.addWidget(self.view_only_box)
        connection_layout.addLayout(data_row)
        self.status = QLabel('Not connected. Select Refresh to fetch readings.')
        self.status.setWordWrap(True)
        self.status.setObjectName('caption')
        connection_layout.addWidget(self.status)
        layout.addWidget(connection_panel)
        for field in (self.host, self.username, self.remote_directory):
            field.textEdited.connect(self.connection_changed)
        self.auth.currentIndexChanged.connect(self.connection_changed)

        graph_panel = QFrame()
        graph_panel.setObjectName('panel')
        graph_layout = QVBoxLayout(graph_panel)
        graph_layout.setContentsMargins(18, 14, 18, 12)
        graph_layout.setSpacing(10)

        graph_header = QHBoxLayout()
        graph_title = QLabel('Wind speed history')
        graph_title.setObjectName('sectionTitle')
        self.summary = QLabel()
        self.summary.setObjectName('summary')
        graph_header.addWidget(graph_title)
        self.range_label = QLabel()
        self.range_label.setObjectName('summary')
        graph_header.addWidget(self.range_label)
        graph_header.addStretch()
        graph_header.addWidget(self.summary)
        graph_layout.addLayout(graph_header)

        buttons_layout = QHBoxLayout()
        buttons_layout.setSpacing(6)
        self.period_buttons = QButtonGroup(self)
        self.buttons = {}
        for period in PERIODS:
            button = QPushButton(period)
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda checked=False, name=period: self.select_period(name))
            self.period_buttons.addButton(button)
            self.buttons[period] = button
            buttons_layout.addWidget(button)
        buttons_layout.addStretch()
        self.previous_button = QPushButton('Previous')
        self.next_button = QPushButton('Next')
        self.previous_button.clicked.connect(lambda: self.navigate(-1))
        self.next_button.clicked.connect(lambda: self.navigate(1))
        buttons_layout.addWidget(self.previous_button)
        buttons_layout.addWidget(self.next_button)
        graph_layout.addLayout(buttons_layout)

        self.chart = WindChart()
        graph_layout.addWidget(self.chart, 1)
        self.graph_note = QLabel()
        self.graph_note.setObjectName('caption')
        graph_layout.addWidget(self.graph_note)
        self.marker_legend = QLabel()
        self.marker_legend.setObjectName('caption')
        graph_layout.addWidget(self.marker_legend)
        layout.addWidget(graph_panel, 5)

        dashboard_header = QHBoxLayout()
        dashboard_title = QLabel('WIND SENSOR #1')
        dashboard_title.setObjectName('sectionTitle')
        dashboard_header.addWidget(dashboard_title)
        dashboard_header.addStretch()
        self.timestamp = QLabel()
        self.timestamp.setObjectName('caption')
        dashboard_header.addWidget(self.timestamp)
        layout.addLayout(dashboard_header)

        current = QFrame()
        current.setObjectName('currentCard')
        current_layout = QVBoxLayout(current)
        current_layout.setContentsMargins(10, 6, 10, 6)
        current_layout.setSpacing(0)
        self.current_value = QLabel()
        self.current_value.setAlignment(Qt.AlignCenter)
        self.current_value.setObjectName('currentValue')
        current_unit = QLabel('MPH')
        current_unit.setAlignment(Qt.AlignCenter)
        current_unit.setObjectName('currentUnit')
        current_layout.addWidget(self.current_value)
        current_layout.addWidget(current_unit)
        layout.addWidget(current, 2)

        grid = QGridLayout()
        grid.setSpacing(8)
        self.cards = {}
        for index, (period, colour) in enumerate(RECORD_COLOURS.items()):
            card = record_card(period.upper(), None, colour)
            self.cards[period] = card
            grid.addWidget(card, index // 2, index % 2)
        layout.addLayout(grid, 3)

        windows = sys.platform == 'win32'
        self.setStyleSheet(f"""
            QWidget#root {{ background: #edf2f7; color: #17283b; }}
            QLabel#title {{ font-size: {26 if windows else 23}px; font-weight: 800; color: #12243a; }}
            QLabel#subtitle {{ font-size: {13 if windows else 10}px; font-weight: 600; color: #75879a; }}
            QLabel#badge {{ background: #fff0cf; color: #805100; border: 1px solid #e8cf99;
                            border-radius: 5px; padding: 7px 10px; font-size: {13 if windows else 10}px;
                            font-weight: 700; }}
            QFrame#panel {{ background: white; border: 1px solid #dfe7ef; border-radius: 8px; }}
            QLabel#sectionTitle {{ color: #23384d; font-size: {17 if windows else 15}px; font-weight: 700; }}
            QLabel#summary {{ color: #607387; font-size: {13 if windows else 11}px; }}
            QLabel#caption {{ color: {'#52677b' if windows else '#73869a'}; font-size: {13 if windows else 10}px; }}
            QPushButton {{ background: #f1f5f9; color: #455b70; border: 1px solid #dce5ed;
                           border-radius: 5px; padding: 6px 12px; font-weight: 600; }}
            QPushButton:hover {{ background: #e3edf8; }}
            QPushButton:disabled {{ color: #a4afba; }}
            QPushButton:checked {{ background: #1b5fac; color: white; border-color: #1b5fac; }}
            QFrame#currentCard {{ background: #111820; border-radius: 6px; }}
            QLabel#currentValue {{ color: white; font-size: {64 if windows else 48}px; font-weight: 700; }}
            QLabel#currentUnit {{ color: white; font-size: {16 if windows else 13}px; font-weight: 700; }}
        """)
        self.buttons['Daily'].setChecked(True)
        self.select_period('Daily')
        self.set_fetch_controls_enabled(True)
        if self.view_only:
            self.badge.setText('VIEW ONLY')
        self.timer = QTimer(self)
        self.timer.setInterval(15 * 60 * 1000)
        self.timer.timeout.connect(self.refresh)
        if not self.preview and auto_refresh:
            self.timer.start()
            QTimer.singleShot(0, self.refresh)

    def select_period(self, period):
        self.selected_period = period
        first = self.readings[0].timestamp if self.readings else self.now
        anchor = self.now if period in ('YTD', 'All-time') else self.selected_date
        start = period_start(period, anchor, first)
        end = period_end(period, start, self.now)
        readings = readings_for_period(self.readings, period, self.now, self.selected_date)
        self.update_records()
        markers = visible_records(self.records, period, start, min(self.now, end - timedelta(microseconds=1)))
        self.chart.set_data(readings, start, end, period, markers)
        if period == 'Hourly':
            range_text = f'{start:%b %d, %Y  %H:%M} - {end:%H:%M}'
        elif period == 'Daily':
            range_text = start.strftime('%b %d, %Y')
        elif period == 'Weekly':
            range_text = f'{start:%b %d} - {end - timedelta(days=1):%b %d, %Y}'
        elif period == 'Monthly':
            range_text = start.strftime('%B %Y')
        elif period in ('YTD', 'Year'):
            range_text = str(start.year)
        else:
            range_text = 'All history'
        self.range_label.setText(range_text)
        navigable = period in ('Hourly', 'Daily', 'Weekly', 'Monthly', 'Year')
        self.previous_button.setEnabled(navigable)
        self.next_button.setEnabled(navigable and
                                    start < period_start(period, self.now, first))
        legend = [
            f'<span style="color:{RECORD_COLOURS[name]}; font-size:14px">&#9679;</span> {name}'
            for name in markers
        ]
        self.marker_legend.setText('Record markers:  ' + ' &nbsp; '.join(legend) if legend else '')
        if len(self.chart.plot_readings) < len(readings):
            self.graph_note.setText(
                f'Line: {len(self.chart.plot_readings)} time-bucket averages'
                '  |  Peak: individual readings  |  PST (UTC-08:00)')
        else:
            self.graph_note.setText(('Individual readings (simulated, hourly)' if self.preview
                                     else 'Individual readings')
                                    + '  |  Time zone: PST (UTC-08:00)')
        if readings:
            average = sum(reading.mph for reading in readings) / len(readings)
            peak = max(reading.mph for reading in readings)
            self.summary.setText(f'Average {average:.1f} mph   |   Peak {peak:.1f} mph'
                                 f'   |   {len(readings):,} readings')
        else:
            self.summary.setText('No readings')

    def update_records(self):
        self.records = {}
        first = self.readings[0].timestamp if self.readings else self.now
        # Saved and simulated data have no Pi records file, so records come from the readings.
        derived = self.preview or self.local_data
        for period in ('Daily', 'Weekly', 'Monthly'):
            selected_start = period_start(period, self.selected_date, first)
            current_start = period_start(period, self.now, first)
            if not derived and selected_start == current_start:
                record = self.remote_records.get(period)
                if record and record.period_start == selected_start.strftime('%Y-%m-%d'):
                    self.records[period] = record
            else:
                values = readings_for_period(self.readings, period, self.now, self.selected_date)
                if values:
                    self.records[period] = max(values, key=lambda reading: reading.mph)
        if derived:
            if self.readings:
                self.records['All-time'] = max(self.readings, key=lambda reading: reading.mph)
        elif 'All-time' in self.remote_records:
            self.records['All-time'] = self.remote_records['All-time']
        for name, card in self.cards.items():
            record = self.records.get(name)
            card.value_label.setText(f'{record.mph:.0f}' if record else '--')
            card.when_label.setText(record.timestamp.strftime('%m/%d/%Y %H:%M')
                                    if record and record.timestamp else '--')
        self.current_value.setText(f'{self.current.mph:.0f}' if self.current else '--')
        self.timestamp.setText(('PREVIEW  |  ' if self.preview else 'LAST SAMPLE  |  ')
                               + (self.current.timestamp.strftime('%Y-%m-%d  %H:%M:%S PST')
                                  if self.current else '--'))

    def navigate(self, direction):
        if self.selected_period not in ('Hourly', 'Daily', 'Weekly', 'Monthly', 'Year'):
            return
        target = shift_period(self.selected_date, self.selected_period, direction)
        first = self.readings[0].timestamp if self.readings else self.now
        if period_start(self.selected_period, target, first) > period_start(self.selected_period, self.now, first):
            return
        self.selected_date = min(target, self.now)
        self.select_period(self.selected_period)

    def connection_changed(self):
        self.password = None
        if self.last_success:
            self.badge.setText('STALE  |  SETTINGS CHANGED')
            self.status.setText('Connection settings changed. Refresh to load data from the selected Pi.')

    def browse_data_folder(self):
        if self.worker is not None or self.preview:
            return
        selected = QFileDialog.getExistingDirectory(self, 'Choose data folder', self.data_folder_path)
        if selected:
            self.load_data_folder(selected)

    def load_data_folder(self, folder):
        changing = folder != self.data_folder_path
        self.set_fetch_controls_enabled(False)
        self.status.setText('Reading saved data...')
        self.worker = LoadWorker(folder)
        self.worker.loaded.connect(lambda readings: self.data_folder_loaded(folder, readings, changing))
        self.worker.failed.connect(lambda error: self.data_folder_failed(error, changing))
        self.worker.finished.connect(self.refresh_finished)
        self.worker.start()

    def data_folder_loaded(self, folder, readings, changing):
        if changing:
            self.settings.setValue('data_folder', folder)
            self.settings.sync()
            if self.settings.status() != QSettings.NoError:
                self.settings.setValue('data_folder', self.data_folder_path)
                self.settings.sync()
                self.data_folder_failed('Could not save the setting.', changing)
                return
            self.data_folder_path = folder
            self.data_folder.setText(folder)
        now = datetime.now(PST)
        # Keep a historical selection across reloads; otherwise show the newest data.
        if (changing or not self.local_data or self.current is None
                or self.selected_date >= self.current.timestamp):
            self.selected_date = min(readings[-1].timestamp, now) if readings else now
        self.now = now
        self.readings = readings
        self.current = readings[-1] if readings else None
        self.remote_records = {}
        self.local_data = True
        self.last_success = None
        self.badge.setText('VIEW ONLY' if self.view_only else 'SAVED DATA  |  NOT CONNECTED')
        hint = '' if self.view_only else '  |  Select Refresh to fetch from the Pi'
        self.status.setText(f'Showing {len(readings):,} saved readings from the data folder{hint}'
                            if readings else f'No wind logs found in the data folder{hint}')
        self.select_period(self.selected_period)

    def data_folder_failed(self, error, changing):
        kept = ' The previous folder is still in use.' if changing else ''
        self.status.setText(f'Could not read data folder: {error}.{kept}')

    def set_view_only(self, enabled):
        self.view_only = enabled
        self.password = None
        self.settings.setValue('view_only', enabled)
        self.set_fetch_controls_enabled(True)
        if enabled:
            self.badge.setText('VIEW ONLY')
            self.refresh()
        else:
            self.badge.setText('NOT CONNECTED')
            self.status.setText('Select Refresh to connect. Fetched logs are saved in the data folder.')

    def set_fetch_controls_enabled(self, enabled):
        self.refresh_button.setEnabled(enabled)
        self.browse_button.setEnabled(enabled and not self.preview)
        self.view_only_box.setEnabled(enabled and not self.preview)
        for field in (self.host, self.username, self.remote_directory, self.auth):
            field.setEnabled(enabled and not self.view_only)

    def refresh(self, manual=False):
        if self.worker is not None or self.preview:
            return
        if self.view_only:
            self.load_data_folder(self.data_folder_path)
            return
        authentication = self.auth.currentData()
        if authentication == 'password' and not self.password:
            if not manual:
                self.status.setText('Password required. Select Refresh to enter it.')
                return
            password, accepted = QInputDialog.getText(
                self, 'SSH password', 'Password for the Pi:', QLineEdit.Password)
            if not accepted or not password:
                self.status.setText('Refresh cancelled: no password entered.')
                return
            self.password = password
        connection = Connection(self.host.text().strip(), self.username.text().strip(),
                                self.remote_directory.text().strip(), authentication)
        cache_root = self.data_folder_path
        if not cache_root:
            self.refresh_failed('Cannot determine a local data directory for the cache.')
            return
        self.set_fetch_controls_enabled(False)
        self.status.setText('Fetching readings from the Pi...')
        self.worker = FetchWorker(connection, self.password, cache_root)
        self.worker.fetched.connect(self.refresh_succeeded)
        self.worker.failed.connect(self.refresh_failed)
        self.worker.finished.connect(self.refresh_finished)
        self.worker.start()

    def refresh_succeeded(self, result):
        now = datetime.now(PST)
        if (self.local_data or self.selected_date.replace(minute=0, second=0, microsecond=0)
                == self.now.replace(minute=0, second=0, microsecond=0)):
            self.selected_date = now
        self.local_data = False
        self.now = now
        self.readings = result.readings
        self.current = result.current
        self.remote_records = result.records
        self.last_success = now
        age = now - self.current.timestamp
        stale = age > timedelta(minutes=15) or age < -timedelta(minutes=5)
        self.badge.setText('STALE SAMPLE' if stale else 'CONNECTED')
        warning = '  |  Latest sample is old or has a future timestamp' if stale else ''
        self.status.setText(f'Last successful refresh: {now:%Y-%m-%d %H:%M:%S} PST'
                            f'  |  {len(self.readings):,} cached readings{warning}')
        self.select_period(self.selected_period)

    def refresh_failed(self, error):
        if error.startswith('ValueError: SSH authentication failed'):
            self.password = None
        self.badge.setText('STALE  |  REFRESH FAILED' if self.last_success else 'NOT CONNECTED')
        last = (f' Last successful refresh: {self.last_success:%Y-%m-%d %H:%M:%S} PST.'
                if self.last_success else '')
        self.status.setText(f'Refresh failed: {error}.{last}')

    def refresh_finished(self):
        self.worker = None
        self.set_fetch_controls_enabled(True)
        if self.closing:
            self.close()

    def closeEvent(self, event):
        self.timer.stop()
        if self.worker is not None:
            self.closing = True
            self.status.setText('Waiting for the current operation to finish before closing...')
            event.ignore()
        else:
            self.password = None
            event.accept()


def main():
    parser = argparse.ArgumentParser(description='Wind monitoring desktop dashboard')
    parser.add_argument('--demo', action='store_true', help='show simulated data without connecting')
    args = parser.parse_args()
    if sys.platform == 'win32':
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    app = QApplication(sys.argv)
    app.setApplicationName('WindMonitor')
    app.setStyle('Fusion')
    now = datetime.now(PST)
    window = WindWindow(demo_readings(now), now) if args.demo else WindWindow()
    window.show()
    return app.exec_()


if __name__ == '__main__':
    sys.exit(main())
