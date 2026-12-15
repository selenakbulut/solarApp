"""Visual Crossing Timeline -> ortak biçim.

- İstek timezone=Z ile yapılır; tarih aralığı UTC günleridir. Saat anahtarı olarak
  yerel 'datetime' yerine her zaman benzersiz olan 'datetimeEpoch' kullanılır
  (yaz saati geçişinde yerel saat tekrar eder).
- Projede 2026-11-09 Kentpark kontrolünde VC saatlik değerinin ÖNCEKİ saati temsil
  ettiği görüldü; bu yüzden etiket aralık sonu kabul edilir.
- Geçmiş tahmin (historical_forecast) ücretli "Historical Forecast" eklentisi ister.
  forecastBasisDay=N, her hedef gün için N gün önce üretilmiş tahmini döndürür;
  parametre anlamını VC dokümantasyonundan doğrula.
"""
from datetime import datetime, timedelta
import os

from ..errors import WeatherError
from ..services.sun_edges import fix_edge_hours
from ..time_axis import HOUR, UTC, format_utc, parse_utc
from .common import check_row, number_or_none

PROVIDER = 'visual_crossing'
TIMELINE_URL = 'https://weather.visualcrossing.com/VisualCrossingWebServices/rest/services/timeline'
LABEL_IS_INTERVAL_END = True
ELEMENTS = ('datetimeEpoch', 'temp', 'windspeed', 'cloudcover', 'solarradiation',
            'precip', 'snow', 'snowdepth', 'dew')


def api_key():
    key = os.getenv('VISUAL_CROSSING_API_KEY', '').strip()
    if not key:
        raise WeatherError('VISUAL_CROSSING_API_KEY ortam değişkeni eksik.')
    return key


def build_request(site, hours, mode, *, lead_days=None):
    """Dönüş: (url, params, tahmini kayıt sayısı)."""
    shift = HOUR if LABEL_IS_INTERVAL_END else timedelta(0)
    first = (parse_utc(hours[0]) + shift).date()
    last = (parse_utc(hours[-1]) + shift).date()
    params = {
        'key': api_key(), 'unitGroup': 'metric', 'include': 'hours', 'contentType': 'json',
        'elements': ','.join(ELEMENTS), 'timezone': 'Z',
    }
    if mode == 'historical_forecast':
        if not lead_days or not 1 <= lead_days <= 7:
            raise ValueError('Geçmiş tahmin için öncelik süresi 1–7 gün olmalı.')
        params['forecastBasisDay'] = lead_days
    elif mode not in ('live', 'historical_weather'):
        raise ValueError(f'Bilinmeyen mod: {mode}')
    days = (last - first).days + 1
    records = 24 * days if mode != 'live' else 1
    location = f"{TIMELINE_URL}/{site['latitude']},{site['longitude']}"
    if mode == 'live':
        # Tarihsiz istek VC'nin 15 günlük tahminidir ve her zaman 1 kayıt sayılır.
        # timezone=Z ile bugünün UTC 00:00'ından başlar; geçmiş saatler zaten istenmez.
        return location, params, records
    return f"{location}/{first.isoformat()}/{last.isoformat()}", params, records


def normalize(payload, hours):
    by_start = {}
    for day in payload.get('days') or []:
        for hour in day.get('hours') or []:
            epoch = hour.get('datetimeEpoch')
            if not isinstance(epoch, int):
                raise ValueError('Visual Crossing yanıtında datetimeEpoch yok.')
            label = datetime.fromtimestamp(epoch, UTC)
            start = label - HOUR if LABEL_IS_INTERVAL_END else label
            stamp = format_utc(start)
            if stamp in by_start:
                raise ValueError(f'Visual Crossing yanıtında tekrar eden saat: {stamp}')
            depth_cm = number_or_none(hour.get('snowdepth'), 'snowdepth')
            by_start[stamp] = {
                'hour_start': stamp,
                'ghi': number_or_none(hour.get('solarradiation'), 'solarradiation'),
                'temperature': number_or_none(hour.get('temp'), 'temp'),
                'wind_speed': number_or_none(hour.get('windspeed'), 'windspeed'),
                'cloud_cover': number_or_none(hour.get('cloudcover'), 'cloudcover'),
                'precipitation_mm': number_or_none(hour.get('precip'), 'precip'),
                'snowfall_cm': number_or_none(hour.get('snow'), 'snow'),
                'snow_depth_m': None if depth_cm is None else depth_cm / 100,
                'dew_point': number_or_none(hour.get('dew'), 'dew'),
            }
    latitude, longitude = payload.get('latitude'), payload.get('longitude')
    if isinstance(latitude, (int, float)) and isinstance(longitude, (int, float)) and by_start:
        ordered = sorted(by_start)          # gün doğumu / batımı saatleri (bkz. services/sun_edges)
        fixed = fix_edge_hours([by_start[stamp] for stamp in ordered], lambda row: parse_utc(row['hour_start']),
                               latitude, longitude, 'ghi')
        by_start = {row['hour_start']: row for row in fixed}
    rows = []
    for stamp in hours:
        row = by_start.get(stamp)
        if row and check_row(row, PROVIDER):
            rows.append(row)
    return rows
