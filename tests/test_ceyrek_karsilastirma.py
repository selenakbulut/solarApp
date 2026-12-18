"""15 dk karşılaştırma ve değerlendirme araçları (ağ yok: kaynaklar sahte veriyle)."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from openpyxl import Workbook, load_workbook
import pytest

from backend.database import initialize_database
from backend.repositories.sites import SiteRepository
from backend.services.panel_irradiance import estimate_panel_irradiance
from backend.services.quarter_hour import clear_sky_mean
from tools import ceyrek_degerlendirme as ev
from tools import ceyrek_karsilastirma as ck
from tools.forecast_15min import CsvLog, load_site

DAY = datetime(2026, 12, 19).date()
ZONE = ZoneInfo('Europe/Bucharest')


def make_site(tmp_path):
    path = tmp_path / 'solar.db'
    initialize_database(path)
    site = SiteRepository(path).create({'name': 'Butimanu GES -Land 1', 'latitude': 44.671496,
                                        'longitude': 25.860058, 'tilt': 25, 'azimuth': 0, 'panel_count': 2000,
                                        'panel_power_wp': 500, 'ac_power_kw': 900, 'site_age_years': 1,
                                        'timezone': 'Europe/Bucharest'})
    return path, site


def ghi(end_local, k=0.7):
    start = (end_local - timedelta(hours=1)).replace(tzinfo=ZONE).astimezone(timezone.utc)
    return clear_sky_mean(start, 60, 44.671496, 25.860058) * k


def fake_open_meteo(site, day):
    first = datetime.combine(day - timedelta(days=1), datetime.min.time()).replace(tzinfo=timezone.utc)
    hours = [first + timedelta(hours=i) for i in range(72)]
    local = [h.astimezone(ZONE).replace(tzinfo=None) for h in hours]
    ghis = [ghi(t) for t in local]
    poa = [r['tilted_radiation'] for r in estimate_panel_irradiance(
        [{'weather_time': t.isoformat(), 'shortwave_radiation': g} for t, g in zip(local, ghis)], site)]
    quarters = [first + timedelta(minutes=15 * i) for i in range(72 * 4)]
    return {
        'hourly': {'time': [h.strftime('%Y-%m-%dT%H:%M') for h in hours], 'shortwave_radiation': ghis,
                   'global_tilted_irradiance': poa, 'temperature_2m': [3.0] * 72, 'cloud_cover': [40.0] * 72,
                   'dew_point_2m': [-3.0] * 72, 'snowfall': [0.0] * 72},
        'minutely_15': {'time': [q.strftime('%Y-%m-%dT%H:%M') for q in quarters],
                        'global_tilted_irradiance': [poa[i // 4] for i in range(len(quarters))],
                        'shortwave_radiation': [ghis[i // 4] for i in range(len(quarters))],
                        'temperature_2m': [3.0] * len(quarters)},
    }


def fake_visual_crossing(site, day):
    first = datetime.combine(day, datetime.min.time())
    rows = [{'weather_time': (first + timedelta(hours=i)).isoformat(timespec='minutes'),
             'shortwave_radiation': ghi(first + timedelta(hours=i), 0.5), 'temperature': 2.0, 'cloud_cover': 60.0,
             'dew_point_2m': -4.0, 'snowfall': 0.0} for i in range(26)]
    rows = estimate_panel_irradiance(rows, site)
    return [{**r, 'end': datetime.fromisoformat(r['weather_time']), 'ghi': r['shortwave_radiation'],
             'poa': r['tilted_radiation'], 'cloud': r['cloud_cover']} for r in rows]


@pytest.fixture
def collected(tmp_path, monkeypatch):
    path, site = make_site(tmp_path)
    monkeypatch.setattr(ck, 'fetch_open_meteo', fake_open_meteo)
    monkeypatch.setattr(ck, 'fetch_visual_crossing', fake_visual_crossing)
    site, energy = load_site(path, site['id'])
    results, errors = ck.collect_once(site, energy, DAY, datetime(2026, 12, 18, 17))
    return path, site, results, errors


def test_three_methods_cover_the_day(collected):
    _, _, results, errors = collected
    assert errors == [] and set(results) == set(ck.METHODS)
    for quarters in results.values():
        assert {q['start'].date() for q in quarters} == {DAY}
        assert len(quarters) == 96
        assert all(q['start'].minute in (0, 15, 30, 45) for q in quarters)
    om_native = sum(q['model'] for q in results['OM_15dk'])
    om_smart = sum(q['model'] for q in results['OM_akilli'])
    assert om_smart == pytest.approx(om_native, rel=0.03)      # aynı saatlik enerji, farklı dağılım
    night = [q for q in results['VC_akilli'] if q['start'].hour < 7]
    assert all(q['model'] == 0 for q in night)


def test_same_day_run_only_future_quarters(tmp_path, monkeypatch):
    path, site = make_site(tmp_path)
    monkeypatch.setattr(ck, 'fetch_open_meteo', fake_open_meteo)
    monkeypatch.setattr(ck, 'fetch_visual_crossing', fake_visual_crossing)
    site, energy = load_site(path, site['id'])
    results, _ = ck.collect_once(site, energy, DAY, datetime(2026, 12, 19, 7, 0))
    assert min(q['start'] for q in results['VC_akilli']) == datetime(2026, 12, 19, 7, 0)


def test_source_error_does_not_stop_other(tmp_path, monkeypatch):
    path, site = make_site(tmp_path)
    monkeypatch.setattr(ck, 'fetch_open_meteo', fake_open_meteo)

    def broken(site, day):
        raise RuntimeError('HTTP 429 key=GIZLI')
    monkeypatch.setattr(ck, 'fetch_visual_crossing', broken)
    monkeypatch.setenv('VISUAL_CROSSING_API_KEY', 'GIZLI')
    site, energy = load_site(path, site['id'])
    results, errors = ck.collect_once(site, energy, DAY, datetime(2026, 12, 18, 17))
    assert set(results) == {'OM_15dk', 'OM_akilli'} and 'GIZLI' not in errors[0]


def test_evaluation_workbook(collected, tmp_path):
    path, site, results, _ = collected
    log = CsvLog(tmp_path / 'logs' / f'ceyrek_karsilastirma_{DAY}.csv', ck.COLUMNS)
    log.write(ck.csv_rows('2026-12-18T18:00:05+03:00', DAY, site, results))
    actual = Workbook()
    sheet = actual.active
    sheet.append(['Tarih saat (Romanya)', 'Saha', 'Üretim (kWh)'])
    for q in results['VC_akilli']:
        sheet.append([q['start'], site['name'], q['model'] * 1.1])
    actual_path = tmp_path / 'gercek.xlsx'
    actual.save(actual_path)
    ev.PROJECT_DIR = tmp_path
    ev.main(['--gercek', str(actual_path), '--db', str(path)])
    wb = load_workbook(tmp_path / 'logs' / f'ceyrek_degerlendirme_{DAY}_{DAY}.xlsx')
    assert wb.sheetnames == ['Özet', 'Ortalama', 'Dilimler', 'Saatlik', 'Açıklama']
    assert wb['Özet']['C5'].value == '18:00 önceki gün'
    assert {wb['Özet'][f'D{r}'].value for r in (5, 6, 7)} == set(ck.METHODS.values())


def test_actual_reader_tsi_and_hourly(tmp_path):
    path = tmp_path / 'g.csv'
    path.write_text('Tarih saat;Saha;kWh\n2026-12-19 11:00;18;10,5\n2026-12-19 12:00;18;12\n', encoding='utf-8')
    values, resolution = ev.read_actuals(path, {18: {'id': 18, 'name': 'Land 1'}}, tsi=True, end_label=False)
    assert resolution == 'saat' and values[18][datetime(2026, 12, 19, 10)] == 10.5
