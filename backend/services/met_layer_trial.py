"""Frozen Kentpark experiment. Candidate calculation accepts no meter input."""
from datetime import datetime, timedelta
from functools import partial
from zoneinfo import ZoneInfo

from ..errors import NotFoundError
from ..model import calculate_production
from ..repositories.sites import LOSS_COLUMNS
from .hour_labels import start_rows
from .kentpark_candidate import is_kentpark
from .met_norway import precipitation_details
from .model_test import evaluate_kentpark_hour, KENTPARK_AUTOMATIC_OPTIONS, KENTPARK_AUTOMATIC_MODEL_VERSION
from .panel_irradiance import estimate_panel_irradiance
from .provider_comparison import compare_hourly_sources

VERSION = 'kentpark-met-layers-v1'
# Experimental attenuation at full cover. Fixed before scoring; not fitted to production.
LAYER_FACTORS = {'cloud_low': 0.85, 'cloud_medium': 0.70, 'cloud_high': 0.40}


def layer_ghi(row):
    layers = [row.get(key) for key in LAYER_FACTORS]
    ghi = row['shortwave_radiation']
    if any(v is None or not 0 <= v <= 100 for v in layers):
        return ghi, 'Eksik katman · toplam bulut hesabı'
    if sum(layers) == 0:
        return ghi, 'Katman örtüsü sıfır · toplam bulut hesabı'
    attenuation = sum(row[key] * factor for key, factor in LAYER_FACTORS.items()) / sum(layers)
    cover = (row['cloud_cover'] / 100) ** 3.4
    # Replace the baseline attenuation at hourly-mean cover, retaining the
    # original minute-integrated geometry and the site's total cloud fraction.
    return ghi * (1 - attenuation * cover) / (1 - 0.75 * cover), 'Katman ağırlıklı'


def build_trial(site, weather, labels, energy):
    candidate = []
    for row in weather:
        ghi, method = layer_ghi(row)
        candidate.append(dict(row, shortwave_radiation=ghi, layer_method=method))
    tilted = estimate_panel_irradiance(candidate, site)
    by_end = {datetime.fromisoformat(row['weather_time']): row for row in tilted}
    rows = []
    for stamp in labels:
        end = datetime.fromisoformat(stamp)
        row = by_end[end]
        value, rule, _, _ = evaluate_kentpark_hour(end, by_end, site, energy, **KENTPARK_AUTOMATIC_OPTIONS)
        rows.append(dict(row, forecast_time=stamp, predicted_energy_kwh=value, rule=rule))
    return rows


def layer_test(runs, actuals, run_id, *, create=False):
    forecast = runs.get(run_id, snapshot_only=True)
    run, meta = forecast['run'], forecast['metadata']
    site = {**run, **meta, 'id': run['site_id']}
    if run['model_version'] != KENTPARK_AUTOMATIC_MODEL_VERSION or not is_kentpark(site):
        raise NotFoundError('Bu test Kentpark otomatik modelinin MET Norway kayıtları içindir.')
    baseline = [r for r in runs.provider_results(run_id) if r['provider'] == 'met_norway']
    if not baseline:
        raise NotFoundError('Kayıtta MET Norway tahmini bulunamadı.')
    trial = runs.met_trial(run_id, VERSION)
    if create and not trial:
        snapshot = next(s for s in runs.weather_snapshots(run_id) if s['provider'] == 'met_norway')
        weather = snapshot['hourly']
        # Older snapshots have the numerical rain total but not the weather symbol.
        if any('weather_symbol' not in row for row in weather):
            payload = runs.met_raw_weather(run_id)
            periods = {}
            for entry in (payload or {}).get('properties', {}).get('timeseries', []):
                period = entry['data'].get('next_1_hours')
                if period:
                    end = datetime.fromisoformat(entry['time'].replace('Z', '+00:00')) + timedelta(hours=1)
                    stamp = end.astimezone(ZoneInfo(site['timezone'])).replace(tzinfo=None).isoformat(timespec='minutes')
                    periods[stamp] = precipitation_details(period)
            weather = [{**row, **periods.get(row['weather_time'], {})} for row in weather]
        energy = partial(calculate_production, dc_power_kwp=run['panel_count'] * run['panel_power_wp'] / 1000,
                         inverter_power_kw=run['ac_power_kw'], panel_age_years=run['site_age_years'],
                         temperature_coefficient=forecast['assumptions']['temperature_coefficient'],
                         **{k: run[k] for k in LOSS_COLUMNS})
        rows = build_trial(site, weather, [r['forecast_time'] for r in baseline], energy)
        runs.save_met_trial(run_id, VERSION, rows)
        trial = runs.met_trial(run_id, VERSION)
    if not trial:
        return {'ready': False}
    created, rows = trial
    result = compare_hourly_sources(forecast, {'baseline': baseline, 'candidate': rows}, actuals.list(run['site_id']))
    by_time = {r['forecast_time']: r for r in rows}
    for item in result['hourly']:
        row = by_time[item['forecast_time']]
        for k in ('cloud_cover', *LAYER_FACTORS, 'layer_method', 'shortwave_radiation', 'tilted_radiation',
                  'rule', 'weather_symbol', 'precipitation_type', 'precipitation_mm', 'snowfall', 'snow_depth'):
            item[k] = row.get(k)
    return dict(result, hourly=start_rows(result['hourly']), ready=True, version=VERSION, created_at=created)
