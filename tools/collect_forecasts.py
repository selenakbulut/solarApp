"""İleri tahmini 15 dakikada bir (:00, :15, :30, :45) üç kaynaktan kontrol eder.

Tarihler seçilebilir: bugün, yarın ya da en fazla 7 günlük bir aralık (yalnızca ileri tarih).

Her kontrolde Open-Meteo, Visual Crossing ve MET Norway verisi çekilir. Üç kaynaktan
en az birinin verisi son tahminden farklıysa yeni tahmin kaydedilir. Kaydedilen her
tahmin üç kaynağın da en son verisini içerir ve uygulamadaki Üretim tahmini ile
Kaynak karşılaştırması ekranlarında görünür. Hiçbiri değişmediyse kayıt oluşturulmaz;
ekranlardaki son tahmin hâlâ en güncel veridir. Her kontrolün sonucu bir CSV dosyasına
yazılır.

Backend açıkken ayrı bir terminalde çalıştırın (bilgisayar uyku moduna geçmemeli):
    .venv\\Scripts\\python.exe -m tools.collect_forecasts --sites 18 19 20                      (bugün)
    .venv\\Scripts\\python.exe -m tools.collect_forecasts --sites 18 19 20 --start yarin        (yarın)
    .venv\\Scripts\\python.exe -m tools.collect_forecasts --sites 18 19 20 --start 2026-12-12 --end 2026-12-13

Bugün ve yarın için iki ayrı terminalde aynı anda çalıştırılabilir; her tahmin yalnızca
aynı saatleri kapsayan önceki tahminle karşılaştırılır.

Çalışırken CSV dosyasını Excel'de açmak yerine bir kopyasını açın; Excel dosyayı
kilitler. Kilitliyse script durmaz, satırları bekletip dosya kapanınca yazar.

Belirli saatlerde birer kez çekmek için (ör. bugün 18:00 ve yarın 08:00, 15 Aralık tahmini):
    .venv\\Scripts\\python.exe -m tools.collect_forecasts --sites 18 19 20 --start 2026-12-15 --at 18:00 "2026-12-15 08:00"

Seçenekler:
    --at              yalnızca bu saatlerde (TSİ) birer kontrol: 18:00 (bugün) ya da "2026-12-15 08:00"
    --her-seferinde-kaydet  hava verisi değişmese de her kontrolde yeni tahmin kaydı aç
    --start bugun     ilk tahmin günü: bugun, yarin, +2 (2 gün sonra) ya da 2026-12-12
    --end             son tahmin günü (verilmezse --start ile aynı gün)
    --interval 15     kontrol aralığı (dakika)
    --until 18:00     durma saati (TSİ). Yalnızca saat verilirse son tahmin gününün o saati;
                      ör. "--until 2026-12-12 09:00" ile tarih de verilebilir
    --once            tek kontrol yapıp çıkar (deneme için)
    --dry-run         istek göndermeden ne yapılacağını yazar
"""
import argparse
import csv
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ISTANBUL = ZoneInfo('Europe/Istanbul')
PROJECT_DIR = Path(__file__).resolve().parents[1]
CSV_COLUMNS = ['kontrol_zamani', 'saha_id', 'tahmin_gunleri', 'sonuc', 'kayit_id', 'onceki_kayit_id',
               'met_guncelleme', 'uyarilar']
MAX_DAYS = 7          # backend ileri tahminde en fazla 7 günlük aralık kabul eder
WORDS = {'bugun': 0, 'bugün': 0, 'yarin': 1, 'yarın': 1}


def now_local():
    return datetime.now(ISTANBUL)


def parse_day(text, today):
    """'bugun', 'yarin', '+2' ya da '2026-12-12' -> date."""
    value = text.strip().casefold()
    if value in WORDS:
        return today + timedelta(days=WORDS[value])
    if value.startswith('+') and value[1:].isdigit():
        return today + timedelta(days=int(value[1:]))
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise SystemExit(f'Tarih anlaşılamadı: {text!r}. bugun, yarin, +2 ya da 2026-12-12 yazın.') from None


def target_days(start_text, end_text, today):
    start = parse_day(start_text, today)
    end = parse_day(end_text, today) if end_text else start
    if start < today:
        raise SystemExit(f'Başlangıç ({start}) geçmişte; bu script yalnızca ileri tahmin içindir.')
    if end < start:
        raise SystemExit(f'Bitiş ({end}) başlangıçtan ({start}) önce olamaz.')
    if (end - start).days >= MAX_DAYS:
        raise SystemExit(f'Aralık en fazla {MAX_DAYS} gün olabilir ({start} – {end}).')
    return start, end


def stop_time(text, last_day, now):
    """'18:00' -> son tahmin gününün 18:00'i; '2026-12-12 09:00' -> o an (TSİ)."""
    try:
        if ' ' in text.strip():
            moment = datetime.fromisoformat(text.strip())
        else:
            hour, minute = (int(part) for part in text.split(':'))
            moment = datetime.combine(last_day, datetime.min.time()).replace(hour=hour, minute=minute)
    except ValueError:
        raise SystemExit(f'Durma saati anlaşılamadı: {text!r}. ör. 18:00 ya da "2026-12-12 09:00"') from None
    moment = moment.replace(tzinfo=ISTANBUL)
    if moment <= now:
        raise SystemExit(f'Durma zamanı ({moment:%d.%m %H:%M}) geçmişte; --until ile ileri bir saat verin.')
    return moment


def parse_moments(texts, now):
    """'18:00' -> bugün 18:00, '2026-12-15 08:00' -> o an (TSİ). Sıralı liste; geçmiş an hata verir."""
    moments = []
    for text in texts:
        value = text.strip()
        try:
            if ' ' in value or 'T' in value:
                moment = datetime.fromisoformat(value)
            else:
                hour, minute = (int(part) for part in value.split(':'))
                moment = datetime.combine(now.date(), datetime.min.time()).replace(hour=hour, minute=minute)
        except ValueError:
            raise SystemExit(f'Saat anlaşılamadı: {text!r}. ör. 18:00 ya da "2026-12-15 08:00"') from None
        moment = moment.replace(tzinfo=ISTANBUL)
        if moment < now - timedelta(minutes=1):
            raise SystemExit(f'{moment:%d.%m %H:%M} geçmişte kaldı; ileri bir saat verin.')
        moments.append(moment)
    return sorted(moments)


def sleep_until(moment):
    """Uzun beklemeleri dakikalık parçalarla yapar (bilgisayar saati kayarsa sapma birikmez)."""
    while True:
        remaining = (moment - now_local()).total_seconds()
        if remaining <= 0:
            return
        time.sleep(min(remaining, 60.0))


def post(base_url, path, body, timeout=180):
    request = Request(f'{base_url.rstrip("/")}{path}', data=json.dumps(body).encode('utf-8'),
                      headers={'Content-Type': 'application/json'}, method='POST')
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)


def next_slot(moment, interval):
    """Bir sonraki tam dilim: interval=15 için :00, :15, :30, :45."""
    base = moment.replace(second=0, microsecond=0)
    minutes = (base.minute // interval + 1) * interval
    return base.replace(minute=0) + timedelta(minutes=minutes)


def get(base_url, path, timeout=60):
    with urlopen(f'{base_url.rstrip("/")}{path}', timeout=timeout) as response:
        return json.load(response)


def met_update(base_url, run_id):
    """Tahminde kullanılan MET Norway güncellemesi (meta.updated_at)."""
    try:
        weather = get(base_url, f'/forecasts/{run_id}/weather-sources')
        hours = (weather.get('providers') or {}).get('met_norway', {}).get('hourly') or []
        return next((row.get('updated_at') for row in hours if row.get('updated_at')), '')
    except (HTTPError, URLError, OSError, ValueError):
        return ''


PENDING_ROWS = []


def write_row(path, row):
    """Satırı CSV'ye ekler. Dosya kilitliyse (ör. Excel'de açık) satırları bekletir;
    dosya kapanınca bir sonraki kontrolde hepsini sırayla yazar. Script durmaz."""
    PENDING_ROWS.append(row)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        new_file = not path.exists()
        with path.open('a', newline='', encoding='utf-8-sig') as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS, delimiter=';')
            if new_file:
                writer.writeheader()
            writer.writerows(PENDING_ROWS)
        PENDING_ROWS.clear()
    except OSError as error:
        print(f'  ! CSV yazılamadı ({error.__class__.__name__}); dosya Excel\'de açık olabilir. '
              f'{len(PENDING_ROWS)} satır bekletiliyor, dosya kapanınca yazılacak.', flush=True)


def current_days(days, today):
    """Gece yarısı geçince biten günler aralıktan düşer (backend geçmiş günü ileri tahminde kabul etmez).
    Dönüş: (ilk, son) ya da aralık bittiyse None."""
    first = max(days[0], today)
    return (first, days[1]) if first <= days[1] else None


def check_site(args, site_id, days, log_path):
    """Tek saha için tek kontrol. Dönüş: False ise bu saha için hesaplanacak saat kalmadı."""
    stamp = now_local().isoformat(timespec='seconds')
    first, last = (day.isoformat() for day in days)
    body = {'site_id': site_id, 'source': 'forecast', 'start_date': first, 'end_date': last,
            'compare_weather_providers': True, 'include_met_norway': True, 'only_if_changed': not args.always}
    if args.dry_run:
        print(f'{stamp} | saha {site_id} | POST /forecasts {body}', flush=True)
        return True
    row = {'kontrol_zamani': stamp, 'saha_id': site_id, 'tahmin_gunleri': first if first == last else f'{first}/{last}',
           'kayit_id': '', 'onceki_kayit_id': '',
           'met_guncelleme': '', 'uyarilar': ''}
    keep_going = True
    try:
        result = post(args.api, '/forecasts', body)
        run_id = result['run']['id']
        row.update(met_guncelleme=met_update(args.api, run_id), uyarilar=result.get('warning') or '')
        if result.get('unchanged'):
            row.update(sonuc='değişmedi', onceki_kayit_id=run_id)
        else:
            row.update(sonuc='kaydedildi', kayit_id=run_id)
    except HTTPError as error:
        detail = error.read().decode('utf-8', errors='replace')
        try:
            detail = json.loads(detail).get('detail', detail)
        except ValueError:
            pass
        row.update(sonuc=f'hata HTTP {error.code}', uyarilar=str(detail))
        if error.code == 422 and ('aralık kalmadı' in str(detail) or 'saat kalmadı' in str(detail)):
            keep_going = False
    except (URLError, OSError, ValueError, KeyError) as error:
        row.update(sonuc='hata', uyarilar=f'Backend\'e ulaşılamadı: {error}')
    except Exception as error:  # noqa: BLE001 - tek bir hata tüm günlük toplamayı durdurmamalı
        row.update(sonuc='hata', uyarilar=f'Beklenmeyen hata: {error!r}')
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
    parser.add_argument('--start', default='bugun', help='İlk tahmin günü: bugun, yarin, +2, 2026-12-12')
    parser.add_argument('--end', default=None, help='Son tahmin günü (varsayılan: --start)')
    parser.add_argument('--interval', type=int, default=15, choices=[5, 10, 15, 20, 30, 60])
    parser.add_argument('--until', default='18:00', help='Durma saati (TSİ), ör. 18:00 ya da "2026-12-12 09:00"')
    parser.add_argument('--at', nargs='+', default=None,
                        help='Yalnızca bu saatlerde (TSİ) birer kontrol: 18:00 ya da "2026-12-15 08:00"')
    parser.add_argument('--her-seferinde-kaydet', dest='always', action='store_true',
                        help='Hava verisi değişmese de her kontrolde yeni tahmin kaydı aç')
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()

    start = now_local()
    days = target_days(args.start, args.end, start.date())
    span = days[0].isoformat() if days[0] == days[1] else f'{days[0]}_{days[1]}'
    log_path = PROJECT_DIR / 'logs' / f'tahmin_kontrol_{span}.csv'
    active = list(args.sites)
    if args.at:
        run_at_moments(args, parse_moments(args.at, start), days, span, log_path)
        return
    stop_at = stop_time(args.until, days[1], start)
    print(f'Başladı: {start:%d.%m %H:%M} TSİ | tahmin günleri: {span.replace("_", " – ")} | sahalar: {active} | '
          f'her {args.interval} dk | bitiş: {stop_at:%d.%m %H:%M} | kayıt dosyası: {log_path}', flush=True)

    try:
        while active:
            window = current_days(days, now_local().date())
            if window is None:
                print('Seçilen günler bitti.', flush=True)
                break
            active = [site for site in active if check_site(args, site, window, log_path)]
            if args.once:
                break
            wake = next_slot(now_local(), args.interval)
            if wake >= stop_at:
                print(f'Durma saati ({args.until}) geldi.', flush=True)
                break
            time.sleep(max(1.0, (wake - now_local()).total_seconds()))
        if not active:
            print('Seçilen günler için hesaplanacak saat kalmadı.', flush=True)
    except KeyboardInterrupt:
        print('\nDurduruldu (Ctrl+C).', flush=True)
    finally:
        if PENDING_ROWS:
            write_row(log_path, PENDING_ROWS.pop())
            if PENDING_ROWS:
                print(f'  ! {len(PENDING_ROWS)} satır CSV\'ye yazılamadı.', flush=True)


def run_at_moments(args, moments, days, span, log_path):
    """--at: verilen her an için bir kontrol, sonra çıkış."""
    print(f'Başladı: {now_local():%d.%m %H:%M} TSİ | tahmin günleri: {span.replace("_", " – ")} | sahalar: {args.sites} | '
          f'çekim saatleri: {", ".join(f"{m:%d.%m %H:%M}" for m in moments)} | kayıt dosyası: {log_path}', flush=True)
    try:
        for moment in moments:
            if moment > now_local():
                print(f'Bekleniyor: {moment:%d.%m %H:%M} TSİ (bilgisayar uyku moduna geçmemeli, backend açık kalmalı)',
                      flush=True)
                sleep_until(moment)
            window = current_days(days, now_local().date())
            if window is None:
                print('Seçilen günler bitti.', flush=True)
                break
            for site in args.sites:
                check_site(args, site, window, log_path)
        print('Bütün çekimler tamamlandı.', flush=True)
    except KeyboardInterrupt:
        print('\nDurduruldu (Ctrl+C).', flush=True)
    finally:
        if PENDING_ROWS:
            write_row(log_path, PENDING_ROWS.pop())
            if PENDING_ROWS:
                print(f'  ! {len(PENDING_ROWS)} satır CSV\'ye yazılamadı.', flush=True)


if __name__ == '__main__':
    main()
