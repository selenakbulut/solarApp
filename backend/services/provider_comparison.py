from collections import defaultdict

from ..errors import NotFoundError
from ..repositories.forecasts import PARAMETERS
from ..repositories.sites import LOSS_COLUMNS
from .comparison import metrics, production_day
from .kentpark_candidate import success_percent


def _score(prediction, actual):
    if actual is None:
        return {'success_percent': None, 'error_kwh': None, 'direction': None}
    error = prediction - actual
    direction = 'high' if error > 0 else 'low' if error < 0 else 'exact'
    return {'success_percent': success_percent(prediction, actual),
            'error_kwh': error, 'direction': direction}


def _comparison_row(predictions, actual):
    scores = {}
    for provider, value in predictions.items():
        scores[f'{provider}_kwh'] = value
        scores.update({f'{provider}_{key}': result for key, result in _score(value, actual).items()})
    return {'actual_energy_kwh': actual, **scores}


def compare_provider_production(forecast, visual_rows, meter_rows):
    if {row['forecast_time'] for row in visual_rows} != {row['forecast_time'] for row in forecast['hourly']}:
        raise NotFoundError('Bu kayıt için iki sağlayıcının saatlik üretim sonuçları bulunamadı.')
    return _compare_runs(forecast, visual_rows, meter_rows, ('open_meteo', 'visual_crossing'))


def compare_saved_models(forecast, visual_rows, meter_rows, baseline_rows):
    saved = compare_provider_production(forecast, visual_rows, meter_rows)
    saved['physical'] = None
    if not baseline_rows:
        return saved
    versions = {row['model_version'] for row in baseline_rows}
    expected = {row['forecast_time'] for row in forecast['hourly']}
    hours = {}
    for source in ('open_meteo', 'visual_crossing'):
        hours[source] = [row for row in baseline_rows if row['provider'] == source]
        if {row['forecast_time'] for row in hours[source]} != expected or len(versions) != 1:
            raise ValueError('Kayıtlı temel model saatleri veya sürümü tutarsız.')
    base = compare_provider_production(
        {**forecast, 'hourly': hours['open_meteo']}, hours['visual_crossing'], meter_rows,
    )
    base['model_version'] = versions.pop()
    for scope in ('hourly', 'daily'):
        for original, adjusted in zip(base[scope], saved[scope]):
            for source in hours:
                key = f'{source}_error_kwh'
                adjusted[f'{source}_gain_kwh'] = (
                    abs(original[key]) - abs(adjusted[key]) if original[key] is not None else None
                )
    saved['physical'] = base
    return saved


def compare_historical_production(archive, prediction, meter_rows):
    if archive['metadata']['source'] != 'historical' or prediction['metadata']['source'] not in (
        'previous_day1', 'forecast',
    ):
        raise ValueError('Bir arşiv hesabı ve bir geçmiş hava tahmini veya kayıtlı ileri tahmin seçin.')
    if any(archive['run'][key] != prediction['run'][key]
           for key in ('site_id', 'model_version', *PARAMETERS, *LOSS_COLUMNS)) or any(
        archive['metadata'].get(key) != prediction['metadata'].get(key)
        for key in ('latitude', 'longitude', 'timezone')
    ) or any((archive['assumptions'] or {}).get(key) != (prediction['assumptions'] or {}).get(key)
             for key in ('temperature_coefficient', 'annual_degradation', 'dc_loss', 'ac_loss')):
        raise ValueError('İki kaydın sahası, model sürümü ve santral ayarları aynı olmalı.')
    result = _compare_runs(archive, prediction['hourly'], meter_rows, ('archive', 'prediction'))
    if not result['hourly']:
        raise ValueError('İki kaydın ortak üretim saati bulunamadı.')
    result['prediction_source'] = prediction['metadata']['source']
    result['prediction_created_at'] = prediction['run']['created_at']
    return result


def _compare_runs(forecast, other_hours, meter_rows, labels):
    primary, secondary = labels
    other = {row['forecast_time']: row['predicted_energy_kwh'] for row in other_hours}
    actual = {row['production_time']: row['actual_energy_kwh'] for row in meter_rows}
    hourly = []
    days = defaultdict(list)
    for row in forecast['hourly']:
        stamp = row['forecast_time']
        if stamp not in other:
            continue
        item = {'forecast_time': stamp, **_comparison_row(
            {primary: row['predicted_energy_kwh'], secondary: other[stamp]}, actual.get(stamp),
        )}
        hourly.append(item)
        days[production_day(stamp)].append(item)
    daily = []
    for day, rows in days.items():
        matched = [row for row in rows if row['actual_energy_kwh'] is not None]
        counted = matched or rows
        daily.append({'date': day, 'matched_hours': len(matched), 'forecast_hours': len(rows),
                      **_comparison_row(
                          {label: sum(row[f'{label}_kwh'] for row in counted) for label in labels},
                          sum(row['actual_energy_kwh'] for row in matched) if matched else None,
                      )})
    run = forecast['run']
    capacity = run['panel_count'] * run['panel_power_wp'] / 1000
    matched = [row for row in hourly if row['actual_energy_kwh'] is not None]
    return {'run_id': run['id'], 'model_version': run['model_version'], 'hourly': hourly, 'daily': daily,
            'metrics': {provider: metrics([
                {**row, 'predicted_energy_kwh': row[f'{provider}_kwh']} for row in matched
            ], capacity) for provider in labels}}
