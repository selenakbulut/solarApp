"""Visual Crossing gün doğumu / batımı saati düzeltmesi."""
from datetime import datetime, timedelta, timezone

import pytest

from backend.services.sun_edges import clear_sky, fix_edge_hours

LAT, LON = 44.671496, 25.860058          # Butimanu (saha 18); 13.12.2026 doğum ~07:50, batım ~16:31 (UTC+2)


def day_rows(sunrise_value, sunset_value):
    """13.12.2026 UTC 04:00–16:00 saatleri; tam güneşli saatler açık gökün %97'si."""
    rows = []
    for hour in range(4, 16):
        start = datetime(2026, 12, 13, hour, tzinfo=timezone.utc)
        cs, sunlit = clear_sky(start, LAT, LON)
        value = 0.0 if sunlit == 0 else round(0.97 * cs, 1)
        if 0 < sunlit < 60:
            value = sunrise_value if hour < 10 else sunset_value
        rows.append({'start': start, 'ghi': value})
    return rows


def test_only_partial_sun_hours_change():
    rows = day_rows(sunrise_value=15.0, sunset_value=0.0)
    fixed = fix_edge_hours(rows, lambda row: row['start'], LAT, LON, 'ghi')
    changed = {row['start'].hour: row for row in fixed if 'ghi_kaynak' in row}
    assert set(changed) == {5, 14}                             # Romanya 07:00 ve 16:00 saatleri
    assert changed[5]['ghi'] < 1 and changed[5]['ghi_kaynak'] == 15.0
    sunset_cs, sunlit = clear_sky(datetime(2026, 12, 13, 14, tzinfo=timezone.utc), LAT, LON)
    assert 20 < sunlit < 40 and changed[14]['ghi'] == pytest.approx(0.97 * sunset_cs, rel=0.02)
    assert [row['ghi'] for row in fixed if 'ghi_kaynak' not in row] == \
           [row['ghi'] for row in rows if row['start'].hour not in (5, 14)]


def test_clearness_is_capped_and_gaps_are_skipped():
    rows = day_rows(sunrise_value=15.0, sunset_value=0.0)
    rows[-3]['ghi'] = 10 * rows[-3]['ghi']                       # sunset öncesi saat açık gökün çok üstünde
    fixed = fix_edge_hours(rows, lambda row: row['start'], LAT, LON, 'ghi')
    sunset_cs, _ = clear_sky(datetime(2026, 12, 13, 14, tzinfo=timezone.utc), LAT, LON)
    assert fixed[-2]['ghi'] == pytest.approx(1.2 * sunset_cs, rel=0.01)
    lonely = fix_edge_hours([rows[1]], lambda row: row['start'], LAT, LON, 'ghi')   # komşu saat yok
    assert lonely[0]['ghi'] == 15.0 and 'ghi_kaynak' not in lonely[0]
