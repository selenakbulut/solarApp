import pytest

from backend.database import transaction
from backend.model import calculate_production


def save_run(system, site_id, values):
    hours = []
    for hour, radiation, cloud, air in values:
        stamp = f'2026-11-22T{hour:02}:00'
        hours.append(dict(forecast_time=stamp, predicted_energy_kwh=999, clipping_loss_kwh=0,
                          cell_temperature=20, temperature=air, tilted_radiation=radiation,
                          cloud_cover=cloud, fetched_at='2026-11-20T15:00:00Z'))
    state = system.app.state
    return state.runs.save(state.sites.get(site_id), hours, None, -0.004, 'forecast')


def test_model_test_uses_snapshot_and_interval_start(system):
    run_id = save_run(system, 13, [(10, 200, 62, 1), (11, 435.9, 63, 6), (12, 126, 100, 7),
                                   (13, 150, 100, 8), (14, 200, 100, 9), (17, 184.6, 0, 5.9),
                                   (18, 13.9, 0, 4.5), (19, 0, 0, 4)])
    get = system.client.get
    run = f'/forecasts/{run_id}'
    with transaction(system.settings.db_path) as db:
        db.execute("INSERT INTO actual_production (site_id,production_time,actual_energy_kwh) VALUES (13,'2026-11-22T18:00',0)")
    original = get(run).json()
    def by_hour(url):
        response = get(url)
        assert response.status_code == 200
        return {row['forecast_time'][-5:]: row for row in response.json()['hourly']}
    base = by_hour(run + '/model-test')
    assert base['09:00']['candidate_kwh'] == pytest.approx(calculate_production(200, 1, 9819.7, 7500, 3)[0])
    assert base['10:00']['candidate_kwh'] == pytest.approx(0.75 * calculate_production(435.9, 6, 9819.7, 7500, 3)[0])
    assert base['16:00']['candidate_kwh'] == pytest.approx(600.247757, abs=.001)
    assert base['17:00']['candidate_kwh'] == base['17:00']['actual_energy_kwh'] == 0
    assert base['17:00']['predicted_energy_kwh'] == 999
    assert base['16:00']['actual_energy_kwh'] is None
    trial = by_hour(run + '/model-test?noon_trial=true')
    assert trial['12:00']['candidate_kwh'] > base['12:00']['candidate_kwh']
    assert get(run).json() == original
    assert not system.calls

    with transaction(system.settings.db_path) as db:
        db.execute("DELETE FROM forecast_hour_inputs WHERE run_id=? AND forecast_time='2026-11-22T19:00'", (run_id,))
    gap = by_hour(run + '/model-test')
    assert gap['18:00']['candidate_kwh'] is None
    assert gap['17:00']['candidate_kwh'] > 0


def test_model_test_profiles_follow_site_id(system):
    run_id = save_run(system, 12, [(11, 435.9, 63, 6)])
    assert system.client.get(f'/forecasts/{run_id}/model-test').json()['available'] is False
