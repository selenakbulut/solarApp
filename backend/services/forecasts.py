from datetime import datetime, timedelta
from functools import partial
import math
from zoneinfo import ZoneInfo

from ..errors import NotFoundError, QuotaError, WeatherError
from ..model import calculate_cell_temperature, calculate_production
from ..repositories.forecasts import ForecastRepository, PARAMETERS
from ..repositories.sites import SiteRepository
from .met_layer_trial import VERSION as MET_TRIAL_VERSION, build_trial
from .kentpark_candidate import is_kentpark
from .model_test import (
    KENTPARK_AUTOMATIC_MODEL_VERSION,
    KENTPARK_AUTOMATIC_OPTIONS,
    evaluate_kentpark_hour,
)
from .production_adjustments import GENERAL_MODEL_VERSION, hourly_energy_factor
from .change_detection import FORECAST_WEATHER_KEYS, rows_changed
from .timezones import site_timezone


LOSS_KEYS = ('soiling_loss', 'reflection_loss', 'mismatch_loss', 'dc_cable_loss', 'ac_cable_loss',
             'transformer_loss', 'shading_loss', 'availability_loss', 'snow_loss')


def interval_labels(start_date, end_date):
    start = datetime.combine(start_date, datetime.min.time())
    count = ((end_date - start_date).days + 1) * 24
    return [(start + timedelta(hours=i + 1)).strftime('%Y-%m-%dT%H:%M') for i in range(count)]


def calculate_hourly_forecast(site, expected, weather, calculate_energy, kentpark_automatic):
    hourly = []
    weather_by_end = {datetime.fromisoformat(row['weather_time']): row for row in weather}
    for stamp in expected:
        hour_end = datetime.fromisoformat(stamp)
        row = weather_by_end[hour_end]
        energy, clipping = calculate_energy(row['tilted_radiation'], row['temperature'])
        physical_energy = energy
        candidate = None
        if kentpark_automatic:
            candidate, _, _, _ = evaluate_kentpark_hour(
                hour_end, weather_by_end, site, calculate_energy, **KENTPARK_AUTOMATIC_OPTIONS,
            )
        if candidate is not None:
            energy = candidate
        elif energy > 0:
            energy *= hourly_energy_factor(site, hour_end, weather_by_end)
        hourly.append({**row, 'forecast_time': row['weather_time'],
                       'physical_energy_kwh': physical_energy, 'predicted_energy_kwh': energy, 'clipping_loss_kwh': clipping,
                       'cell_temperature': calculate_cell_temperature(row['tilted_radiation'], row['temperature'])})
    return hourly


class ForecastService:
    def __init__(self, settings, weather):
        self.sites = SiteRepository(settings.db_path)
        self.runs = ForecastRepository(settings.db_path)
        self.weather = weather

    def _unchanged_run(self, site, request, expected, weather, extra, losses):
        """Aynı türdeki ve istenen saatleri kapsayan son tahminle hava verisi ve ayarlar aynıysa
        o tahmini döndürür. Saat kapsamına bakılır; böylece bugün ve yarın için ayrı ayrı (ör. iki
        toplama script'iyle) tahmin oluşturulduğunda kayıtlar birbirini "değişti" saymaz."""
        previous_run = next((run for run in self.runs.list(site['id'])
                             if run['source'] == request.source and run['first_time'] and run['last_time']
                             and run['first_time'] <= expected[0] and run['last_time'] >= expected[-1]), None)
        if previous_run is None:
            return None
        if any(previous_run[key] != site[key] for key in PARAMETERS):
            return None
        if any(previous_run[key] != (losses[key] if losses else None) for key in LOSS_KEYS):
            return None
        stored = self.runs.get(previous_run['id'])
        if (stored['assumptions'] or {}).get('temperature_coefficient') != request.temperature_coefficient:
            return None
        wanted = set(expected)
        current = {'open_meteo': [row for row in weather if row['weather_time'] in wanted]}
        for snapshot in extra:
            current[snapshot['provider']] = [row for row in snapshot['hourly'] if row['weather_time'] in wanted]
        try:
            previous = {item['provider']: item['hourly'] for item in self.runs.weather_snapshots(previous_run['id'])}
        except NotFoundError:
            previous = {}
        previous.setdefault('open_meteo', [{**row, 'weather_time': row['forecast_time']} for row in stored['hourly']])
        if rows_changed(previous, current, time_key='weather_time', keys=FORECAST_WEATHER_KEYS):
            return None
        stored['is_fallback'] = False
        stored['unchanged'] = True
        stored['warning'] = (f"Hava verisi #{previous_run['id']} kaydından beri değişmedi; "
                             'yeni kayıt oluşturulmadı, en son tahmin gösteriliyor.')
        return stored

    def create(self, request):
        site = self.sites.get(request.site_id)
        for key in PARAMETERS:
            value = getattr(request, key)
            if value is not None:
                site[key] = value

        if any(site[key] is None for key in PARAMETERS):
            raise ValueError("Santralin teknik bilgileri eksik.")
        if any(not math.isfinite(site[key]) for key in PARAMETERS):
            raise ValueError("Santralin teknik bilgileri geçersiz.")
        if site['panel_count'] <= 0 or site['panel_power_wp'] <= 0 or site['ac_power_kw'] <= 0:
            raise ValueError("Panel sayısı ve kurulu güçler pozitif olmalı.")
        dc_power = site['panel_count'] * site['panel_power_wp'] / 1000
        if not 0.8 <= dc_power / site['ac_power_kw'] <= 1.5:
            raise ValueError("DC/AC oranı 0.8–1.5 arasında olmalı.")
        site['timezone'] = site_timezone(site)
        local_now = self.weather.clock().astimezone(ZoneInfo(site['timezone'])).replace(tzinfo=None)
        today = local_now.date()
        if request.source != 'forecast':
            start, end = request.start_date, request.end_date
            if end >= today - timedelta(days=1):
                raise ValueError("Arşiv hesabında bitiş en geç önceki günün bir gün öncesi olmalı.")
        elif request.start_date is not None:
            start, end = request.start_date, request.end_date
            if start < today or end > today + timedelta(days=7):
                raise ValueError("İleri tahmin tarihleri bugün ile 7 gün sonrası arasında olmalı.")
        else:
            start = today + timedelta(days=1)
            end = today + timedelta(days=request.forecast_days)
        weather_hours = interval_labels(start, end)
        expected = weather_hours
        if request.source == 'forecast' and start == today:
            first_interval = local_now.replace(minute=0, second=0, microsecond=0)
            if first_interval < local_now:
                first_interval += timedelta(hours=1)
            first_label = (first_interval + timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M')
            expected = [stamp for stamp in weather_hours if stamp >= first_label]
            if not expected:
                raise ValueError("Seçilen tarihte henüz başlamamış saatlik aralık kalmadı.")
        losses = self.sites.losses(site['id'])
        compare_providers = request.compare_weather_providers
        refresh_weather = request.refresh_weather or compare_providers or request.include_met_norway
        try:
            weather, cache_source = self.weather.ensure_hours(
                site, request.source, weather_hours, refresh_weather=refresh_weather,
            )
        except (WeatherError, QuotaError) as error:
            if request.source != 'forecast' or refresh_weather:
                raise
            for old in self.runs.list(site['id']):
                if old['source'] not in ('forecast', 'legacy'):
                    continue
                if request.start_date is not None and (
                    old['first_time'] != expected[0] or old['last_time'] != expected[-1]
                    or old['hour_count'] != len(expected)
                ):
                    continue
                if any(old[key] != site[key] for key in PARAMETERS):
                    continue
                if any(old[key] != (losses[key] if losses else None) for key in
                       ('soiling_loss', 'reflection_loss', 'mismatch_loss', 'dc_cable_loss',
                        'ac_cable_loss', 'transformer_loss', 'shading_loss', 'availability_loss', 'snow_loss')):
                    continue
                result = self.runs.get(old['id'])
                recorded_coefficient = (result['assumptions'] or {}).get('temperature_coefficient')
                if recorded_coefficient != request.temperature_coefficient:
                    continue
                result['is_fallback'] = True
                result['warning'] = f"{error} Yeni tahmin oluşturulmadı; uyumlu eski kayıt gösteriliyor."
                return result
            raise
        visual_crossing, provider_warning = None, None
        if compare_providers:
            try:
                visual_crossing = self.weather.capture_visual_crossing(site, weather_hours, kind=request.source)
            except (WeatherError, QuotaError) as error:
                provider_warning = f'Visual Crossing karşılaştırması kaydedilemedi. {error}'
        extra = [visual_crossing] if visual_crossing else []
        warnings = [provider_warning] if provider_warning else []
        if request.include_met_norway:
            try:
                if request.source == 'forecast':
                    met = self.weather.capture_met_norway(site)
                else:
                    # MET bu bölge için geçmiş veri sunmaz; aynı modelin (ECMWF IFS) arşivi kullanılır.
                    met = self.weather.capture_met_history(site, weather_hours, kind=request.source)
                requested = set(expected)
                available = sum(row['weather_time'] in requested for row in met['hourly'])
                if available < len(expected):
                    warnings.append(f'MET Norway saatlik kapsam: {available}/{len(expected)}.')
                if available:
                    extra.append(met)
            except (WeatherError, QuotaError) as error:
                warnings.append(str(error))
        snapshots = ([{'provider': 'open_meteo', 'request_id': weather[0]['request_id'],
                       'fetched_at': weather[0]['fetched_at'], 'irradiance_model': 'provider_gti',
                       'hourly': weather}] + extra) if extra else []
        if request.only_if_changed:
            unchanged = self._unchanged_run(site, request, expected, weather, extra, losses)
            if unchanged is not None:
                if warnings:
                    unchanged['warning'] = ' '.join([unchanged['warning'], *warnings])
                return unchanged
        calculate_energy = partial(
            calculate_production,
            dc_power_kwp=dc_power, inverter_power_kw=site['ac_power_kw'],
            panel_age_years=site['site_age_years'],
            temperature_coefficient=request.temperature_coefficient, **(losses or {}),
        )
        kentpark_automatic = is_kentpark(site)
        hourly = calculate_hourly_forecast(site, expected, weather, calculate_energy, kentpark_automatic)
        secondary = {}
        met_trial = None
        for snapshot in extra:
            covered = {row['weather_time'] for row in snapshot['hourly']}
            labels = [stamp for stamp in expected if stamp in covered]
            secondary[snapshot['provider']] = calculate_hourly_forecast(
                site, labels, snapshot['hourly'], calculate_energy, kentpark_automatic)
            if snapshot['provider'] == 'met_norway' and kentpark_automatic:
                met_trial = MET_TRIAL_VERSION, build_trial(site, snapshot['hourly'], labels, calculate_energy)
        run_id = self.runs.save(
            site, hourly, losses, request.temperature_coefficient, request.source,
            model_version=KENTPARK_AUTOMATIC_MODEL_VERSION if kentpark_automatic else GENERAL_MODEL_VERSION,
            provider_snapshots=snapshots, secondary=secondary, met_trial=met_trial,
        )
        result = self.runs.get(run_id)
        result['weather_access'] = cache_source
        if warnings:
            result['warning'] = ' '.join(warnings)
        return result
