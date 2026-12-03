"""Read-only comparison using the inputs frozen with each forecast."""
from datetime import datetime, timedelta
from functools import partial
from itertools import groupby

from ..model import calculate_production
from ..repositories.sites import LOSS_COLUMNS
from .hour_labels import interval_start
from .kentpark_candidate import is_kentpark, success_percent
from .production_adjustments import hourly_energy_factor
from .solar import interval_solar_context, solar_noon_on_date

HOUR = timedelta(hours=1)


MORNING_RULE = 'Bulutlu sabah ×0,75'
SUNSET_RULE = 'Kademeli gün batımı'


def kentpark_hour(end, weather, site, energy, noon_trial):
    row = weather[end]
    radiation, cloud, air = row['tilted_radiation'], row['cloud_cover'], row['temperature']
    if radiation is None or air is None or cloud is None:
        return None, 'Kayıtlı saatlik hava eksik'

    # Keep the physical temperature response and general irradiance adjustments.
    factor = hourly_energy_factor(site, end, weather, use_air_temperature=False)
    base = energy(radiation, air)[0] * factor
    if radiation == 0:
        return base, 'Işınım sıfır'

    location = (site['latitude'], site['longitude'], site['timezone'])
    midpoint = end - HOUR / 2
    noon = solar_noon_on_date(midpoint.date(), *location).replace(tzinfo=None)
    if midpoint < noon - 2 * HOUR and radiation >= 300 and cloud >= 60:
        return base * 0.75, MORNING_RULE

    following = weather.get(end + HOUR, {}).get('tilted_radiation')
    if noon_trial and abs(midpoint - noon) <= 2 * HOUR and cloud >= 80 and radiation < 200:
        previous = weather.get(end - HOUR, {}).get('tilted_radiation')
        if previous is not None and following is not None and previous < radiation < following:
            blended = 0.75 * radiation + 0.25 * following
            return energy(blended, air)[0] * factor, 'Öğle ışınım denemesi'

    if midpoint > noon:
        solar = interval_solar_context(row['weather_time'], *location)
        height = solar['midpoint_solar_elevation_deg']
        if solar['sun_is_descending'] and solar['sun_above_horizon_fraction'] > 0 and height <= 12:
            if following is None:
                return base, 'Temel hesap · sonraki ışınım eksik'
            if following < radiation:
                if height <= 0 and radiation <= 15 and following == 0:
                    return 0.0, 'Son aydınlık saat'
                # Both irradiances are forecasts frozen in this run.
                remaining_light_ratio = max(0.0, following) / radiation
                low_band = 0.80 * min(base, 375)
                high_band = 0.25 * max(base - 375, 0) * remaining_light_ratio
                return low_band + high_band, SUNSET_RULE
    return base, 'Temel hesap'


def daily_scores(hourly):
    daily = []
    for date, group in groupby(hourly, key=lambda row: row['forecast_time'][:10]):
        hours = list(group)
        matched = [row for row in hours if row['success_percent'] is not None]
        candidate = actual = None
        if matched:
            candidate = sum(row['candidate_kwh'] for row in matched)
            actual = sum(row['actual_energy_kwh'] for row in matched)
        elif all(row['candidate_kwh'] is not None for row in hours):
            candidate = sum(row['candidate_kwh'] for row in hours)
        daily.append({'date': date, 'candidate_kwh': candidate, 'actual_energy_kwh': actual,
                      'success_percent': success_percent(candidate, actual),
                      'matched_hours': len(matched), 'forecast_hours': len(hours)})
    return daily


def afternoon_candidate(end, weather, site, energy, current, rule, trial):
    row = weather[end]
    following = weather.get(end + HOUR, {}).get('tilted_radiation')
    if following is None or following >= row['tilted_radiation']:
        return current, rule
    solar = interval_solar_context(row['weather_time'], site['latitude'], site['longitude'], site['timezone'])
    if not solar['sun_is_descending'] or not 12 < solar['midpoint_solar_elevation_deg'] <= 20:
        return current, rule
    if trial == 'fixed':
        return current * 0.65, 'Alçalan güneş ×0,65'
    following_energy = energy(following, row['temperature'])[0]
    return current + 0.65 * min(0, following_energy - current), 'Alçalan güneş · sonraki ışınım'


KENTPARK_AUTOMATIC_MODEL_VERSION = 'v2.1-kentpark-auto'
KENTPARK_AUTOMATIC_OPTIONS = {
    'noon_trial': True,
    'afternoon_trial': 'fixed',
    'morning_ramp': True,
    'sunset_ramp': True,
}


def evaluate_kentpark_hour(end, weather, site, energy, *, noon_trial=False,
                           afternoon_trial='off', morning_ramp=False, sunset_ramp=False):
    row = weather[end]
    candidate, rule = kentpark_hour(end, weather, site, energy, noon_trial)
    reference = candidate
    if afternoon_trial != 'off' and candidate is not None:
        candidate, rule = afternoon_candidate(end, weather, site, energy, candidate, rule, afternoon_trial)
    trial_reference = candidate
    if morning_ramp and rule == MORNING_RULE:
        radiation = row['tilted_radiation']
        discount = 0.25 * min(1.0, (radiation - 300) / 300)
        candidate = candidate / 0.75 * (1 - discount)
        rule = 'Kademeli sabah indirimi'
    elif sunset_ramp and rule == SUNSET_RULE:
        light_ratio = weather[end + HOUR]['tilted_radiation'] / row['tilted_radiation']
        candidate -= min(candidate, 300) * 0.65 * (1 - light_ratio)
        rule = 'Sonraki ışınıma göre gün batımı'
    return candidate, rule, reference, trial_reference


def preview_model(forecast, actuals, *, noon_trial=False, afternoon_trial='off',
                  morning_ramp=False, sunset_ramp=False):
    run, meta = forecast['run'], forecast['metadata']
    if run['site_id'] != 13:
        return {'available': False, 'reason': 'Bu saha için tanımlı test kuralı bulunmuyor.'}
    if any(meta.get(key) is None for key in ('latitude', 'longitude', 'timezone')):
        return {'available': False, 'reason': 'Bu sürümde kayıtlı konum veya saat dilimi eksik.'}
    site = dict(meta, id=run['site_id'])
    if not is_kentpark(site):
        return {'available': False, 'reason': 'Bu sürümün konumu Kentpark ile eşleşmiyor.'}
    assumptions = forecast['assumptions'] or {}
    if (assumptions.get('temperature_coefficient') is None or
            any(run.get(key) is None for key in ('panel_count', 'panel_power_wp', 'ac_power_kw', 'site_age_years'))):
        return {'available': False, 'reason': 'Bu sürümde kayıtlı üretim parametreleri eksik.'}
    energy = partial(calculate_production, dc_power_kwp=run['panel_count'] * run['panel_power_wp'] / 1000,
                     inverter_power_kw=run['ac_power_kw'], panel_age_years=run['site_age_years'],
                     temperature_coefficient=assumptions['temperature_coefficient'],
                     **{key: run[key] for key in LOSS_COLUMNS})
    weather = {datetime.fromisoformat(row['forecast_time']): dict(row, weather_time=row['forecast_time'])
               for row in forecast['hourly']}
    meter = {row['production_time']: row['actual_energy_kwh'] for row in actuals}
    result = []
    for end, row in weather.items():
        candidate, rule, reference, trial_reference = evaluate_kentpark_hour(
            end, weather, site, energy, noon_trial=noon_trial, afternoon_trial=afternoon_trial,
            morning_ramp=morning_ramp, sunset_ramp=sunset_ramp,
        )
        stamp = row['forecast_time']
        actual = meter.get(stamp)
        result.append({'forecast_time': interval_start(stamp), 'predicted_energy_kwh': row['predicted_energy_kwh'],
                       'trial_reference_kwh': trial_reference, 'candidate_kwh': candidate, 'reference_kwh': reference, 'actual_energy_kwh': actual, 'rule': rule,
                       'success_percent': success_percent(candidate, actual) if candidate is not None else None,
                       'temperature': row['temperature'], 'shortwave_radiation': row['shortwave_radiation'],
                       'tilted_radiation': row['tilted_radiation'], 'cloud_cover': row['cloud_cover'],
                       'precipitation_mm': row['precipitation_mm'], 'wind_speed': row['wind_speed'],
                       **{key: row.get(key) for key in ('snowfall', 'snow_depth', 'rain', 'dew_point_2m')}})
    return {'available': True, 'profile': 'Kentpark', 'hourly': result, 'daily': daily_scores(result)}
