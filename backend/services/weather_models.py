"""Her kaynağın çekilen hava verisinde kullandığı model (tablolarda son sütun).

Not:
- Open-Meteo best_match, konuma göre modeli kendisi seçer ve seçtiği modeli yanıtta
  bildirmez. Kesin bir ad için backend/sources/open_meteo.py içinde MODEL sabitine
  açık bir model yazılabilir (ör. 'icon_seamless', 'ecmwf_ifs').
- Visual Crossing varsayılan tahmini birden çok modeli birleştirir.
- MET Norway İskandinavya dışında ECMWF IFS HRES kullanır; geçmiş modlarda aynı
  modelin Open-Meteo arşivi MET vekili olarak kullanılır.
"""
from ..sources import met_norway as met_source
from ..sources import open_meteo

# Mevcut tahmin kayıtlarındaki 'source' değerleri -> karşılaştırma modları
LEGACY_SOURCES = {'forecast': ('live', None), 'historical': ('historical_weather', None),
                  'previous_day1': ('historical_forecast', 1), 'legacy': ('live', None)}


def open_meteo_model_name():
    if open_meteo.MODEL:
        return f'Open-Meteo {open_meteo.MODEL}'
    return 'Open-Meteo best_match (model otomatik seçilir, adı yanıtta bildirilmez)'


def weather_model(provider, mode, lead_days=None, model=None):
    if provider == 'open_meteo':
        name = open_meteo_model_name()
        if mode == 'historical_weather':
            return f'{name} · geçmiş hava arşivi (reanaliz / analiz)'
        if mode == 'historical_forecast':
            return f'{name} · {lead_days} gün önceki tahmin (Previous Runs)'
        return name
    if provider == 'visual_crossing':
        if mode == 'historical_weather':
            return 'Visual Crossing geçmiş hava (gözlem ve model verisi)'
        if mode == 'historical_forecast':
            return f'Visual Crossing birleşik model · {lead_days} gün önceki tahmin'
        return 'Visual Crossing birleşik model (birden çok modelin karışımı)'
    if provider == 'met_norway':
        if mode == 'live':
            return 'ECMWF IFS HRES (MET Norway Locationforecast)'
        model = model or met_source.ECMWF_MODEL
        name = 'ECMWF IFS HRES' if model == 'ecmwf_ifs' else 'ECMWF IFS 0.25°'
        suffix = 'geçmiş analiz' if mode == 'historical_weather' else f'{lead_days} gün önceki tahmin'
        return f'{name} · {suffix} (Open-Meteo {model}, MET vekili)'
    return provider


def weather_model_for_source(provider, source):
    mode, lead_days = LEGACY_SOURCES.get(source, ('live', None))
    return weather_model(provider, mode, lead_days)
