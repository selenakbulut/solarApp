import json
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo

from ..database import transaction
from ..errors import QuotaError

VISUAL_CROSSING_RECORD_BUDGET = 1000


class WeatherRepository:
    def __init__(self, db_path):
        self.db_path = db_path

    def daily_usage(self, now, connection=None, *, provider='open_meteo'):
        local = now.astimezone(ZoneInfo("Europe/Istanbul"))
        start = local.replace(hour=0, minute=0, second=0, microsecond=0)
        bounds = (start.astimezone(timezone.utc).isoformat(),
                  (start + timedelta(days=1)).astimezone(timezone.utc).isoformat(), provider)
        sql = """SELECT COUNT(*) FROM api_requests
                 WHERE datetime(requested_at) >= datetime(?)
                   AND datetime(requested_at) < datetime(?)
                   AND provider=?"""
        if connection is not None:
            return connection.execute(sql, bounds).fetchone()[0]
        with transaction(self.db_path) as db:
            return db.execute(sql, bounds).fetchone()[0]

    def record_usage(self, now, connection=None, *, provider='visual_crossing'):
        """Son 24 saatte harcanan kayıt sayısı (Visual Crossing queryCost toplamı)."""
        sql = """SELECT COALESCE(SUM(record_count), 0) FROM api_requests
                 WHERE provider=? AND datetime(requested_at) > datetime(?)"""
        params = (provider, (now - timedelta(hours=24)).isoformat())
        if connection is not None:
            return connection.execute(sql, params).fetchone()[0]
        with transaction(self.db_path) as db:
            return db.execute(sql, params).fetchone()[0]

    def reserve_request(self, endpoint, now, limit, *, provider='open_meteo', estimated_records=1,
                        record_budget=VISUAL_CROSSING_RECORD_BUDGET):
        with transaction(self.db_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            used = self.daily_usage(now, connection, provider=provider)
            if used >= limit:
                raise QuotaError(f"Günlük hava servisi sınırı dolu ({provider}): {used}/{limit}.")
            if provider == 'visual_crossing':
                records = self.record_usage(now, connection, provider=provider)
                if records + estimated_records > record_budget:
                    raise QuotaError(
                        f"Visual Crossing kayıt bütçesi yetersiz. Son 24 saat: {records}/"
                        f"{record_budget}, bu istek için tahmin: {estimated_records} kayıt."
                    )
            return connection.execute("""
                INSERT INTO api_requests(requested_at, endpoint, status_code, success, provider, record_count)
                VALUES (?, ?, NULL, 0, ?, ?)
            """, (now.isoformat(), endpoint, provider, estimated_records)).lastrowid

    def finish_request(self, request_id, endpoint, params, payload, now, status, success, *, record_count=None):
        with transaction(self.db_path) as connection:
            if payload is not None:
                connection.execute("""
                    INSERT INTO raw_api_responses
                    (request_id, endpoint, params_json, payload_json, fetched_at)
                    VALUES (?, ?, ?, ?, ?)
                """, (request_id, endpoint, json.dumps(params, sort_keys=True),
                      json.dumps(payload, ensure_ascii=False), now.isoformat()))
            connection.execute("""
                UPDATE api_requests SET status_code=?, success=?, record_count=COALESCE(?, record_count)
                WHERE id=?
            """, (status, int(success), record_count, request_id))

    def read_hours(self, key, first, last):
        with transaction(self.db_path) as connection:
            return [dict(row) for row in connection.execute("""
                SELECT weather_time, temperature, wind_speed, cloud_cover,
                       shortwave_radiation, tilted_radiation, fetched_at, precipitation_mm, precipitation_requested,
                       snowfall, snow_depth, rain, dew_point_2m, supplemental_requested
                FROM weather_cache_hours
                WHERE kind=? AND latitude=? AND longitude=? AND timezone=?
                  AND tilt=? AND azimuth=? AND weather_time>=? AND weather_time<=?
                ORDER BY weather_time
            """, (*key, first, last))]

    def save_hours(self, key, site_id, rows, elevation=None):
        with transaction(self.db_path) as connection:
            connection.executemany("""
                INSERT INTO weather_cache_hours
                (kind, latitude, longitude, timezone, tilt, azimuth, weather_time,
                 temperature, wind_speed, cloud_cover, shortwave_radiation,
                 tilted_radiation, fetched_at, precipitation_mm, precipitation_requested,
                 snowfall, snow_depth, rain, dew_point_2m, supplemental_requested)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(kind, latitude, longitude, timezone, tilt, azimuth, weather_time)
                DO UPDATE SET
                    temperature=excluded.temperature, wind_speed=excluded.wind_speed,
                    cloud_cover=excluded.cloud_cover, precipitation_mm=excluded.precipitation_mm,
                    precipitation_requested=excluded.precipitation_requested,
                    snowfall=excluded.snowfall, snow_depth=excluded.snow_depth, rain=excluded.rain,
                    dew_point_2m=excluded.dew_point_2m, supplemental_requested=excluded.supplemental_requested,
                    shortwave_radiation=excluded.shortwave_radiation,
                    tilted_radiation=excluded.tilted_radiation, fetched_at=excluded.fetched_at
                WHERE julianday(excluded.fetched_at) >= julianday(weather_cache_hours.fetched_at)
                   OR julianday(weather_cache_hours.fetched_at) IS NULL
            """, [(*key, *(row[name] for name in (
                'weather_time', 'temperature', 'wind_speed', 'cloud_cover',
                'shortwave_radiation', 'tilted_radiation', 'fetched_at', 'precipitation_mm', 'precipitation_requested',
                'snowfall', 'snow_depth', 'rain', 'dew_point_2m', 'supplemental_requested'
            ))) for row in rows])
            # Preserve legacy inputs used by saved runs without forecast_hour_inputs.
            # The authoritative renewable cache is weather_cache_hours above.
            if key[0] == 'forecast':
                connection.executemany("""
                    INSERT OR IGNORE INTO weather_data
                    (site_id, forecast_time, temperature, wind_speed, cloud_cover,
                     shortwave_radiation, tilted_radiation, tilt, azimuth, fetched_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, [(site_id, r['weather_time'], r['temperature'], r['wind_speed'],
                       r['cloud_cover'], r['shortwave_radiation'], r['tilted_radiation'],
                       key[4], key[5], r['fetched_at']) for r in rows])
            elif key[0] == 'historical':
                connection.executemany("""
                    INSERT OR IGNORE INTO historical_weather_data
                    (site_id, latitude, longitude, weather_time, temperature,
                     wind_speed, cloud_cover, shortwave_radiation, tilted_radiation,
                     tilt, azimuth, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, [(site_id, key[1], key[2], r['weather_time'], r['temperature'],
                       r['wind_speed'], r['cloud_cover'], r['shortwave_radiation'],
                       r['tilted_radiation'], key[4], key[5], r['fetched_at']) for r in rows])
            if elevation is not None:
                connection.execute("UPDATE sites SET elevation=? WHERE id=? AND elevation IS NULL",
                                   (elevation, site_id))

    def cached_location(self, query):
        with transaction(self.db_path) as connection:
            row = connection.execute("SELECT result_json FROM location_results WHERE query_name=?",
                                     (query,)).fetchone()
            if row:
                return json.loads(row[0])
            old = connection.execute("SELECT * FROM geocoding_cache WHERE query_name=?", (query,)).fetchone()
            if old:
                return [{"name": old['display_name'], **{key: old[key] for key in
                         ('latitude', 'longitude', 'elevation', 'timezone')}}]
        return None

    def save_location(self, query, result, now):
        with transaction(self.db_path) as connection:
            connection.execute("""
                INSERT OR REPLACE INTO location_results VALUES (?, ?, ?)
            """, (query, json.dumps(result, ensure_ascii=False), now.isoformat()))

    def cached_met_response(self, location_key):
        with transaction(self.db_path) as db:
            row = db.execute("""
                SELECT c.*, r.payload_json, r.fetched_at FROM met_response_cache c
                JOIN raw_api_responses r ON r.request_id=c.request_id WHERE c.location_key=?
            """, (location_key,)).fetchone()
        return dict(row) if row else None

    def cache_met_response(self, location_key, request_id, refresh_after, last_modified):
        with transaction(self.db_path) as db:
            db.execute("""
                INSERT INTO met_response_cache VALUES (?, ?, ?, ?)
                ON CONFLICT(location_key) DO UPDATE SET request_id=excluded.request_id,
                    refresh_after=excluded.refresh_after, last_modified=excluded.last_modified
            """, (location_key, request_id, refresh_after, last_modified))
