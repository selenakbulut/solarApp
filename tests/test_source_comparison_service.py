"""Servis uçtan uca: sahte HTTP, gerçek SQLite (FastAPI gerektirmez)."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from backend.database import initialize_database, transaction
from backend.repositories.actuals import ActualRepository
from backend.repositories.source_comparisons import SourceComparisonRepository
from backend.repositories.sites import SiteRepository
from backend.schemas import SourceComparisonCreate
from backend.services.source_comparison_service import SourceComparisonService
from backend.services.weather import WeatherService
from backend.settings import Settings
from backend.sources import met_norway as met_source
from backend.sources.met_norway import cloud_ghi
from backend.sources import open_meteo
from backend.time_axis import HOUR

LAT, LON = 40.862088, 33.094728
NOW = datetime(2026, 12, 10, 8, 0, tzinfo=timezone.utc)
SCALE = {'visual_crossing': 0.6, 'open_meteo': 0.8}   # testler veriyi değiştirmek için kullanır


def clear_end(label_utc, scale):
    """Etiketi aralık SONU olan saatin açık gök GHI'si."""
    return scale * cloud_ghi(label_utc - HOUR, 0.0, 0.0, LAT, LON)


def utc_labels(params):
    current = datetime.fromisoformat(params['start_date']).replace(tzinfo=timezone.utc)
    stop = datetime.fromisoformat(params['end_date']).replace(tzinfo=timezone.utc) + timedelta(days=1)
    while current < stop:
        yield current
        current += HOUR


def open_meteo_payload(params):
    names = params['hourly'].split(',')
    labels = list(utc_labels(params))
    hourly = {'time': [label.strftime('%Y-%m-%dT%H:%M') for label in labels]}
    for name in names:
        base = name.split('_previous_day')[0]
        if base in ('shortwave_radiation', 'global_tilted_irradiance'):
            hourly[name] = [clear_end(label, SCALE['open_meteo']) for label in labels]
        elif base.startswith('cloud_cover'):
            hourly[name] = [0.0 for _ in labels]
        elif base == 'temperature_2m':
            hourly[name] = [5.0 for _ in labels]
        else:
            hourly[name] = [0.0 if base != 'wind_speed_10m' else 2.0 for _ in labels]
    return {'hourly': hourly}


def visual_crossing_payload(url):
    first, last = url.rsplit('/', 2)[-2:]
    if not first[:4].isdigit():             # tarihsiz ileri tahmin: bugünden itibaren 15 gün
        first, last = NOW.date().isoformat(), (NOW.date() + timedelta(days=14)).isoformat()
    day = date.fromisoformat(first)
    days = []
    while day <= date.fromisoformat(last):
        hours = []
        for hour in range(24):
            label = datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc)
            hours.append({'datetimeEpoch': int(label.timestamp()),
                          'solarradiation': clear_end(label, SCALE['visual_crossing']),
                          'temp': 5, 'windspeed': 7, 'cloudcover': 40, 'precip': 0, 'snow': 0,
                          'snowdepth': 0, 'dew': 0})
        days.append({'datetime': day.isoformat(), 'hours': hours})
        day += timedelta(days=1)
    return {'days': days, 'queryCost': 24 * len(days)}


def met_payload():
    series = []
    for i in range(96):
        instant = NOW + i * HOUR
        series.append({'time': instant.strftime('%Y-%m-%dT%H:%M:%SZ'), 'data': {
            'instant': {'details': {'air_temperature': 5.0, 'cloud_area_fraction': 0.0, 'wind_speed': 2.0}},
            'next_1_hours': {'details': {'precipitation_amount': 0.0}},
        }})
    return {'properties': {'meta': {'units': {'wind_speed': 'm/s'}, 'updated_at': '2026-12-10T06:00:00Z'},
                           'timeseries': series}}


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setenv('VISUAL_CROSSING_API_KEY', 'test')
    calls = []

    def http_get(url, *, params, timeout, headers=None):
        calls.append((url, params))
        if 'visualcrossing' in url:
            payload = visual_crossing_payload(url)
        elif 'met.no' in url:
            payload = met_payload()
        else:
            payload = open_meteo_payload(params)
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: payload,
                               headers={'Expires': 'Thu, 10 Dec 2026 11:00:00 GMT'})

    settings = Settings(tmp_path / 'solar.db', daily_api_limit=100)
    initialize_database(settings.db_path)
    with transaction(settings.db_path) as db:
        db.execute("""INSERT INTO sites(id, name, latitude, longitude, tilt, azimuth, panel_count,
                      panel_power_wp, ac_power_kw, site_age_years, timezone)
                      VALUES (13, 'Saha 2', ?, ?, 25, 0, 17854, 550, 7500, 3, 'Europe/Istanbul')""", (LAT, LON))
    weather = WeatherService(settings, http_get=http_get, clock=lambda: NOW)
    sites, actuals = SiteRepository(settings.db_path), ActualRepository(settings.db_path)
    comparisons = SourceComparisonService(weather, sites, actuals, SourceComparisonRepository(settings.db_path))
    return SimpleNamespace(comparisons=comparisons, settings=settings, calls=calls)


def store_actuals(settings, rows):
    """Projedeki eski biçimle: yerel (İstanbul), aralık SONU etiketi."""
    zone = ZoneInfo('Europe/Istanbul')
    with transaction(settings.db_path) as db:
        db.executemany("""INSERT INTO actual_production(site_id, production_time, actual_energy_kwh)
                          VALUES (13, ?, ?)""",
                       [((datetime.fromisoformat(row['hour_start'].replace('Z', '+00:00')) + HOUR)
                         .astimezone(zone).strftime('%Y-%m-%dT%H:%M'), row['open_meteo_kwh'])
                        for row in rows])


def test_live_comparison_is_saved_and_scored_later(service):
    result = service.comparisons.create(SourceComparisonCreate(site_id=13))
    assert set(result['sources']) == {'open_meteo', 'visual_crossing', 'met_norway'}
    assert result['production_models'] == {'physical': 'physical-v1', 'optimized': 'v2.1-kentpark-auto'}
    assert 'global_tilted_irradiance' in result['sources']['open_meteo']['irradiance_model']
    assert result['sources']['met_norway']['issued_at'] == '2026-12-10T06:00:00Z'
    assert 'ECMWF' in result['sources']['met_norway']['weather_model']
    assert result['common_hours'] == 0 and result['forecast']           # sayaç yokken de tablo var
    first = result['forecast'][0]
    assert first['forecast_time'] == '2026-12-10T12:00' and first['utc_offset'] == '+03:00'
    assert list(first)[-3:] == ['open_meteo_weather_model', 'visual_crossing_weather_model',
                                'met_norway_weather_model']                  # model sütunları en sonda
    assert 'icon_seamless' in first['open_meteo_weather_model']
    assert all(call[1].get('timezone') in ('GMT', 'Z') for call in service.calls if 'met.no' not in call[0])

    # Sayaç sonradan gelir: dosyada 12:00 = 12:00–12:59 (içe aktarma bunu 13:00 bitiş olarak yazar).
    stored = service.comparisons.repository.get(result['id'])
    store_actuals(service.settings, [{'hour_start': row['hour_start'], 'open_meteo_kwh': row['physical_kwh']}
                                     for row in stored['rows_by_provider']['open_meteo']])
    scored = service.comparisons.get(result['id'])
    assert scored['common_hours'] > 10
    assert scored['metrics']['physical']['open_meteo']['mae_kwh'] == pytest.approx(0, abs=1e-6)
    assert scored['metrics']['physical']['visual_crossing']['bias_kwh'] < 0
    assert scored['metrics']['optimized']['met_norway'] is not None
    noon = next(row for row in scored['hourly'] if row['forecast_time'] == '2026-12-10T12:00')
    assert noon['actual_kwh'] == pytest.approx(noon['open_meteo_physical_kwh'])


def test_historical_forecast_uses_lead_for_all_sources(service):
    result = service.comparisons.create(SourceComparisonCreate(
        site_id=13, mode='historical_forecast', lead_days=1,
        start_date=date(2026, 12, 1), end_date=date(2026, 12, 2)))
    assert 'vekili' in result['sources']['met_norway']['weather_model']
    assert '_previous_day1' in result['sources']['open_meteo']['data_api']
    urls = {url: params for url, params in service.calls}
    assert open_meteo.PREVIOUS_RUNS_URL in urls
    proxy = [params for url, params in service.calls if params.get('models') == met_source.ECMWF_MODEL]
    assert proxy and 'cloud_cover_previous_day1' in proxy[0]['hourly']
    vc = [params for url, params in service.calls if 'visualcrossing' in url]
    assert vc[0]['forecastBasisDay'] == 1
    assert len(result['sources']) == 3 and not result['warnings']


def test_historical_weather_rejects_today(service):
    with pytest.raises(ValueError, match='dün'):
        service.comparisons.create(SourceComparisonCreate(
            site_id=13, mode='historical_weather', start_date=date(2026, 12, 9), end_date=date(2026, 12, 10)))
