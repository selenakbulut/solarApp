"""Kar/buz geriye dönük test aracı: çekim seçimi, eski/yeni hesap ve Excel (ağ gerektirmez)."""
from datetime import date, datetime, timedelta

from openpyxl import load_workbook

from backend.database import initialize_database, transaction
from backend.repositories.forecasts import ForecastRepository
from backend.repositories.sites import SiteRepository
from tools import kar_buz_testi as kb

DAY = date(2026, 12, 16)


def weather_rows(temp, dew, cloud):
    rows = []
    for hour in range(24):
        end = datetime(2026, 12, 16) + timedelta(hours=hour + 1)
        poa = 300.0 if 9 <= hour <= 13 else 0.0
        rows.append({'weather_time': end.isoformat(timespec='minutes'), 'forecast_time': end.isoformat(timespec='minutes'),
                     'temperature': temp, 'dew_point_2m': dew, 'cloud_cover': cloud, 'snowfall': 0.0,
                     'tilted_radiation': poa, 'shortwave_radiation': poa, 'wind_speed': 5.0,
                     'predicted_energy_kwh': poa * 2, 'physical_energy_kwh': poa * 2, 'cell_temperature': temp, 'clipping_loss_kwh': 0.0,
                     'fetched_at': '2026-12-15T15:00:00+00:00'})
    return rows


def make_db(tmp_path):
    path = tmp_path / 'solar.db'
    initialize_database(path)
    site = SiteRepository(path).create({'name': 'Butimanu GES -Land 1', 'latitude': 44.671496,
                                        'longitude': 25.860058, 'tilt': 25, 'azimuth': 0, 'panel_count': 1000,
                                        'panel_power_wp': 500, 'ac_power_kw': 450, 'site_age_years': 1,
                                        'timezone': 'Europe/Bucharest'})
    runs = ForecastRepository(path)
    with transaction(path) as db:
        db.execute("INSERT INTO api_requests(id, requested_at, endpoint, success) VALUES (1, 'x', 'test', 1)")
    rime = weather_rows(-1.0, -1.5, 100)   # kırç koşulu
    snapshots = [{'provider': 'open_meteo', 'request_id': 1, 'fetched_at': 'x', 'irradiance_model': 'gti',
                  'hourly': rime},
                 {'provider': 'visual_crossing', 'request_id': 1, 'fetched_at': 'x', 'irradiance_model': 'eh',
                  'hourly': weather_rows(3.0, -3.0, 50)}]   # kış koşulu yok
    times = {}
    for created in ('2026-12-15T14:55:00+00:00', '2026-12-15T10:00:00+00:00', '2026-12-16T05:00:00+00:00'):
        run_id = runs.save(site, rime, None, -0.004, 'forecast', model_version='v2.0-hourly-start',
                           provider_snapshots=snapshots, secondary={'visual_crossing': snapshots[1]['hourly']})
        times[created] = run_id
        with transaction(path) as db:
            db.execute('UPDATE forecast_runs SET created_at=? WHERE id=?', (created, run_id))
    with transaction(path) as db:
        db.executemany('INSERT INTO actual_production(site_id, production_time, actual_energy_kwh) VALUES (?,?,?)',
                       [(site['id'], row['forecast_time'], 100.0) for row in rime])
    return path, site, times


def test_moment_semantics():
    assert kb.moment_for(DAY, '18:00').isoformat() == '2026-12-15T18:00:00+03:00'
    assert kb.moment_for(DAY, '08:00').isoformat() == '2026-12-16T08:00:00+03:00'


def test_backtest_picks_runs_and_applies_rule(tmp_path):
    path, site, times = make_db(tmp_path)
    db = kb.connect(path)
    results = kb.collect(db, dict(db.execute('SELECT * FROM sites').fetchone()), [DAY], ['18:00', '08:00'])
    picked = {(r['moment'], r['provider']): r['run']['id'] for r in results}
    # 18:00 TSİ = 15:00 UTC; 14:55 UTC'lik çekim seçilir, 10:00 UTC'lik (3 saatten eski) seçilmez.
    assert picked[('18:00 önceki gün', 'Open-Meteo')] == times['2026-12-15T14:55:00+00:00']
    assert picked[('08:00 aynı gün', 'Visual Crossing')] == times['2026-12-16T05:00:00+00:00']
    om = next(r for r in results if r['provider'] == 'Open-Meteo' and r['moment'].startswith('18'))
    noon = next(h for h in om['hours'] if h['start'].hour == 11)
    assert noon['ice'] == 0.25 and noon['new'] == noon['physical'] * 0.25 and noon['old'] > noon['new']
    vc = next(r for r in results if r['provider'] == 'Visual Crossing' and r['moment'].startswith('18'))
    assert all(h['new'] == h['old'] for h in vc['hours'])


def test_main_writes_workbook(tmp_path, capsys):
    path, site, _ = make_db(tmp_path)
    kb.PROJECT_DIR = tmp_path
    kb.main(['--baslangic', '2026-12-16', '--bitis', '2026-12-16', '--db', str(path)])
    out = tmp_path / 'logs' / 'kar_buz_testi_2026-12-16_2026-12-16.xlsx'
    wb = load_workbook(out)
    assert wb.sheetnames == ['Özet', 'Saatlik', 'Toplam', 'Açıklama']
    assert wb['Özet']['D5'].value in ('Open-Meteo', 'Visual Crossing')
    assert 'Ortalama' in capsys.readouterr().out
