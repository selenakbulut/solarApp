"""Eski tahmin akışında MET Norway geçmişi: ECMWF IFS vekili (FastAPI gerektirmez)."""
from datetime import date
from types import SimpleNamespace

import requests

from backend.schemas import ForecastCreate
from backend.services.forecasts import ForecastService
from backend.services.weather import WeatherService
from tests.test_source_comparison_service import NOW, open_meteo_payload, service  # noqa: F401


def forecast_service(service, *, fail_model=None):
    calls = []

    def http_get(url, *, params, timeout, headers=None):
        calls.append(params)
        if fail_model and params.get('models') == fail_model:
            def fail():
                raise requests.HTTPError('400 Bad Request')
            return SimpleNamespace(status_code=400, raise_for_status=fail, json=lambda: {}, headers={})
        payload = open_meteo_payload(params)
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: payload, headers={})

    weather = WeatherService(service.settings, http_get=http_get, clock=lambda: NOW)
    return ForecastService(service.settings, weather), weather, calls


def met_snapshot(forecasts, result):
    snapshots = forecasts.runs.weather_snapshots(result['run']['id'])
    return next(item for item in snapshots if item['provider'] == 'met_norway')


def test_previous_day_forecast_with_met_proxy(service):
    forecasts, _, calls = forecast_service(service)
    result = forecasts.create(ForecastCreate(site_id=13, source='previous_day1', include_met_norway=True,
                                             start_date=date(2026, 12, 1), end_date=date(2026, 12, 2)))
    proxy = [params for params in calls if params.get('models') == 'ecmwf_ifs']
    assert proxy and 'cloud_cover_previous_day1' in proxy[0]['hourly']
    assert 'cloud_cover_low' not in proxy[0]['hourly']          # Previous Runs'ta katman yok
    snapshot = met_snapshot(forecasts, result)
    assert len(snapshot['hourly']) == 48
    assert 'MET vekili' in snapshot['hourly'][0]['weather_model']
    assert all('tilted_radiation' in row for row in snapshot['hourly'])


def test_historical_met_falls_back_to_ifs025(service):
    forecasts, _, _ = forecast_service(service, fail_model='ecmwf_ifs')
    result = forecasts.create(ForecastCreate(site_id=13, source='historical', include_met_norway=True,
                                             start_date=date(2026, 12, 1), end_date=date(2026, 12, 1)))
    label = met_snapshot(forecasts, result)['hourly'][0]['weather_model']
    assert 'ECMWF IFS 0.25°' in label and 'ecmwf_ifs025' in label
