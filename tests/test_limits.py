"""Sağlayıcı sınırları (FastAPI gerektirmez)."""
from datetime import datetime, timezone

import pytest

from backend.database import initialize_database
from backend.errors import QuotaError
from backend.repositories.weather import WeatherRepository
from backend.settings import Settings

NOW = datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)


def test_defaults_fit_free_plans():
    settings = Settings()
    assert settings.daily_api_limit == 5000
    assert settings.visual_crossing_daily_api_limit == 1000
    assert settings.met_norway_daily_api_limit == 500
    assert settings.visual_crossing_record_budget == 1000


def test_environment_overrides_and_open_meteo_ceiling(monkeypatch):
    monkeypatch.setenv('SOLAR_DAILY_API_LIMIT', '8000')
    monkeypatch.setenv('SOLAR_MET_NORWAY_DAILY_API_LIMIT', '200')
    monkeypatch.setenv('SOLAR_VISUAL_CROSSING_RECORD_BUDGET', '900')
    settings = Settings.from_environment()
    assert (settings.daily_api_limit, settings.met_norway_daily_api_limit,
            settings.visual_crossing_record_budget) == (8000, 200, 900)
    monkeypatch.setenv('SOLAR_DAILY_API_LIMIT', '20000')
    with pytest.raises(ValueError, match='10000'):
        Settings.from_environment()


def test_limits_are_counted_per_provider(tmp_path):
    initialize_database(tmp_path / 'solar.db')
    repo = WeatherRepository(tmp_path / 'solar.db')
    repo.reserve_request('https://api.open-meteo.com', NOW, 1)
    repo.reserve_request('https://api.met.no', NOW, 1, provider='met_norway')   # ayrı sayaç
    with pytest.raises(QuotaError, match='open_meteo'):
        repo.reserve_request('https://api.open-meteo.com', NOW, 1)


def test_visual_crossing_record_budget_is_configurable(tmp_path):
    initialize_database(tmp_path / 'solar.db')
    repo = WeatherRepository(tmp_path / 'solar.db')
    repo.reserve_request('vc', NOW, 100, provider='visual_crossing', estimated_records=24, record_budget=30)
    assert repo.record_usage(NOW) == 24
    with pytest.raises(QuotaError, match='kayıt bütçesi'):
        repo.reserve_request('vc', NOW, 100, provider='visual_crossing', estimated_records=24, record_budget=30)
