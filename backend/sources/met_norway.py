"""MET Norway -> ortak biçim (canlı) ve ECMWF IFS vekili (geçmiş modlar).

Canlı: Locationforecast 'complete'. Zamanlar UTC anlarıdır; [t, t+1) aralığı t ve t+1
anındaki değerlerden kurulur, yağış t anının next_1_hours alanıdır.
Işınım vermediği için GHI, bulutluluktan Haurwitz açık gök + Kasten–Czeplak ile
dakika dakika hesaplanır (projedeki mevcut yöntem).

Geçmiş: MET, İskandinavya dışı için geçmiş tahmin sunmaz; bu bölgede ECMWF IFS HRES
kullanır. Aynı modelin geçmişi Open-Meteo'dan (models=ecmwf_ifs) alınır ve AYNI
bulut -> GHI yönteminden geçirilir. Sonuç "MET vekili"dir; MET'in kendi rakım
düzeltmeleri yoktur. Raporlarda bu ayrım `variant` alanıyla gösterilir.
"""
from datetime import datetime
import math

from ..services.solar import solar_elevation
from ..time_axis import HOUR, format_utc, parse_naive_utc, parse_utc, utc_date_span
from .common import check_row, mean_or_none, number_or_none

PROVIDER = 'met_norway'
LIVE_URL = 'https://api.met.no/weatherapi/locationforecast/2.0/complete'
ARCHIVE_URL = 'https://archive-api.open-meteo.com/v1/archive'
PREVIOUS_RUNS_URL = 'https://previous-runs-api.open-meteo.com/v1/forecast'
# IFS HRES 9 km. Bulunamazsa açık veri IFS 0.25° denenir; kullanılan model kayda yazılır.
ECMWF_MODEL = 'ecmwf_ifs'
ECMWF_MODELS = ('ecmwf_ifs', 'ecmwf_ifs025')
IRRADIANCE_METHOD = 'haurwitz-kasten-czeplak'

PROXY_FIELDS = {
    'air_temperature': 'temperature_2m',
    'cloud_area_fraction': 'cloud_cover',
    'wind_speed': 'wind_speed_10m',             # m/s istenir (MET ile aynı birim)
    'dew_point_temperature': 'dew_point_2m',
}
# Bulut katmanları Previous Runs API'de listelenmiyor; yalnızca arşivde istenir.
LAYER_FIELDS = {
    'cloud_area_fraction_low': 'cloud_cover_low',
    'cloud_area_fraction_medium': 'cloud_cover_mid',
    'cloud_area_fraction_high': 'cloud_cover_high',
}
PROXY_REQUIRED = ('temperature_2m', 'cloud_cover', 'wind_speed_10m', 'precipitation')


def cloud_ghi(start, cloud0, cloud1, latitude, longitude):
    """[start, start+1h) ortalama GHI; bulutluluk iki uç arasında doğrusal değişir."""
    ghi = 0.0
    for minute in range(60):
        fraction = (minute + 0.5) / 60
        height = solar_elevation(start + fraction * HOUR, latitude, longitude)
        mu = math.sin(math.radians(height))
        if mu > 0:
            cloud = (cloud0 + fraction * (cloud1 - cloud0)) / 100
            ghi += 1098 * mu * math.exp(-0.059 / mu) * (1 - 0.75 * cloud ** 3.4) / 60
    return ghi


def _rows_from_instants(instants, precipitation, site, hours):
    """instants: {UTC datetime: MET 'details' sözlüğü}, precipitation: {hour_start: mm}."""
    rows = []
    for stamp in hours:
        start = parse_utc(stamp)
        a, b = instants.get(start), instants.get(start + HOUR)
        if a is None or b is None:
            continue

        def pair(key):
            return (number_or_none(a.get(key), key), number_or_none(b.get(key), key))

        cloud0, cloud1 = pair('cloud_area_fraction')
        if cloud0 is None or cloud1 is None:
            continue
        if not (0 <= cloud0 <= 100 and 0 <= cloud1 <= 100):
            raise ValueError(f'MET bulutluluğu aralık dışında – {stamp}')
        wind = mean_or_none(*pair('wind_speed'))
        row = {
            'hour_start': format_utc(start),
            'ghi': cloud_ghi(start, cloud0, cloud1, site['latitude'], site['longitude']),
            'temperature': mean_or_none(*pair('air_temperature')),
            'wind_speed': None if wind is None else wind * 3.6,
            'cloud_cover': (cloud0 + cloud1) / 2,
            'cloud_low': mean_or_none(*pair('cloud_area_fraction_low')),
            'cloud_mid': mean_or_none(*pair('cloud_area_fraction_medium')),
            'cloud_high': mean_or_none(*pair('cloud_area_fraction_high')),
            'dew_point': mean_or_none(*pair('dew_point_temperature')),
            'precipitation_mm': precipitation.get(stamp),
        }
        if check_row(row, PROVIDER):
            rows.append(row)
    return rows


# --- Canlı Locationforecast ---------------------------------------------------------

def normalize_live(payload, site, hours):
    """Dönüş: (rows, issued_at). issued_at = MET'in meta.updated_at değeri."""
    properties = payload['properties']
    if properties['meta']['units']['wind_speed'] != 'm/s':
        raise ValueError('Beklenmeyen MET Norway rüzgâr birimi.')
    instants, precipitation = {}, {}
    for entry in properties['timeseries']:
        instant = parse_utc(entry['time'])
        instants[instant] = entry['data']['instant']['details']
        period = entry['data'].get('next_1_hours')
        if period:
            amount = period.get('details', {}).get('precipitation_amount')
            precipitation[format_utc(instant)] = number_or_none(amount, 'precipitation_amount')
    issued = properties['meta'].get('updated_at')
    return _rows_from_instants(instants, precipitation, site, hours), issued


# --- Geçmiş modlar: ECMWF IFS vekili ------------------------------------------------

def build_proxy_request(site, hours, mode, *, lead_days=None, model=ECMWF_MODEL):
    first, last = utc_date_span(hours)
    if mode == 'historical_weather':
        url, suffix = ARCHIVE_URL, ''
    elif mode == 'historical_forecast':
        if not lead_days or not 1 <= lead_days <= 7:
            raise ValueError('Geçmiş tahmin için öncelik süresi 1–7 gün olmalı.')
        url, suffix = PREVIOUS_RUNS_URL, f'_previous_day{lead_days}'
    else:
        raise ValueError('Canlı MET için Locationforecast kullanılır.')
    fields = {**PROXY_FIELDS, **(LAYER_FIELDS if mode == 'historical_weather' else {})}
    names = [*fields.values(), 'precipitation']
    params = {
        'latitude': site['latitude'], 'longitude': site['longitude'], 'models': model,
        'hourly': ','.join(name + suffix for name in names),
        'timezone': 'GMT', 'wind_speed_unit': 'ms', 'precipitation_unit': 'mm',
        'start_date': first.isoformat(), 'end_date': last.isoformat(),
    }
    return url, params, suffix


def normalize_proxy(payload, site, hours, suffix=''):
    hourly = payload.get('hourly')
    if not isinstance(hourly, dict) or not isinstance(hourly.get('time'), list):
        raise ValueError('ECMWF yanıtında hourly.time yok.')
    times = [parse_naive_utc(text) for text in hourly['time']]
    for name in PROXY_REQUIRED:
        values = hourly.get(name + suffix)
        if not isinstance(values, list) or len(values) != len(times):
            raise ValueError(f'ECMWF yanıtında eksik seri: {name + suffix}')
    instants = {}
    for i, instant in enumerate(times):
        details = {}
        for met_key, name in {**PROXY_FIELDS, **LAYER_FIELDS}.items():
            series = hourly.get(name + suffix)
            details[met_key] = series[i] if isinstance(series, list) and len(series) == len(times) else None
        instants[instant] = details
    # Open-Meteo yağışı ÖNCEKİ saatin toplamıdır: t etiketi [t-1, t) aralığına aittir.
    precipitation = {
        format_utc(instant - HOUR): number_or_none(hourly['precipitation' + suffix][i], 'precipitation')
        for i, instant in enumerate(times)
    }
    return _rows_from_instants(instants, precipitation, site, hours)
