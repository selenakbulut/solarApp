from datetime import datetime, timezone
import json

from ..database import transaction
from ..errors import NotFoundError

INPUT_KEYS = ('wind_speed', 'precipitation_mm', 'snowfall_cm', 'snow_depth_m', 'dew_point',
              'cloud_low', 'cloud_mid', 'cloud_high', 'provider_gti', 'cell_temperature')
SOURCE_KEYS = ('data_api', 'weather_model', 'irradiance_model', 'request_id', 'fetched_at', 'issued_at')


class SourceComparisonRepository:
    def __init__(self, db_path):
        self.db_path = db_path

    def save(self, *, site, mode, lead_days, start_date, end_date, physical_model, optimized_model,
             temperature_coefficient, warnings, sources, rows_by_provider):
        created_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
        with transaction(self.db_path) as db:
            comparison_id = db.execute("""
                INSERT INTO source_comparisons
                (site_id, mode, lead_days, start_date, end_date, created_at, physical_model,
                 optimized_model, temperature_coefficient, site_json, warnings_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (site['id'], mode, lead_days, start_date.isoformat(), end_date.isoformat(), created_at,
                  physical_model, optimized_model, temperature_coefficient,
                  json.dumps(site, ensure_ascii=False, default=str),
                  json.dumps(warnings, ensure_ascii=False))).lastrowid
            db.executemany(f"""
                INSERT INTO source_comparison_sources (comparison_id, provider, {', '.join(SOURCE_KEYS)})
                VALUES (?, ?, {', '.join('?' for _ in SOURCE_KEYS)})
            """, [(comparison_id, provider, *(info.get(key) for key in SOURCE_KEYS))
                  for provider, info in sources.items()])
            db.executemany("""
                INSERT INTO source_comparison_hours
                (comparison_id, provider, hour_start, ghi, poa, poa_source, temperature, cloud_cover,
                 physical_kwh, optimized_kwh, clipping_kwh, inputs_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, [(comparison_id, provider, row['hour_start'], row['ghi'], row['poa'], row['poa_source'],
                   row['temperature'], row['cloud_cover'], row['physical_kwh'], row['optimized_kwh'],
                   row['clipping_loss_kwh'],
                   json.dumps({key: row.get(key) for key in INPUT_KEYS}, allow_nan=False))
                  for provider, rows in rows_by_provider.items() for row in rows])
        return comparison_id

    def get(self, comparison_id):
        with transaction(self.db_path) as db:
            head = db.execute("SELECT * FROM source_comparisons WHERE id=?", (comparison_id,)).fetchone()
            if head is None:
                raise NotFoundError('Karşılaştırma bulunamadı.')
            sources = db.execute("SELECT * FROM source_comparison_sources WHERE comparison_id=? ORDER BY rowid",
                                 (comparison_id,)).fetchall()
            hours = db.execute("""
                SELECT * FROM source_comparison_hours WHERE comparison_id=? ORDER BY provider, hour_start
            """, (comparison_id,)).fetchall()
        rows_by_provider = {}
        for row in hours:
            item = dict(row)
            item.update(json.loads(item.pop('inputs_json')))
            rows_by_provider.setdefault(item['provider'], []).append(item)
        result = dict(head)
        result['site'] = json.loads(result.pop('site_json'))
        result['warnings'] = json.loads(result.pop('warnings_json'))
        result['sources'] = {row['provider']: {key: row[key] for key in SOURCE_KEYS} for row in sources}
        result['rows_by_provider'] = rows_by_provider
        return result

    def latest_id(self, site_id, mode, lead_days=None):
        with transaction(self.db_path) as db:
            row = db.execute("""
                SELECT id FROM source_comparisons
                WHERE site_id=? AND mode=? AND COALESCE(lead_days, 0)=?
                ORDER BY id DESC LIMIT 1
            """, (site_id, mode, lead_days or 0)).fetchone()
        return row[0] if row else None

    def list(self, site_id, mode=None, lead_days=None):
        conditions, params = ['c.site_id=?'], [site_id]
        if mode:
            conditions.append('c.mode=?')
            params.append(mode)
        if lead_days:
            conditions.append('c.lead_days=?')
            params.append(lead_days)
        with transaction(self.db_path) as db:
            rows = db.execute(f"""
                SELECT c.id, c.mode, c.lead_days, c.start_date, c.end_date, c.created_at,
                       c.physical_model, c.optimized_model, GROUP_CONCAT(s.provider) AS providers
                FROM source_comparisons c LEFT JOIN source_comparison_sources s ON s.comparison_id=c.id
                WHERE {' AND '.join(conditions)}
                GROUP BY c.id ORDER BY c.id DESC
            """, params).fetchall()
        return [dict(row) for row in rows]
