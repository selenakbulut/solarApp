"""Çeyrek saatlik tahmin: zaman etiketleri, saat toplamı ve değişiklik kontrolü (ağ gerektirmez)."""
from datetime import date, datetime, timedelta, timezone

import pytest

from tools import forecast_15min as q

SITE = {'id': 18, 'name': 'Butimanu GES -Land 1', 'latitude': 44.671496, 'longitude': 25.860058, 'tilt': 25,
        'azimuth': 0, 'timezone': 'Europe/Bucharest'}
WINDOW = (date(2026, 12, 12), date(2026, 12, 12))


def energy(gti, temperature):
    return gti * 2.0, 0.0                       # kW: doğrusal sahte model (1000 W/m² -> 2000 kW)


def payload(level=400.0):
    """11-13 Aralık UTC; ışınım her saat içinde sabit, gündüz 08-14 UTC."""
    start = datetime(2026, 12, 11, tzinfo=timezone.utc)
    quarter_times = [start + timedelta(minutes=15 * i) for i in range(1, 3 * 96 + 1)]
    hour_times = [start + timedelta(hours=i) for i in range(1, 3 * 24 + 1)]
    day = lambda t: level if 8 <= (t - timedelta(minutes=1)).hour < 14 else 0.0
    fmt = lambda t: t.strftime('%Y-%m-%dT%H:%M')
    return {
        'minutely_15': {'time': [fmt(t) for t in quarter_times],
                        'global_tilted_irradiance': [day(t) for t in quarter_times],
                        'shortwave_radiation': [day(t) for t in quarter_times],
                        'temperature_2m': [5.0] * len(quarter_times)},
        'hourly': {'time': [fmt(t) for t in hour_times],
                   'global_tilted_irradiance': [day(t) for t in hour_times],
                   'temperature_2m': [5.0] * len(hour_times), 'cloud_cover': [0.0] * len(hour_times)},
    }


def test_quarter_labels_are_local_starts_and_four_make_an_hour():
    rows = q.quarters(SITE, payload(), WINDOW, energy, datetime(2026, 12, 11, tzinfo=timezone.utc))
    assert len(rows) == 96 and rows[0]['start'] == datetime(2026, 12, 12, 0, 0)
    by_start = {row['start']: row for row in rows}
    # UTC 08:00-08:15 ışınımı (etiket 08:15) Romanya 10:00 çeyreğidir (UTC+2)
    assert by_start[datetime(2026, 12, 12, 10, 0)]['gti'] == 400 and by_start[datetime(2026, 12, 12, 9, 45)]['gti'] == 0
    hour = [by_start[datetime(2026, 12, 12, 12, m)]['physical'] for m in (0, 15, 30, 45)]
    assert sum(hour) == pytest.approx(400 * 2.0)            # 4 çeyrek = 1 saatlik enerji


def test_started_quarters_and_other_days_are_skipped():
    now = datetime(2026, 12, 12, 10, 5, tzinfo=timezone.utc)     # Romanya 12:05
    rows = q.quarters(SITE, payload(), WINDOW, energy, now)
    assert rows[0]['start'] == datetime(2026, 12, 12, 12, 15) and rows[-1]['start'] == datetime(2026, 12, 12, 23, 45)


def test_change_detection_on_weather_values():
    first = q.quarters(SITE, payload(), WINDOW, energy, datetime(2026, 12, 11, tzinfo=timezone.utc))
    saved = {row['start']: row for row in first}
    assert q.changed(None, first)
    assert not q.changed(saved, first[10:])
    assert q.changed(saved, q.quarters(SITE, payload(380.0), WINDOW, energy,
                                       datetime(2026, 12, 11, tzinfo=timezone.utc)))
