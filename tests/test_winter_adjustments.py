from datetime import datetime, timedelta

import pytest

from backend.services import winter_adjustments as w
from backend.services.production_adjustments import hourly_energy_factor

SITE = {'latitude': 44.671496, 'longitude': 25.860058, 'timezone': 'Europe/Bucharest'}
DAY = datetime(2026, 12, 16)


def rows(values):
    """values: {bitiş saati: (sıcaklık, çiy, bulut, kar_cm, panel_ışınımı)}"""
    out = {}
    for hour, (temp, dew, cloud, snow, poa) in values.items():
        end = DAY + timedelta(hours=hour)
        out[end] = {'weather_time': end.isoformat(timespec='minutes'), 'temperature': temp,
                    'dew_point_2m': dew, 'cloud_cover': cloud, 'snowfall': snow, 'tilted_radiation': poa}
    return out


def test_no_winter_conditions_gives_one():
    weather = rows({h: (5.0, -2.0, 50, 0.0, 300) for h in range(6, 16)})
    assert w.winter_factors(DAY + timedelta(hours=12), weather) == (1.0, 1.0)


def test_snow_covers_then_clears_hour_by_hour():
    values = {h: (0.5, -2.0, 100, 0.0, 0) for h in range(1, 6)}
    values.update({6: (1.0, -1.5, 100, 0.4, 0), 7: (0.0, -1.5, 100, 0.5, 0), 8: (0.0, -1.0, 100, 0.1, 0),
                   9: (0.0, -2.0, 90, 0.0, 30), 10: (1.0, -2.0, 30, 0.0, 70), 11: (1.0, -1.5, 90, 0.0, 120),
                   12: (2.0, -1.5, 90, 0.0, 150)})
    weather = rows(values)
    snow = [w.winter_factors(DAY + timedelta(hours=h), weather)[0] for h in (8, 9, 10, 11, 12)]
    assert snow == pytest.approx([0.05, 0.25, 0.5, 0.75, 1.0])


def test_no_clearing_while_still_snowing_or_frozen_in_dark():
    weather = rows({1: (-3.0, -6.0, 100, 0.6, 0), 2: (-3.0, -6.0, 100, 0.3, 0), 3: (-3.0, -6.0, 100, 0.0, 0)})
    assert w.winter_factors(DAY + timedelta(hours=3), weather)[0] == w.MIN_FACTOR


def test_rime_under_overcast_and_melt_after_thaw():
    values = {h: (-1.0, -1.5, 100, 0.0, 300) for h in range(2, 13)}
    values.update({13: (0.4, -1.0, 90, 0.0, 300), 14: (1.4, -0.5, 90, 0.0, 200)})
    weather = rows(values)
    ice = [w.winter_factors(DAY + timedelta(hours=h), weather)[1] for h in (10, 13, 14)]
    assert ice == pytest.approx([0.25, 0.625, 0.8125])


def test_clear_sky_frost_is_mild():
    weather = rows({8: (-2.6, -4.0, 0, 0.0, 0), 9: (-0.6, -2.5, 0, 0.0, 100), 10: (2.4, -1.9, 0, 0.0, 300)})
    assert w.winter_factors(DAY + timedelta(hours=9), weather)[1] == pytest.approx(0.8)
    assert w.winter_factors(DAY + timedelta(hours=10), weather)[1] == pytest.approx(0.9)


def test_missing_dew_point_never_triggers_ice():
    weather = rows({10: (-1.0, None, 100, 0.0, 300)})
    assert w.winter_factors(DAY + timedelta(hours=10), weather) == (1.0, 1.0)


def test_met_snow_from_precipitation_type():
    assert w.snowfall_cm({'snowfall': None, 'precipitation_type': 'Kar', 'precipitation_mm': 1.0}) == 0.7
    assert w.snowfall_cm({'precipitation_type': 'Yağmur', 'precipitation_mm': 3.0}) == 0.0


def test_hourly_factor_takes_smaller_and_can_be_disabled(monkeypatch):
    values = {h: (-1.0, -1.5, 100, 0.0, 300) for h in range(2, 13)}
    weather = rows(values)
    end = DAY + timedelta(hours=10)  # 09:00–10:00, soğuk sabah kuralı (×0,65) de geçerli
    assert hourly_energy_factor(SITE, end, weather, winter=True) == pytest.approx(0.25)
    assert hourly_energy_factor(SITE, end, weather, winter=False) == pytest.approx(0.65)
    monkeypatch.setenv('SOLAR_WINTER_RULES', '0')
    assert hourly_energy_factor(SITE, end, weather) == pytest.approx(0.65)
    # Kentpark test yolu (hava sıcaklığı kullanılmaz) etkilenmez.
    assert hourly_energy_factor(SITE, end, weather, use_air_temperature=False, winter=True) != 0.25


def test_warm_snow_does_not_stick():
    # 12.12: tahminde +3 °C'de kar; gerçekte yağmur yağdı. Panel örtülmemeli.
    weather = rows({h: (3.0, 1.3, 100, 0.4, 100) for h in range(9, 14)})
    assert w.winter_factors(DAY + timedelta(hours=13), weather)[0] == 1.0
    assert w.snowfall_cm({'precipitation_type': 'Karla karışık yağmur', 'precipitation_mm': 2.0}) == 0.0
