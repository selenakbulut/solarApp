from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Request, Response

from ..errors import NotFoundError
from ..schemas import ForecastCreate
from ..services.hour_labels import forecast_response, interval_start, start_rows
from ..services.exports import forecast_export
from ..services.kentpark_candidate import candidate_preview
from ..services.model_test import preview_model

router = APIRouter(tags=['Tahminler'])
PositiveId = Annotated[int, Path(gt=0)]


@router.post('/forecasts', status_code=201)
def create_forecast(body: ForecastCreate, request: Request, response: Response):
    result = request.app.state.forecasts.create(body)
    if result['is_fallback']:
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
        if run['source'] != 'historical':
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


@router.get('/forecasts/{run_id}/kentpark-candidate')
def preview_kentpark_candidate(run_id: PositiveId, request: Request):
    forecast = request.app.state.runs.get(run_id)
    meter_rows = request.app.state.actuals.list(forecast['run']['site_id'])
    result = candidate_preview(forecast, meter_rows)
    return {**result, 'hourly': start_rows(result['hourly'])}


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
