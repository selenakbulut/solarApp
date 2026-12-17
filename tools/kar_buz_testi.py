"""Kar/buz kuralının geriye dönük testi: kayıtlı tahminleri eski (v2.0) ve yeni (v2.1) kurallarla
yeniden hesaplar ve gerçek üretimle karşılaştırır. Veritabanına hiçbir şey yazmaz.

Her tahminin kendi kayıtlı hava girdileri ve o anki saha ayarları kullanılır; yalnız saatlik çarpan
değişir. Böylece fark tamamen kar/buz kuralından gelir.

Proje kökünde:
    .venv\\Scripts\\python.exe -m tools.kar_buz_testi --baslangic 2026-12-12 --bitis 2026-12-16
    .venv\\Scripts\\python.exe -m tools.kar_buz_testi --baslangic 2026-12-12 --bitis 2026-12-16 --sahalar 18 --cekim-saatleri 18:00 08:00

Çıktı: logs/kar_buz_testi_<başlangıç>_<bitiş>.xlsx
"""
import argparse
from datetime import date, datetime, timedelta, timezone
from functools import partial
import json
from pathlib import Path
import sqlite3
import sys
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from backend.model import calculate_production  # noqa: E402
from backend.repositories.sites import LOSS_COLUMNS  # noqa: E402
from backend.services.kentpark_candidate import is_kentpark  # noqa: E402
from backend.services.production_adjustments import hourly_energy_factor  # noqa: E402
from backend.services.winter_adjustments import winter_factors  # noqa: E402

TSI = ZoneInfo('Europe/Istanbul')
HOUR = timedelta(hours=1)
PROVIDERS = (('open_meteo', 'Open-Meteo'), ('visual_crossing', 'Visual Crossing'), ('met_norway', 'MET Norway'))
INPUT_COLUMNS = ('temperature', 'wind_speed', 'cloud_cover', 'shortwave_radiation', 'tilted_radiation',
                 'precipitation_mm', 'snowfall', 'snow_depth', 'rain', 'dew_point_2m')
WINDOW = timedelta(hours=3)      # çekim saatinden en fazla bu kadar önce yapılmış tahmin kabul edilir
GRACE = timedelta(minutes=15)

FONT = Font(name='Arial', size=10)
WHITE = Font(name='Arial', size=10, bold=True, color='FFFFFF')
TITLE = Font(name='Arial', size=13, bold=True)
HEAD = PatternFill('solid', fgColor='1F4E78')
GREEN, RED, BLUE = (PatternFill('solid', fgColor=c) for c in ('C6EFCE', 'FFC7CE', 'BDD7EE'))
THIN = Side(style='thin', color='BFBFBF')
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def connect(path):
    if not path.exists():
        sys.exit(f'Veritabanı bulunamadı: {path}. Komut proje kökünde çalıştırılmalı.')
    db = sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True)
    db.row_factory = sqlite3.Row
    return db


def moment_for(day, text):
    """'18:00' → hedef günden önceki gün 18:00 TSİ; '08:00' → hedef gün 08:00 TSİ."""
    hour, minute = (int(x) for x in text.split(':'))
    base = day - timedelta(days=1) if hour >= 12 else day
    return datetime(base.year, base.month, base.day, hour, minute, tzinfo=TSI)


def label(text):
    return f'{text} önceki gün' if int(text.split(':')[0]) >= 12 else f'{text} aynı gün'


def runs_for(db, site_id):
    return [dict(row) for row in db.execute("""
        SELECT r.*, m.source AS run_source, m.timezone AS run_timezone,
               a.temperature_coefficient
        FROM forecast_runs r JOIN forecast_metadata m ON m.run_id=r.id
        LEFT JOIN forecast_assumptions a ON a.run_id=r.id
        WHERE r.site_id=? AND m.source='forecast' ORDER BY r.created_at""", (site_id,))]


def created(run):
    value = datetime.fromisoformat(run['created_at'].replace('Z', '+00:00'))
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def provider_data(db, run, provider):
    """(hava satırları {bitiş: satır}, kayıtlı tahmin {bitiş: kWh}) ya da None."""
    if provider == 'open_meteo':
        stored = {row['forecast_time']: row['predicted_energy_kwh'] for row in db.execute(
            'SELECT forecast_time, predicted_energy_kwh FROM forecast_results WHERE run_id=?', (run['id'],))}
    else:
        stored = {row['forecast_time']: row['predicted_energy_kwh'] for row in db.execute(
            'SELECT forecast_time, predicted_energy_kwh FROM forecast_provider_results '
            'WHERE run_id=? AND provider=?', (run['id'], provider))}
    if not stored:
        return None
    snapshot = db.execute('SELECT hourly_json FROM forecast_weather_snapshots WHERE run_id=? AND provider=?',
                          (run['id'], provider)).fetchone()
    if snapshot:
        rows = json.loads(snapshot['hourly_json'])
    elif provider == 'open_meteo':
        rows = [{**dict(row), 'weather_time': row['forecast_time']} for row in db.execute(
            f"SELECT forecast_time, {', '.join(INPUT_COLUMNS)} FROM forecast_hour_inputs WHERE run_id=?",
            (run['id'],))]
    else:
        return None
    weather = {datetime.fromisoformat(row['weather_time']): row for row in rows}
    return weather, stored


def energy_function(run):
    losses = {key: run.get(key) for key in LOSS_COLUMNS}
    losses = losses if all(value is not None for value in losses.values()) else {}
    return partial(calculate_production,
                   dc_power_kwp=run['panel_count'] * run['panel_power_wp'] / 1000,
                   inverter_power_kw=run['ac_power_kw'], panel_age_years=run['site_age_years'],
                   temperature_coefficient=run['temperature_coefficient'] or -0.004, **losses)


def evaluate(site, run, weather, stored, actuals, day):
    energy = energy_function(run)
    geo = {'latitude': site['latitude'], 'longitude': site['longitude'],
           'timezone': run['run_timezone'] or site.get('timezone') or 'Europe/Bucharest'}
    hours = []
    for stamp, saved in sorted(stored.items()):
        end = datetime.fromisoformat(stamp)
        start = end - HOUR
        if start.date() != day or stamp not in actuals or end not in weather:
            continue
        row = weather[end]
        if row.get('tilted_radiation') is None or row.get('temperature') is None:
            continue
        physical = energy(row['tilted_radiation'], row['temperature'])[0]
        old_factor = hourly_energy_factor(geo, end, weather, winter=False) if physical > 0 else 1.0
        new_factor = hourly_energy_factor(geo, end, weather, winter=True) if physical > 0 else 1.0
        snow, ice = winter_factors(end, weather)
        hours.append({'start': start, 'actual': actuals[stamp], 'stored': saved, 'physical': physical,
                      'old_factor': old_factor, 'new_factor': new_factor, 'snow': snow, 'ice': ice,
                      'old': physical * old_factor, 'new': physical * new_factor,
                      'temperature': row.get('temperature'), 'dew': row.get('dew_point_2m'),
                      'cloud': row.get('cloud_cover'), 'snowfall': row.get('snowfall'),
                      'poa': row.get('tilted_radiation')})
    return hours


def collect(db, site, days, moments):
    actuals = {row['production_time']: row['actual_energy_kwh'] for row in db.execute(
        'SELECT production_time, actual_energy_kwh FROM actual_production WHERE site_id=?', (site['id'],))}
    runs = runs_for(db, site['id'])
    results = []
    for day in days:
        for moment_text in moments:
            moment = moment_for(day, moment_text)
            candidates = [run for run in runs if moment - WINDOW <= created(run) <= moment + GRACE]
            for provider, provider_label in PROVIDERS:
                for run in reversed(candidates):
                    data = provider_data(db, run, provider)
                    if data is None:
                        continue
                    hours = evaluate(site, run, *data, actuals, day)
                    if hours:
                        results.append({'site': site, 'day': day, 'moment': label(moment_text),
                                        'provider': provider_label, 'run': run, 'hours': hours})
                        break
    return results


def put(ws, row, col, value, font=FONT, fill=None, fmt=None, wrap=False):
    cell = ws.cell(row=row, column=col, value=value)
    cell.font, cell.border = font, BOX
    cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=wrap)
    if fill:
        cell.fill = fill
    if fmt:
        cell.number_format = fmt
    return cell


def header(ws, row, columns):
    for col, (name, width) in enumerate(columns, 1):
        put(ws, row, col, name, WHITE, HEAD, wrap=True)
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.row_dimensions[row].height = 45


def ratio_colors(ws, rng):
    first = rng.split(':')[0]
    ws.conditional_formatting.add(rng, FormulaRule(
        formula=[f'AND(ISNUMBER({first}),ROUND({first},3)>=0.9,ROUND({first},3)<=1.1)'], fill=GREEN))
    ws.conditional_formatting.add(rng, FormulaRule(formula=[f'AND(ISNUMBER({first}),ROUND({first},3)<0.9)'],
                                                   fill=RED))
    ws.conditional_formatting.add(rng, FormulaRule(formula=[f'AND(ISNUMBER({first}),ROUND({first},3)>1.1)'],
                                                   fill=BLUE))


SUMMARY = [('Saha', 22), ('Hedef gün\n(Romanya)', 11), ('Çekim (TSİ)', 15), ('Kaynak', 15), ('Tahmin no', 9),
           ('Oluşturulma\n(TSİ)', 15), ('Saat\nsayısı', 7), ('Gerçek\nkWh', 10), ('Eski tahmin\nkWh (v2.0)', 11),
           ('Yeni tahmin\nkWh (v2.1)', 11), ('ESKİ\ngerçek/tahmin', 11), ('YENİ\ngerçek/tahmin', 11),
           ('Eski saatlik\nsapma', 10), ('Yeni saatlik\nsapma', 10), ('Saatlik sapma\niyileşmesi (puan)', 12),
           ('Kayıtlı tahmin\nkWh', 11), ('Kayıtlı ile eski\nhesap farkı', 11)]

HOURLY = [('Saha', 22), ('Hedef gün', 11), ('Çekim (TSİ)', 15), ('Kaynak', 15), ('Saat\n(başlangıç)', 9),
          ('Gerçek\nkWh', 10), ('Fiziksel\nkWh', 10), ('Eski\nçarpan', 8), ('Kar\nçarpanı', 8), ('Buz\nçarpanı', 8),
          ('Yeni\nçarpan', 8), ('Eski tahmin\nkWh', 10), ('Yeni tahmin\nkWh', 10), ('Eski\ngerçek/tahmin', 10),
          ('Yeni\ngerçek/tahmin', 10), ('Sıcaklık\n°C', 8), ('Çiy\n°C', 7), ('Bulut\n%', 7), ('Kar\ncm', 7),
          ('Panel ışınımı\nW/m²', 10)]


def write(results, out, days):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Özet'
    ws['A1'] = f'Kar/buz kuralı geriye dönük testi — {days[0]:%d.%m.%Y}–{days[-1]:%d.%m.%Y}'
    ws['A1'].font = TITLE
    ws['A2'] = ('Aynı kayıtlı hava girdisiyle eski (v2.0) ve yeni (v2.1 kar/buz) kurallar. Başarı = gerçek/tahmin '
                '(yeşil %90–110). Saatlik sapma = Σ|gerçek−tahmin| / Σgerçek (küçük daha iyi).')
    ws['A2'].font = Font(name='Arial', size=9, italic=True)
    header(ws, 4, SUMMARY)
    hs = wb.create_sheet('Saatlik')
    header(hs, 1, HOURLY)
    r, h = 5, 2
    for item in results:
        hours = item['hours']
        first_h = h
        for hour in hours:
            values = [item['site']['name'], item['day'], item['moment'], item['provider'],
                      hour['start'].strftime('%H:00'), hour['actual'], hour['physical'], hour['old_factor'],
                      hour['snow'], hour['ice'], hour['new_factor'], f'=G{h}*H{h}', f'=G{h}*K{h}',
                      f'=IF(L{h}>0,F{h}/L{h},"")', f'=IF(M{h}>0,F{h}/M{h},"")', hour['temperature'], hour['dew'],
                      hour['cloud'], hour['snowfall'], hour['poa']]
            formats = [None, 'DD.MM.YYYY', None, None, None, '#,##0.0', '#,##0.0', '0.00', '0.00', '0.00', '0.00',
                       '#,##0.0', '#,##0.0', '0.0%', '0.0%', '0.0', '0.0', '0', '0.0#', '0']
            for col, (value, fmt) in enumerate(zip(values, formats), 1):
                put(hs, h, col, value, fmt=fmt)
            h += 1
        last_h = h - 1
        span = lambda c: f'Saatlik!{c}{first_h}:{c}{last_h}'  # noqa: E731
        created_tsi = created(item['run']).astimezone(TSI).replace(tzinfo=None)
        values = [item['site']['name'], item['day'], item['moment'], item['provider'], item['run']['id'],
                  created_tsi, len(hours), f'=SUM({span("F")})', f'=SUM({span("L")})', f'=SUM({span("M")})',
                  f'=IF(I{r}>0,H{r}/I{r},"")', f'=IF(J{r}>0,H{r}/J{r},"")',
                  f'=IF(H{r}>0,SUMPRODUCT(ABS({span("F")}-{span("L")}))/H{r},"")',
                  f'=IF(H{r}>0,SUMPRODUCT(ABS({span("F")}-{span("M")}))/H{r},"")',
                  f'=IF(AND(ISNUMBER(M{r}),ISNUMBER(N{r})),(M{r}-N{r})*100,"")',
                  sum(hour['stored'] for hour in hours), f'=IF(P{r}>0,I{r}/P{r}-1,"")']
        formats = [None, 'DD.MM.YYYY', None, None, '0', 'DD.MM HH:MM', '0', '#,##0', '#,##0', '#,##0', '0.0%',
                   '0.0%', '0.0%', '0.0%', '+0.0;-0.0;0.0', '#,##0', '+0.0%;-0.0%;0.0%']
        for col, (value, fmt) in enumerate(zip(values, formats), 1):
            put(ws, r, col, value, fmt=fmt)
        r += 1
    last = r - 1
    if last >= 5:
        ratio_colors(ws, f'K5:L{last}')
        ws.conditional_formatting.add(f'O5:O{last}', FormulaRule(formula=['AND(ISNUMBER(O5),O5>0.5)'], fill=GREEN))
        ws.conditional_formatting.add(f'O5:O{last}', FormulaRule(formula=['AND(ISNUMBER(O5),O5<-0.5)'], fill=RED))
        ws.auto_filter.ref = f'A4:Q{last}'
    if h > 2:
        ratio_colors(hs, f'N2:O{h - 1}')
        hs.auto_filter.ref = f'A1:T{h - 1}'
    ws.freeze_panes, hs.freeze_panes = 'E5', 'F2'

    # Kaynak × çekim ortalamaları (formüllü)
    ts = wb.create_sheet('Toplam')
    ts['A1'] = 'Kaynak ve çekim saatine göre ortalama (Özet satırlarından)'
    ts['A1'].font = TITLE
    header(ts, 3, [('Kaynak', 16), ('Çekim (TSİ)', 16), ('Karşılaştırma\nsayısı', 11),
                   ('ESKİ ort.\ngerçek/tahmin', 12), ('YENİ ort.\ngerçek/tahmin', 12),
                   ('ESKİ ort.\nsaatlik sapma', 12), ('YENİ ort.\nsaatlik sapma', 12), ('Yeni daha iyi\n(adet)', 11)])
    pairs = sorted({(item['provider'], item['moment']) for item in results})
    col = lambda c: f'Özet!${c}$5:${c}${max(last, 5)}'  # noqa: E731
    for i, (provider, moment) in enumerate(pairs):
        t = 4 + i
        crit = f'{col("D")},$A{t},{col("C")},$B{t}'
        put(ts, t, 1, provider)
        put(ts, t, 2, moment)
        put(ts, t, 3, f'=COUNTIFS({crit})', fmt='0')
        for c, source in zip('DEFG', 'KLMN'):
            put(ts, t, 'ABCDEFGH'.index(c) + 1, f'=IFERROR(AVERAGEIFS({col(source)},{crit}),"")', fmt='0.0%')
        put(ts, t, 8, f'=COUNTIFS({crit},{col("O")},">0")', fmt='0')
    if pairs:
        ratio_colors(ts, f'D4:E{3 + len(pairs)}')

    help_ws = wb.create_sheet('Açıklama')
    help_ws.column_dimensions['A'].width = 26
    help_ws.column_dimensions['B'].width = 105
    notes = [
        ('Eski (v2.0)', 'Fiziksel üretim × mevcut saatlik kural (gün batımı, soğuk sabah ×0,65, artan bulut).'),
        ('Yeni (v2.1)', 'Eski çarpan ile kar/buz çarpanının küçüğü. Kar: 0,5 cm taze kar paneli örter; '
                        'T > −ışınım/80 iken saatte %25 açılır. Buz: T ≤ 0 °C ve T−çiy ≤ 1,5 °C ise '
                        'açık gökyüzünde ×0,80, kapalıda ×0,25; 0 °C üstünde her saat kayıp yarıya iner.'),
        ('Çekim', '"18:00 önceki gün": hedef günden bir gün önce 18:00 TSİ (en geç 18:15, en erken 15:00); '
                  '"08:00 aynı gün": hedef gün 08:00 TSİ. Her kaynak için bu aralıktaki en son tahmin.'),
        ('Saatler', 'Romanya yerel saati, aralık başlangıcı (10:00 = 10:00–10:59). Yalnız gerçek üretimi '
                    'olan ve tahminde bulunan saatler.'),
        ('Kayıtlı ile eski hesap farkı', 'Yeniden hesaplanan eski tahminin, o gün kaydedilen tahminden farkı. '
                                         '~0 olmalı; büyükse o tahminden sonra saha ayarı değişmiş olabilir.'),
        ('Dikkat', 'Kural iki olaydan (15.12 kar, 16.12 kırç) kalibre edildi. Bu test aynı günleri içerdiği '
                   'için iyimserdir; asıl ölçüt yeni kış günleridir.'),
    ]
    for i, (a, b) in enumerate(notes, 1):
        help_ws.cell(row=i, column=1, value=a).font = Font(name='Arial', size=10, bold=True)
        cell = help_ws.cell(row=i, column=2, value=b)
        cell.font, cell.alignment = FONT, Alignment(wrap_text=True, vertical='top')
    out.parent.mkdir(exist_ok=True)
    wb.save(out)


def print_summary(results):
    groups = {}
    for item in results:
        a = sum(hour['actual'] for hour in item['hours'])
        if a <= 0:
            continue
        old = sum(hour['old'] for hour in item['hours'])
        new = sum(hour['new'] for hour in item['hours'])
        dev_old = sum(abs(hour['actual'] - hour['old']) for hour in item['hours']) / a
        dev_new = sum(abs(hour['actual'] - hour['new']) for hour in item['hours']) / a
        key = (item['provider'], item['moment'])
        groups.setdefault(key, []).append((a / old if old else 0, a / new if new else 0, dev_old, dev_new))
        print(f"{item['site']['name'][:22]:22} {item['day']:%d.%m} {item['moment']:16} {item['provider']:15} "
              f"gerçek/tahmin {a / old if old else 0:6.1%} → {a / new if new else 0:6.1%}   "
              f"sapma {dev_old:6.1%} → {dev_new:6.1%}")
    print('\nOrtalama (kaynak, çekim): gerçek/tahmin eski → yeni | saatlik sapma eski → yeni')
    for (provider, moment), values in sorted(groups.items()):
        n = len(values)
        avg = [sum(v[i] for v in values) / n for i in range(4)]
        print(f'  {provider:15} {moment:16} n={n:2}  {avg[0]:6.1%} → {avg[1]:6.1%} | {avg[2]:6.1%} → {avg[3]:6.1%}')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--baslangic', required=True, help='İlk hedef gün (YYYY-AA-GG, Romanya günü)')
    parser.add_argument('--bitis', required=True, help='Son hedef gün')
    parser.add_argument('--sahalar', type=int, nargs='+', help='Saha id (varsayılan: Kentpark dışındaki tümü)')
    parser.add_argument('--cekim-saatleri', nargs='+', default=['18:00', '08:00'],
                        help="TSİ; 12:00 ve sonrası bir önceki günün saati sayılır (varsayılan '18:00 08:00')")
    parser.add_argument('--db', default=str(PROJECT_DIR / 'solar.db'))
    args = parser.parse_args(argv)
    start, end = date.fromisoformat(args.baslangic), date.fromisoformat(args.bitis)
    if end < start:
        sys.exit('Bitiş günü başlangıçtan önce olamaz.')
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    db = connect(Path(args.db))
    sites = [dict(row) for row in db.execute('SELECT * FROM sites ORDER BY id')]
    if args.sahalar:
        sites = [site for site in sites if site['id'] in args.sahalar]
    sites = [site for site in sites if not is_kentpark(site)]
    if not sites:
        sys.exit('Uygun saha bulunamadı.')
    results = []
    for site in sites:
        results += collect(db, site, days, args.cekim_saatleri)
    if not results:
        sys.exit('Bu günler ve çekim saatleri için gerçek üretimi olan kayıtlı tahmin bulunamadı.')
    out = PROJECT_DIR / 'logs' / f'kar_buz_testi_{start}_{end}.xlsx'
    write(results, out, days)
    print_summary(results)
    print(f'\nYazıldı: {out}')


if __name__ == '__main__':
    main()
