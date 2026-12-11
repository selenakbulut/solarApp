import json
import math
from email.utils import parsedate_to_datetime
import threading
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

from ..errors import WeatherError
from ..repositories.weather import WeatherRepository
from . import met_norway
from ..sources import met_norway as met_source
from ..sources import open_meteo as open_meteo_source
from ..time_axis import hour_start_to_legacy_end_label, legacy_end_label_to_hour_start
from .panel_irradiance import estimate_panel_irradiance
from .weather_models import weather_model
from .visual_crossing import (
    IRRADIANCE_MODEL,
    estimate_visual_crossing_tilted_radiation,
    validate_visual_crossing_hours,
    visual_crossing_request,
)

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
PREVIOUS_RUNS_URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
SUPPLEMENTAL_FIELDS = ('snowfall', 'snow_depth', 'rain', 'dew_point_2m')
FIELDS = {
    'temperature': 'temperature_2m', 'wind_speed': 'wind_speed_10m',
    'cloud_cover': 'cloud_cover', 'shortwave_radiation': 'shortwave_radiation',
    'tilted_radiation': 'global_tilted_irradiance', 'precipitation_mm': 'precipitation',
    **{field: field for field in SUPPLEMENTAL_FIELDS},
}
PREVIOUS_FIELDS = {
    name: f'{field}_previous_day1' for name, field in FIELDS.items()
    if name in ('temperature', 'wind_speed', 'cloud_cover', 'shortwave_radiation', 'tilted_radiation')
}

FORECAST_CACHE_TTL = timedelta(hours=6)
ARCHIVE_CACHE_TTL = timedelta(hours=24)
RECENT_ARCHIVE_DAYS = 7


def _needs_refresh(row, kind, now, local_today):
    if kind == 'previous_day1':
        return False  # Completed model-run data is historical, with its own cache key.
    # Labels mark interval ends: midnight belongs to the preceding production day.
    production_day = (datetime.fromisoformat(row['weather_time']) - timedelta(hours=1)).date()
    if kind != 'forecast' and production_day < local_today - timedelta(days=RECENT_ARCHIVE_DAYS):
        return False
    try:
        fetched = datetime.fromisoformat(row['fetched_at'])
        if fetched.tzinfo is None:
            return True  # Unknown timezone: do not guess the age of a legacy timestamp.
    except (KeyError, TypeError, ValueError):
        return True
    age = now - fetched
    ttl = FORECAST_CACHE_TTL if kind == 'forecast' else ARCHIVE_CACHE_TTL
    return age < timedelta(0) or age >= ttl


def customer_url(url):
    """Ücretli Open-Meteo adresi: api.open-meteo.com -> customer-api.open-meteo.com."""
    scheme, rest = url.split('://', 1)
    host = rest.split('/', 1)[0]
    if host.endswith('open-meteo.com') and not host.startswith('customer-'):
        return f'{scheme}://customer-{rest}'
    return url


def utc_now():
    return datetime.now(timezone.utc)


class WeatherService:
    def __init__(self, settings, http_get=None, clock=None):
        self.settings = settings
        self.repo = WeatherRepository(settings.db_path)
        self.http_get = http_get or requests.get
        self.clock = clock or utc_now
        self.lock = threading.RLock()

    def request_json(self, url, params, validator, *, provider='open_meteo', estimated_records=1):
        now = self.clock()
        visual_crossing = provider == 'visual_crossing'
        api_key = self.settings.open_meteo_api_key if provider == 'open_meteo' else ''
        if api_key:
            url, params = customer_url(url), {**params, 'apikey': api_key}
        limit = self.settings.visual_crossing_daily_api_limit if visual_crossing else self.settings.daily_api_limit
        request_id = self.repo.reserve_request(
            url, now, limit, provider=provider, estimated_records=estimated_records,
            record_budget=self.settings.visual_crossing_record_budget,
        )
        payload, status, success = None, None, False
        try:
            response = self.http_get(url, params=params, timeout=self.settings.request_timeout)
            status = response.status_code
            response.raise_for_status()
            payload = response.json()
            result = validator(payload)
            success = True
            return result, request_id
        except WeatherError:
            raise
        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
            if visual_crossing:
                detail = f' (HTTP {status})' if status is not None and status >= 400 else ''
                raise WeatherError(f'Visual Crossing yanıtı alınamadı veya geçersiz{detail}.') from None
            message = str(error).replace(api_key, '***') if api_key else str(error)
            detail = f' (HTTP {status})' if status in (400, 401, 403) and api_key else ''
            raise WeatherError(f"Open-Meteo verisi alınamadı veya geçersiz{detail}: {message}") from None
        finally:
            # API anahtarları veritabanına (raw_api_responses.params_json) yazılmaz.
            safe_params = {key: value for key, value in params.items() if key not in ('key', 'apikey')}
            query_cost = payload.get('queryCost') if visual_crossing and isinstance(payload, dict) else None
            record_count = query_cost if type(query_cost) is int and query_cost >= 0 else None
            self.repo.finish_request(
                request_id, url, safe_params, payload, now, status, success, record_count=record_count,
            )

    def capture_visual_crossing(self, site, expected, *, kind):
        url, params = visual_crossing_request(site, expected)
        # Timeline date bounds are inclusive, including the day of the final midnight label.
        days = (datetime.fromisoformat(expected[-1][:10]) - datetime.fromisoformat(expected[0][:10])).days + 1
        hours, request_id = self.request_json(
            url, params, lambda payload: validate_visual_crossing_hours(payload, site, expected),
            provider='visual_crossing', estimated_records=24 * days if kind == 'historical' else 1,
        )
        return {
            'provider': 'visual_crossing', 'request_id': request_id,
            'fetched_at': self.clock().isoformat(), 'irradiance_model': IRRADIANCE_MODEL,
            'hourly': estimate_visual_crossing_tilted_radiation(hours, site),
        }

    def fetch_met_payload(self, site, parse):
        """MET Locationforecast yanıtını Expires / If-Modified-Since kurallarına uyarak alır.

        parse(payload) yanıtı doğrular ve dönüştürür; dönüş: (parse sonucu, request_id, fetched_at).
        """
        params = met_norway.request_params(site)
        key = json.dumps(params, sort_keys=True)
        with self.lock:
            now = self.clock()
            cached = self.repo.cached_met_response(key)
            if cached and now < datetime.fromisoformat(cached['refresh_after']):
                try:
                    result = parse(json.loads(cached['payload_json']))
                except (ValueError, KeyError, TypeError) as exc:
                    raise WeatherError(f'MET Norway verisi alınamadı: {exc}') from exc
                return result, cached['request_id'], cached['fetched_at']
            headers = {'User-Agent': 'solarApp/1.0 (https://github.com/selenakbulut/solarApp)'}
            if cached and cached['last_modified']:
                headers['If-Modified-Since'] = cached['last_modified']
            request_id = self.repo.reserve_request(met_norway.URL, now, self.settings.met_norway_daily_api_limit,
                                                   provider='met_norway')
            audit_id = request_id
            raw, status, success = None, None, False
            try:
                response = self.http_get(met_norway.URL, params=params, headers=headers,
                                         timeout=self.settings.request_timeout)
                status = response.status_code
                response.raise_for_status()
                if status == 304 and cached:
                    payload = json.loads(cached['payload_json'])
                    request_id, fetched = cached['request_id'], cached['fetched_at']
                else:
                    raw = payload = response.json()
                    fetched = now.isoformat()
                result = parse(payload)
                refresh = now + timedelta(hours=3)
                if response.headers.get('Expires'):
                    refresh = max(refresh, parsedate_to_datetime(response.headers['Expires']))
                success = True
            except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
                raise WeatherError(f'MET Norway verisi alınamadı: {exc}') from exc
            finally:
                self.repo.finish_request(audit_id, met_norway.URL, params, raw, now, status, success)
            self.repo.cache_met_response(key, request_id, refresh.isoformat(),
                                         response.headers.get('Last-Modified', headers.get('If-Modified-Since')))
            return result, request_id, fetched

    def fetch_ecmwf_proxy(self, site, hours, mode, lead_days=None):
        """MET Norway'in geçmişi yerine aynı modelin (ECMWF IFS) Open-Meteo arşivi.

        hours: UTC aralık başlangıçları. Dönüş: (ortak biçim satırları, request_id, model).
        """
        errors = []
        for model in met_source.ECMWF_MODELS:
            url, params, suffix = met_source.build_proxy_request(site, hours, mode, lead_days=lead_days,
                                                                 model=model)
            try:
                rows, request_id = self.request_json(
                    url, params, lambda payload: met_source.normalize_proxy(payload, site, hours, suffix))
            except WeatherError as error:
                errors.append(f'{model}: {error}')
                continue
            if rows:
                return rows, request_id, model
            errors.append(f'{model}: istenen saatler için veri yok')
        raise WeatherError('MET Norway vekili (ECMWF IFS) alınamadı. ' + ' | '.join(errors))

    def capture_met_history(self, site, labels, *, kind):
        """Eski tahmin akışı için: yerel aralık SONU etiketleriyle MET vekili snapshot'ı."""
        mode, lead_days = {'historical': ('historical_weather', None),
                           'previous_day1': ('historical_forecast', 1)}[kind]
        zone = site['timezone']
        hours = [legacy_end_label_to_hour_start(label, zone) for label in labels]
        rows, request_id, model = self.fetch_ecmwf_proxy(site, hours, mode, lead_days)
        label = weather_model('met_norway', mode, lead_days, model)
        legacy = [{
            'weather_time': hour_start_to_legacy_end_label(row['hour_start'], zone),
            'temperature': row['temperature'], 'cloud_cover': row['cloud_cover'],
            'shortwave_radiation': row['ghi'], 'wind_speed': row.get('wind_speed'),
            'precipitation_mm': row.get('precipitation_mm'), 'dew_point_2m': row.get('dew_point'),
            'cloud_low': row.get('cloud_low'), 'cloud_medium': row.get('cloud_mid'),
            'cloud_high': row.get('cloud_high'), 'weather_symbol': None, 'precipitation_type': None,
            'updated_at': None, 'weather_model': label,
        } for row in rows]
        return dict(provider='met_norway', request_id=request_id, fetched_at=self.clock().isoformat(),
                    irradiance_model=met_norway.MODEL, weather_model=label,
                    hourly=estimate_panel_irradiance(legacy, site))

    def capture_met_norway(self, site):
        def parse(payload):
            hours = met_norway.hourly_weather(payload, site)
            if not hours:
                raise ValueError('Saatlik MET Norway verisi yok.')
            return hours

        hours, request_id, fetched = self.fetch_met_payload(site, parse)
        return dict(provider='met_norway', request_id=request_id, fetched_at=fetched,
                    irradiance_model=met_norway.MODEL, hourly=hours)

    def geocode(self, name):
        query = name.strip().casefold()
        if len(query) < 2:
            raise ValueError("Konum adı en az iki karakter olmalı.")
        with self.lock:
            cached = self.repo.cached_location(query)
            if cached is not None:
                return cached

            def validate(payload):
                results = payload.get('results', [])
                if not isinstance(results, list):
                    raise ValueError("Konum yanıtı geçersiz.")
                for place in results:
                    if not all(key in place for key in ('name', 'latitude', 'longitude')):
                        raise ValueError("Konum alanları eksik.")
                return results

            result, _ = self.request_json(GEOCODING_URL, {
                'name': name.strip(), 'count': 5, 'language': 'tr', 'format': 'json'
            }, validate)
            self.repo.save_location(query, result, self.clock())
            return result

    def ensure_hours(self, site, kind, expected, *, refresh_weather=False):
        key = (kind, site['latitude'], site['longitude'], site['timezone'], site['tilt'], site['azimuth'])
        url = {'forecast': FORECAST_URL, 'historical': ARCHIVE_URL, 'previous_day1': PREVIOUS_RUNS_URL}[kind]
        fields = PREVIOUS_FIELDS if kind == 'previous_day1' else FIELDS
        with self.lock:
            cached = [] if refresh_weather else self.repo.read_hours(key, expected[0], expected[-1])
            now = self.clock()
            local_today = now.astimezone(ZoneInfo(site['timezone'])).date()
            present = {row['weather_time'] for row in cached
                       if row['supplemental_requested'] and row['precipitation_requested']
                       and not _needs_refresh(row, kind, now, local_today)}
            missing_days = sorted({hour[:10] for hour in expected if hour not in present})
            source = 'cache'
            refreshed = {}
            for first_day, last_day in _consecutive_days(missing_days):
                params = {
                    'latitude': site['latitude'], 'longitude': site['longitude'],
                    'hourly': ','.join(fields.values()), 'precipitation_unit': 'mm', 'tilt': site['tilt'],
                    'azimuth': site['azimuth'], 'timezone': site['timezone'],
                    'start_date': first_day, 'end_date': last_day,
                }
                model = open_meteo_source.configured_model()
                if model and kind != 'historical':  # arşivde ICON yok
                    params['models'] = model
                payload, request_id = self.request_json(
                    url,
                    params, lambda payload: _validate_requested_weather(
                        payload, [hour for hour in expected
                                  if first_day <= hour[:10] <= last_day], fields.values()),
                )
                fetched_at = self.clock().isoformat()
                hourly = payload['hourly']
                rows = [dict(weather_time=hour, fetched_at=fetched_at,
                             precipitation_requested=True, supplemental_requested=True,
                             **{name: hourly[fields[name]][i]
                                if name in fields and fields[name] in hourly else None for name in FIELDS})
                        for i, hour in enumerate(hourly['time'])]
                elevation = payload.get('elevation')
                if not isinstance(elevation, (int, float)) or not math.isfinite(elevation):
                    elevation = None
                self.repo.save_hours(key, site['id'], rows, elevation)
                if refresh_weather:
                    refreshed.update((row['weather_time'], {**row, 'request_id': request_id}) for row in rows)
                source = 'open_meteo'
            if refresh_weather:
                return [refreshed[stamp] for stamp in expected], source
            result = self.repo.read_hours(key, expected[0], expected[-1])
            if [row['weather_time'] for row in result] != expected:
                raise WeatherError("Hava yanıtında istenen saatlerin tamamı bulunamadı.")
            self.repo.save_hours(key, site['id'], result)
            return result, source


def _validate_requested_weather(payload, expected, fields=None):
    payload = _validate_weather(payload, fields)
    if not set(expected).issubset(payload['hourly']['time']):
        raise ValueError("Yenilenen hava yanıtında istenen saatler eksik; eski veri güncel sayılmadı.")
    return payload


def _validate_weather(payload, fields=None):
    hourly = payload.get('hourly')
    if not isinstance(hourly, dict):
        raise ValueError("hourly alanı yok.")
    times = hourly.get('time')
    if not isinstance(times, list) or not times or len(times) != len(set(times)):
        raise ValueError("Saatler boş veya yineleniyor.")
    for hour in times:
        parsed = datetime.fromisoformat(hour)
        if parsed.minute or parsed.second or parsed.microsecond or parsed.tzinfo:
            raise ValueError("Beklenmeyen saat etiketi.")
    for field in FIELDS.values() if fields is None else fields:
        if field in SUPPLEMENTAL_FIELDS and field not in hourly:
            continue  # Some providers have no series for this optional variable.
        values = hourly.get(field)
        if not isinstance(values, list) or len(values) != len(times):
            raise ValueError(f"Eksik hava alanı: {field}")
        if field == 'precipitation' or field in SUPPLEMENTAL_FIELDS:
            # A missing provider observation is different from a dry hour.
            values = [x for x in values if x is not None]
            if field != 'dew_point_2m' and any(isinstance(x, (int, float)) and x < 0 for x in values):
                raise ValueError(f"Negatif yağış veya kar değeri: {field}")
        if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in values):
            raise ValueError(f"Geçersiz hava değeri: {field}")
    return payload


def _consecutive_days(days):
    if not days:
        return []
    groups, first, previous = [], days[0], days[0]
    for day in days[1:]:
        if datetime.fromisoformat(day) - datetime.fromisoformat(previous) != timedelta(days=1):
            groups.append((first, previous))
            first = day
        previous = day
    return groups + [(first, previous)]
