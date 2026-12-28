# WS2H Raspberry Pi wind monitor

A wind sensor prototype for a Raspberry Pi Zero 2 W, an Inspeed WS2H
anemometer, and a [Pimoroni Inky Impression 4" (PIM600)](https://shop.pimoroni.com/products/inky-impression-4)
e-ink display. It samples wind speed, shows a dashboard, and saves readings for
later analysis. A separate PC, such as a NUC, can retrieve the log files; this
project does not yet automate that transfer.

## Hardware and setup

- Raspberry Pi with a 40-pin GPIO header and Raspberry Pi OS.
- Inspeed WS2H with its signal output connected to **BCM GPIO19 / physical
  pin 35**, appropriate sensor power, and a common ground with the Pi. The code
  uses an internal pull-up and counts active-low pulses. Consult the sensor
  documentation for its wiring; the Pi GPIO input and its pull-up must not
  be driven above 3.3 V. Power off before changing connections.
- Inky Impression 4" (PIM600), configured for 640 × 400 pixels.
- Python 3, `gpiozero`, `inky`, and Pillow. Enable SPI and I2C as required by
  the display setup. See the [Inky installation guide](https://github.com/pimoroni/inky#installation)
  for Raspberry Pi configuration and troubleshooting.

For example, on the Pi, a virtual environment can be set up from the project
directory:

```bash
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
python -m pip install inky gpiozero pillow
```

Activate that environment before running the examples below if the dependencies
are installed there.

## Run the wind monitor

From the project directory on the Pi:

```bash
python3 wind_sensor.py
```

The program prints a reading approximately every five seconds and starts a
display update after 60 seconds. Press **Ctrl+C** to stop. Display updates run
in the background so acquisition can continue.

To refresh the display every five minutes instead:

```bash
python3 wind_sensor.py --display-interval 300
```

The interval is in whole seconds, defaults to 60, and cannot be less than 60.
Updates are scheduled on the first sample at or after the interval. Overlapping
updates are skipped, and a refresh is stopped if it exceeds 120 seconds.

To log readings without updating the display:

```bash
python3 wind_sensor.py --no-display
```

Only run one sensor process at a time. `--no-display` disables refreshes
regardless of the chosen display interval.

After at least one sensor sample has produced `wind_live.json`, the dashboard
can also be refreshed manually:

```bash
python3 wind_dashboard.py
```

Run this only while automatic display updates are disabled or the sensor
process is stopped, to avoid simultaneous access to the display. If the sensor
is stopped, the dashboard shows its last saved reading.

## Readings and files

The sensor counts pulses over each sample window and converts frequency to mph
using the Inspeed D3 rotor calibration, `mph = 2.73 × Hz + 0.53`. A zero-pulse
sample is reported as zero mph. Check the rotor model before relying on this
calibration. Sample windows can vary in length, so the displayed and logged
speeds are averages over the recorded `sample_seconds`, not instantaneous
gusts.

Files are created beside the scripts:

- `wind_live.json` contains the latest reading and dashboard maxima, even in
  `--no-display` mode.
- `wind_logs/wind_YYYY-MM-DD.csv` and the matching `.jsonl` file contain each
  sample. Each record has `timestamp`, `gpio` (BCM pin), `pulse_count`,
  `sample_seconds`, `frequency_hz`, and `wind_speed_mph`.
- `wind_records.json` stores the dashboard maxima across restarts.

Timestamps, log filenames, and record boundaries use fixed **PST
(UTC-08:00)** year-round, including during daylight saving time. A sample is
assigned to the date on which its measurement ends.

Logs append across restarts and have no automatic retention limit. When
retrieving logs for analysis, copying completed days avoids reading a file
while it is being appended. A logging error stops acquisition rather than
silently discarding samples; an interruption between writing the CSV and JSONL
files can leave their last records different.

## Dashboard records

The dashboard shows the highest sample average for today, the current week
(Sunday through Saturday), the current calendar month, and all time. Records
are restored on restart, and calendar records reset at the start of their next
period. Existing logs are not imported when the records file is first created.

To reset all records for debugging or a new sensor, stop the sensor process,
delete `wind_records.json`, and restart it. The daily logs are not deleted or
used to rebuild the records. The dashboard will update on its next refresh.
Back up the records file first if its all-time maximum should be preserved.
If the records file is corrupt or cannot be written, acquisition stops with an
error instead of silently resetting records.

## Network display utility

The separate `impression_netid.py` utility displays the Pi's hostname, IP
address, and MAC address. For example:

```bash
python3 impression_netid.py --message "192.168.1.50" --colour blue
```

Avoid running it while a wind dashboard update is using the display.
