from datetime import datetime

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
    expected_sunset = 300 + 0.25 * (calculate_production(184.6, 5.9, 9819.7, 7500, 3)[0] - 375) * 13.9 / 184.6
    assert base['16:00']['candidate_kwh'] == pytest.approx(expected_sunset)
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


def test_afternoon_trials_are_separate_and_use_the_saved_next_hour(system):
    run_id = save_run(system, 13, [(15, 639.8, 0, -0.6), (16, 454.1, 0, -0.4),
                                   (17, 206.4, 0, -0.6), (18, 8.8, 0, -0.6)])
    url = f'/forecasts/{run_id}/model-test'
    def hours(trial):
        response = system.client.get(url, params={'afternoon_trial': trial})
        assert response.status_code == 200
        return response.json()['hourly']
    original = hours('off')
    fixed = hours('fixed')
    blend = hours('blend')
    p = original[1]['candidate_kwh']
    assert original[1]['forecast_time'].endswith('T15:00')
    assert fixed[1]['candidate_kwh'] == pytest.approx(p * .65)
    assert blend[1]['candidate_kwh'] == pytest.approx(.35*p + .65*calculate_production(206.4, -.4, 9819.7, 7500, 3)[0])
    assert fixed[1]['reference_kwh'] == blend[1]['reference_kwh'] == p
    for i in (0, 2, 3):
        assert fixed[i] == blend[i] == original[i]
    assert not system.calls


def test_scores_after_actuals_are_imported(system):
    system.now[0] = datetime.fromisoformat('2026-11-24T08:00:00+00:00')
    created = system.client.post('/forecasts', json={
        'site_id': 13, 'start_date': '2026-11-25', 'end_date': '2026-11-26',
    })
    assert created.status_code == 201
    url = f"/forecasts/{created.json()['run']['id']}/model-test"
    before = system.client.get(url).json()
    assert len(before['hourly']) == 48
    assert all(day['success_percent'] is None and day['matched_hours'] == 0 for day in before['daily'])
    noon = before['hourly'][12]
    assert noon['temperature'] == 20 and noon['shortwave_radiation'] == 600 and noon['precipitation_mm'] == 0
    response = system.client.post('/actuals/import', json={'timestamp_label': 'start', 'rows': [
        {'site_id': 13, 'production_time': noon['forecast_time'], 'actual_energy_kwh': noon['candidate_kwh'] / 2},
        {'site_id': 13, 'production_time': '2026-11-25T23:00', 'actual_energy_kwh': 0},
        {'site_id': 13, 'production_time': '2026-11-26T00:00', 'actual_energy_kwh': 5},
    ]})
    assert response.status_code == 200
    after = system.client.get(url).json()
    assert after['hourly'][12]['success_percent'] == pytest.approx(50)
    assert after['hourly'][23]['success_percent'] == 100
    assert after['hourly'][24]['success_percent'] == 0
    first, second = after['daily']
    assert first['candidate_kwh'] == noon['candidate_kwh']
    assert first['matched_hours'] == 2 and first['forecast_hours'] == 24
    assert first['success_percent'] == pytest.approx(50)
    assert second['date'] == '2026-11-26' and second['success_percent'] == 0
    assert len(system.calls) == 1


def test_kentpark_forward_forecast_matches_automatic_model_preview(system):
    response = system.client.post('/forecasts', json={'site_id': 13})
    assert response.status_code == 201
    forecast = response.json()
    run_id = forecast['run']['id']
    response = system.client.get(f'/forecasts/{run_id}/model-test', params={
        'noon_trial': 'true', 'afternoon_trial': 'fixed',
        'morning_ramp': 'true', 'sunset_ramp': 'true',
    })
    assert response.status_code == 200
    assert [(row['forecast_time'], row['predicted_energy_kwh']) for row in forecast['hourly']] == [
        (row['forecast_time'], row['candidate_kwh']) for row in response.json()['hourly']
    ]
