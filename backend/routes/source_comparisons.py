from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Request

from ..schemas import SourceComparisonCreate

router = APIRouter(tags=['Kaynak karşılaştırması'])
PositiveId = Annotated[int, Path(gt=0)]
Mode = Literal['live', 'historical_weather', 'historical_forecast']


@router.post('/source-comparisons', status_code=201)
def create_source_comparison(body: SourceComparisonCreate, request: Request):
    """Seçilen kaynaklardan fiziksel ve optimize üretimi hesaplar, kullanılan modellerle kaydeder."""
    return request.app.state.source_comparisons.create(body)


@router.get('/source-comparisons/{comparison_id}')
def get_source_comparison(comparison_id: PositiveId, request: Request):
    """Kayıtlı karşılaştırmayı güncel sayaç verisiyle yeniden puanlar."""
    return request.app.state.source_comparisons.get(comparison_id)


@router.get('/sites/{site_id}/source-comparisons')
def list_source_comparisons(site_id: PositiveId, request: Request, mode: Mode | None = None,
                          lead_days: Annotated[int | None, Query(ge=1, le=7)] = None):
    return request.app.state.source_comparisons.list(site_id, mode, lead_days)

