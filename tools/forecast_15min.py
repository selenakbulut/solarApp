"""Çeyrek saatlik (15 dk) üretim tahmini: 15 dakikada bir Open-Meteo minutely_15 verisiyle.

Her kontrolde seçilen günlerin henüz başlamamış her çeyrek saati için (12:00, 12:15, 12:30,
12:45 ...) üretim tahmini hesaplanır; bir saatin 4 çeyreğinin toplamı o saatin üretimidir.
Open-Meteo verisi son kayıttan farklıysa bütün çeyrekler CSV'ye yazılır, değilse yazılmaz.

Kaynak yalnızca Open-Meteo'dur: Visual Crossing'in 15 dakikalık verisi ücretsiz planda yok,
MET Norway ise en fazla saatlik veri verir. Romanya, Open-Meteo'nun gerçek 15 dakikalık
modellerinin (ICON-D2) alanı dışında olduğundan buradaki 15 dakikalık ışınım ICON-EU'nun
saatlik verisinden Open-Meteo tarafından ara değerlenir.

Hesap uygulamadakiyle aynıdır: fiziksel model (calculate_production) 15 dakikalık ışınım ve
sıcaklıkla çalışır, enerji = güç × 0,25 saat. "Model" sütunu, çeyreğin ait olduğu saate
uygulamanın v2.0 saat kurallarının (gün batımı, soğuk sabah, artan bulut) çarpanını uygular.

Backend gerekmez; anahtar .env dosyasındaki OPEN_METEO_API_KEY satırından okunur ve
hiçbir dosyaya yazılmaz. Proje kökünde, ayrı bir terminalde:
    .venv\\Scripts\\python.exe -m tools.forecast_15min --sites 18 19 20 --start yarin --end 2026-12-14 --until "2026-12-14 09:00"

Çıktılar (logs klasörü, ';' ayraçlı, Türkçe Excel'de açılır; açmak için kopyasını kullanın):
    ceyrek_tahmin_<günler>.csv   kaydedilen çekimlerin bütün çeyrek tahminleri
    ceyrek_kontrol_<günler>.csv  her kontrolün sonucu (kaydedildi / değişmedi / hata)
"""
import argparse
import csv
from datetime import datetime, timedelta, timezone
from functools import partial
import os
from pathlib import Path
import time
from zoneinfo import ZoneInfo

import requests

from backend.model import calculate_production
from backend.repositories.sites import SiteRepository
from backend.services.production_adjustments import hourly_energy_factor
from backend.services.timezones import site_timezone
from backend.services.weather import customer_url
from backend.services.weather_models import open_meteo_model_name
from backend.sources.open_meteo import configured_model
from tools.collect_forecasts import current_days, next_slot, now_local, stop_time, target_days

PROJECT_DIR = Path(__file__).resolve().parents[1]
URL = 'https://api.open-meteo.com/v1/forecast'
QUARTER = timedelta(minutes=15)
HOUR = timedelta(hours=1)
TEMPERATURE_COEFFICIENT = -0.004          # uygulamadaki varsayılan
FORECAST_COLUMNS = ['cekim_zamani', 'cekim_no', 'saha_id', 'saha', 'ceyrek_baslangic', 'ceyrek_bitis',
                    'saat', 'gti_wm2', 'sicaklik_c', 'fiziksel_kwh', 'saat_carpani', 'model_kwh', 'hava_modeli']
CHECK_COLUMNS = ['cekim_zamani', 'saha_id', 'sonuc', 'cekim_no', 'ceyrek_sayisi', 'ilk_ceyrek', 'son_ceyrek',
                 'uyari']


def api_key():
    key = os.getenv('OPEN_METEO_API_KEY', '').strip()
    env = PROJECT_DIR / '.env'
    if not key and env.exists():
        for line in env.read_text(encoding='utf-8').splitlines():
            if line.strip().startswith('OPEN_METEO_API_KEY='):
                key = line.split('=', 1)[1].strip().strip('"').strip("'")
    return key


def number(value, digits=3):
    return '' if value is None else f'{value:.{digits}f}'.replace('.', ',')


class CsvLog:
    """CSV'ye ekler; dosya Excel'de açık (kilitli) ise satırları bekletir, script durmaz."""

    def __init__(self, path, columns):
        self.path, self.columns, self.pending = path, columns, []

    def write(self, rows):
        self.pending.extend(rows)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            new_file = not self.path.exists()
            with self.path.open('a', newline='', encoding='utf-8-sig') as handle:
                writer = csv.DictWriter(handle, fieldnames=self.columns, delimiter=';')
                if new_file:
                    writer.writeheader()
                writer.writerows(self.pending)
            self.pending.clear()
        except OSError as error:
            print(f'  ! {self.path.name} yazılamadı ({error.__class__.__name__}); Excel\'de açık olabilir. '
                  f'{len(self.pending)} satır bekletiliyor.', flush=True)


def load_site(db_path, site_id):
    repo = SiteRepository(db_path)
    site = repo.get(site_id)
    site['timezone'] = site_timezone(site)
    losses = repo.losses(site_id) or {}
    dc_power = site['panel_count'] * site['panel_power_wp'] / 1000
    energy = partial(calculate_production, dc_power_kwp=dc_power, inverter_power_kw=site['ac_power_kw'],
                     panel_age_years=site['site_age_years'], temperature_coefficient=TEMPERATURE_COEFFICIENT,
                     **losses)
    return site, energy


def fetch(site, window, key, timeout=60):
    """Open-Meteo minutely_15 + saatlik (saat kuralları için) veri. Etiketler UTC."""
    first, last = window
    params = {
        'latitude': site['latitude'], 'longitude': site['longitude'],
        'tilt': site['tilt'], 'azimuth': site['azimuth'],
        'minutely_15': 'global_tilted_irradiance,shortwave_radiation,temperature_2m',
        'hourly': 'global_tilted_irradiance,temperature_2m,cloud_cover',
        'timezone': 'GMT', 'start_date': (first - timedelta(days=1)).isoformat(),
        'end_date': (last + timedelta(days=1)).isoformat(),
    }
    model = configured_model()
    if model:
        params['models'] = model
    url = customer_url(URL) if key else URL
    response = requests.get(url, params={**params, 'apikey': key} if key else params, timeout=timeout)
    if not response.ok:
        try:
            reason = response.json().get('reason', '')
        except ValueError:
            reason = response.text[:200]
        raise RuntimeError(f'Open-Meteo HTTP {response.status_code}: {reason}'.replace(key or '\0', '***'))
    payload = response.json()
    if not isinstance(payload.get('minutely_15'), dict) or not payload['minutely_15'].get('time'):
        raise RuntimeError('Open-Meteo yanıtında minutely_15 verisi yok.')
    return payload


def utc(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def quarters(site, payload, window, energy, not_before):
    """Seçilen yerel günlerde, not_before'dan sonra başlayan çeyreklerin tahmini."""
    zone = ZoneInfo(site['timezone'])
    hourly = payload.get('hourly') or {}
    weather_by_end = {}
    for i, text in enumerate(hourly.get('time', [])):
        end = utc(text).astimezone(zone).replace(tzinfo=None)      # ışınım etiketi = saat SONU
        weather_by_end[end] = {'weather_time': end.strftime('%Y-%m-%dT%H:%M'),
                               'tilted_radiation': hourly['global_tilted_irradiance'][i],
                               'temperature': hourly['temperature_2m'][i],
                               'cloud_cover': hourly['cloud_cover'][i]}
    data = payload['minutely_15']
    times = [utc(text) for text in data['time']]
    temperature = dict(zip(times, data['temperature_2m']))
    rows = []
    for i, end_utc in enumerate(times):
        start_utc = end_utc - QUARTER                                  # ışınım: önceki 15 dk ortalaması
        start = start_utc.astimezone(zone).replace(tzinfo=None)
        if start_utc < not_before or not window[0] <= start.date() <= window[1]:
            continue
        gti = data['global_tilted_irradiance'][i]
        ends = [value for value in (temperature.get(start_utc), temperature.get(end_utc)) if value is not None]
        if gti is None or not ends:
            continue
        air = sum(ends) / len(ends)                                    # anlık sıcaklık: iki ucun ortalaması
        power_kw, _ = energy(gti, air)
        physical = power_kw * 0.25
        hour_end = start.replace(minute=0) + HOUR
        factor = 1.0
        if physical > 0 and hour_end in weather_by_end and weather_by_end[hour_end]['tilted_radiation'] is not None:
            factor = hourly_energy_factor(site, hour_end, weather_by_end)
        rows.append({'start': start, 'gti': gti, 'temperature': air, 'physical': physical,
                     'factor': factor, 'model': physical * factor})
    return rows


def changed(previous, rows):
    if previous is None:
        return True
    for row in rows:
        old = previous.get(row['start'])
        if old is None or round(old['gti'], 1) != round(row['gti'], 1) \
                or round(old['temperature'], 1) != round(row['temperature'], 1):
            return True
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--sites', type=int, nargs='+', required=True)
    parser.add_argument('--start', default='bugun', help='bugun, yarin, +2 ya da 2026-12-12')
    parser.add_argument('--end', default=None)
    parser.add_argument('--until', default='18:00', help='Durma saati (TSİ), ör. 18:00 ya da "2026-12-14 09:00"')
    parser.add_argument('--interval', type=int, default=15, choices=[5, 10, 15, 30, 60])
    parser.add_argument('--db', default=str(PROJECT_DIR / 'solar.db'))
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()

    started = now_local()
    days = target_days(args.start, args.end, started.date())
    stop_at = stop_time(args.until, days[1], started)
    key = api_key()
    sites = {site_id: load_site(args.db, site_id) for site_id in args.sites}
    span = days[0].isoformat() if days[0] == days[1] else f'{days[0]}_{days[1]}'
    forecast_log = CsvLog(PROJECT_DIR / 'logs' / f'ceyrek_tahmin_{span}.csv', FORECAST_COLUMNS)
    check_log = CsvLog(PROJECT_DIR / 'logs' / f'ceyrek_kontrol_{span}.csv', CHECK_COLUMNS)
    model_name = open_meteo_model_name()
    print(f'Başladı: {started:%d.%m %H:%M} TSİ | çeyrek tahmin günleri: {span.replace("_", " – ")} | '
          f'sahalar: {args.sites} | {"ücretli" if key else "ÜCRETSİZ"} Open-Meteo, {model_name} | '
          f'bitiş: {stop_at:%d.%m %H:%M}\n  {forecast_log.path}', flush=True)
    last_saved, counter = {}, 0
    try:
        while True:
            moment = now_local()
            window = current_days(days, moment.date())
            if window is None:
                print('Seçilen günler bitti.', flush=True)
                break
            for site_id, (site, energy) in sites.items():
                stamp = now_local().isoformat(timespec='seconds')
                check = {'cekim_zamani': stamp, 'saha_id': site_id, 'cekim_no': '', 'ceyrek_sayisi': '',
                         'ilk_ceyrek': '', 'son_ceyrek': '', 'uyari': ''}
                try:
                    payload = fetch(site, window, key)
                    rows = quarters(site, payload, window, energy, datetime.now(timezone.utc))
                    if not rows:
                        check.update(sonuc='hesaplanacak çeyrek yok')
                    elif changed(last_saved.get(site_id), rows):
                        counter += 1
                        forecast_log.write([{
                            'cekim_zamani': stamp, 'cekim_no': counter, 'saha_id': site_id, 'saha': site['name'],
                            'ceyrek_baslangic': row['start'].strftime('%Y-%m-%d %H:%M'),
                            'ceyrek_bitis': (row['start'] + QUARTER).strftime('%H:%M'),
                            'saat': row['start'].strftime('%H:00'), 'gti_wm2': number(row['gti'], 1),
                            'sicaklik_c': number(row['temperature'], 1), 'fiziksel_kwh': number(row['physical']),
                            'saat_carpani': number(row['factor'], 2), 'model_kwh': number(row['model']),
                            'hava_modeli': model_name,
                        } for row in rows])
                        last_saved[site_id] = {row['start']: row for row in rows}
                        check.update(sonuc='kaydedildi', cekim_no=counter)
                    else:
                        check.update(sonuc='değişmedi')
                    if rows:
                        check.update(ceyrek_sayisi=len(rows), ilk_ceyrek=rows[0]['start'].strftime('%Y-%m-%d %H:%M'),
                                     son_ceyrek=rows[-1]['start'].strftime('%Y-%m-%d %H:%M'))
                except Exception as error:  # noqa: BLE001 - tek hata hafta sonu toplamasını durdurmamalı
                    check.update(sonuc='hata', uyari=str(error).replace(key or '\0', '***')[:300])
                check_log.write([check])
                detail = f" #{check['cekim_no']}" if check['cekim_no'] else ''
                print(f"{stamp} | saha {site_id} | {check['sonuc']}{detail} | {check['ceyrek_sayisi']} çeyrek"
                      + (f" | {check['uyari']}" if check['uyari'] else ''), flush=True)
            if args.once:
                break
            wake = next_slot(now_local(), args.interval)
            if wake >= stop_at:
                print(f'Durma zamanı geldi ({stop_at:%d.%m %H:%M}).', flush=True)
                break
            time.sleep(max(1.0, (wake - now_local()).total_seconds()))
    except KeyboardInterrupt:
        print('\nDurduruldu (Ctrl+C).', flush=True)
    finally:
        for log in (forecast_log, check_log):
            if log.pending:
                log.write([])


if __name__ == '__main__':
    main()
