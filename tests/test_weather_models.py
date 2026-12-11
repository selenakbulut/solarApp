from backend.services.weather_models import weather_model, weather_model_for_source


def test_model_names_per_source_and_mode():
    assert 'icon_seamless' in weather_model('open_meteo', 'live')
    assert 'best_match' in weather_model('open_meteo', 'historical_weather')   # arşivde ICON yok
    assert '2 gün önceki' in weather_model('open_meteo', 'historical_forecast', 2)
    assert 'birleşik' in weather_model('visual_crossing', 'live')
    assert weather_model('met_norway', 'live') == 'ECMWF IFS HRES (MET Norway Locationforecast)'
    assert 'MET vekili' in weather_model('met_norway', 'historical_weather')
    assert weather_model_for_source('met_norway', 'forecast') == weather_model('met_norway', 'live')


def test_open_meteo_model_can_be_changed_or_left_to_best_match(monkeypatch):
    monkeypatch.setenv('SOLAR_OPEN_METEO_MODEL', 'best_match')
    assert 'otomatik' in weather_model('open_meteo', 'live')
    monkeypatch.setenv('SOLAR_OPEN_METEO_MODEL', 'ecmwf_ifs025')
    assert weather_model('open_meteo', 'live') == 'Open-Meteo ecmwf_ifs025'
