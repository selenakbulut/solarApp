"""Manually check Kentpark's Visual Crossing irradiance without using the database."""
import argparse
from datetime import date, datetime, time, timedelta

import requests

from backend.errors import WeatherError
from backend.services.visual_crossing import (
    estimate_visual_crossing_tilted_radiation,
    validate_visual_crossing_hours,
    visual_crossing_request,
)


def fetch_hours(site, expected):
    """Fetch weather for the supplied local interval-end labels."""
    url, params = visual_crossing_request(site, expected)
    try:
        response = requests.get(url, params=params, timeout=20)
    except requests.RequestException:
        raise WeatherError('Visual Crossing bağlantısı kurulamadı.') from None
    if response.status_code != 200:
        raise WeatherError(f'Visual Crossing HTTP {response.status_code}.')
    try:
        payload = response.json()
    except ValueError:
        raise WeatherError('Visual Crossing yanıtı geçerli JSON değil.') from None
    return validate_visual_crossing_hours(payload, site, expected)


def main():
    parser = argparse.ArgumentParser(description='Kentpark için saatlik Visual Crossing bağlantı testi')
    parser.add_argument('day', type=date.fromisoformat)
    parser.add_argument('--hourly', action='store_true', help='24 saatin ayrı ayrı ışınım değerlerini göster')
    args = parser.parse_args()
    midnight = datetime.combine(args.day, time.min)
    labels = [(midnight + timedelta(hours=h)).isoformat(timespec='minutes') for h in range(1, 25)]
    site = {'latitude': 40.862088, 'longitude': 33.094728, 'timezone': 'Europe/Istanbul',
            'tilt': 25, 'azimuth': 0}
    try:
        hours = estimate_visual_crossing_tilted_radiation(fetch_hours(site, labels), site)
    except WeatherError as exc:
        parser.exit(1, f'{exc}\n')
    print(f"{len(hours)} saat | API bitiş etiketleri: {hours[0]['weather_time']} – {hours[-1]['weather_time']}")
    print(f"En yüksek yatay ışınım: {max(row['shortwave_radiation'] for row in hours)} W/m²")
    print(f"En yüksek hesaplanan eğimli ışınım: {max(row['tilted_radiation'] for row in hours):.2f} W/m²")
    if args.hourly:
        print('Uygulama başlangıcı | API bitişi | Yatay (W/m²) | Eğimli (W/m²)')
        for row in hours:
            end = datetime.fromisoformat(row['weather_time'])
            start = (end - timedelta(hours=1)).isoformat(timespec='minutes')
            print(f"{start} | {row['weather_time']} | "
                  f"{row['shortwave_radiation']:.2f} | {row['tilted_radiation']:.2f}")


if __name__ == '__main__':
    main()
