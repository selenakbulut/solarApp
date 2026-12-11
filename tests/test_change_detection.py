"""Yalnızca hava verisi değişince kaydetme (FastAPI gerektirmez)."""
from backend.schemas import SourceComparisonCreate
from backend.services.source_comparison import weather_changed
from tests.test_source_comparison_service import SCALE, service  # noqa: F401

ROWS = [{'hour_start': '2026-12-11T09:00Z', 'ghi': 200.0, 'temperature': 3.0, 'cloud_cover': 40.0},
        {'hour_start': '2026-12-11T10:00Z', 'ghi': 250.0, 'temperature': 4.0, 'cloud_cover': 30.0}]


def test_weather_changed_rules():
    previous = {'open_meteo': ROWS, 'met_norway': ROWS}
    assert not weather_changed(previous, {'open_meteo': ROWS[1:], 'met_norway': ROWS[1:]})   # saat geçti
    assert not weather_changed(previous, {'open_meteo': ROWS})            # MET bu sefer hata verdi
    assert weather_changed(previous, {'open_meteo': [{**ROWS[0], 'ghi': 201.0}]})
    assert weather_changed(previous, {'visual_crossing': ROWS})           # yeni kaynak
    assert weather_changed(previous, {'open_meteo': ROWS + [{**ROWS[0], 'hour_start': '2026-12-11T11:00Z'}]})


def test_only_if_changed_skips_identical_data(service, monkeypatch):
    request = SourceComparisonCreate(site_id=13, only_if_changed=True)
    first = service.comparisons.create(request)
    assert first['saved'] is True
    same = service.comparisons.create(request)
    assert same['saved'] is False and same['previous_id'] == first['id']
    monkeypatch.setitem(SCALE, 'visual_crossing', 0.5)                    # VC verisi değişti
    changed = service.comparisons.create(request)
    assert changed['saved'] is True and changed['id'] != first['id']
    assert len(service.comparisons.list(13, 'live')) == 2


def test_visual_crossing_live_request_costs_one_record(service):
    service.comparisons.create(SourceComparisonCreate(site_id=13))
    vc = [url for url, _ in service.calls if 'visualcrossing' in url]
    assert vc and vc[0].endswith('40.862088,33.094728')                    # tarihsiz istek
