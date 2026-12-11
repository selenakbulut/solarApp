"""Ücretli Open-Meteo anahtarı: doğru adres, anahtarın saklanmaması, model parametresi."""
import json
import sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import requests

from backend.database import initialize_database
from backend.errors import WeatherError
from backend.services.weather import WeatherService, customer_url
from backend.settings import OPEN_METEO_FREE_DAILY_LIMIT, Settings

KEY = 'gizli-anahtar-123'
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
SITE = {'id': 18, 'latitude': 44.671496, 'longitude': 25.860058, 'timezone': 'Europe/Bucharest',
        'tilt': 25, 'azimuth': 0}


def payload(day='2026-12-11'):
    times = [f'{day}T{h:02d}:00' for h in range(24)]
    names = ('temperature_2m', 'wind_speed_10m', 'cloud_cover', 'shortwave_radiation', 'global_tilted_irradiance',
             'precipitation', 'snowfall', 'snow_depth', 'rain', 'dew_point_2m')
    return {'hourly': {'time': times, **{name: [0.0] * 24 for name in names}}, 'elevation': 80.0}


def make(tmp_path, key, responder):
    db = tmp_path / 'solar.db'
    initialize_database(db)
    with sqlite3.connect(db) as connection:
        connection.execute("""INSERT INTO sites(id, name, latitude, longitude, tilt, azimuth, panel_count,
            panel_power_wp, ac_power_kw, site_age_years, timezone, mounting_type)
            VALUES (18, 'Butimanu GES -Land 1', 44.671496, 25.860058, 25, 0, 8236, 600, 4170, 2,
                    'Europe/Bucharest', 'Arazi')""")
    calls = []

    def http_get(url, *, params, timeout, headers=None):
        calls.append((url, dict(params)))
        return responder(url, params)

    settings = Settings(db, open_meteo_api_key=key)
    return WeatherService(settings, http_get=http_get, clock=lambda: NOW), calls, db


def ok(url, params):
    return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: payload())


def stored(db):
    with sqlite3.connect(db) as connection:
        return connection.execute('SELECT endpoint, params_json FROM raw_api_responses').fetchall()


def test_customer_url():
    assert customer_url('https://api.open-meteo.com/v1/forecast') == 'https://customer-api.open-meteo.com/v1/forecast'
    assert customer_url('https://archive-api.open-meteo.com/v1/archive').startswith('https://customer-archive-api.')
    assert customer_url('https://customer-api.open-meteo.com/v1/forecast').count('customer-') == 1
    assert customer_url('https://api.met.no/x') == 'https://api.met.no/x'


def test_paid_key_uses_customer_endpoint_and_is_never_stored(tmp_path, monkeypatch):
    monkeypatch.delenv('SOLAR_OPEN_METEO_MODEL', raising=False)
    service, calls, db = make(tmp_path, KEY, ok)
    expected = [f'2026-12-11T{h:02d}:00' for h in range(1, 24)]
    service.ensure_hours(SITE, 'forecast', expected, refresh_weather=True)
    url, params = calls[0]
    assert url == 'https://customer-api.open-meteo.com/v1/forecast'
    assert params['apikey'] == KEY and params['models'] == 'icon_seamless'
    endpoint, params_json = stored(db)[0]
    assert endpoint.startswith('https://customer-api.') and KEY not in params_json
    assert 'apikey' not in json.loads(params_json)


def test_free_api_without_key_and_archive_without_model(tmp_path, monkeypatch):
    monkeypatch.delenv('SOLAR_OPEN_METEO_MODEL', raising=False)
    service, calls, _ = make(tmp_path, '', ok)
    expected = [f'2026-12-11T{h:02d}:00' for h in range(1, 24)]
    service.ensure_hours(SITE, 'historical', expected, refresh_weather=True)
    url, params = calls[0]
    assert url == 'https://archive-api.open-meteo.com/v1/archive'
    assert 'apikey' not in params and 'models' not in params


def test_error_message_hides_key(tmp_path):
    def fail(url, params):
        error = requests.HTTPError(f'401 Client Error for url: {url}?apikey={params["apikey"]}')
        return SimpleNamespace(status_code=401, raise_for_status=lambda: (_ for _ in ()).throw(error),
                               json=lambda: {})
    service, _, db = make(tmp_path, KEY, fail)
    with pytest.raises(WeatherError) as caught:
        service.ensure_hours(SITE, 'forecast', ['2026-12-11T12:00'], refresh_weather=True)
    assert KEY not in str(caught.value) and '***' in str(caught.value) and 'HTTP 401' in str(caught.value)
    assert all(KEY not in (row[1] or '') for row in stored(db))


def test_daily_limit_cap_only_for_free_api(monkeypatch):
    monkeypatch.setenv('SOLAR_DAILY_API_LIMIT', str(OPEN_METEO_FREE_DAILY_LIMIT + 1))
    monkeypatch.delenv('OPEN_METEO_API_KEY', raising=False)
    with pytest.raises(ValueError):
        Settings.from_environment()
    monkeypatch.setenv('OPEN_METEO_API_KEY', f' {KEY} ')
    settings = Settings.from_environment()
    assert settings.daily_api_limit == OPEN_METEO_FREE_DAILY_LIMIT + 1
    assert settings.open_meteo_api_key == KEY and settings.open_meteo_paid
    assert KEY not in repr(settings)
