from typing import Annotated

from fastapi import APIRouter, Path, Request

from ..schemas import ActualImport
from ..services.hour_labels import interval_start, start_rows

router = APIRouter(tags=['Gerçek üretim ve karşılaştırma'])


@router.get('/sites/{site_id}/actuals')
def actuals(site_id: Annotated[int, Path(gt=0)], request: Request):
    return start_rows(request.app.state.actuals.list(site_id), 'production_time')


@router.post('/actuals/import')
def import_actuals(body: ActualImport, request: Request):
    result = request.app.state.actuals.save(body)
    return {**result, 'timestamp_semantics': 'interval_start'}


@router.get('/forecasts/{run_id}/comparison')
def comparison(run_id: Annotated[int, Path(gt=0)], request: Request):
    result = request.app.state.comparison.actual_comparison(run_id)
    return {**result, 'hourly': start_rows(result['hourly']),
            'missing_actual_hours': [interval_start(stamp) for stamp in result['missing_actual_hours']]}
