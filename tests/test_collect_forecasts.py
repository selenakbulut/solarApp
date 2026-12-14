"""Toplama script'inin tarih ve durma saati seçimi (backend gerektirmez)."""
from datetime import date, datetime

import pytest

from tools.collect_forecasts import (ISTANBUL, current_days, next_slot, parse_day, parse_moments, stop_time,
                                     target_days)

TODAY = date(2026, 12, 11)
NOW = datetime(2026, 12, 11, 17, 10, tzinfo=ISTANBUL)


def test_day_words_and_offsets():
    assert parse_day('bugun', TODAY) == parse_day('bugün', TODAY) == TODAY
    assert parse_day('yarın', TODAY) == parse_day('+1', TODAY) == date(2026, 12, 12)
    assert parse_day('2026-12-14', TODAY) == date(2026, 12, 14)
    with pytest.raises(SystemExit):
        parse_day('perşembe', TODAY)


def test_range_is_forward_and_at_most_seven_days():
    assert target_days('yarin', None, TODAY) == (date(2026, 12, 12), date(2026, 12, 12))
    assert target_days('bugun', '+6', TODAY) == (TODAY, date(2026, 12, 17))
    for start, end in (('2026-12-10', None), ('+2', '+1'), ('bugun', '+7')):
        with pytest.raises(SystemExit):
            target_days(start, end, TODAY)


def test_stop_time_defaults_to_last_target_day():
    assert stop_time('18:00', date(2026, 12, 12), NOW) == datetime(2026, 12, 12, 18, 0, tzinfo=ISTANBUL)
    assert stop_time('2026-12-12 09:00', date(2026, 12, 13), NOW).hour == 9
    with pytest.raises(SystemExit):
        stop_time('17:00', TODAY, NOW)


def test_slots_are_quarter_hours():
    assert next_slot(NOW, 15) == datetime(2026, 12, 11, 17, 15, tzinfo=ISTANBUL)
    assert next_slot(datetime(2026, 12, 11, 23, 50, tzinfo=ISTANBUL), 15).day == 12


def test_past_days_drop_out_after_midnight():
    days = (date(2026, 12, 12), date(2026, 12, 14))
    assert current_days(days, TODAY) == days
    assert current_days(days, date(2026, 12, 13)) == (date(2026, 12, 13), date(2026, 12, 14))
    assert current_days(days, date(2026, 12, 15)) is None


def test_fixed_moments_today_and_tomorrow():
    moments = parse_moments(['2026-12-12 08:00', '18:00'], NOW)
    assert moments == [datetime(2026, 12, 11, 18, 0, tzinfo=ISTANBUL), datetime(2026, 12, 12, 8, 0, tzinfo=ISTANBUL)]
    with pytest.raises(SystemExit):
        parse_moments(['09:00'], NOW)                      # bugün 09:00 geçti
    with pytest.raises(SystemExit):
        parse_moments(['sabah'], NOW)
