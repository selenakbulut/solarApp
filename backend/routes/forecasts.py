from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Request, Response

from ..errors import NotFoundError
from ..schemas import ForecastCreate
from ..services.hour_labels import forecast_response, interval_start, start_rows
from ..services.exports import forecast_export, provider_workbook
from ..services.kentpark_candidate import candidate_preview
from ..services.met_layer_trial import layer_test
from ..services.model_test import preview_model
from ..services.provider_comparison import compare_historical_production, compare_saved_models
from ..services.weather_models import weather_model_for_source

router = APIRouter(tags=['Tahminler'])
PositiveId = Annotated[int, Path(gt=0)]


@router.get('/history/compare')
def compare_history(request: Request, archive_run_id: Annotated[int, Query(gt=0)],
                    prediction_run_id: Annotated[int, Query(gt=0)]):
    state = request.app.state
    archive = state.runs.get(archive_run_id, snapshot_only=True)
    prediction = state.runs.get(prediction_run_id, snapshot_only=True)
    result = compare_historical_production(
        archive, prediction, state.actuals.list(archive['run']['site_id']),
    )
    return {**result, 'hourly': start_rows(result['hourly'])}


@router.post('/forecasts', status_code=201)
def create_forecast(body: ForecastCreate, request: Request, response: Response):
    result = request.app.state.forecasts.create(body)
    if result['is_fallback'] or result.get('unchanged'):
        response.status_code = 200
    return forecast_response(result)


@router.get('/sites/{site_id}/forecasts')
def list_forecasts(site_id: PositiveId, request: Request):
    request.app.state.sites.get(site_id)
    return [{**run, 'first_time': interval_start(run['first_time']),
             'last_time': interval_start(run['last_time'])} for run in request.app.state.runs.list(site_id)]


@router.get('/sites/{site_id}/forecasts/latest')
def latest_forecast(site_id: PositiveId, request: Request):
    request.app.state.sites.get(site_id)
    for run in request.app.state.runs.list(site_id):
        if run['source'] in ('forecast', 'legacy'):
            result = request.app.state.runs.get(run['id'])
            return forecast_response(result)
    raise NotFoundError('Kayıtlı ileri tahmin bulunamadı.')


@router.get('/forecasts/{run_id}')
def get_forecast(run_id: PositiveId, request: Request):
    result = request.app.state.runs.get(run_id)
    return forecast_response(result)


@router.get('/forecasts/{run_id}/export')
def export_forecast(run_id: PositiveId, request: Request, format: Literal['csv', 'xlsx'] = 'csv'):
    content = forecast_export(request.app.state.runs.get(run_id), format)
    media = 'text/csv; charset=utf-8' if format == 'csv' else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    return Response(content=content, media_type=media,
                    headers={'Content-Disposition': f'attachment; filename="forecast_{run_id}.{format}"'})


@router.get('/forecasts/{run_id}/weather-sources')
def forecast_weather_sources(run_id: PositiveId, request: Request):
    repository = request.app.state.runs
    snapshots = repository.weather_snapshots(run_id)
    forecast = repository.get(run_id, snapshot_only=True)
    saved_hours = {row['forecast_time'] for row in forecast['hourly']}
    keys = ('temperature', 'wind_speed', 'cloud_cover', 'shortwave_radiation', 'tilted_radiation',
            'precipitation_mm', 'snowfall', 'snow_depth', 'rain', 'dew_point_2m')
    providers = {}
    for snapshot in snapshots:
        model = weather_model_for_source(snapshot['provider'], forecast['metadata'].get('source'))
        hours = [{'weather_time': row['weather_time'], **{key: row.get(key) for key in keys},
                  **{key: row[key] for key in ('cloud_low', 'cloud_medium', 'cloud_high', 'updated_at') if key in row},
                  'weather_model': row.get('weather_model') or model}
                 for row in snapshot['hourly'] if row['weather_time'] in saved_hours]
        providers[snapshot['provider']] = {**snapshot, 'weather_model': model,
                                           'hourly': start_rows(hours, key='weather_time')}
    return {
        'run_id': run_id, 'timestamp_semantics': 'interval_start',
        'timezone': forecast['metadata']['timezone'],
        'latitude': forecast['metadata']['latitude'], 'longitude': forecast['metadata']['longitude'],
        'providers': providers,
    }


@router.get('/forecasts/{run_id}/kentpark-candidate')
def preview_kentpark_candidate(run_id: PositiveId, request: Request):
    forecast = request.app.state.runs.get(run_id)
    meter_rows = request.app.state.actuals.list(forecast['run']['site_id'])
    result = candidate_preview(forecast, meter_rows)
    return {**result, 'hourly': start_rows(result['hourly'])}


@router.get('/forecasts/{run_id}/provider-comparison')
def compare_forecast_providers(run_id: PositiveId, request: Request):
    state = request.app.state
    forecast = state.runs.get(run_id, snapshot_only=True)
    result = compare_saved_models(
        forecast, state.runs.provider_results(run_id),
        state.actuals.list(forecast['run']['site_id']), state.runs.physical_baselines(run_id),
    )
    if result['physical']:
        result['physical']['hourly'] = start_rows(result['physical']['hourly'])
    return {**result, 'hourly': start_rows(result['hourly'])}


@router.get('/forecasts/{run_id}/provider-comparison/export')
def export_provider_comparison(run_id: PositiveId, request: Request):
    result = compare_forecast_providers(run_id, request)
    weather = forecast_weather_sources(run_id, request)
    return Response(
        content=provider_workbook(result, weather),
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition': f'attachment; filename="kaynak_karsilastirmasi_{run_id}.xlsx"'},
    )


@router.get('/forecasts/{run_id}/model-test')
def test_saved_model(run_id: PositiveId, request: Request, noon_trial: bool = False,
                     afternoon_trial: Literal['off', 'fixed', 'blend'] = 'off',
                     morning_ramp: bool = False, sunset_ramp: bool = False):
    state = request.app.state
    forecast = state.runs.get(run_id, snapshot_only=True)
    actuals = state.actuals.list(forecast['run']['site_id'])
    return preview_model(forecast, actuals, noon_trial=noon_trial, afternoon_trial=afternoon_trial,
                         morning_ramp=morning_ramp, sunset_ramp=sunset_ramp)


@router.get('/scenarios/compare')
def compare_scenarios(request: Request, first_run_id: Annotated[int, Query(gt=0)],
                      second_run_id: Annotated[int, Query(gt=0)]):
    result = request.app.state.comparison.scenarios(first_run_id, second_run_id)
    return {**result, 'hourly': start_rows(result['hourly'])}

@router.get('/forecasts/{run_id}/met-layer-test')
def get_met_layer_test(run_id: PositiveId, request: Request):
    state = request.app.state
    return layer_test(state.runs, state.actuals, run_id)


@router.post('/forecasts/{run_id}/met-layer-test')
def save_met_layer_test(run_id: PositiveId, request: Request):
    state = request.app.state
    return layer_test(state.runs, state.actuals, run_id, create=True)
