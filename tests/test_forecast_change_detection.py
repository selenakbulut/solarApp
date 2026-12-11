"""Normal tahmin akışında yalnızca hava verisi değişince kaydetme (FastAPI gerektirmez)."""
from datetime import date

from backend.schemas import ForecastCreate
from backend.services.forecasts import ForecastService
from tests.test_source_comparison_service import SCALE, service  # noqa: F401


def request(**changes):
    values = dict(site_id=13, source='forecast', start_date=date(2026, 12, 10), end_date=date(2026, 12, 10),
                  include_met_norway=True, only_if_changed=True)
    return ForecastCreate(**{**values, **changes})


def test_saves_only_when_any_source_changes(service, monkeypatch):
    forecasts = ForecastService(service.settings, service.comparisons.weather)
    first = forecasts.create(request())
    assert not first.get('unchanged')
    run_id = first['run']['id']

    same = forecasts.create(request())
    assert same['unchanged'] is True and same['run']['id'] == run_id
    assert 'değişmedi' in same['warning'] and same['hourly']          # son tahmin gösterilir
    assert len(forecasts.runs.list(13)) == 1

    monkeypatch.setitem(SCALE, 'open_meteo', 0.7)                      # yalnızca Open-Meteo değişti
    changed = forecasts.create(request())
    assert not changed.get('unchanged') and changed['run']['id'] != run_id
    providers = {item['provider'] for item in forecasts.runs.weather_snapshots(changed['run']['id'])}
    assert providers == {'open_meteo', 'met_norway'}                   # MET de en son haliyle kayıtta


def test_setting_change_creates_new_run(service):
    forecasts = ForecastService(service.settings, service.comparisons.weather)
    first = forecasts.create(request())
    other = forecasts.create(request(temperature_coefficient=-0.005))
    assert not other.get('unchanged') and other['run']['id'] != first['run']['id']


def test_today_and_tomorrow_runs_do_not_trigger_each_other(service):
    forecasts = ForecastService(service.settings, service.comparisons.weather)
    today = forecasts.create(request())
    tomorrow = forecasts.create(request(start_date=date(2026, 12, 11), end_date=date(2026, 12, 11)))
    assert not tomorrow.get('unchanged') and tomorrow['run']['id'] != today['run']['id']
    again_today = forecasts.create(request())
    again_tomorrow = forecasts.create(request(start_date=date(2026, 12, 11), end_date=date(2026, 12, 11)))
    assert again_today['unchanged'] and again_today['run']['id'] == today['run']['id']
    assert again_tomorrow['unchanged'] and again_tomorrow['run']['id'] == tomorrow['run']['id']
    assert len(forecasts.runs.list(13)) == 2
