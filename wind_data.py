
"""Live wind data adapter for the existing Inky dashboard."""
from dataclasses import dataclass
from pathlib import Path
import json

@dataclass
class WindData:
    current_speed: float
    max_1d: float
    max_1d_time: str
    max_1w: float
    max_1w_datetime: str
    max_1m: float
    max_1m_datetime: str
    max_alltime: float
    max_alltime_datetime: str

def get_wind_data() -> WindData:
    path = Path(__file__).resolve().parent / 'wind_live.json'
    payload = json.loads(path.read_text())
    def speed(key):
        return float(payload[key]['mph'])
    def when(key):
        return payload[key]['when']
    return WindData(
        current_speed=float(payload['current_speed']),
        max_1d=speed('max_1d'),
        max_1d_time=when('max_1d')[-5:],
        max_1w=speed('max_1w'),
        max_1w_datetime=when('max_1w')[0:5] + ' ' + when('max_1w')[-5:],
        max_1m=speed('max_1m'),
        max_1m_datetime=when('max_1m')[0:5] + ' ' + when('max_1m')[-5:],
        max_alltime=speed('max_alltime'),
        max_alltime_datetime=when('max_alltime'),
    )
