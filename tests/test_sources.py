"""Kaynak adaptörlerinin saat hizalaması (FastAPI gerektirmez)."""
from datetime import datetime, timedelta, timezone

import pytest

from backend.sources import met_norway, open_meteo, visual_crossing

SITE = {'id': 13, 'latitude': 40.862088, 'longitude': 33.094728, 'tilt': 25, 'azimuth': 0,
        'timezone': 'Europe/Istanbul'}
HOURS = ['2026-12-01T09:00Z', '2026-12-01T10:00Z']


def open_meteo_payload(suffix=''):
    times = ['2026-12-01T09:00', '2026-12-01T10:00', '2026-12-01T11:00']
    return {'hourly': {
        'time': times,
        'shortwave_radiation' + suffix: [100.0, 200.0, 300.0],
        'global_tilted_irradiance' + suffix: [110.0, 220.0, 330.0],
        'precipitation' + suffix: [0.0, 0.5, 1.0],
        'snowfall' + suffix: [0.0, 0.0, 0.0],
        'temperature_2m' + suffix: [4.0, 6.0, 8.0],
        'wind_speed_10m' + suffix: [10.0, 20.0, 30.0],
        'cloud_cover' + suffix: [20.0, 40.0, 60.0],
        'dew_point_2m' + suffix: [0.0, 0.0, 0.0],
        'snow_depth' + suffix: [0.0, 0.0, 0.0],
    }}


def test_open_meteo_interval_values_move_to_previous_hour():
    rows = open_meteo.normalize(open_meteo_payload(), HOURS)
    first = rows[0]
    assert first['hour_start'] == '2026-12-01T09:00Z'
    assert first['ghi'] == 200.0              # 10:00 etiketi = [09:00, 10:00)
    assert first['precipitation_mm'] == 0.5
    assert first['temperature'] == 5.0         # 09:00 ve 10:00 anlarının ortalaması
    assert first['provider_gti'] == 220.0


def test_open_meteo_previous_runs_suffix():
    rows = open_meteo.normalize(open_meteo_payload('_previous_day2'), HOURS, '_previous_day2')
    assert [row['ghi'] for row in rows] == [200.0, 300.0]


def test_open_meteo_request_is_utc_and_padded():
    url, params, suffix = open_meteo.build_request(SITE, HOURS, 'historical_forecast', lead_days=1)
    assert url == open_meteo.PREVIOUS_RUNS_URL
    assert params['timezone'] == 'GMT'
    assert params['start_date'] == '2026-11-30' and params['end_date'] == '2026-12-02'
    assert 'shortwave_radiation_previous_day1' in params['hourly']


def test_visual_crossing_uses_epoch_and_label_end(monkeypatch):
    monkeypatch.setenv('VISUAL_CROSSING_API_KEY', 'test')
    end = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
    payload = {'days': [{'hours': [
        {'datetimeEpoch': int(end.timestamp()), 'solarradiation': 250, 'temp': 5,
         'windspeed': 12, 'cloudcover': 30, 'precip': 0, 'snow': 0, 'snowdepth': 2, 'dew': 1},
    ]}]}
    rows = visual_crossing.normalize(payload, HOURS)
    assert rows[0]['hour_start'] == '2026-12-01T09:00Z'
    assert rows[0]['snow_depth_m'] == 0.02
    url, params, records = visual_crossing.build_request(SITE, HOURS, 'historical_forecast', lead_days=2)
    assert params['timezone'] == 'Z' and params['forecastBasisDay'] == 2


def test_visual_crossing_rejects_repeated_hour():
    epoch = int(datetime(2026, 12, 1, 10, tzinfo=timezone.utc).timestamp())
    hour = {'datetimeEpoch': epoch, 'solarradiation': 1, 'temp': 1, 'cloudcover': 1}
    with pytest.raises(ValueError, match='tekrar'):
        visual_crossing.normalize({'days': [{'hours': [hour, dict(hour)]}]}, HOURS)


def met_payload():
    start = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)
    series = []
    for i, cloud in enumerate((0.0, 50.0, 100.0)):
        series.append({'time': (start + timedelta(hours=i)).strftime('%Y-%m-%dT%H:%M:%SZ'), 'data': {
            'instant': {'details': {'air_temperature': 2.0 * i, 'cloud_area_fraction': cloud,
                                    'wind_speed': 1.0, 'dew_point_temperature': -1.0}},
            'next_1_hours': {'summary': {'symbol_code': 'rain'}, 'details': {'precipitation_amount': 0.1 * i}},
        }})
    return {'properties': {'meta': {'units': {'wind_speed': 'm/s'}, 'updated_at': '2026-12-01T06:00:00Z'},
                           'timeseries': series}}


def test_met_live_interval_starts_at_instant():
    rows, issued = met_norway.normalize_live(met_payload(), SITE, HOURS)
    assert issued == '2026-12-01T06:00:00Z'
    assert rows[0]['hour_start'] == '2026-12-01T09:00Z'
    assert rows[0]['precipitation_mm'] == 0.0       # 09:00 anının next_1_hours değeri
    assert rows[0]['temperature'] == 1.0
    assert rows[0]['wind_speed'] == pytest.approx(3.6)
    assert rows[0]['ghi'] > rows[1]['ghi'] > 0        # bulut arttıkça GHI düşer


def test_met_proxy_matches_live_construction():
    payload = {'hourly': {
        'time': ['2026-12-01T09:00', '2026-12-01T10:00', '2026-12-01T11:00'],
        'temperature_2m': [0.0, 2.0, 4.0], 'cloud_cover': [0.0, 50.0, 100.0],
        'wind_speed_10m': [1.0, 1.0, 1.0], 'dew_point_2m': [-1.0, -1.0, -1.0],
        'precipitation': [9.0, 0.0, 0.1],
    }}
    proxy = met_norway.normalize_proxy(payload, SITE, HOURS)
    live, _ = met_norway.normalize_live(met_payload(), SITE, HOURS)
    assert [row['ghi'] for row in proxy] == pytest.approx([row['ghi'] for row in live])
    assert proxy[0]['precipitation_mm'] == 0.0        # 10:00 etiketi = [09:00, 10:00)


def test_open_meteo_model_is_fixed_except_archive(monkeypatch):
    monkeypatch.delenv('SOLAR_OPEN_METEO_MODEL', raising=False)
    hours = ['2026-12-10T09:00Z']
    _, live, _ = open_meteo.build_request(SITE, hours, 'live')
    _, previous, _ = open_meteo.build_request(SITE, hours, 'historical_forecast', lead_days=1)
    _, archive, _ = open_meteo.build_request(SITE, hours, 'historical_weather')
    assert live['models'] == previous['models'] == 'icon_seamless'
    assert 'models' not in archive
    monkeypatch.setenv('SOLAR_OPEN_METEO_MODEL', 'best_match')
    assert 'models' not in open_meteo.build_request(SITE, hours, 'live')[1]
