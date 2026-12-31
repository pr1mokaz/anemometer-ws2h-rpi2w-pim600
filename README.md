# WS2H Raspberry Pi wind monitor

A wind sensor prototype for a Raspberry Pi Zero 2 W, an Inspeed WS2H
anemometer, and a [Pimoroni Inky Impression 4" (PIM600)](https://shop.pimoroni.com/products/inky-impression-4)
e-ink display. It samples wind speed, shows a dashboard, and saves readings for
later analysis. A separate Linux or Windows PC can retrieve readings over SSH
and show them in a desktop dashboard.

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

## Desktop dashboard

`wind_desktop.py` runs on a Linux or Windows computer and retrieves the Pi's
readings over SSH. Run it on the computer where you want the window to appear,
not in the Pi's SSH terminal. The project files must be present on that
computer.

### Linux: setup and launch

Open a terminal on the desktop computer and change to its project directory.
For example, on the development computer:

```bash
cd /media/jeff/NVME1TB/Code/anemometer-ws2h-rpi2w-pim600
```

On another computer, use the path where you placed the project instead.
The first time, create the environment and install the dependencies:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-desktop.txt
```

Then, whenever you want to open the dashboard, run:

```bash
sh run-desktop-dashboard.sh
```

For direct execution, first run `chmod +x run-desktop-dashboard.sh`, then use
`./run-desktop-dashboard.sh`. Both launchers accept `--demo` for simulated data.
There is no need to activate the environment or reinstall dependencies each
time. Close the window to exit; after updating the program, close and reopen
the dashboard to use the new version.

### Windows: setup and launch

In Command Prompt, change to the folder containing the project files. Replace
the example path with the actual location:

```bat
cd /d C:\path\to\anemometer-ws2h-rpi2w-pim600
```

The first time, create the environment and install the dependencies:

```bat
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-desktop.txt
```

Thereafter, double-click `run-desktop-dashboard.bat` in File Explorer, or run
it from the project directory:

```bat
run-desktop-dashboard.bat
```

Use `run-desktop-dashboard.bat --demo` from a terminal to show simulated data.
On Windows, the dashboard follows display scaling. The dashboard uses
scrollbars when the window is too small to show all of its contents.

### Connecting and using the dashboard

The default connection is `jeff@192.168.3.50`, with project directory
`~/anemometer-ws2h-rpi2w-pim600`. Edit the fields if they change. The Pi must
be running SSH, and its sensor program must have created `wind_live.json`,
`wind_records.json`, and the `wind_logs` directory.

The default authentication uses an SSH key or agent. Alternatively select
**Password** and click **Refresh** to enter it in a masked prompt. The password
is kept only in memory for automatic refreshes, not saved. Unknown or changed
SSH host keys are rejected: verify the Pi's host-key fingerprint through a
trusted channel, then connect once using your SSH client and accept the
verified key. The dashboard reads the standard `~/.ssh/known_hosts` file.

#### Windows: set up SSH key authentication

On the Windows computer, generate a key in PowerShell, accepting the default
filename and choosing a passphrase:

```powershell
ssh-keygen -t ed25519
```

Do not overwrite an existing key; use that key instead. Copy only its public
key to the Pi, entering the Pi account password when prompted:

```powershell
Get-Content "$env:USERPROFILE\.ssh\id_ed25519.pub" | ssh jeff@192.168.3.50 'umask 077; mkdir -p ~/.ssh; cat >> ~/.ssh/authorized_keys'
```

To let the dashboard use a passphrase-protected key, enable and start the
Windows OpenSSH agent in an **administrator** PowerShell:

```powershell
Set-Service ssh-agent -StartupType Manual
Start-Service ssh-agent
```

Then in a regular PowerShell, unlock the key and verify the connection:

```powershell
ssh-add "$env:USERPROFILE\.ssh\id_ed25519"
ssh -o BatchMode=yes jeff@192.168.3.50
```

Type `exit` to leave the Pi. Select **SSH key / agent** in the dashboard and
click **Refresh**. After a restart, start the agent and run `ssh-add` again if
needed. Use your actual public and private key paths if you chose a different
filename. Keep the private key and its passphrase private.

The dashboard fetches on startup and every 15 minutes; **Refresh** fetches
immediately. A failed refresh leaves the previous values visible but marked
stale. The sample timestamp is shown separately from the last successful
fetch; an old or future-dated sample is flagged even if the SSH fetch
succeeded. If the Pi's clock is wrong, correct it before relying on the graph.

JSONL logs are incrementally cached under Qt's application data directory
(`~/.local/share/WindMonitor` by default on Linux, and
`%LOCALAPPDATA%\WindMonitor` on Windows). The files are stored in an
identity-specific subfolder of that directory.

To use another location, select **Browse** beside **Data folder** and choose an
existing folder. The dashboard reads the logs in that folder and displays them,
then saves the choice in this user's local settings. It does not move or copy
logs: history stays in the old folder, and the next fetch downloads only what
the Pi still has into the new one.

#### Viewing saved data without the Pi

Check **View only** to use the dashboard as a viewer. It never connects to the
Pi and never writes to the data folder, and the choice is remembered. **Browse**
switches to another folder's data. **Refresh** and the 15-minute timer reread
the current folder, picking up newly synced files. Select either the chosen data
folder or one of its identity-specific subfolders. Logs from all identity
subfolders of a data folder are shown together.

The viewer shows the newest saved sample rather than a live value, and
calculates all record cards from the saved logs, so records reset on the Pi are
not reflected.

A cloud-sync client can sync the chosen folder independently of the dashboard.
Use **View only** on computers that just read a synced folder. Do not have more
than one computer fetching into the same folder, to avoid conflicting writes.
Unchecking **View only** and selecting **Refresh** writes into the selected
folder.

Cached logs remain when their
counterparts are deleted on the Pi. The cache is associated with the Pi's
verified SSH key, username, and project directory, so an address change does
not normally create a separate history. If a remote log changes or shrinks,
the dashboard replaces that day's cached log with the current remote copy.
Readings present only in that cached log are lost. If the replacement cannot
be downloaded or validated, the existing cache is retained. Back up the cache
if its historical readings matter; deleting it removes local history that is
no longer available on the Pi.

The graph buttons show an hour, day, Sunday-start week, month, current year to
date, calendar year, and all cached history. **Previous** and **Next** navigate
hours, days, weeks, months, or years; YTD is always January 1 through today and
has no navigation. Year covers January through December, with future dates blank.
Switching graph periods retains the selected date and hour. Times use fixed PST
(UTC-08:00), matching the sensor. The current-period and all-time cards use the
Pi's records file, so a reset is not undone by older cached readings. Past
daily, weekly, and monthly cards are calculated from available cached logs.
The hourly graph spans the selected clock hour and plots every recorded sample
without time-bucket averaging. Each sample is itself an average over the sensor's
approximately five-second measurement window. Longer graph ranges are averaged
into time buckets for readability; the displayed peak is calculated from the
individual readings.
The daily graph spans midnight to midnight, with ticks at 00:00, 6:00, 12:00,
18:00, and 24:00. The weekly graph spans Sunday through Saturday and labels
each day, leaving future days blank. Colored markers identify the dashboard's daily (blue), weekly
(green), monthly (orange), and all-time (red) records at their actual sample
times and speeds. The hourly view shows the daily marker if it falls in that
hour. The daily, weekly, and monthly views add their respective
records; year-to-date and year show daily, weekly, and monthly records;
all-time shows all four. A marker is shown only when its timestamp is within
the graph's range. Overlapping records are drawn as concentric dots.
Pi records retain times to the minute; the desktop matches these to cached
samples for exact times when possible, and otherwise uses minute precision.

To see the simulated preview without connecting to a Pi, use the same launch
command with `--demo`. For example, on Linux:

```bash
.venv/bin/python wind_desktop.py --demo
```

## Optional network information display

The standalone `display_network_info.py` utility displays the Pi's hostname,
IP address, and MAC address on the Inky screen. It can be useful for checking
the screen or finding network information, but is not needed by the wind
sensor or either dashboard. Run it on the Pi:

```bash
python3 display_network_info.py
```

The optional `--message` argument replaces the IP address with custom text.
The utility was previously named `impression_netid.py`; update any scripts
that invoke the old name. Avoid running it while a wind dashboard update is
using the display.
