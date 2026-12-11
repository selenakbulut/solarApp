"""Open-Meteo -> ortak biçim.

Saat anlamı (Open-Meteo dokümantasyonu):
- Işınım (shortwave_radiation, global_tilted_irradiance): ÖNCEKİ saatin ortalaması.
- precipitation, snowfall: ÖNCEKİ saatin toplamı.
- temperature_2m, cloud_cover, wind_speed_10m, dew_point_2m, snow_depth: o ANDAKİ değer.

İstek timezone=GMT ile yapılır; böylece etiketler UTC'dir ve yaz saati sorunu çıkmaz.
'12:00' etiketli ışınım [11:00, 12:00) aralığına, yani hour_start='11:00Z'ye yazılır.
Anlık değişkenler için aralığın iki ucundaki değerlerin ortalaması alınır.
"""
import os

from ..time_axis import HOUR, format_utc, parse_naive_utc, parse_utc, utc_date_span
from .common import check_row, mean_or_none, number_or_none

PROVIDER = 'open_meteo'
FORECAST_URL = 'https://api.open-meteo.com/v1/forecast'
ARCHIVE_URL = 'https://archive-api.open-meteo.com/v1/archive'
PREVIOUS_RUNS_URL = 'https://previous-runs-api.open-meteo.com/v1/forecast'
# Sabit model. Romanya sahalarında (18-20) best_match ile icon_seamless saatlik değerleri birebir
# aynı çıktı (11.12.2026 testi); sabitleyince model adı kesinleşir ve Open-Meteo best_match
# bileşimini değiştirse bile karşılaştırmalar aynı modelle yapılır.
# .env: SOLAR_OPEN_METEO_MODEL=icon_seamless (best_match yazılırsa Open-Meteo kendisi seçer).
MODEL = 'icon_seamless'
# Arşiv (Historical Weather API) ICON sunmaz; orada Open-Meteo'nun kendi seçimi kullanılır.
MODEL_MODES = ('live', 'historical_forecast')


def configured_model():
    value = os.getenv('SOLAR_OPEN_METEO_MODEL', MODEL).strip()
    return None if value in ('', 'best_match') else value

INTERVAL_FIELDS = {          # etiket = aralık SONU
    'ghi': 'shortwave_radiation',
    'provider_gti': 'global_tilted_irradiance',
    'precipitation_mm': 'precipitation',
    'snowfall_cm': 'snowfall',
}
INSTANT_FIELDS = {           # etiket = o an
    'temperature': 'temperature_2m',
    'wind_speed': 'wind_speed_10m',
    'cloud_cover': 'cloud_cover',
    'dew_point': 'dew_point_2m',
    'snow_depth_m': 'snow_depth',
}
REQUIRED_SERIES = ('shortwave_radiation', 'temperature_2m', 'cloud_cover', 'wind_speed_10m')


def build_request(site, hours, mode, *, lead_days=None, model=None):
    """hours: istenen UTC aralık başlangıçları. Dönüş: (url, params, suffix)."""
    first, last = utc_date_span(hours)
    if mode == 'live':
        url, suffix = FORECAST_URL, ''
    elif mode == 'historical_weather':
        url, suffix = ARCHIVE_URL, ''
    elif mode == 'historical_forecast':
        if not lead_days or not 1 <= lead_days <= 7:
            raise ValueError('Geçmiş tahmin için öncelik süresi 1–7 gün olmalı.')
        url, suffix = PREVIOUS_RUNS_URL, f'_previous_day{lead_days}'
    else:
        raise ValueError(f'Bilinmeyen mod: {mode}')
    names = [*INTERVAL_FIELDS.values(), *INSTANT_FIELDS.values()]
    params = {
        'latitude': site['latitude'], 'longitude': site['longitude'],
        'hourly': ','.join(name + suffix for name in names),
        'tilt': site['tilt'], 'azimuth': site['azimuth'],
        'timezone': 'GMT', 'wind_speed_unit': 'kmh', 'precipitation_unit': 'mm',
        'start_date': first.isoformat(), 'end_date': last.isoformat(),
    }
    model = model or configured_model()
    if model and mode in MODEL_MODES:
        params['models'] = model
    return url, params, suffix


def normalize(payload, hours, suffix=''):
    hourly = payload.get('hourly')
    if not isinstance(hourly, dict) or not isinstance(hourly.get('time'), list):
        raise ValueError('Open-Meteo yanıtında hourly.time yok.')
    times = [parse_naive_utc(text) for text in hourly['time']]
    if len(set(times)) != len(times):
        raise ValueError('Open-Meteo yanıtında tekrar eden saat var.')
    index = {stamp: i for i, stamp in enumerate(times)}
    for name in REQUIRED_SERIES:
        values = hourly.get(name + suffix)
        if not isinstance(values, list) or len(values) != len(times):
            raise ValueError(f'Open-Meteo yanıtında eksik seri: {name + suffix}')

    def value(name, i):
        series = hourly.get(name + suffix)
        if i is None or not isinstance(series, list) or len(series) != len(times):
            return None
        return number_or_none(series[i], name)

    rows = []
    for stamp in hours:
        start = parse_utc(stamp)
        i_start, i_end = index.get(start), index.get(start + HOUR)
        row = {'hour_start': format_utc(start)}
        for key, name in INTERVAL_FIELDS.items():
            row[key] = value(name, i_end)
        for key, name in INSTANT_FIELDS.items():
            row[key] = mean_or_none(value(name, i_start), value(name, i_end))
        if check_row(row, PROVIDER):
            rows.append(row)
    return rows
