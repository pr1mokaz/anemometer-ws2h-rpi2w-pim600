#!/bin/sh

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 1
python="$script_dir/.venv/bin/python"
if [ ! -x "$python" ]; then
    echo "Desktop environment not found. See the Linux setup instructions in README.md." >&2
    exit 1
fi
exec "$python" "$script_dir/wind_desktop.py" "$@"
