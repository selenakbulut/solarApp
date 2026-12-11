"""Kaynak karşılaştırmasının hesap ve puanlama kısmı.

- Eğik ışınım: kaynak kendi GTI'sini veriyorsa (Open-Meteo) doğrudan kullanılır;
  vermiyorsa (Visual Crossing, MET Norway) GHI'den Erbs/Hay–Davies ile hesaplanır.
- Her kaynak için iki üretim hesaplanır ve ayrı puanlanır:
    fiziksel  -> physical-v1 (model.calculate_production)
    optimize  -> sahanın kayıtlı modeli: Kentpark'ta otomatik kurallar, diğer sahalarda
                 genel saatlik düzeltmeler (projedeki calculate_hourly_forecast ile aynı)
- Uygulamada 12:00 etiketi 12:00–12:59 üretimidir (sahanın yerel saati, aralık başlangıcı).
  İçeride saatler UTC tutulur; ekrana yerel başlangıç etiketi verilir.
"""
from collections import defaultdict
from functools import partial
from zoneinfo import ZoneInfo

from ..model import calculate_production
from ..time_axis import HOUR, parse_utc
from .comparison import metrics
from .forecasts import calculate_hourly_forecast
from .kentpark_candidate import is_kentpark, success_percent
from .model_test import KENTPARK_AUTOMATIC_MODEL_VERSION
from .panel_irradiance import plane_irradiance_utc
from .production_adjustments import GENERAL_MODEL_VERSION
from .solar import solar_elevation

PHYSICAL_MODEL = 'physical-v1'
TRANSPOSITION_MODEL = 'erbs-hay-davies-v1'
KINDS = ('physical', 'optimized')


def optimized_model_version(site):
    return KENTPARK_AUTOMATIC_MODEL_VERSION if is_kentpark(site) else GENERAL_MODEL_VERSION


def energy_function(site, losses, temperature_coefficient):
    dc_kwp = site['panel_count'] * site['panel_power_wp'] / 1000
    return partial(
        calculate_production, dc_power_kwp=dc_kwp, inverter_power_kw=site['ac_power_kw'],
        panel_age_years=site['site_age_years'], temperature_coefficient=temperature_coefficient,
        **(losses or {}),
    )


def local_start(hour_start, tz_name):
    """'2026-12-01T09:00Z' -> ('2026-12-01T12:00', '+03:00'): 12:00 = 12:00–12:59."""
    local = parse_utc(hour_start).astimezone(ZoneInfo(tz_name))
    return local.strftime('%Y-%m-%dT%H:%M'), local.isoformat()[-6:]


def _legacy_end_label(hour_start, tz_name):
    """Projedeki optimize model yerel, aralık SONU etiketiyle çalışır."""
    end = parse_utc(hour_start) + HOUR
    return end.astimezone(ZoneInfo(tz_name)).strftime('%Y-%m-%dT%H:%M')


def plane_of_array(rows, site):
    """Her satıra 'poa' ve 'poa_source' ekler."""
    missing = [row for row in rows if row.get('provider_gti') is None]
    computed = {row['hour_start']: row['poa'] for row in plane_irradiance_utc(missing, site)} if missing else {}
    result = []
    for row in rows:
        if row.get('provider_gti') is not None:
            result.append({**row, 'poa': row['provider_gti'], 'poa_source': 'provider_gti'})
        else:
            result.append({**row, 'poa': computed[row['hour_start']], 'poa_source': TRANSPOSITION_MODEL})
    return result


def production_rows(rows, site, energy):
    """Fiziksel ve optimize üretim. Dönüş: (satırlar, atlanan saat sayısı)."""
    legacy, seen, skipped = [], set(), 0
    for row in plane_of_array(rows, site):
        label = _legacy_end_label(row['hour_start'], site['timezone'])
        if label in seen:
            # Yaz saati uygulayan sahada Ekim'de tekrar eden yerel saat; optimize model
            # yerel etiketle çalıştığı için ikinci görünüm hesaplanamaz.
            skipped += 1
            continue
        seen.add(label)
        legacy.append({**row, 'weather_time': label, 'tilted_radiation': row['poa'],
                       'shortwave_radiation': row['ghi']})
    hourly = calculate_hourly_forecast(site, [row['weather_time'] for row in legacy], legacy,
                                       energy, is_kentpark(site))
    result = [{**row, 'physical_kwh': row['physical_energy_kwh'], 'optimized_kwh': row['predicted_energy_kwh']}
              for row in hourly]
    return result, skipped


WEATHER_KEYS = ('ghi', 'provider_gti', 'temperature', 'cloud_cover', 'wind_speed', 'precipitation_mm')


def weather_changed(previous, current, digits=3):
    """previous/current: {kaynak: [satırlar]}. Ortak kaynaklarda hava verisi farklı mı?

    - Önceki kayıtta olmayan bir kaynak veya saat geldiyse: değişti.
    - Bu çekimde hata veren kaynak (öncekinde var, şimdi yok) değişiklik sayılmaz.
    - Geçen saatler zaten istenmediği için yalnızca ortak saatler karşılaştırılır.
    """
    for provider, rows in current.items():
        if provider not in previous:
            return True
        before = {row['hour_start']: row for row in previous[provider]}
        for row in rows:
            old = before.get(row['hour_start'])
            if old is None:
                return True
            for key in WEATHER_KEYS:
                new_value, old_value = row.get(key), old.get(key)
                if (new_value is None) != (old_value is None):
                    return True
                if new_value is not None and round(new_value, digits) != round(old_value, digits):
                    return True
    return False


def is_daylight(hour_start, latitude, longitude):
    start = parse_utc(hour_start)
    return any(solar_elevation(start + step, latitude, longitude) > 0
               for step in (HOUR * 0, HOUR / 2, HOUR))


def forecast_table(site, provider_rows):
    """Gerçek üretim olmadan da gösterilebilen tahmin tablosu (tüm saatler)."""
    by_provider = {name: {row['hour_start']: row for row in rows} for name, rows in provider_rows.items()}
    stamps = sorted(set().union(*(set(values) for values in by_provider.values()))) if by_provider else []
    table = []
    for stamp in stamps:
        label, offset = local_start(stamp, site['timezone'])
        item = {'forecast_time': label, 'utc_offset': offset, 'hour_start_utc': stamp}
        for name, values in by_provider.items():
            row = values.get(stamp)
            for kind in KINDS:
                item[f'{name}_{kind}_kwh'] = row[f'{kind}_kwh'] if row else None
        table.append(item)
    return table


def score(site, provider_rows, actuals):
    """provider_rows: {kaynak: production_rows çıktısı}, actuals: {hour_start UTC: kWh}.

    Yalnızca tüm kaynakların verisi ve gerçek üretimi olan gündüz saatleri puanlanır.
    """
    capacity = site['panel_count'] * site['panel_power_wp'] / 1000
    zone = site['timezone']
    by_provider = {name: {row['hour_start']: row for row in rows} for name, rows in provider_rows.items()}
    available = set.intersection(*(set(values) for values in by_provider.values())) if by_provider else set()
    common = sorted(stamp for stamp in available
                    if actuals.get(stamp) is not None
                    and is_daylight(stamp, site['latitude'], site['longitude']))

    hourly, pairs = [], defaultdict(list)
    days = defaultdict(lambda: defaultdict(float))
    for stamp in common:
        actual = actuals[stamp]
        label, offset = local_start(stamp, zone)
        item = {'forecast_time': label, 'utc_offset': offset, 'hour_start_utc': stamp, 'actual_kwh': actual}
        day = days[label[:10]]
        day['actual_kwh'] += actual
        day['hours'] += 1
        for name, values in by_provider.items():
            for kind in KINDS:
                value = values[stamp][f'{kind}_kwh']
                key = f'{name}_{kind}'
                item[f'{key}_kwh'] = value
                item[f'{key}_success_percent'] = success_percent(value, actual)
                day[f'{key}_kwh'] += value
                pairs[(kind, name)].append({'predicted_energy_kwh': value, 'actual_energy_kwh': actual})
        hourly.append(item)

    daily = []
    for date, values in sorted(days.items()):
        row = {'date': date, 'hours': int(values['hours']), 'actual_kwh': values['actual_kwh']}
        for name in by_provider:
            for kind in KINDS:
                key = f'{name}_{kind}'
                row[f'{key}_kwh'] = values[f'{key}_kwh']
                row[f'{key}_success_percent'] = success_percent(values[f'{key}_kwh'], values['actual_kwh'])
        daily.append(row)

    return {
        'common_hours': len(common),
        'metrics': {kind: {name: metrics(pairs[(kind, name)], capacity) for name in by_provider}
                    for kind in KINDS},
        'hourly': hourly,
        'daily': daily,
    }
