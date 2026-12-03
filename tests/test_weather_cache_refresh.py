from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import requests

from backend.database import transaction
from backend.errors import WeatherError
from backend.repositories.sites import SiteRepository
from backend.services.weather import _needs_refresh
from tests.conftest import fake_weather
from tests.test_api import create, count


def changing_response(system, *, incomplete=False):
    def get(url, *, params, timeout):
        system.calls.append((url, params))
        payload = fake_weather(params)
        hourly = payload['hourly']
        hourly['temperature_2m'] = [30.0] * len(hourly['time'])
        if incomplete:
            for key in hourly:
                hourly[key] = hourly[key][:1]
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: payload)
    system.app.state.weather.http_get = get


def test_six_hour_refresh_preserves_saved_and_legacy_inputs(system):
    first = create(system)
    changing_response(system)
    system.now[0] += timedelta(hours=6) - timedelta(seconds=1)
    assert create(system)['hourly'] == first['hourly']
    assert len(system.calls) == 1
    system.now[0] += timedelta(seconds=1)
    second = create(system)
    assert len(system.calls) == 2
    assert second['hourly'][0]['temperature'] == 30
    assert second['metadata']['weather_fetched_at'] != first['metadata']['weather_fetched_at']
    assert system.client.get(f"/forecasts/{first['run']['id']}").json()['hourly'] == first['hourly']
    with transaction(system.settings.db_path) as db:
        # Simulate a legacy run that relies on weather_data instead of snapshots.
        db.execute('DELETE FROM forecast_hour_inputs WHERE run_id=?', (first['run']['id'],))
    legacy = system.client.get(f"/forecasts/{first['run']['id']}").json()['hourly']
    assert legacy == [{**row, 'precipitation_mm': None, 'snowfall': None, 'snow_depth': None,
                       'rain': None, 'dew_point_2m': None} for row in first['hourly']]
    assert count(system, 'raw_api_responses') == 2
    create(system)
    assert len(system.calls) == 2


def test_archive_refreshes_at_24_hours_but_old_archive_stays_cached(system):
    service = system.app.state.weather
    site = SiteRepository(system.settings.db_path).get(12)
    for hours in [['2026-10-24T12:00'], ['2026-10-10T12:00']]:
        service.ensure_hours(site, 'historical', hours)
    changing_response(system)
    system.now[0] += timedelta(hours=24) - timedelta(seconds=1)
    assert service.ensure_hours(site, 'historical', ['2026-10-24T12:00'])[1] == 'cache'
    system.now[0] += timedelta(seconds=1)
    rows, source = service.ensure_hours(site, 'historical', ['2026-10-24T12:00'])
    assert source == 'open_meteo' and rows[0]['temperature'] == 30
    rows, source = service.ensure_hours(site, 'historical', ['2026-10-10T12:00'])
    assert source == 'cache' and rows[0]['temperature'] == 20
    assert len(system.calls) == 3


def test_partial_refresh_cannot_silently_reuse_stale_hours(system):
    service = system.app.state.weather
    site = SiteRepository(system.settings.db_path).get(12)
    hours = ['2026-10-27T12:00']
    first, _ = service.ensure_hours(site, 'forecast', hours)
    system.now[0] += timedelta(hours=6)
    changing_response(system, incomplete=True)
    with pytest.raises(WeatherError):
        service.ensure_hours(site, 'forecast', hours)
    key = ('forecast', site['latitude'], site['longitude'], site['timezone'], site['tilt'], site['azimuth'])
    assert service.repo.read_hours(key, hours[0], hours[-1]) == first
    with transaction(system.settings.db_path) as db:
        assert db.execute('SELECT success FROM api_requests ORDER BY id DESC LIMIT 1').fetchone()[0] == 0


def test_refresh_network_failure_returns_explicit_old_run(system):
    first = create(system)
    system.now[0] += timedelta(hours=6)
    def fail(*args, **kwargs):
        raise requests.ConnectionError('offline')
    system.app.state.weather.http_get = fail
    response = system.client.post('/forecasts', json={'site_id': 12})
    assert response.status_code == 200
    result = response.json()
    assert result['is_fallback'] and result['warning']
    assert result['run']['id'] == first['run']['id']


def test_archive_boundary_uses_local_production_day():
    now = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
    def row(hour):
        return {'weather_time': hour, 'fetched_at': '2026-11-01T00:00:00+00:00'}
    assert _needs_refresh(row('2026-11-03T01:00'), 'historical', now, now.date())
    assert not _needs_refresh(row('2026-11-03T00:00'), 'historical', now, now.date())


@pytest.mark.parametrize('stamp', [None, 'bad', '2026-11-10T00:00:00', '2026-12-01T00:00:00+00:00'])
def test_unknown_or_future_fetch_time_is_refreshed(stamp):
    now = datetime(2026, 11, 10, tzinfo=timezone.utc)
    assert _needs_refresh({'weather_time': '2026-11-11T12:00', 'fetched_at': stamp}, 'forecast', now, now.date())


@pytest.mark.parametrize('source,day', [('forecast', '2026-10-27'), ('historical', '2026-10-10')])
def test_precipitation_export_interval_cache_and_legacy_run(system, source, day):
    import csv
    from io import BytesIO, StringIO

    from openpyxl import load_workbook
    from backend.database import initialize_database
    from backend.services.weather import ARCHIVE_URL, FORECAST_URL

    request = dict(source=source, start_date=day, end_date=day)
    old = create(system, **request)
    old_path = f"/forecasts/{old['run']['id']}"
    with transaction(system.settings.db_path) as db:
        # Recreate the pre-upgrade schema, retaining the forecast and its inputs.
        db.execute("ALTER TABLE forecast_hour_inputs DROP COLUMN precipitation_mm")
        db.execute("ALTER TABLE weather_cache_hours DROP COLUMN precipitation_mm")
        db.execute("ALTER TABLE weather_cache_hours DROP COLUMN precipitation_requested")
    initialize_database(system.settings.db_path)
    initialize_database(system.settings.db_path)

    def wet_response(url, *, params, timeout):
        assert url == (FORECAST_URL if source == 'forecast' else ARCHIVE_URL)
        assert 'precipitation' in params['hourly'].split(',')
        assert params['precipitation_unit'] == 'mm'
        system.calls.append((url, params))
        payload = fake_weather(params)
        for i, stamp in enumerate(payload['hourly']['time']):
            if stamp.endswith('T13:00'):
                payload['hourly']['precipitation'][i] = 2.4
            elif stamp.endswith('T14:00'):
                payload['hourly']['precipitation'][i] = None
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: payload)

    system.app.state.weather.http_get = wet_response
    new = create(system, **request)
    assert new['weather_access'] == 'open_meteo'
    assert create(system, **request)['weather_access'] == 'cache'
    assert len(system.calls) == 2
    assert [r['predicted_energy_kwh'] for r in new['hourly']] == [r['predicted_energy_kwh'] for r in old['hourly']]
    assert all(r['precipitation_mm'] is None for r in system.client.get(old_path).json()['hourly'])
    assert new['hourly'][12]['forecast_time'] == day + 'T12:00'
    assert [r['precipitation_mm'] for r in new['hourly'][11:14]] == [0, 2.4, None]
    path = f"/forecasts/{new['run']['id']}/export"
    rows = list(csv.DictReader(StringIO(system.client.get(path).content.decode('utf-8-sig'))))
    assert float(rows[12]['precipitation_mm']) == 2.4 and rows[13]['precipitation_mm'] == ''
    book = load_workbook(BytesIO(system.client.get(path + '?format=xlsx').content), read_only=True)
    sheet = book['Saatlik Tahminler']
    col = next(sheet.values).index('precipitation_mm') + 1
    assert sheet.cell(14, col).value == 2.4 and sheet.cell(15, col).value is None
    book.close()

@pytest.mark.parametrize('source,day', [('forecast', '2026-10-27'), ('historical', '2026-10-10')])
def test_snow_rain_and_dewpoint_survive_cache_and_run_migration(system, source, day):
    from backend.database import initialize_database

    request = dict(source=source, start_date=day, end_date=day)
    old = create(system, **request)
    fields = {'rain': 0.4, 'snowfall': 0.7, 'snow_depth': 0.03, 'dew_point_2m': -5.2}
    with transaction(system.settings.db_path) as db:
        for field in fields:
            for table in ('forecast_hour_inputs', 'weather_cache_hours'):
                db.execute(f"ALTER TABLE {table} DROP COLUMN {field}")
        db.execute("ALTER TABLE weather_cache_hours DROP COLUMN supplemental_requested")
    initialize_database(system.settings.db_path)

    def snowy_response(url, *, params, timeout):
        assert fields.keys() <= set(params['hourly'].split(','))
        system.calls.append((url, params))
        payload = fake_weather(params)
        for key, value in fields.items():
            for i, stamp in enumerate(payload['hourly']['time']):
                if stamp.endswith('T13:00'):
                    payload['hourly'][key][i] = value
                if stamp.endswith('T14:00'):
                    payload['hourly'][key][i] = None
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: payload)

    system.app.state.weather.http_get = snowy_response
    new = create(system, **request)
    cached = create(system, **request)
    assert new['weather_access'] == 'open_meteo' and cached['weather_access'] == 'cache'
    assert len(system.calls) == 2
    assert cached['hourly'] == new['hourly']
    assert new['hourly'][12]['forecast_time'] == day + 'T12:00'
    actual = system.client.get(f"/forecasts/{new['run']['id']}").json()['hourly']
    assert all(actual[12][key] == value and actual[13][key] is None for key, value in fields.items())
    legacy = system.client.get(f"/forecasts/{old['run']['id']}").json()['hourly']
    assert all(row[key] is None for row in legacy for key in fields)
    assert [r['predicted_energy_kwh'] for r in actual] == [r['predicted_energy_kwh'] for r in legacy]
