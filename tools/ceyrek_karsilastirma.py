"""15 dakikalık üretim tahmini: üç yöntemi aynı anda üretir ve CSV'ye yazar.

Yöntemler (her biri bütün çeyrekler için ayrı satır):
    OM_15dk    Open-Meteo minutely_15 panel ışınımı (mevcut yöntem; Romanya'da Open-Meteo bunu
               saatlik veriden kendisi ara değerler)
    OM_akilli  Open-Meteo SAATLİK tahmini → akıllı bölme (backend/services/quarter_hour.py)
    VC_akilli  Visual Crossing SAATLİK tahmini → akıllı bölme
Akıllı bölme: açık gök indeksi (ışınım/açık gök; güneş alçakken bulut örtüsünden), saat ortaları
arasında kademeli geçiş, çeyreğin kendi güneş konumu, saatlik enerjinin korunması.
Üretim uygulamadakiyle aynı: fiziksel model × saatin kural çarpanı (v2.1: gün batımı, soğuk sabah,
artan bulut, kar/buz). Enerji = güç × 0,25 saat.

Proje kökünde (backend gerekmez; anahtarlar .env'den okunur):
    # şimdi bir kez, yarın için
    .venv\\Scripts\\python.exe -m tools.ceyrek_karsilastirma --sites 18 19 20 --hedef yarin
    # bu akşam 18:00 ve yarın sabah 08:00, hedef gün yarın (pencere açık kalmalı)
    .venv\\Scripts\\python.exe -m tools.ceyrek_karsilastirma --sites 18 19 20 --hedef 2026-12-19 --at 18:00 "2026-12-19 08:00"

Çıktı: logs/ceyrek_karsilastirma_<hedef gün>.csv (';' ayraçlı, virgüllü ondalık). Aynı gün sabah
çekiminde yalnız henüz başlamamış çeyrekler yazılır. Değerlendirme: tools.ceyrek_degerlendirme
"""
import argparse
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys

import requests

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from backend.services.panel_irradiance import estimate_panel_irradiance  # noqa: E402
from backend.services.production_adjustments import hourly_energy_factor  # noqa: E402
from backend.services.quarter_hour import HOUR, QUARTER, downscale, local_naive  # noqa: E402
from backend.services.visual_crossing import validate_visual_crossing_hours, visual_crossing_request  # noqa: E402
from backend.services.weather import customer_url  # noqa: E402
from backend.services.weather_models import open_meteo_model_name  # noqa: E402
from backend.sources.open_meteo import configured_model  # noqa: E402
from tools.collect_forecasts import now_local, parse_day, parse_moments, sleep_until  # noqa: E402
from tools.forecast_15min import CsvLog, load_site, number  # noqa: E402

OPEN_METEO_URL = 'https://api.open-meteo.com/v1/forecast'
METHODS = {
    'OM_15dk': 'Open-Meteo 15 dk (mevcut)',
    'OM_akilli': 'Open-Meteo saatlik → akıllı bölme',
    'VC_akilli': 'Visual Crossing saatlik → akıllı bölme',
}
COLUMNS = ['cekim_zamani', 'hedef_gun', 'saha_id', 'saha', 'yontem', 'ceyrek_baslangic', 'saat', 'ghi_wm2',
           'panel_isinimi_wm2', 'sicaklik_c', 'bulut_yuzde', 'acik_gok_indeksi', 'fiziksel_kwh', 'saat_carpani',
           'model_kwh']


def load_env():
    """.env satırlarını (ortamda yoksa) ortam değişkenine alır; anahtarlar hiçbir yere yazılmaz."""
    env = PROJECT_DIR / '.env'
    if not env.exists():
        return
    for line in env.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            name, value = line.split('=', 1)
            os.environ.setdefault(name.strip(), value.strip().strip('"').strip("'"))


def hide(text, *secrets):
    for secret in secrets:
        if secret:
            text = text.replace(secret, '***')
    return text


# ---------------------------------------------------------------- Open-Meteo
def fetch_open_meteo(site, day, timeout=60):
    key = os.getenv('OPEN_METEO_API_KEY', '').strip()
    params = {
        'latitude': site['latitude'], 'longitude': site['longitude'],
        'tilt': site['tilt'], 'azimuth': site['azimuth'],
        'minutely_15': 'global_tilted_irradiance,shortwave_radiation,temperature_2m',
        'hourly': 'shortwave_radiation,global_tilted_irradiance,temperature_2m,cloud_cover,dew_point_2m,snowfall',
        'timezone': 'GMT', 'start_date': (day - timedelta(days=1)).isoformat(),
        'end_date': (day + timedelta(days=1)).isoformat(),
    }
    model = configured_model()
    if model:
        params['models'] = model
    url = customer_url(OPEN_METEO_URL) if key else OPEN_METEO_URL
    response = requests.get(url, params={**params, 'apikey': key} if key else params, timeout=timeout)
    if not response.ok:
        raise RuntimeError(hide(f'Open-Meteo HTTP {response.status_code}: {response.text[:200]}', key))
    return response.json()


def open_meteo_hourly(site, payload):
    hourly = payload.get('hourly') or {}
    rows = []
    for i, text in enumerate(hourly.get('time', [])):
        end = local_naive(text, site['timezone'])                       # ışınım etiketi = saat SONU
        rows.append({'end': end, 'weather_time': end.isoformat(timespec='minutes'),
                     'ghi': hourly['shortwave_radiation'][i], 'poa': hourly['global_tilted_irradiance'][i],
                     'tilted_radiation': hourly['global_tilted_irradiance'][i],
                     'temperature': hourly['temperature_2m'][i], 'cloud': hourly['cloud_cover'][i],
                     'cloud_cover': hourly['cloud_cover'][i], 'dew_point_2m': hourly['dew_point_2m'][i],
                     'snowfall': hourly['snowfall'][i]})
    return rows


def open_meteo_native(site, payload):
    """minutely_15: ışınım = önceki 15 dk ortalaması (etiket = çeyrek SONU), sıcaklık anlık."""
    data = payload.get('minutely_15') or {}
    times = data.get('time') or []
    temperature = {text: value for text, value in zip(times, data.get('temperature_2m') or [])}
    quarters = []
    for i, text in enumerate(times):
        end = local_naive(text, site['timezone'])
        start = end - QUARTER
        start_text = (datetime.fromisoformat(text) - QUARTER).isoformat(timespec='minutes')
        temps = [value for value in (temperature.get(start_text), temperature.get(text)) if value is not None]
        poa = data['global_tilted_irradiance'][i]
        if poa is None or not temps:
            continue
        quarters.append({'start': start, 'hour_end': start.replace(minute=0) + HOUR, 'poa': poa,
                         'ghi': data['shortwave_radiation'][i], 'temperature': sum(temps) / len(temps),
                         'clear_sky': None, 'k': None})
    return quarters


# ---------------------------------------------------------------- Visual Crossing
def fetch_visual_crossing(site, day, timeout=60):
    first = datetime.combine(day, datetime.min.time())
    expected = [(first + i * HOUR).isoformat(timespec='minutes') for i in range(26)]   # gün öncesi + sonrası
    url, params = visual_crossing_request(site, expected)
    response = requests.get(url, params=params, timeout=timeout)
    if not response.ok:
        raise RuntimeError(hide(f'Visual Crossing HTTP {response.status_code}: {response.text[:200]}',
                                params.get('key')))
    rows = validate_visual_crossing_hours(response.json(), site, expected)
    rows = estimate_panel_irradiance(rows, site)
    return [{**row, 'end': datetime.fromisoformat(row['weather_time']), 'ghi': row['shortwave_radiation'],
             'poa': row['tilted_radiation'], 'cloud': row['cloud_cover']} for row in rows]


# ---------------------------------------------------------------- ortak
def production(site, energy, quarters, hourly, day, not_before):
    """Çeyreklere fiziksel üretim ve saatin kural çarpanını uygular (yalnız hedef gün, not_before sonrası)."""
    weather_by_end = {row['end']: row for row in hourly}
    cloud = {row['end']: row.get('cloud') for row in hourly}
    factors, out = {}, []
    for q in quarters:
        if q['start'].date() != day or q['start'] < not_before:
            continue
        if q['poa'] is None or q['temperature'] is None:
            continue
        physical = energy(q['poa'], q['temperature'])[0] * 0.25
        end = q['hour_end']
        if physical > 0 and end in weather_by_end:
            if end not in factors:
                factors[end] = hourly_energy_factor(site, end, weather_by_end)
            factor = factors[end]
        else:
            factor = 1.0
        out.append({**q, 'cloud': cloud.get(end), 'physical': physical, 'factor': factor,
                    'model': physical * factor})
    return out


def collect_once(site, energy, day, not_before):
    """{'OM_15dk': [...], 'OM_akilli': [...], 'VC_akilli': [...]}, hatalar."""
    results, errors = {}, []
    try:
        payload = fetch_open_meteo(site, day)
        om_hourly = open_meteo_hourly(site, payload)
        results['OM_15dk'] = production(site, energy, open_meteo_native(site, payload), om_hourly, day, not_before)
        results['OM_akilli'] = production(site, energy, downscale(om_hourly, site), om_hourly, day, not_before)
    except Exception as error:  # noqa: BLE001 - bir kaynak hatası diğerini durdurmamalı
        errors.append(f'Open-Meteo: {error}'[:300])
    try:
        vc_hourly = fetch_visual_crossing(site, day)
        results['VC_akilli'] = production(site, energy, downscale(vc_hourly, site), vc_hourly, day, not_before)
    except Exception as error:  # noqa: BLE001
        errors.append(hide(f'Visual Crossing: {error}', os.getenv('VISUAL_CROSSING_API_KEY', ''))[:300])
    return results, errors


def csv_rows(stamp, day, site, results):
    rows = []
    for method, quarters in results.items():
        for q in quarters:
            rows.append({
                'cekim_zamani': stamp, 'hedef_gun': day.isoformat(), 'saha_id': site['id'], 'saha': site['name'],
                'yontem': method, 'ceyrek_baslangic': q['start'].strftime('%Y-%m-%d %H:%M'),
                'saat': q['start'].strftime('%H:00'), 'ghi_wm2': number(q.get('ghi'), 1),
                'panel_isinimi_wm2': number(q['poa'], 1), 'sicaklik_c': number(q['temperature'], 1),
                'bulut_yuzde': number(q.get('cloud'), 0), 'acik_gok_indeksi': number(q.get('k'), 2),
                'fiziksel_kwh': number(q['physical']), 'saat_carpani': number(q['factor'], 2),
                'model_kwh': number(q['model']),
            })
    return rows


def run(sites, day, log):
    stamp = now_local()
    for site_id, (site, energy) in sites.items():
        not_before = local_naive(datetime.now(timezone.utc), site['timezone'])
        results, errors = collect_once(site, energy, day, not_before)
        log.write(csv_rows(stamp.isoformat(timespec='seconds'), day, site, results))
        totals = ' | '.join(f'{m}: {sum(q["model"] for q in qs):,.0f} kWh ({len(qs)} çeyrek)'
                            for m, qs in results.items())
        print(f'{stamp:%d.%m %H:%M} | saha {site_id} | {totals or "veri yok"}'
              + (f' | HATA: {"; ".join(errors)}' if errors else ''), flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--sites', type=int, nargs='+', required=True)
    parser.add_argument('--hedef', default=None,
                        help='Tahmin günü (Romanya): bugun, yarin ya da 2026-12-19. Varsayılan: 12:00 sonrası yarın')
    parser.add_argument('--at', nargs='+', help='Çekim saatleri (TSİ): 18:00 ya da "2026-12-19 08:00"')
    parser.add_argument('--db', default=str(PROJECT_DIR / 'solar.db'))
    args = parser.parse_args(argv)

    load_env()
    now = now_local()
    day = parse_day(args.hedef or ('yarin' if now.hour >= 12 else 'bugun'), now.date())
    sites = {site_id: load_site(args.db, site_id) for site_id in args.sites}
    log = CsvLog(PROJECT_DIR / 'logs' / f'ceyrek_karsilastirma_{day}.csv', COLUMNS)
    print(f'Hedef gün: {day:%d.%m.%Y} | sahalar: {args.sites} | {open_meteo_model_name()} | '
          f'{"ücretli" if os.getenv("OPEN_METEO_API_KEY") else "ÜCRETSİZ"} Open-Meteo\n  {log.path}', flush=True)
    moments = parse_moments(args.at, now) if args.at else [None]
    try:
        for moment in moments:
            if moment is not None and moment > now_local():
                print(f'Bekleniyor: {moment:%d.%m %H:%M} TSİ (bilgisayar uyku moduna geçmemeli)', flush=True)
                sleep_until(moment)
            if now_local().date() > day:
                print('Hedef gün geçti.', flush=True)
                break
            run(sites, day, log)
    except KeyboardInterrupt:
        print('\nDurduruldu (Ctrl+C).', flush=True)
    finally:
        if log.pending:
            log.write([])


if __name__ == '__main__':
    main()
