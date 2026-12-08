from datetime import datetime, timezone
import json

from ..database import transaction
from ..errors import NotFoundError
from ..model import calculate_total_loss
from .sites import LOSS_COLUMNS

PARAMETERS = ('panel_count', 'panel_power_wp', 'ac_power_kw', 'site_age_years', 'tilt', 'azimuth')


class ForecastRepository:
    def __init__(self, db_path):
        self.db_path = db_path

    def save(self, site, hourly, losses, coefficient, source, *, model_version='v1.0',
             provider_snapshots=(), secondary=None, met_trial=None):
        secondary = secondary or {}
        created_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
        columns = ('site_id', 'created_at', 'model_version', *PARAMETERS, *LOSS_COLUMNS, 'mounting_type')
        values = (site['id'], created_at, model_version, *(site[key] for key in PARAMETERS),
                  *(losses[key] if losses else None for key in LOSS_COLUMNS), site.get('mounting_type'))
        with transaction(self.db_path) as connection:
            cursor = connection.execute(
                f"INSERT INTO forecast_runs ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                values,
            )
            run_id = cursor.lastrowid
            connection.executemany("""
                INSERT INTO forecast_results
                (run_id, forecast_time, predicted_energy_kwh, cell_temperature, clipping_loss_kwh)
                VALUES (?, ?, ?, ?, ?)
            """, [(run_id, row['forecast_time'], row['predicted_energy_kwh'],
                   row['cell_temperature'], row['clipping_loss_kwh']) for row in hourly])
            dc_loss = calculate_total_loss([losses[key] for key in
                      ('soiling_loss', 'reflection_loss', 'mismatch_loss', 'dc_cable_loss',
                       'shading_loss', 'snow_loss')]) if losses else 0.05
            ac_loss = calculate_total_loss([losses[key] for key in
                      ('ac_cable_loss', 'transformer_loss')]) if losses else 0.02
            explanation = ('Sahaya özel dokuz katsayı kullanıldı.' if losses else
                           'Sahaya özel katsayı yok; varsayılan DC %5 ve AC %2 kullanıldı.')
            connection.execute("""
                INSERT INTO forecast_assumptions VALUES (?, ?, ?, ?, ?, ?)
            """, (run_id, dc_loss, ac_loss, coefficient, 0.005, explanation))
            connection.execute("""
                INSERT INTO forecast_metadata
                (run_id, source, timezone, latitude, longitude, weather_fetched_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (run_id, source, site['timezone'], site['latitude'], site['longitude'],
                  min(row['fetched_at'] for row in hourly)))
            connection.executemany("""
                INSERT INTO forecast_hour_inputs
                (run_id, forecast_time, temperature, wind_speed, cloud_cover,
                 shortwave_radiation, tilted_radiation, precipitation_mm, snowfall, snow_depth, rain, dew_point_2m)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, [(run_id, row['forecast_time'], *(row.get(key) for key in
                   ('temperature', 'wind_speed', 'cloud_cover', 'shortwave_radiation', 'tilted_radiation',
                    'precipitation_mm', 'snowfall', 'snow_depth', 'rain', 'dew_point_2m')))
                  for row in hourly])
            connection.executemany("""
                INSERT INTO forecast_weather_snapshots
                (run_id, provider, request_id, fetched_at, irradiance_model, hourly_json)
                VALUES (?, ?, ?, ?, ?, ?)
            """, [(run_id, snapshot['provider'], snapshot['request_id'],
                   snapshot['fetched_at'], snapshot['irradiance_model'],
                   json.dumps(snapshot['hourly'], allow_nan=False)) for snapshot in provider_snapshots])
            connection.executemany("""
                INSERT INTO forecast_provider_results
                (run_id, provider, forecast_time, predicted_energy_kwh, cell_temperature, clipping_loss_kwh)
                VALUES (?, ?, ?, ?, ?, ?)
            """, [(run_id, provider, row['forecast_time'], row['predicted_energy_kwh'],
                   row['cell_temperature'], row['clipping_loss_kwh'])
                  for provider, rows in secondary.items() for row in rows])
            if secondary:
                connection.executemany("""
                    INSERT INTO forecast_physical_baselines
                    (run_id, provider, forecast_time, model_version, predicted_energy_kwh)
                    VALUES (?, ?, ?, 'physical-v1', ?)
                """, [(run_id, provider, row['forecast_time'], row['physical_energy_kwh'])
                      for provider, rows in {'open_meteo': hourly, **secondary}.items()
                      for row in rows])
            if met_trial:
                self._insert_met_trial(connection, run_id, *met_trial)
        return run_id

    @staticmethod
    def _insert_met_trial(db, run_id, version, rows):
        db.execute("""
            INSERT INTO met_layer_trials(run_id,version,created_at,hourly_json) VALUES (?,?,?,?)
            ON CONFLICT(run_id,version) DO NOTHING
        """, (run_id, version, datetime.now(timezone.utc).isoformat(), json.dumps(rows, allow_nan=False)))

    def save_met_trial(self, run_id, version, rows):
        with transaction(self.db_path) as db:
            self._insert_met_trial(db, run_id, version, rows)

    def met_trial(self, run_id, version):
        with transaction(self.db_path) as db:
            row = db.execute("SELECT created_at,hourly_json FROM met_layer_trials WHERE run_id=? AND version=?",
                             (run_id, version)).fetchone()
        if row:
            return row['created_at'], json.loads(row['hourly_json'])

    def met_raw_weather(self, run_id):
        with transaction(self.db_path) as db:
            row = db.execute("""
                SELECT r.payload_json FROM forecast_weather_snapshots s
                JOIN raw_api_responses r ON r.request_id=s.request_id
                WHERE s.run_id=? AND s.provider='met_norway'
            """, (run_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def physical_baselines(self, run_id):
        with transaction(self.db_path) as connection:
            rows = connection.execute("""
                SELECT provider, forecast_time, model_version, predicted_energy_kwh
                FROM forecast_physical_baselines WHERE run_id=? ORDER BY forecast_time
            """, (run_id,)).fetchall()
        return [dict(row) for row in rows]

    def provider_results(self, run_id):
        with transaction(self.db_path) as connection:
            return [dict(row) for row in connection.execute("""
                SELECT provider, forecast_time, predicted_energy_kwh FROM forecast_provider_results
                WHERE run_id=? ORDER BY forecast_time
            """, (run_id,))]

    def weather_snapshots(self, run_id):
        with transaction(self.db_path) as connection:
            rows = connection.execute("""
                SELECT provider, fetched_at, irradiance_model, hourly_json
                FROM forecast_weather_snapshots WHERE run_id=?
            """, (run_id,)).fetchall()
        if not rows:
            raise NotFoundError('Bu tahmin için sağlayıcı karşılaştırma verisi bulunamadı.')
        return [{
            'provider': row['provider'], 'fetched_at': row['fetched_at'],
            'irradiance_model': row['irradiance_model'], 'hourly': json.loads(row['hourly_json']),
        } for row in rows]

    def list(self, site_id):
        with transaction(self.db_path) as connection:
            return [dict(row) for row in connection.execute("""
                SELECT r.*, COUNT(f.id) AS hour_count, MIN(f.forecast_time) AS first_time,
                       MAX(f.forecast_time) AS last_time, COALESCE(m.source, 'legacy') AS source,
                       EXISTS(SELECT 1 FROM forecast_provider_results p
                              WHERE p.run_id=r.id) AS has_provider_comparison,
                       EXISTS(SELECT 1 FROM forecast_provider_results p
                              WHERE p.run_id=r.id AND p.provider='met_norway') AS has_met_norway
                FROM forecast_runs r JOIN forecast_results f ON f.run_id=r.id
                LEFT JOIN forecast_metadata m ON m.run_id=r.id
                WHERE r.site_id=? GROUP BY r.id ORDER BY r.id DESC
            """, (site_id,))]

    def get(self, run_id, *, snapshot_only=False):
        with transaction(self.db_path) as connection:
            run = connection.execute("SELECT * FROM forecast_runs WHERE id=?", (run_id,)).fetchone()
            if run is None:
                raise NotFoundError("Tahmin bulunamadı.")
            site = connection.execute("SELECT * FROM sites WHERE id=?", (run['site_id'],)).fetchone()
            metadata = connection.execute("SELECT * FROM forecast_metadata WHERE run_id=?", (run_id,)).fetchone()
            assumptions = connection.execute("SELECT * FROM forecast_assumptions WHERE run_id=?", (run_id,)).fetchone()
            rows = connection.execute("""
                SELECT f.forecast_time, f.predicted_energy_kwh, f.cell_temperature,
                       f.clipping_loss_kwh,
                       COALESCE(i.temperature, w.temperature) AS temperature,
                       COALESCE(i.wind_speed, w.wind_speed) AS wind_speed,
                       COALESCE(i.cloud_cover, w.cloud_cover) AS cloud_cover,
                       COALESCE(i.shortwave_radiation, w.shortwave_radiation) AS shortwave_radiation,
                       COALESCE(i.tilted_radiation, w.tilted_radiation) AS tilted_radiation,
                       i.precipitation_mm, i.snowfall, i.snow_depth, i.rain, i.dew_point_2m
                FROM forecast_results f JOIN forecast_runs r ON r.id=f.run_id
                LEFT JOIN forecast_hour_inputs i ON i.run_id=f.run_id AND i.forecast_time=f.forecast_time
                LEFT JOIN weather_data w ON NOT ? AND w.site_id=r.site_id AND w.forecast_time=f.forecast_time
                                        AND w.tilt=r.tilt AND w.azimuth=r.azimuth
                WHERE f.run_id=? ORDER BY f.forecast_time
            """, (snapshot_only, run_id)).fetchall()
        if not rows:
            raise NotFoundError("Bu tahminin saatlik sonucu bulunmuyor.")
        hourly = [dict(row, average_power_kw=row['predicted_energy_kwh'] / 1.0) for row in rows]
        meta = dict(metadata) if metadata else {
            'source': 'legacy', 'timezone': site['timezone'],
            'timestamp_semantics': 'interval_end', 'weather_fetched_at': None,
        }
        return {'run': dict(run), 'site_name': site['name'], 'metadata': meta,
                'assumptions': dict(assumptions) if assumptions else None, 'hourly': hourly,
                'is_fallback': False, 'warning': None}
