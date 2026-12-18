from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from backend.services.panel_irradiance import estimate_panel_irradiance
from backend.services.quarter_hour import clear_sky_mean, cloud_clearness, downscale

SITE = {'latitude': 44.671496, 'longitude': 25.860058, 'tilt': 25, 'azimuth': 0, 'timezone': 'Europe/Bucharest'}
ZONE = ZoneInfo(SITE['timezone'])


def hourly(k_by_hour, cloud=None):
    rows = []
    for hour, k in k_by_hour.items():
        end = datetime(2026, 12, 13, hour)
        start_utc = (end - timedelta(hours=1)).replace(tzinfo=ZONE).astimezone(timezone.utc)
        ghi = clear_sky_mean(start_utc, 60, SITE['latitude'], SITE['longitude']) * k
        rows.append({'weather_time': end.isoformat(), 'shortwave_radiation': ghi, 'temperature': hour - 10.0})
    rows = estimate_panel_irradiance(rows, SITE)
    return [{'end': datetime.fromisoformat(r['weather_time']), 'ghi': r['shortwave_radiation'],
             'poa': r['tilted_radiation'], 'temperature': r['temperature'], 'cloud': cloud} for r in rows]


def by_hour(quarters, end):
    return [q for q in quarters if q['hour_end'] == end]


def test_hourly_energy_is_conserved():
    rows = hourly({h: (0.9 if h < 12 else 0.3) for h in range(7, 18)})
    quarters = downscale(rows, SITE)
    assert len(quarters) == 4 * len(rows)
    for row in rows:
        qs = by_hour(quarters, row['end'])
        assert sum(q['poa'] for q in qs) / 4 == pytest.approx(row['poa'])
        assert sum(q['ghi'] for q in qs) / 4 == pytest.approx(row['ghi'])


def test_sunrise_quarters_before_sunrise_are_zero_and_rise():
    quarters = downscale(hourly({h: 0.8 for h in range(8, 12)}), SITE)
    first_hour = by_hour(quarters, datetime(2026, 12, 13, 8))          # 07:00–08:00, güneş ~07:45 doğar
    assert first_hour[0]['poa'] == 0 and first_hour[1]['poa'] == 0
    morning = [q['poa'] for q in by_hour(quarters, datetime(2026, 12, 13, 9))]
    assert morning == sorted(morning)                                   # sabah çeyrekleri artar


def test_cloud_transition_is_gradual():
    quarters = downscale(hourly({10: 0.9, 11: 0.9, 12: 0.3, 13: 0.3}), SITE)
    ks = [q['k'] for q in quarters if datetime(2026, 12, 13, 10) <= q['start'] < datetime(2026, 12, 13, 12)]
    assert ks[0] == pytest.approx(0.9) and ks[-1] == pytest.approx(0.3, abs=0.1)
    assert all(a >= b - 1e-9 for a, b in zip(ks, ks[1:]))              # 0,9 → 0,3 kademeli


def test_low_sun_uses_cloud_cover():
    assert cloud_clearness(0) == 1 and cloud_clearness(100) == pytest.approx(0.25)
    quarters = downscale(hourly({8: 0.0, 9: 0.5}, cloud=100), SITE)     # 07–08 saatinde açık gök < 30 W/m²
    assert by_hour(quarters, datetime(2026, 12, 13, 8))[3]['k'] == pytest.approx(0.25, abs=0.15)
