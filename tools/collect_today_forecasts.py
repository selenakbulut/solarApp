"""Bugünün ileri tahminini 15 dakikada bir üç kaynaktan kontrol eder.

Her kontrolde Open-Meteo, Visual Crossing ve MET Norway verisi çekilir. Üç kaynaktan
en az birinin verisi bir önceki kayıttan farklıysa yeni karşılaştırma kaydedilir;
hiçbiri değişmediyse kayıt oluşturulmaz. Her kontrolün sonucu bir CSV dosyasına
yazılır; akşam gerçek üretim gelince "hangi saatte çekilen veri" sorusu bu
dosyadaki kayıt kimlikleriyle cevaplanır.

Backend açıkken ayrı bir terminalde çalıştırın (bilgisayar uyku moduna geçmemeli):
    .venv\\Scripts\\python.exe -m tools.collect_today_forecasts --sites 18 19 20

Seçenekler:
    --interval 15     kontrol aralığı (dakika)
    --until 18:00     bu saatte (TSİ) durur
    --once            tek kontrol yapıp çıkar (deneme için)
    --dry-run         istek göndermeden ne yapılacağını yazar
"""
import argparse
import csv
from datetime import datetime, timedelta
import json
from pathlib import Path
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ISTANBUL = ZoneInfo('Europe/Istanbul')
PROJECT_DIR = Path(__file__).resolve().parents[1]
PROVIDERS = ['open_meteo', 'visual_crossing', 'met_norway']
CSV_COLUMNS = ['kontrol_zamani', 'saha_id', 'sonuc', 'kayit_id', 'onceki_kayit_id',
               'met_guncelleme', 'uyarilar']


def now_local():
    return datetime.now(ISTANBUL)


def post(base_url, path, body, timeout=180):
    request = Request(f'{base_url.rstrip("/")}{path}', data=json.dumps(body).encode('utf-8'),
                      headers={'Content-Type': 'application/json'}, method='POST')
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)


def next_slot(moment, interval):
    """Bir sonraki çeyrek saat (interval=15 için :00, :15, :30, :45) + 1 dakika."""
    base = moment.replace(second=0, microsecond=0)
    minutes = (base.minute // interval + 1) * interval
    return base.replace(minute=0) + timedelta(minutes=minutes + 1)


def write_row(path, row):
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists()
    with path.open('a', newline='', encoding='utf-8-sig') as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS, delimiter=';')
        if new_file:
            writer.writeheader()
        writer.writerow(row)


def check_site(args, site_id, today, log_path):
    """Tek saha için tek kontrol. Dönüş: False ise bu saha için bugün hesaplanacak saat kalmadı."""
    stamp = now_local().isoformat(timespec='seconds')
    body = {'site_id': site_id, 'mode': 'live', 'providers': PROVIDERS,
            'start_date': today, 'end_date': today, 'only_if_changed': True}
    if args.dry_run:
        print(f'{stamp} | saha {site_id} | POST /source-comparisons {body}', flush=True)
        return True
    row = {'kontrol_zamani': stamp, 'saha_id': site_id, 'kayit_id': '', 'onceki_kayit_id': '',
           'met_guncelleme': '', 'uyarilar': ''}
    keep_going = True
    try:
        result = post(args.api, '/source-comparisons', body)
        met = (result.get('sources') or {}).get('met_norway') or {}
        row.update(met_guncelleme=met.get('issued_at') or '',
                   uyarilar=' | '.join(result.get('warnings') or []))
        if result.get('saved'):
            row.update(sonuc='kaydedildi', kayit_id=result['id'])
        else:
            row.update(sonuc='değişmedi', onceki_kayit_id=result.get('previous_id') or '')
    except HTTPError as error:
        detail = error.read().decode('utf-8', errors='replace')
        try:
            detail = json.loads(detail).get('detail', detail)
        except ValueError:
            pass
        row.update(sonuc=f'hata HTTP {error.code}', uyarilar=str(detail))
        if error.code == 422 and 'saat kalmadı' in str(detail):
            keep_going = False
    except (URLError, OSError, ValueError, KeyError) as error:
        row.update(sonuc='hata', uyarilar=f'Backend\'e ulaşılamadı: {error}')
    write_row(log_path, row)
    record = (f"#{row['kayit_id']}" if row['kayit_id']
              else f"(önceki #{row['onceki_kayit_id']})" if row['onceki_kayit_id'] else '')
    parts = [row['kontrol_zamani'], f'saha {site_id}', ' '.join(filter(None, [row['sonuc'], record]))]
    if row['uyarilar']:
        parts.append(row['uyarilar'])
    print(' | '.join(parts), flush=True)
    return keep_going


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--sites', type=int, nargs='+', required=True, help='Saha kimlikleri')
    parser.add_argument('--api', default='http://127.0.0.1:8000')
    parser.add_argument('--interval', type=int, default=15, choices=[5, 10, 15, 20, 30, 60])
    parser.add_argument('--until', default='18:00', help='Durma saati (TSİ), ör. 18:00')
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()

    start = now_local()
    today = start.date().isoformat()
    stop_hour, stop_minute = (int(part) for part in args.until.split(':'))
    stop_at = start.replace(hour=stop_hour, minute=stop_minute, second=0, microsecond=0)
    log_path = PROJECT_DIR / 'logs' / f'kaynak_kontrol_{today}.csv'
    active = list(args.sites)
    print(f'Başladı: {start:%H:%M} TSİ | sahalar: {active} | her {args.interval} dk | '
          f'bitiş: {stop_at:%H:%M} | kayıt dosyası: {log_path}', flush=True)

    try:
        while active:
            active = [site for site in active if check_site(args, site, today, log_path)]
            if args.once:
                break
            wake = next_slot(now_local(), args.interval)
            if wake >= stop_at:
                print(f'Durma saati ({args.until}) geldi.', flush=True)
                break
            time.sleep(max(1.0, (wake - now_local()).total_seconds()))
        if not active:
            print('Bugün için hesaplanacak saat kalmadı.', flush=True)
    except KeyboardInterrupt:
        print('\nDurduruldu (Ctrl+C).', flush=True)


if __name__ == '__main__':
    main()
