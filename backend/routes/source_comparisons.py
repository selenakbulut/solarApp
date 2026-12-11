from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Request, Response

from ..schemas import SourceComparisonCreate

router = APIRouter(tags=['Kaynak karşılaştırması'])
PositiveId = Annotated[int, Path(gt=0)]
Mode = Literal['live', 'historical_weather', 'historical_forecast']


@router.post('/source-comparisons', status_code=201)
def create_source_comparison(body: SourceComparisonCreate, request: Request, response: Response):
    """Seçilen kaynaklardan fiziksel ve optimize üretimi hesaplar, kullanılan modellerle kaydeder.

    only_if_changed=true ise hava verisi son kayıtla aynıysa kayıt oluşturulmaz ve 200 döner.
    """
    result = request.app.state.source_comparisons.create(body)
    if not result['saved']:
        response.status_code = 200
    return result


@router.get('/source-comparisons/{comparison_id}')
def get_source_comparison(comparison_id: PositiveId, request: Request):
    """Kayıtlı karşılaştırmayı güncel sayaç verisiyle yeniden puanlar."""
    return request.app.state.source_comparisons.get(comparison_id)


@router.get('/sites/{site_id}/source-comparisons')
def list_source_comparisons(site_id: PositiveId, request: Request, mode: Mode | None = None,
                          lead_days: Annotated[int | None, Query(ge=1, le=7)] = None):
    return request.app.state.source_comparisons.list(site_id, mode, lead_days)

