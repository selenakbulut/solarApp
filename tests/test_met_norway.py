import json
from datetime import timedelta
from io import BytesIO
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

from backend.database import transaction


def test_three_provider_capture_cache_actuals_and_export(system, monkeypatch):
    weather = system.app.state.weather
    original = weather.http_get
    monkeypatch.setenv('VISUAL_CROSSING_API_KEY', 'test')
    calls = []
    details = dict(air_temperature=2, cloud_area_fraction=70, wind_speed=5,
                   cloud_area_fraction_low=60, cloud_area_fraction_medium=30, cloud_area_fraction_high=5)
    start = system.now[0]
    times = [{'time': (start + timedelta(hours=h)).isoformat(), 'data': {
        'instant': {'details': details}, 'next_1_hours': {'summary': {'symbol_code': 'lightsnow'}, 'details': {'precipitation_amount': 0.2}},
    }} for h in range(9)]
    # Last interval is a six-hour transition and must not become an hourly result.
    times[-1]['time'] = (start + timedelta(hours=13)).isoformat()
    met = {'properties': {'meta': {'updated_at': start.isoformat(), 'units': {'wind_speed': 'm/s'}},
                          'timeseries': times}}

    def fetch(url, *, params, timeout, headers=None):
        if 'api.met.no' in url:
            assert params == {'lat': '40.8620', 'lon': '33.0947', 'altitude': 1396}
            assert 'User-Agent' in headers
            calls.append(url)
            payload = met
        elif 'visualcrossing' in url:
            payload = {'timezone': 'Europe/Istanbul', 'days': [
                {'datetime': day, 'hours': [{'datetime': f'{h:02}:00:00', 'temp': 2,
                                             'cloudcover': 70, 'solarradiation': 120}
                                            for h in range(24)]}
                for day in ('2026-10-26', '2026-10-27')
            ]}
        else:
            return original(url, params=params, timeout=timeout)
        return SimpleNamespace(status_code=200, headers={}, raise_for_status=lambda: None, json=lambda: payload)

    weather.http_get = fetch
    with transaction(system.settings.db_path) as db:
        db.execute('UPDATE sites SET elevation=1396 WHERE id=13')
    body = dict(site_id=13, start_date='2026-10-26', end_date='2026-10-26',
                compare_weather_providers=True, include_met_norway=True)
    for _ in range(2):
        response = system.client.post('/forecasts', json=body)
        assert response.status_code == 201, response.text
        run = response.json()['run']['id']
    assert len(calls) == 1
    prefix = f'/forecasts/{run}'
    url = prefix + '/provider-comparison'
    hourly = system.client.get(url).json()['hourly']
    assert len(hourly) == 7
    first = hourly[0]
    assert first['forecast_time'] == '2026-10-26T12:00'
    assert first['actual_energy_kwh'] is None
    saved = system.client.get(prefix + '/weather-sources').json()['providers']['met_norway']['hourly'][0]
    assert saved['cloud_low'] == 60 and saved['wind_speed'] == 18 and saved['precipitation_mm'] == 0.2
    assert 0 < saved['tilted_radiation'] and first['met_norway_kwh'] > 0
    test_url = prefix + '/met-layer-test'
    fresh = system.client.get(test_url).json()
    assert fresh['ready'] and fresh['metrics']['candidate'] is None
    assert fresh['hourly'][0]['precipitation_type'] == 'Kar'
    assert fresh['hourly'][0]['baseline_kwh'] == first['met_norway_kwh']
    assert fresh['hourly'][0]['candidate_kwh'] != first['met_norway_kwh']
    # Recreate the snapshot format from before the layer test was installed.
    with transaction(system.settings.db_path) as db:
        db.execute('DELETE FROM met_layer_trials WHERE run_id=?', (run,))
        where = "WHERE run_id=? AND provider='met_norway'"
        snapshot = json.loads(db.execute('SELECT hourly_json FROM forecast_weather_snapshots ' + where, (run,)).fetchone()[0])
        for row in snapshot:
            row.pop('weather_symbol')
            row.pop('precipitation_type')
        db.execute('UPDATE forecast_weather_snapshots SET hourly_json=? ' + where, (json.dumps(snapshot), run))
    assert system.client.get(test_url).json() == {'ready': False}
    restored = system.client.post(test_url).json()
    assert restored['hourly'] == fresh['hourly']
    assert system.client.post(test_url).json() == restored
    assert len(calls) == 1
    result = system.client.post('/actuals/import', json={'rows': [
        dict(site_id=13, production_time=first['forecast_time'], actual_energy_kwh=1000)]})
    assert result.is_success
    scored = system.client.get(test_url).json()
    assert scored['daily'][0]['matched_hours'] == 1
    assert scored['created_at'] == restored['created_at']
    assert scored['hourly'][0]['candidate_kwh'] == restored['hourly'][0]['candidate_kwh']
    data = system.client.get(url).json()
    for source in ('open_meteo', 'visual_crossing', 'met_norway'):
        assert data['daily'][0][source+'_error_kwh'] == pytest.approx(first[source+'_kwh'] - 1000)
        assert data['physical']['hourly'][0][source+'_kwh'] >= 0
    book = load_workbook(BytesIO(system.client.get(url+'/export').content), read_only=True)
    assert 'MET Norway hava' in book.sheetnames
    with transaction(system.settings.db_path) as db:
        records = db.execute('SELECT * FROM provider_hourly_comparison WHERE run_id=? AND hour_start=?',
                             (run, first['forecast_time'])).fetchall()
        assert len(records) == 3
        assert all((r['latitude'], r['longitude'], r['actual_energy_kwh']) ==
                   (40.862088, 33.094728, 1000) for r in records)


def test_layer_sensitivity_and_missing_layers():
    from backend.services.met_layer_trial import layer_ghi
    base = dict(shortwave_radiation=100, cloud_cover=80, cloud_low=0, cloud_medium=0, cloud_high=0)
    assert layer_ghi(dict(base, cloud_low=80))[0] < 100 < layer_ghi(dict(base, cloud_high=80))[0]
    assert layer_ghi(dict(base, cloud_high=None))[0] == 100
    assert layer_ghi(dict(base, shortwave_radiation=0, cloud_low=80))[0] == 0
