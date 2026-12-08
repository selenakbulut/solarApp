"""Locationforecast instant cloud cover -> hourly Haurwitz/Kasten–Czeplak GHI."""
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_DOWN
import math
from zoneinfo import ZoneInfo

from .solar import solar_elevation
from .panel_irradiance import estimate_panel_irradiance

URL = 'https://api.met.no/weatherapi/locationforecast/2.0/complete'
MODEL = 'haurwitz-kasten-czeplak-erbs-hay-davies-v1'
HOUR = timedelta(hours=1)


def request_params(site):
    # MET's request precision policy applies only to the external URL.
    def coordinate(value):
        return str(Decimal(str(value)).quantize(Decimal('0.0001'), rounding=ROUND_DOWN))
    params = {'lat': coordinate(site['latitude']), 'lon': coordinate(site['longitude'])}
    if site.get('elevation') is not None:
        params['altitude'] = round(site['elevation'])
    return params


def precipitation_details(period):
    symbol = period.get('summary', {}).get('symbol_code')
    phase = None
    if symbol:
        for token, label in (('sleet', 'Karla karışık yağmur'), ('snow', 'Kar'), ('rain', 'Yağmur')):
            if token in symbol:
                phase = label
                break
    return {'weather_symbol': symbol, 'precipitation_type': phase,
            'precipitation_mm': period['details'].get('precipitation_amount')}


def hourly_weather(payload, site):
    properties = payload['properties']
    if properties['meta']['units']['wind_speed'] != 'm/s':
        raise ValueError('Beklenmeyen MET Norway rüzgâr birimi.')
    zone = ZoneInfo(site['timezone'])
    times = properties['timeseries']
    rows = []
    for first, second in zip(times, times[1:]):
        start = datetime.fromisoformat(first['time'].replace('Z', '+00:00'))
        end = datetime.fromisoformat(second['time'].replace('Z', '+00:00'))
        if end - start != HOUR or 'next_1_hours' not in first['data']:
            continue
        a = first['data']['instant']['details']
        b = second['data']['instant']['details']
        cloud0, cloud1 = a['cloud_area_fraction'], b['cloud_area_fraction']
        if not (0 <= cloud0 <= 100 and 0 <= cloud1 <= 100):
            raise ValueError('Geçersiz MET Norway bulutluluğu.')
        ghi = 0.0
        for minute in range(60):
            fraction = (minute + 0.5) / 60
            height = solar_elevation(start + fraction * HOUR, site['latitude'], site['longitude'])
            mu = math.sin(math.radians(height))
            if mu > 0:
                cloud = (cloud0 + fraction * (cloud1 - cloud0)) / 100
                ghi += 1098 * mu * math.exp(-0.059 / mu) * (1 - 0.75 * cloud ** 3.4) / 60
        def average(field):
            if a.get(field) is None or b.get(field) is None:
                return None
            return (a[field] + b[field]) / 2
        rows.append({
            'weather_time': end.astimezone(zone).replace(tzinfo=None).isoformat(timespec='minutes'),
            'temperature': (a['air_temperature'] + b['air_temperature']) / 2,
            'cloud_cover': (cloud0 + cloud1) / 2, 'shortwave_radiation': ghi,
            'cloud_low': average('cloud_area_fraction_low'),
            'cloud_medium': average('cloud_area_fraction_medium'),
            'cloud_high': average('cloud_area_fraction_high'),
            'wind_speed': (a['wind_speed'] + b['wind_speed']) / 2 * 3.6,
            **precipitation_details(first['data']['next_1_hours']),
            'dew_point_2m': average('dew_point_temperature'),
            'updated_at': properties['meta']['updated_at'],
        })
    return estimate_panel_irradiance(rows, site)
