from datetime import date

import pytest

from backend.services.source_comparison import (
    energy_function, forecast_table, local_start, optimized_model_version, production_rows, score,
)
from backend.services.model_test import KENTPARK_AUTOMATIC_MODEL_VERSION
from backend.services.production_adjustments import GENERAL_MODEL_VERSION
from backend.sources.met_norway import cloud_ghi
from backend.time_axis import local_range_hours, parse_utc

KENTPARK = {'id': 13, 'latitude': 40.862088, 'longitude': 33.094728, 'tilt': 25, 'azimuth': 0,
            'timezone': 'Europe/Istanbul', 'panel_count': 17854, 'panel_power_wp': 550,
            'ac_power_kw': 7500, 'site_age_years': 3}
SAHA_3 = {**KENTPARK, 'id': 14, 'latitude': 38.275934, 'longitude': 39.741377,
          'panel_count': 7123, 'ac_power_kw': 3500}
HOURS = local_range_hours(date(2026, 12, 1), date(2026, 12, 2), 'Europe/Istanbul')


def weather(site, scale, gti=False):
    rows = []
    for stamp in HOURS:
        ghi = scale * cloud_ghi(parse_utc(stamp), 0, 0, site['latitude'], site['longitude'])
        rows.append({'hour_start': stamp, 'ghi': ghi, 'temperature': 5.0, 'cloud_cover': 60.0,
                     'provider_gti': ghi * 1.3 if gti else None})
    return rows


def test_local_label_is_interval_start():
    assert local_start('2026-12-01T09:00Z', 'Europe/Istanbul') == ('2026-12-01T12:00', '+03:00')


def test_provider_gti_is_used_directly_and_others_are_transposed():
    energy = energy_function(SAHA_3, None, -0.004)
    with_gti, _ = production_rows(weather(SAHA_3, 0.8, gti=True), SAHA_3, energy)
    without, _ = production_rows(weather(SAHA_3, 0.8), SAHA_3, energy)
    noon = next(row for row in with_gti if row['hour_start'] == '2026-12-01T09:00Z')
    assert noon['poa_source'] == 'provider_gti' and noon['poa'] == pytest.approx(noon['ghi'] * 1.3)
    assert {row['poa_source'] for row in without} == {'erbs-hay-davies-v1'}


def test_physical_and_optimized_are_kept_separately():
    energy = energy_function(KENTPARK, None, -0.004)
    rows, skipped = production_rows(weather(KENTPARK, 0.6), KENTPARK, energy)
    assert skipped == 0
    assert optimized_model_version(KENTPARK) == KENTPARK_AUTOMATIC_MODEL_VERSION
    assert optimized_model_version(SAHA_3) == GENERAL_MODEL_VERSION
    assert any(row['optimized_kwh'] != row['physical_kwh'] for row in rows)   # Kentpark kuralları devrede


def test_score_uses_common_daylight_hours_and_local_start_labels():
    energy = energy_function(SAHA_3, None, -0.004)
    open_meteo, _ = production_rows(weather(SAHA_3, 0.8, gti=True), SAHA_3, energy)
    vc, _ = production_rows(weather(SAHA_3, 0.6), SAHA_3, energy)
    met, _ = production_rows(weather(SAHA_3, 0.7)[:-6], SAHA_3, energy)
    actuals = {row['hour_start']: row['physical_kwh'] for row in open_meteo}
    result = score(SAHA_3, {'open_meteo': open_meteo, 'visual_crossing': vc, 'met_norway': met}, actuals)
    assert result['metrics']['physical']['open_meteo']['mae_kwh'] == pytest.approx(0)
    assert set(result['metrics']) == {'physical', 'optimized'}
    assert all(row['actual_kwh'] > 0 for row in result['hourly'])
    assert result['hourly'][0]['forecast_time'][11:] >= '07:00'               # yerel saat
    table = forecast_table(SAHA_3, {'open_meteo': open_meteo, 'met_norway': met})
    assert len(table) == len(HOURS) and table[-1]['met_norway_physical_kwh'] is None
