# inky-impression-pim600

Display network information on a Pimoroni Inky Impression 4" e-ink display (PIM600) connected to a Raspberry Pi.

https://shop.pimoroni.com/products/inky-impression-4

## Usage

```bash
python3 impression_netid.py --message "192.168.1.50" --colour blue
```

Options:
- `--message` / `-m`: IP address or message to display (required)
- `--colour` / `-c`: Text color - black, red, yellow, blue, green (default: black)

## Example

```bash
python3 impression_netid.py -m "192.168.1.50" -c "blue"
```

Displays:
- Hostname at top
- IP address in center
- MAC address at bottom

## Wind sensor logging

Run `python3 wind_sensor.py` to log readings and update the wind dashboard, or
use `python3 wind_sensor.py --no-display` to log without updating the display.
The display interval defaults to 60 seconds; use, for example,
`python3 wind_sensor.py --display-interval 300` for five-minute updates.
The interval must be a whole number of seconds and at least 60. Updates are
scheduled on the first sample at or after the interval; `--no-display` disables
them regardless of the interval.
Both modes write the live dashboard data to `wind_live.json` and append each
sample to `wind_logs/wind_YYYY-MM-DD.csv` and the corresponding `.jsonl` file.
The files are created beside the scripts and retained across restarts. Run only
one sensor process at a time.

Each record contains `timestamp`, `gpio` (BCM pin), `pulse_count`,
`sample_seconds`, `frequency_hz`, and `wind_speed_mph`. Timestamps and daily
file boundaries use fixed PST (UTC-08:00), including during daylight saving
time. A sample is assigned to the date on which its measurement ends.

The NUC can later copy these files for analysis; copying completed days avoids
reading a file while it is being appended. No automatic transfer or retention
limit is configured. A logging error stops acquisition rather than silently
discarding samples; an interruption between writing the two formats can leave
their last records different. Display updates run in the background; overlapping
updates are skipped and a refresh is stopped if it exceeds 120 seconds. Sample
timing can still vary, so use `sample_seconds` when analyzing the data.

The dashboard records the highest sample average for today, the current week
(starting Sunday), the current calendar month, and all time. Period boundaries
use fixed PST (UTC-08:00). The records are saved in `wind_records.json`, restored
on restart, and reset as each calendar period begins. Records start when this
feature is first run; existing sample logs are not imported.

To reset all records for debugging or a new sensor, stop the sensor process,
delete `wind_records.json`, and restart it. The daily logs are not deleted or
used to rebuild the records. The dashboard will update on its next refresh.
Back up the records file first if its all-time maximum should be preserved.
If the records file is corrupt or cannot be written, acquisition stops with an
error instead of silently resetting records.

## Requirements

- Inky Impression 4" (PIM600) connected to Raspberry Pi
- Python 3
- `inky` library: `pip3 install inky[rpi]`
- `pillow` (PIL)
- `gpiozero` for the wind sensor
