"""Read-only comparison using the inputs frozen with each forecast."""
from datetime import datetime, timedelta
from functools import partial

from ..model import calculate_production
from ..repositories.sites import LOSS_COLUMNS
from .hour_labels import interval_start
from .kentpark_candidate import is_kentpark
from .production_adjustments import hourly_energy_factor
from .solar import interval_solar_context, solar_noon_on_date

HOUR = timedelta(hours=1)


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
        return base * 0.75, 'Bulutlu sabah ×0,75'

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
                return 0.80 * min(base, 375) + 0.25 * max(base - 375, 0), 'Kademeli gün batımı'
    return base, 'Temel hesap'


def preview_model(forecast, actuals, *, noon_trial=False):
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
        candidate, rule = kentpark_hour(end, weather, site, energy, noon_trial)
        stamp = row['forecast_time']
        result.append({'forecast_time': interval_start(stamp), 'predicted_energy_kwh': row['predicted_energy_kwh'],
                       'candidate_kwh': candidate, 'actual_energy_kwh': meter.get(stamp), 'rule': rule,
                       'tilted_radiation': row['tilted_radiation'], 'cloud_cover': row['cloud_cover'],
                       'precipitation_mm': row['precipitation_mm'], 'wind_speed': row['wind_speed']})
    return {'available': True, 'profile': 'Kentpark', 'hourly': result}
