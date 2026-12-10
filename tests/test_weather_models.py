from backend.services.weather_models import weather_model, weather_model_for_source


def test_model_names_per_source_and_mode():
    assert 'best_match' in weather_model('open_meteo', 'live')
    assert '2 gün önceki' in weather_model('open_meteo', 'historical_forecast', 2)
    assert 'birleşik' in weather_model('visual_crossing', 'live')
    assert weather_model('met_norway', 'live') == 'ECMWF IFS HRES (MET Norway Locationforecast)'
    assert 'MET vekili' in weather_model('met_norway', 'historical_weather')
    assert weather_model_for_source('met_norway', 'forecast') == weather_model('met_norway', 'live')
