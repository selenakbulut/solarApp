from datetime import date

import pytest

from backend.time_axis import (
    legacy_end_label_to_hour_start,
    local_day,
    local_day_hours,
    local_labels_to_hour_starts,
    to_local_label,
)


def test_istanbul_day_always_has_24_hours():
    hours = local_day_hours(date(2026, 10, 25), 'Europe/Istanbul')
    assert len(hours) == 24
    assert hours[0] == '2026-10-24T21:00Z'          # 00:00 TSİ
    assert hours[-1] == '2026-10-25T20:00Z'


def test_bucharest_dst_days_have_23_and_25_hours():
    assert len(local_day_hours(date(2026, 3, 29), 'Europe/Bucharest')) == 23
    assert len(local_day_hours(date(2026, 10, 25), 'Europe/Bucharest')) == 25
    assert len(local_day_hours(date(2026, 12, 10), 'Europe/Bucharest')) == 24


def test_local_label_shows_offset_for_repeated_hour():
    first, second = '2026-10-25T00:00Z', '2026-10-25T01:00Z'
    assert to_local_label(first, 'Europe/Bucharest') == '2026-10-25T03:00+03:00'
    assert to_local_label(second, 'Europe/Bucharest') == '2026-10-25T03:00+02:00'
    assert local_day(second, 'Europe/Bucharest') == date(2026, 10, 25)


def test_meter_start_labels_with_fixed_utc_plus_3():
    # Sayaçlar kış saatine geçmeyen sabit UTC+3: 'Etc/GMT-3'
    assert local_labels_to_hour_starts(['2026-12-01T12:00'], 'Etc/GMT-3') == ['2026-12-01T09:00Z']
    assert local_labels_to_hour_starts(['2026-12-01T12:00'], 'Etc/GMT-3', label='end') == ['2026-12-01T08:00Z']


def test_meter_repeated_autumn_hour_is_resolved_by_order():
    labels = ['2026-10-25T02:00', '2026-10-25T03:00', '2026-10-25T03:00', '2026-10-25T04:00']
    assert local_labels_to_hour_starts(labels, 'Europe/Bucharest') == [
        '2026-10-24T23:00Z', '2026-10-25T00:00Z', '2026-10-25T01:00Z', '2026-10-25T02:00Z',
    ]


def test_meter_missing_spring_hour_is_rejected():
    with pytest.raises(ValueError, match='yaz saati'):
        local_labels_to_hour_starts(['2026-03-29T03:00'], 'Europe/Bucharest')


def test_legacy_end_label_conversion():
    assert legacy_end_label_to_hour_start('2026-12-01T13:00', 'Europe/Istanbul') == '2026-12-01T09:00Z'
