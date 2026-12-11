"""Üç kaynaktan veri çekip karşılaştırmayı kaydeden ve puanlayan servis.

Kayıt anında hava verisi, fiziksel ve optimize üretim ile her kaynağın kullandığı
modeller saklanır. Puanlama her okumada güncel sayaç verisiyle yeniden yapılır;
böylece bugün kaydedilen ileri tahminler, gerçek üretim geldiğinde puanlanır.
"""
from datetime import timedelta
from zoneinfo import ZoneInfo

from ..errors import QuotaError, WeatherError
from ..repositories.forecasts import PARAMETERS
from ..sources import met_norway as met_source
from ..sources import open_meteo, visual_crossing
from ..time_axis import HOUR, format_utc, legacy_end_label_to_hour_start, local_range_hours
from . import source_comparison
from .timezones import site_timezone
from .weather_models import weather_model

LIVE_DAYS = 3
IRRADIANCE = {
    'open_meteo': 'Open-Meteo global_tilted_irradiance (kaynağın kendi eğik ışınımı)',
    'visual_crossing': f'Visual Crossing GHI + {source_comparison.TRANSPOSITION_MODEL}',
    'met_norway': f'bulutluluk -> {met_source.IRRADIANCE_METHOD} GHI + {source_comparison.TRANSPOSITION_MODEL}',
}


def model_description(provider, mode, lead_days, model=None):
    """Hangi veri servisi ve hangi hava modeli kullanıldı (ekranda gösterilir)."""
    if provider == 'open_meteo':
        api = {'live': 'Open-Meteo Forecast API',
               'historical_weather': 'Open-Meteo Historical Weather API (archive)',
               'historical_forecast': f'Open-Meteo Previous Runs API (_previous_day{lead_days})'}[mode]
    elif provider == 'visual_crossing':
        api = {'live': 'Visual Crossing Timeline (ileri tahmin)',
               'historical_weather': 'Visual Crossing Timeline (geçmiş hava)',
               'historical_forecast': f'Visual Crossing Historical Forecast (forecastBasisDay={lead_days})'}[mode]
    elif mode == 'live':
        api = 'MET Norway Locationforecast 2.0 (complete)'
    else:
        api = ('Open-Meteo Historical Weather API (archive)' if mode == 'historical_weather'
               else f'Open-Meteo Previous Runs API (_previous_day{lead_days})')
        api += f', models={model or met_source.ECMWF_MODEL}'
    return {'data_api': api, 'weather_model': weather_model(provider, mode, lead_days, model),
            'irradiance_model': IRRADIANCE[provider]}


def with_models(scored, sources, forecast):
    """Tablolarda her kaynağın hava modeli en sondaki sütunlarda yer alır."""
    def add(rows):
        return [{**row, **{f'{name}_weather_model': info['weather_model'] for name, info in sources.items()}}
                for row in rows]
    return {**scored, 'forecast': add(forecast), 'hourly': add(scored['hourly']), 'daily': add(scored['daily'])}


class SourceComparisonService:
    def __init__(self, weather, sites, actuals, repository):
        self.weather = weather
        self.sites = sites
        self.actuals = actuals
        self.repository = repository

    # --- Oluşturma ------------------------------------------------------------------

    def create(self, request):
        site = self.sites.get(request.site_id)
        if any(site.get(key) is None for key in PARAMETERS):
            raise ValueError('Santralin teknik bilgileri eksik.')
        site['timezone'] = site_timezone(site)
        now = self.weather.clock()
        today = now.astimezone(ZoneInfo(site['timezone'])).date()
        start, end, hours = self._hours(request, site, now, today)

        energy = source_comparison.energy_function(site, self.sites.losses(site['id']),
                                                 request.temperature_coefficient)
        warnings, sources, rows_by_provider = [], {}, {}
        for provider in request.providers:
            try:
                weather_rows, info = self._fetch(provider, site, hours, request.mode, request.lead_days)
            except (WeatherError, QuotaError) as error:
                warnings.append(f'{provider}: {error}')
                continue
            if not weather_rows:
                warnings.append(f'{provider}: istenen saatler için veri dönmedi.')
                continue
            rows, skipped = source_comparison.production_rows(weather_rows, site, energy)
            if skipped:
                warnings.append(f'{provider}: yaz saati geçişindeki {skipped} tekrar eden saat hesaplanmadı.')
            description = model_description(provider, request.mode, request.lead_days, info.pop('model', None))
            if provider == 'open_meteo' and any(row['poa_source'] != 'provider_gti' for row in rows):
                description['irradiance_model'] += f' (GTI eksik saatlerde {source_comparison.TRANSPOSITION_MODEL})'
            rows_by_provider[provider], sources[provider] = rows, {**info, **description}
        if len(rows_by_provider) < 2:
            raise WeatherError('Karşılaştırma için en az iki kaynaktan veri alınamadı. ' + ' '.join(warnings))

        if request.only_if_changed:
            previous_id = self.repository.latest_id(site['id'], request.mode, request.lead_days)
            if previous_id is not None:
                previous = self.repository.get(previous_id)['rows_by_provider']
                if not source_comparison.weather_changed(previous, rows_by_provider):
                    return {'saved': False, 'previous_id': previous_id, 'site_id': site['id'],
                            'checked_at': now.isoformat(), 'warnings': warnings,
                            'sources': {name: {key: info.get(key) for key in ('fetched_at', 'issued_at')}
                                        for name, info in sources.items()}}

        comparison_id = self.repository.save(
            site=site, mode=request.mode, lead_days=request.lead_days, start_date=start, end_date=end,
            physical_model=source_comparison.PHYSICAL_MODEL,
            optimized_model=source_comparison.optimized_model_version(site),
            temperature_coefficient=request.temperature_coefficient, warnings=warnings,
            sources=sources, rows_by_provider=rows_by_provider,
        )
        return {'saved': True, **self.get(comparison_id)}

    def _hours(self, request, site, now, today):
        if request.mode == 'live':
            start = request.start_date or today
            end = request.end_date or start + timedelta(days=LIVE_DAYS - 1)
            if start < today:
                raise ValueError('İleri tahmin bugünden önce başlayamaz.')
            first = format_utc(now.replace(minute=0, second=0, microsecond=0) + HOUR)
            hours = [hour for hour in local_range_hours(start, end, site['timezone']) if hour >= first]
        else:
            start, end = request.start_date, request.end_date
            if end >= today:
                raise ValueError('Geçmiş modlarda bitiş en geç dün olabilir.')
            hours = local_range_hours(start, end, site['timezone'])
        if not hours:
            raise ValueError('Seçilen aralıkta hesaplanacak saat kalmadı.')
        return start, end, hours

    def _fetch(self, provider, site, hours, mode, lead_days):
        fetched_at = self.weather.clock().isoformat()
        if provider == 'open_meteo':
            url, params, suffix = open_meteo.build_request(site, hours, mode, lead_days=lead_days)
            rows, request_id = self.weather.request_json(
                url, params, lambda payload: open_meteo.normalize(payload, hours, suffix))
            return rows, {'request_id': request_id, 'fetched_at': fetched_at}
        if provider == 'visual_crossing':
            url, params, records = visual_crossing.build_request(site, hours, mode, lead_days=lead_days)
            rows, request_id = self.weather.request_json(
                url, params, lambda payload: visual_crossing.normalize(payload, hours),
                provider='visual_crossing', estimated_records=records)
            return rows, {'request_id': request_id, 'fetched_at': fetched_at}
        if provider == 'met_norway':
            if mode == 'live':
                (rows, issued), request_id, fetched = self.weather.fetch_met_payload(
                    site, lambda payload: met_source.normalize_live(payload, site, hours))
                return rows, {'request_id': request_id, 'fetched_at': fetched, 'issued_at': issued}
            rows, request_id, model = self.weather.fetch_ecmwf_proxy(site, hours, mode, lead_days)
            return rows, {'request_id': request_id, 'fetched_at': fetched_at, 'model': model}
        raise ValueError(f'Bilinmeyen kaynak: {provider}')

    # --- Okuma ve puanlama ------------------------------------------------------------

    def actuals_by_start(self, site):
        """Sayaç kayıtları -> UTC aralık başlangıcı.

        Sayaç dosyasında 12:00, 12:00–12:59 üretimidir; içe aktarma bunu veritabanına
        eski biçimde (aralık sonu 13:00) yazar. Burada yeniden başlangıca çevrilir.
        """
        zone = site.get('meter_timezone') or site['timezone']
        result, skipped = {}, 0
        for row in self.actuals.list(site['id']):
            try:
                result[legacy_end_label_to_hour_start(row['production_time'], zone)] = row['actual_energy_kwh']
            except ValueError:
                skipped += 1
        return result, skipped

    def get(self, comparison_id):
        stored = self.repository.get(comparison_id)
        site = stored['site']
        actuals, skipped = self.actuals_by_start(site)
        scored = source_comparison.score(site, stored['rows_by_provider'], actuals)
        warnings = list(stored['warnings'])
        if skipped:
            warnings.append(f'{skipped} sayaç kaydı yaz saati boşluğuna düştüğü için atlandı.')
        return {
            'id': stored['id'], 'site_id': stored['site_id'], 'mode': stored['mode'],
            'lead_days': stored['lead_days'], 'start_date': stored['start_date'],
            'end_date': stored['end_date'], 'created_at': stored['created_at'],
            'timezone': site['timezone'],
            'timestamp_semantics': 'interval_start_local',
            'timestamp_note': '12:00 etiketi sahanın yerel saatinde 12:00–12:59 üretimidir.',
            'production_models': {'physical': stored['physical_model'], 'optimized': stored['optimized_model']},
            'sources': stored['sources'], 'warnings': warnings,
            **with_models(scored, stored['sources'], source_comparison.forecast_table(site, stored['rows_by_provider'])),
        }

    def list(self, site_id, mode=None, lead_days=None):
        self.sites.get(site_id)
        return self.repository.list(site_id, mode, lead_days)
