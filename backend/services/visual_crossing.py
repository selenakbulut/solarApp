"""Normalize Visual Crossing Timeline weather fields for provider comparisons."""
from datetime import datetime, timedelta, timezone
import math
import os
from zoneinfo import ZoneInfo

from ..errors import WeatherError
from .panel_irradiance import estimate_panel_irradiance as estimate_visual_crossing_tilted_radiation
from .sun_edges import fix_edge_hours


def _finite_number(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)


def _rain_only_amount(precipitation, precipitation_type):
    if not _finite_number(precipitation) or precipitation < 0:
        return None
    if precipitation == 0:
        return 0.0
    if isinstance(precipitation_type, list) and set(precipitation_type) == {'rain'}:
        return precipitation
    return None  # Total precipitation does not identify the rain share in a mixed hour.


def normalize_visual_crossing_hours(payload, expected_timezone):
    if payload['timezone'] != expected_timezone:
        raise ValueError('Visual Crossing saat dilimi saha saat dilimiyle eşleşmiyor.')

    hours = {}
    for day in payload['days']:
        for hour in day['hours']:
            # Timeline defines this as the preceding-hour average, consistent with the
            # Kentpark Open-Meteo alignment check for 2026-11-09.
            stamp = datetime.fromisoformat(f"{day['datetime']}T{hour['datetime']}")
            if stamp.minute or stamp.second or stamp.microsecond or stamp.tzinfo or stamp in hours:
                raise ValueError('Visual Crossing yanıtında geçersiz veya yinelenen saat.')
            depth_cm = hour.get('snowdepth')
            precipitation = hour.get('precip')
            precipitation_type = hour.get('preciptype')
            hours[stamp] = {
                'weather_time': stamp.isoformat(timespec='minutes'),
                'temperature': hour.get('temp'),
                'wind_speed': hour.get('windspeed'),
                'cloud_cover': hour.get('cloudcover'),
                'shortwave_radiation': hour.get('solarradiation'),
                'precipitation_mm': precipitation,
                'precipitation_probability': hour.get('precipprob'),
                'precipitation_type': precipitation_type,
                'rain': _rain_only_amount(precipitation, precipitation_type),
                'snowfall': hour.get('snow'),
                'snow_depth': None if depth_cm is None else depth_cm / 100,
                'dew_point_2m': hour.get('dew'),
            }
    return [hours[stamp] for stamp in sorted(hours)]


TIMELINE_URL = 'https://weather.visualcrossing.com/VisualCrossingWebServices/rest/services/timeline'
IRRADIANCE_MODEL = 'erbs-hay-davies-v1'
ELEMENTS = (
    'datetime', 'temp', 'windspeed', 'cloudcover', 'solarradiation',
    'precip', 'precipprob', 'preciptype', 'snow', 'snowdepth', 'dew',
)


def visual_crossing_request(site, expected):
    key = os.getenv('VISUAL_CROSSING_API_KEY', '').strip()
    if not key:
        raise WeatherError('VISUAL_CROSSING_API_KEY ortam değişkeni eksik.')

    first, last = min(expected)[:10], max(expected)[:10]
    url = f"{TIMELINE_URL}/{site['latitude']},{site['longitude']}/{first}/{last}"
    return url, {
        'key': key, 'unitGroup': 'metric', 'include': 'hours',
        'elements': ','.join(ELEMENTS), 'contentType': 'json',
    }


def validate_visual_crossing_hours(payload, site, expected):
    try:
        rows = normalize_visual_crossing_hours(payload, site['timezone'])
        zone = ZoneInfo(site['timezone'])
        rows = fix_edge_hours(  # gün doğumu / batımı saatleri (bkz. sun_edges)
            rows, lambda row: datetime.fromisoformat(row['weather_time']).replace(tzinfo=zone).astimezone(timezone.utc)
            - timedelta(hours=1), site['latitude'], site['longitude'], 'shortwave_radiation')
        by_time = {row['weather_time']: row for row in rows}
        selected = [by_time[stamp] for stamp in expected]
    except (ValueError, KeyError, TypeError):
        raise WeatherError('Visual Crossing yanıt biçimini, saat dilimini ve saat kapsamını doğrula.') from None
    for row in selected:
        ghi = row['shortwave_radiation']
        if not _finite_number(ghi) or ghi < 0:
            raise WeatherError(f"Visual Crossing yatay ışınımı eksik veya geçersiz: {row['weather_time']}.")
        if not _finite_number(row['temperature']):
            raise WeatherError(f"Visual Crossing sıcaklığı eksik veya geçersiz: {row['weather_time']}.")
        cloud_cover = row['cloud_cover']
        if not _finite_number(cloud_cover) or not 0 <= cloud_cover <= 100:
            raise WeatherError(f"Visual Crossing bulutluluğu eksik veya geçersiz: {row['weather_time']}.")
        for field in ('wind_speed', 'precipitation_mm', 'precipitation_probability',
                      'snowfall', 'snow_depth', 'rain', 'dew_point_2m'):
            value = row[field]
            if value is not None and not _finite_number(value):
                raise WeatherError(f"Visual Crossing {field} değeri geçersiz: {row['weather_time']}.")
    return selected
