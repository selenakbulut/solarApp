from io import BytesIO
import json

from openpyxl import load_workbook
from types import SimpleNamespace

import requests

from backend.database import transaction
from backend.errors import QuotaError


def test_forward_forecast_captures_audited_provider_pair(system, monkeypatch):
    key = 'test-visual-crossing-key'
    monkeypatch.setenv('VISUAL_CROSSING_API_KEY', key)
    weather = system.app.state.weather
    open_meteo_get = weather.http_get
    visual_calls = []

    def fetch(url, *, params, timeout):
        if 'visualcrossing.com' not in url:
            return open_meteo_get(url, params=params, timeout=timeout)
        visual_calls.append(url)
        assert params['key'] == key
        payload = {'timezone': 'Europe/Istanbul', 'queryCost': 1, 'days': [
            {'datetime': day, 'hours': [
                {'datetime': f'{hour:02d}:00:00', 'temp': 20, 'cloudcover': 40,
                 'solarradiation': 300 if 9 <= hour <= 16 else 0}
                for hour in range(24)
            ]}
            for day in ('2026-10-26', '2026-10-27')
        ]}
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: payload)

    weather.http_get = fetch
    body = {'site_id': 13, 'start_date': '2026-10-26', 'end_date': '2026-10-26'}
    normal = system.client.post('/forecasts', json=body)
    pair = system.client.post('/forecasts', json={**body, 'compare_weather_providers': True})
    assert normal.status_code == pair.status_code == 201, pair.text
    baseline, paired = normal.json(), pair.json()
    prefix = f"/forecasts/{paired['run']['id']}/weather-sources"
    assert [row['predicted_energy_kwh'] for row in baseline['hourly']] == [
        row['predicted_energy_kwh'] for row in paired['hourly']
    ]
    providers = system.client.get(prefix).json()['providers']
    assert list(providers) == ['open_meteo', 'visual_crossing']
    for provider in providers.values():
        assert [row['weather_time'] for row in provider['hourly']] == [
            row['forecast_time'] for row in paired['hourly']
        ]
    assert providers['visual_crossing']['hourly'][-1]['weather_time'] == '2026-10-26T23:00'
    comparison_url = f"/forecasts/{paired['run']['id']}/provider-comparison"
    comparison = system.client.get(comparison_url).json()
    assert comparison['model_version'] == paired['run']['model_version']
    assert comparison['metrics'] == {'open_meteo': None, 'visual_crossing': None}
    assert comparison['hourly'][-1]['forecast_time'] == '2026-10-26T23:00'
    daylight = next(row for row in comparison['hourly'] if row['forecast_time'].endswith('T12:00'))
    assert 0 < daylight['visual_crossing_kwh'] < daylight['open_meteo_kwh']
    observed = (daylight['visual_crossing_kwh'] + daylight['open_meteo_kwh']) / 2
    response = system.client.post('/actuals/import', json={'rows': [
        {'site_id': 13, 'production_time': daylight['forecast_time'], 'actual_energy_kwh': observed},
    ]})
    assert response.status_code in (200, 201), response.text
    measured = system.client.get(comparison_url).json()
    day = measured['daily'][0]
    assert day['matched_hours'] == 1 and day['forecast_hours'] == 12
    assert day['open_meteo_direction'] == 'high' and day['visual_crossing_direction'] == 'low'
    assert day['visual_crossing_success_percent'] == daylight['visual_crossing_kwh'] / observed * 100
    assert system.client.get(f"/forecasts/{baseline['run']['id']}/provider-comparison").status_code == 404
    runs = system.client.get('/sites/13/forecasts').json()
    assert [row['has_provider_comparison'] for row in runs] == [1, 0]
    physical = measured['physical']
    assert physical['model_version'] == 'physical-v1'
    assert len(physical['hourly']) == day['forecast_hours']
    for model_hour, base_hour in zip(measured['hourly'], physical['hourly']):
        assert model_hour['forecast_time'] == base_hour['forecast_time']
        for provider in providers:
            actual = model_hour['actual_energy_kwh']
            gain = model_hour[f'{provider}_gain_kwh']
            if actual is None:
                assert gain is None
            else:
                assert gain == abs(base_hour[f'{provider}_kwh'] - actual) - abs(model_hour[f'{provider}_kwh'] - actual)
    exported = system.client.get(comparison_url + '/export')
    assert exported.status_code == 200
    workbook = load_workbook(BytesIO(exported.content), read_only=True)
    assert len(workbook.sheetnames) == 7
    assert workbook['Temel Saatlik'].max_row == day['forecast_hours'] + 1
    assert workbook['Kentpark otomatik Günlük']['A2'].value == day['date']
    assert workbook['Visual Crossing hava']['A2'].value == measured['hourly'][0]['forecast_time']
    workbook.close()
    assert len(visual_calls) == 1
    assert len(system.calls) == 2  # The paired run refreshes a previously cached Open-Meteo forecast.
    assert system.client.get('/api-usage').json()['daily_request_count'] == 2
    with transaction(system.settings.db_path) as db:
        captures = db.execute("""
            SELECT a.provider, p.params_json, p.payload_json, s.hourly_json
            FROM forecast_weather_snapshots s JOIN api_requests a ON a.id=s.request_id
            JOIN raw_api_responses p ON p.request_id=a.id
            WHERE s.run_id=? ORDER BY a.provider
        """, (paired['run']['id'],)).fetchall()
        assert [row['provider'] for row in captures] == ['open_meteo', 'visual_crossing']
        assert all(len(json.loads(row['hourly_json'])) == 24 for row in captures)
        assert 'key' not in json.loads(captures[1]['params_json'])
        assert json.loads(captures[1]['payload_json'])['queryCost'] == 1
        count = db.execute('SELECT COUNT(*) FROM forecast_provider_results WHERE run_id=?',
                           (paired['run']['id'],)).fetchone()[0]
        assert count == day['forecast_hours']


def test_visual_crossing_failure_keeps_primary_forecast(system, monkeypatch):
    key = 'test-visual-crossing-key'
    monkeypatch.setenv('VISUAL_CROSSING_API_KEY', key)
    weather = system.app.state.weather
    open_meteo_get = weather.http_get
    reserve_request = weather.repo.reserve_request
    visual_calls = []

    def fetch(url, *, params, timeout):
        if 'visualcrossing.com' not in url:
            return open_meteo_get(url, params=params, timeout=timeout)
        visual_calls.append(url)
        if case == 'timeout':
            raise requests.Timeout(f'Timed out using {key}')
        payload = {'timezone': 'Europe/Istanbul', 'days': [
            {'datetime': '2026-10-27', 'hours': [
                {'datetime': f'{hour:02d}:00:00', 'temp': 20, 'cloudcover': 40, 'solarradiation': 300}
                for hour in range(1, 24)
            ]},
        ]}
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: payload)

    def reserve(endpoint, now, limit, *, provider='open_meteo', estimated_records=1):
        if case == 'quota' and provider == 'visual_crossing':
            raise QuotaError('Günlük hava servisi sınırı dolu.')
        return reserve_request(endpoint, now, limit, provider=provider, estimated_records=estimated_records)

    monkeypatch.setattr(weather, 'http_get', fetch)
    monkeypatch.setattr(weather.repo, 'reserve_request', reserve)
    body = {'site_id': 13, 'forecast_days': 1, 'compare_weather_providers': True}
    for case, expected_detail in (
        ('timeout', 'yanıtı alınamadı'),
        ('incomplete', 'saat kapsamını'),
        ('quota', 'sınırı dolu'),
        ('missing_key', 'ortam değişkeni eksik'),
    ):
        if case == 'missing_key':
            monkeypatch.delenv('VISUAL_CROSSING_API_KEY')
        response = system.client.post('/forecasts', json=body)
        assert response.status_code == 201, response.text
        assert key not in response.text
        result = response.json()
        assert not result['is_fallback']
        assert expected_detail in result['warning']
        assert len(result['hourly']) == 24
        assert system.client.get(f"/forecasts/{result['run']['id']}/provider-comparison").status_code == 404

    assert len(visual_calls) == 2
    assert len(system.calls) == 4
    with transaction(system.settings.db_path) as db:
        assert db.execute('SELECT COUNT(*) FROM forecast_runs').fetchone()[0] == 4
        assert db.execute('SELECT COUNT(*) FROM forecast_weather_snapshots').fetchone()[0] == 0
        assert db.execute(
            "SELECT COUNT(*) FROM api_requests WHERE provider='visual_crossing' AND success=0"
        ).fetchone()[0] == 2


def test_historical_pair_enforces_visual_crossing_record_budget(system, monkeypatch):
    monkeypatch.setenv('VISUAL_CROSSING_API_KEY', 'test-key')
    weather = system.app.state.weather
    open_meteo_get = weather.http_get
    visual_calls = []

    def fetch(url, *, params, timeout):
        if 'visualcrossing.com' not in url:
            return open_meteo_get(url, params=params, timeout=timeout)
        visual_calls.append(url)
        payload = {'timezone': 'Europe/Istanbul', 'queryCost': 48, 'days': [
            {'datetime': day, 'hours': [
                {'datetime': f'{hour:02d}:00:00', 'temp': 20, 'cloudcover': 40,
                 'solarradiation': 300 if 9 <= hour <= 16 else 0} for hour in range(24)
            ]} for day in ('2026-10-20', '2026-10-21')
        ]}
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: payload)

    monkeypatch.setattr(weather, 'http_get', fetch)
    body = {'site_id': 13, 'source': 'historical', 'start_date': '2026-10-20',
            'end_date': '2026-10-20', 'compare_weather_providers': True}
    response = system.client.post('/forecasts', json=body)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result['warning'] is None
    assert result['run']['model_version'] == 'v2.1-kentpark-auto'
    comparison = system.client.get(f"/forecasts/{result['run']['id']}/provider-comparison").json()
    assert len(comparison['hourly']) == 24
    assert comparison['hourly'][-1]['forecast_time'] == '2026-10-20T23:00'
    assert visual_calls[0].endswith('/2026-10-20/2026-10-21')
    assert 'archive-api.open-meteo.com' in system.calls[0][0]
    with transaction(system.settings.db_path) as db:
        assert db.execute(
            "SELECT record_count FROM api_requests WHERE provider='visual_crossing'"
        ).fetchone()[0] == 48
    weather.repo.reserve_request('test', weather.clock(), 50, provider='visual_crossing', estimated_records=950)
    limited = system.client.post('/forecasts', json=body)
    assert limited.status_code == 201
    assert '998/1000' in limited.json()['warning']
    assert len(visual_calls) == 1


def test_archive_and_day_ahead_are_saved_and_compared_separately(system, monkeypatch):
    weather = system.app.state.weather
    original_fetch = weather.http_get

    def fetch(url, *, params, timeout):
        response = original_fetch(url, params=params, timeout=timeout)
        if 'previous-runs-api' not in url:
            return response
        payload = response.json()
        hourly = payload['hourly']
        fields = params['hourly'].split(',')
        assert 'global_tilted_irradiance_previous_day1' in fields
        assert all(field.endswith('_previous_day1') for field in fields)
        payload['hourly'] = {'time': hourly['time'], **{
            field: hourly[field.removesuffix('_previous_day1')] for field in fields
        }}
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: payload)

    monkeypatch.setattr(weather, 'http_get', fetch)
    body = {'site_id': 13, 'start_date': '2026-10-20', 'end_date': '2026-10-20'}

    def create(source, **overrides):
        response = system.client.post('/forecasts', json={**body, 'source': source, **overrides})
        assert response.status_code == 201, response.text
        return response.json()

    archive, prior = create('historical'), create('previous_day1')
    repeated = create('previous_day1')
    assert repeated['weather_access'] == 'cache'
    assert [url.split('/')[2] for url, _ in system.calls] == [
        'archive-api.open-meteo.com', 'previous-runs-api.open-meteo.com',
    ]
    assert archive['run']['model_version'] == prior['run']['model_version'] == 'v2.1-kentpark-auto'
    assert archive['hourly'][-1]['forecast_time'] == prior['hourly'][-1]['forecast_time'] == '2026-10-20T23:00'
    assert system.client.post('/actuals/import', json={'rows': [
        {'site_id': 13, 'production_time': '2026-10-20T12:00', 'actual_energy_kwh': 5000},
    ]}).status_code == 200
    path = f"/history/compare?archive_run_id={archive['run']['id']}&prediction_run_id="
    reply = system.client.get(path + str(prior['run']['id']))
    assert reply.status_code == 200, reply.text
    result = reply.json()
    assert len(result['hourly']) == 24
    assert result['daily'][0]['matched_hours'] == 1
    assert result['metrics']['archive'] == result['metrics']['prediction']
    different_model_settings = create('previous_day1', temperature_coefficient=-0.003)
    assert system.client.get(path + str(different_model_settings['run']['id'])).status_code == 422
    with transaction(system.settings.db_path) as db:
        groups = db.execute('SELECT DISTINCT kind FROM weather_cache_hours ORDER BY kind').fetchall()
        assert [row['kind'] for row in groups] == ['historical', 'previous_day1']
