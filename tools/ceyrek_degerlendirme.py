"""15 dakikalık tahmin yöntemlerini gerçek üretimle karşılaştırır (tools.ceyrek_karsilastirma çıktısı).

Gerçek üretim:
  --gercek dosya.xlsx|csv  15 dakikalık (ya da saatlik) gerçek üretim. Sütunlar adlarından bulunur:
                           zaman ("Tarih saat ..."), saha ("Saha": id ya da ad), enerji ("Üretim (kWh)" / "kWh").
                           Zaman varsayılan olarak Romanya saati ve aralık BAŞI; --tsi ve --etiket-bitis ile değişir.
  (verilmezse)             uygulamadaki saatlik gerçek üretim; karşılaştırma yalnız saatlik yapılır.

Proje kökünde:
    .venv\\Scripts\\python.exe -m tools.ceyrek_degerlendirme --gercek "$HOME\\Downloads\\ceyrek_gercek.xlsx"
    .venv\\Scripts\\python.exe -m tools.ceyrek_degerlendirme --baslangic 2026-12-19 --bitis 2026-12-25

Çıktı: logs/ceyrek_degerlendirme_<ilk gün>_<son gün>.xlsx
"""
import argparse
import csv
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
import sqlite3
import sys
from zoneinfo import ZoneInfo

from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from tools.ceyrek_karsilastirma import METHODS  # noqa: E402

TSI = ZoneInfo('Europe/Istanbul')
QUARTER, HOUR = timedelta(minutes=15), timedelta(hours=1)
FONT = Font(name='Arial', size=10)
BOLD = Font(name='Arial', size=10, bold=True)
WHITE = Font(name='Arial', size=10, bold=True, color='FFFFFF')
TITLE = Font(name='Arial', size=13, bold=True)
HEAD = PatternFill('solid', fgColor='1F4E78')
GREEN, RED, BLUE = (PatternFill('solid', fgColor=c) for c in ('C6EFCE', 'FFC7CE', 'BDD7EE'))
THIN = Side(style='thin', color='BFBFBF')
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def num(text):
    text = (text or '').strip()
    return float(text.replace(',', '.')) if text else None


def read_forecasts(paths, first, last):
    """{(saha_id, hedef_gün, çekim_zamanı): {yöntem: {çeyrek_başı: kWh}}}, saha adları."""
    runs, names = defaultdict(lambda: defaultdict(dict)), {}
    for path in paths:
        with open(path, encoding='utf-8-sig', newline='') as handle:
            for row in csv.DictReader(handle, delimiter=';'):
                day = date.fromisoformat(row['hedef_gun'])
                if (first and day < first) or (last and day > last):
                    continue
                site = int(row['saha_id'])
                names[site] = row['saha']
                start = datetime.strptime(row['ceyrek_baslangic'], '%Y-%m-%d %H:%M')
                runs[(site, day, row['cekim_zamani'])][row['yontem']][start] = num(row['model_kwh'])
    return runs, names


def find_column(header, *words):
    for index, name in enumerate(header):
        text = str(name or '').casefold()
        if any(word in text for word in words):
            return index
    return None


def read_actuals(path, sites, tsi, end_label):
    """{saha_id: {zaman (Romanya, aralık başı): kWh}}, çözünürlük ('ceyrek' / 'saat')."""
    path = Path(path)
    if path.suffix.lower() in ('.xlsx', '.xlsm'):
        sheet = load_workbook(path, read_only=True, data_only=True).worksheets[0]
        rows = [list(row) for row in sheet.iter_rows(values_only=True)]
    else:
        with open(path, encoding='utf-8-sig', newline='') as handle:
            sample = handle.read(2048)
            handle.seek(0)
            rows = list(csv.reader(handle, delimiter=';' if sample.count(';') > sample.count(',') else ','))
    header_index = next(i for i, row in enumerate(rows) if find_column(row, 'tarih', 'zaman') is not None)
    header = rows[header_index]
    t_col = find_column(header, 'tarih', 'zaman')
    s_col = find_column(header, 'saha', 'santral')
    e_col = find_column(header, 'kwh', 'üretim', 'uretim', 'enerji')
    if None in (t_col, e_col):
        sys.exit(f'{path.name}: zaman ve enerji sütunları bulunamadı (başlık: {header}).')
    by_name = {site['name'].casefold(): site['id'] for site in sites.values()}
    out, minutes = defaultdict(dict), set()
    for row in rows[header_index + 1:]:
        if not row or row[t_col] in (None, ''):
            continue
        stamp = row[t_col] if isinstance(row[t_col], datetime) else datetime.fromisoformat(str(row[t_col]).strip())
        if tsi:
            stamp = stamp.replace(tzinfo=TSI).astimezone(ZoneInfo('Europe/Bucharest')).replace(tzinfo=None)
        raw_site = row[s_col] if s_col is not None else None
        if raw_site is None and len(sites) == 1:
            site = next(iter(sites))
        elif str(raw_site).strip().isdigit():
            site = int(str(raw_site).strip())
        else:
            site = by_name.get(str(raw_site).strip().casefold())
        value = row[e_col]
        value = float(str(value).replace(',', '.')) if value not in (None, '') else None
        if site is None or value is None:
            continue
        minutes.add(stamp.minute)
        out[site][stamp] = value
    resolution = 'saat' if minutes <= {0} else 'ceyrek'
    if end_label:
        step = HOUR if resolution == 'saat' else QUARTER
        out = {site: {t - step: v for t, v in values.items()} for site, values in out.items()}
    return out, resolution


def db_hourly_actuals(db):
    out = defaultdict(dict)
    for row in db.execute('SELECT site_id, production_time, actual_energy_kwh FROM actual_production'):
        out[row['site_id']][datetime.fromisoformat(row['production_time']) - HOUR] = row['actual_energy_kwh']
    return out


def run_label(stamp, day):
    moment = datetime.fromisoformat(stamp).astimezone(TSI)
    return f"{moment:%H:%M} {'önceki gün' if moment.date() < day else 'aynı gün'}"


def to_hours(values):
    """Çeyrekleri saate toplar; dört çeyreği eksik saatler (ör. sabah çekiminin ilk saati) atılır."""
    hours, counts = defaultdict(float), defaultdict(int)
    for start, value in values.items():
        hours[start.replace(minute=0)] += value
        counts[start.replace(minute=0)] += 1
    return {hour: value for hour, value in hours.items() if counts[hour] == 4}


def build_groups(runs, actuals, resolution):
    """Her (saha, gün, çekim) için ortak zaman dilimleri, gerçek ve yöntem değerleri."""
    groups = []
    for (site, day, stamp), methods in sorted(runs.items()):
        methods = {m: v for m, v in methods.items() if m in METHODS}
        if not methods:
            continue
        if resolution == 'saat':
            methods = {m: to_hours(v) for m, v in methods.items()}
        site_actual = actuals.get(site, {})
        common = set.intersection(*(set(v) for v in methods.values())) & set(site_actual)
        slots = sorted(t for t in common if t.date() == day
                       and (site_actual[t] > 0 or any(v[t] > 0 for v in methods.values())))
        if not slots:
            continue
        groups.append({'site': site, 'day': day, 'stamp': stamp, 'label': run_label(stamp, day), 'slots': slots,
                       'actual': [site_actual[t] for t in slots],
                       'methods': {m: [methods[m][t] for t in slots] for m in METHODS if m in methods}})
    return groups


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


def write(groups, names, capacity, resolution, out):
    wb = Workbook()
    summary = wb.active
    summary.title = 'Özet'
    detail = wb.create_sheet('Dilimler')
    slot_name = 'Çeyrek' if resolution == 'ceyrek' else 'Saat'
    method_keys = list(METHODS)
    header(detail, 1, [('Saha', 22), ('Hedef gün', 11), ('Çekim (TSİ)', 14), (f'{slot_name}\n(Romanya, başı)', 11),
                       ('Gerçek\nkWh', 10)] + [(METHODS[m] + '\nkWh', 16) for m in method_keys])
    summary['A1'] = f'15 dakikalık tahmin yöntemleri — {"çeyrek" if resolution == "ceyrek" else "saat"} bazında'
    summary['A1'].font = TITLE
    summary['A2'] = ('Gerçek/tahmin: yeşil %90–110. Sapma = Σ|gerçek−tahmin| / Σgerçek. nMAE = ortalama |hata| / '
                     'dilimdeki kurulu güç enerjisi (AC kW × dilim süresi). Küçük sapma ve nMAE daha iyi; '
                     'her satır grubunda en iyi yöntem kalın.')
    summary['A2'].font = Font(name='Arial', size=9, italic=True)
    header(summary, 4, [('Saha', 22), ('Hedef gün', 11), ('Çekim (TSİ)', 14), ('Yöntem', 30), ('Dilim\nsayısı', 8),
                        ('Gerçek\nkWh', 11), ('Tahmin\nkWh', 11), ('Gerçek/\ntahmin', 10), ('Sapma', 10),
                        ('nMAE\n(kapasiteye)', 11), ('Saatlik\nsapma', 10)])
    hours_sheet = wb.create_sheet('Saatlik')
    header(hours_sheet, 1, [('Saha', 22), ('Hedef gün', 11), ('Çekim (TSİ)', 14), ('Saat', 9), ('Gerçek\nkWh', 10)]
           + [(METHODS[m] + '\nkWh', 16) for m in method_keys])
    d, s, h = 2, 5, 2
    step_hours = 0.25 if resolution == 'ceyrek' else 1.0
    for group in groups:
        first_d = d
        for i, slot in enumerate(group['slots']):
            values = [names.get(group['site'], group['site']), group['day'], group['label'], slot.strftime('%H:%M'),
                      group['actual'][i]] + [group['methods'].get(m, [None] * len(group['slots']))[i]
                                             for m in method_keys]
            for col, value in enumerate(values, 1):
                put(detail, d, col, value, fmt='DD.MM.YYYY' if col == 2 else ('#,##0.0' if col >= 5 else None))
            d += 1
        last_d = d - 1
        # saatlik toplamlar
        hourly_actual, hourly_methods = defaultdict(float), {m: defaultdict(float) for m in group['methods']}
        for i, slot in enumerate(group['slots']):
            hourly_actual[slot.replace(minute=0)] += group['actual'][i]
            for m, vals in group['methods'].items():
                hourly_methods[m][slot.replace(minute=0)] += vals[i]
        first_h = h
        for hour in sorted(hourly_actual):
            values = [names.get(group['site'], group['site']), group['day'], group['label'], hour.strftime('%H:00'),
                      hourly_actual[hour]] + [hourly_methods[m][hour] if m in hourly_methods else None
                                              for m in method_keys]
            for col, value in enumerate(values, 1):
                put(hours_sheet, h, col, value, fmt='DD.MM.YYYY' if col == 2 else ('#,##0.0' if col >= 5 else None))
            h += 1
        last_h = h - 1
        cap = capacity.get(group['site'])
        first_s = s
        for m in method_keys:
            if m not in group['methods']:
                continue
            col = get_column_letter(6 + method_keys.index(m))
            a, f = f'Dilimler!E{first_d}:E{last_d}', f'Dilimler!{col}{first_d}:{col}{last_d}'
            ha, hf = f'Saatlik!E{first_h}:E{last_h}', f'Saatlik!{col}{first_h}:{col}{last_h}'
            values = [names.get(group['site'], group['site']), group['day'], group['label'], METHODS[m],
                      f'=COUNT({a})', f'=SUM({a})', f'=SUM({f})', f'=IF(G{s}>0,F{s}/G{s},"")',
                      f'=IF(F{s}>0,SUMPRODUCT(ABS({a}-{f}))/F{s},"")',
                      f'=IF(E{s}>0,SUMPRODUCT(ABS({a}-{f}))/E{s}/{cap * step_hours},"")' if cap else '',
                      f'=IF(F{s}>0,SUMPRODUCT(ABS({ha}-{hf}))/F{s},"")']
            formats = [None, 'DD.MM.YYYY', None, None, '0', '#,##0', '#,##0', '0.0%', '0.0%', '0.0%', '0.0%']
            for c, (value, fmt) in enumerate(zip(values, formats), 1):
                put(summary, s, c, value, fmt=fmt)
            s += 1
        last_s = s - 1
        if last_s > first_s:  # grubun en iyisi (en küçük sapma) kalın
            summary.conditional_formatting.add(
                f'A{first_s}:K{last_s}',
                FormulaRule(formula=[f'$I{first_s}=MIN($I${first_s}:$I${last_s})'], font=BOLD))
    last = s - 1
    if last >= 5:
        for rule, fill in ((f'AND(ISNUMBER(H5),ROUND(H5,3)>=0.9,ROUND(H5,3)<=1.1)', GREEN),
                           (f'AND(ISNUMBER(H5),ROUND(H5,3)<0.9)', RED), (f'AND(ISNUMBER(H5),ROUND(H5,3)>1.1)', BLUE)):
            summary.conditional_formatting.add(f'H5:H{last}', FormulaRule(formula=[rule], fill=fill))
        summary.auto_filter.ref = f'A4:K{last}'
    summary.freeze_panes, detail.freeze_panes, hours_sheet.freeze_panes = 'E5', 'F2', 'F2'

    # Ortalamalar: yöntem × çekim türü
    avg = wb.create_sheet('Ortalama', 1)
    avg['A1'] = 'Yöntem ve çekim türüne göre ortalama (Özet satırlarından)'
    avg['A1'].font = TITLE
    header(avg, 3, [('Yöntem', 34), ('Çekim türü', 14), ('Karşılaştırma\nsayısı', 11), ('Ort.\ngerçek/tahmin', 12),
                    ('Ort.\nsapma', 10), ('Ort. nMAE', 10), ('Ort. saatlik\nsapma', 11)])
    rng = lambda c: f'Özet!${c}$5:${c}${max(last, 5)}'  # noqa: E731
    row = 4
    for kind in ('önceki gün', 'aynı gün'):
        for m in method_keys:
            crit = f'{rng("D")},$A{row},{rng("C")},"*"&$B{row}'
            put(avg, row, 1, METHODS[m])
            put(avg, row, 2, kind)
            put(avg, row, 3, f'=COUNTIFS({crit})', fmt='0')
            for col, src in zip(range(4, 8), 'HIJK'):
                put(avg, row, col, f'=IFERROR(AVERAGEIFS({rng(src)},{crit}),"")', fmt='0.0%')
            row += 1
    for start in (4, 4 + len(method_keys)):
        avg.conditional_formatting.add(f'A{start}:G{start + len(method_keys) - 1}', FormulaRule(
            formula=[f'AND(ISNUMBER($E{start}),$E{start}=MIN($E${start}:$E${start + len(method_keys) - 1}))'],
            font=BOLD, fill=GREEN))

    notes = wb.create_sheet('Açıklama')
    notes.column_dimensions['A'].width = 26
    notes.column_dimensions['B'].width = 105
    rows = [
        ('Yöntemler', '; '.join(f'{k} = {v}' for k, v in METHODS.items())),
        ('Akıllı bölme', 'Saatlik ışınım → açık gök indeksi (güneş alçakken bulut örtüsünden), saat ortaları arasında '
                         'kademeli geçiş, çeyreğin kendi güneş konumu; dört çeyreğin toplamı saatlik tahmine eşit.'),
        ('Dilimler', 'Yalnız gerçeğin ya da en az bir tahminin sıfırdan büyük olduğu ve bütün yöntemlerin '
                     'tahmininin bulunduğu dilimler. Aynı gün çekiminde yalnız çekimden sonraki dilimler.'),
        ('Çözünürlük', 'Gerçek 15 dakikalıksa çeyrek bazında; saatlikse yöntemlerin çeyrekleri saate toplanır.'),
        ('Saat', 'Romanya yerel saati, aralık başı (10:15 = 10:15–10:30).'),
    ]
    for i, (a, b) in enumerate(rows, 1):
        notes.cell(row=i, column=1, value=a).font = BOLD
        cell = notes.cell(row=i, column=2, value=b)
        cell.font, cell.alignment = FONT, Alignment(wrap_text=True, vertical='top')
    out.parent.mkdir(exist_ok=True)
    wb.save(out)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--csv', nargs='+', help='Varsayılan: logs/ceyrek_karsilastirma_*.csv')
    parser.add_argument('--gercek', nargs='+', help='15 dk (ya da saatlik) gerçek üretim dosyaları')
    parser.add_argument('--tsi', action='store_true', help='Gerçek dosyadaki saatler TSİ')
    parser.add_argument('--etiket-bitis', action='store_true', help='Gerçek dosyadaki saatler aralık SONU')
    parser.add_argument('--baslangic', help='İlk hedef gün (YYYY-AA-GG)')
    parser.add_argument('--bitis', help='Son hedef gün')
    parser.add_argument('--db', default=str(PROJECT_DIR / 'solar.db'))
    args = parser.parse_args(argv)

    paths = args.csv or sorted((PROJECT_DIR / 'logs').glob('ceyrek_karsilastirma_*.csv'))
    if not paths:
        sys.exit('ceyrek_karsilastirma CSV dosyası bulunamadı (önce tools.ceyrek_karsilastirma çalıştırılmalı).')
    first = date.fromisoformat(args.baslangic) if args.baslangic else None
    last = date.fromisoformat(args.bitis) if args.bitis else None
    runs, names = read_forecasts(paths, first, last)
    db = sqlite3.connect(f'{Path(args.db).resolve().as_uri()}?mode=ro', uri=True)
    db.row_factory = sqlite3.Row
    sites = {row['id']: dict(row) for row in db.execute('SELECT * FROM sites')}
    capacity = {site_id: site['ac_power_kw'] for site_id, site in sites.items()}
    if args.gercek:
        actuals, resolution = defaultdict(dict), None
        for path in args.gercek:
            values, file_resolution = read_actuals(path, sites, args.tsi, args.etiket_bitis)
            resolution = 'saat' if 'saat' in (resolution, file_resolution) else file_resolution
            for site, series in values.items():
                actuals[site].update(series)
    else:
        actuals, resolution = db_hourly_actuals(db), 'saat'
    groups = build_groups(runs, actuals, resolution)
    if not groups:
        sys.exit('Tahminlerle aynı güne ait gerçek üretim bulunamadı.')
    days = sorted({g['day'] for g in groups})
    out = PROJECT_DIR / 'logs' / f'ceyrek_degerlendirme_{days[0]}_{days[-1]}.xlsx'
    write(groups, names, capacity, resolution, out)

    print(f'{len(groups)} çekim, {"çeyrek" if resolution == "ceyrek" else "saat"} bazında. Ortalama sapma:')
    totals = defaultdict(list)
    for g in groups:
        a = sum(g['actual'])
        for m, vals in g['methods'].items():
            totals[(g['label'].split(' ', 1)[1], m)].append(sum(abs(x - y) for x, y in zip(g['actual'], vals)) / a)
    for (kind, m), values in sorted(totals.items()):
        print(f'  {kind:10} {METHODS[m]:40} {sum(values) / len(values):6.1%}  (n={len(values)})')
    print(f'Yazıldı: {out}')


if __name__ == '__main__':
    main()
