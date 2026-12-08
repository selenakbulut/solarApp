CREATE TABLE IF NOT EXISTS historical_weather_data (
    site_id INTEGER NOT NULL REFERENCES sites(id), latitude REAL NOT NULL,
    longitude REAL NOT NULL, weather_time TEXT NOT NULL, temperature REAL NOT NULL,
    wind_speed REAL NOT NULL, cloud_cover REAL NOT NULL,
    shortwave_radiation REAL NOT NULL, tilted_radiation REAL NOT NULL,
    tilt REAL NOT NULL, azimuth REAL NOT NULL, fetched_at TEXT NOT NULL,
    PRIMARY KEY(site_id, latitude, longitude, weather_time, tilt, azimuth)
);
CREATE TABLE IF NOT EXISTS weather_cache_hours (
    kind TEXT NOT NULL, latitude REAL NOT NULL, longitude REAL NOT NULL,
    timezone TEXT NOT NULL, tilt REAL NOT NULL, azimuth REAL NOT NULL,
    weather_time TEXT NOT NULL, temperature REAL NOT NULL, wind_speed REAL,
    cloud_cover REAL, shortwave_radiation REAL, tilted_radiation REAL NOT NULL,
    fetched_at TEXT NOT NULL, precipitation_mm REAL,
    precipitation_requested INTEGER NOT NULL DEFAULT 0, supplemental_requested INTEGER NOT NULL DEFAULT 0,
    snowfall REAL, snow_depth REAL, rain REAL, dew_point_2m REAL,
    PRIMARY KEY(kind, latitude, longitude, timezone, tilt, azimuth, weather_time)
);
CREATE TABLE IF NOT EXISTS raw_api_responses (
    id INTEGER PRIMARY KEY, request_id INTEGER REFERENCES api_requests(id),
    endpoint TEXT NOT NULL, params_json TEXT NOT NULL, payload_json TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS location_results (
    query_name TEXT PRIMARY KEY, result_json TEXT NOT NULL, fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS forecast_metadata (
    run_id INTEGER PRIMARY KEY REFERENCES forecast_runs(id),
    source TEXT NOT NULL, timezone TEXT NOT NULL, latitude REAL NOT NULL,
    longitude REAL NOT NULL, weather_fetched_at TEXT,
    timestamp_semantics TEXT NOT NULL DEFAULT 'interval_end'
);
CREATE TABLE IF NOT EXISTS forecast_hour_inputs (
    run_id INTEGER NOT NULL REFERENCES forecast_runs(id), forecast_time TEXT NOT NULL,
    temperature REAL, wind_speed REAL, cloud_cover REAL,
    shortwave_radiation REAL, tilted_radiation REAL, precipitation_mm REAL,
    snowfall REAL, snow_depth REAL, rain REAL, dew_point_2m REAL,
    PRIMARY KEY(run_id, forecast_time)
);
CREATE TABLE IF NOT EXISTS forecast_weather_snapshots (
    run_id INTEGER NOT NULL REFERENCES forecast_runs(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    request_id INTEGER NOT NULL REFERENCES api_requests(id),
    fetched_at TEXT NOT NULL,
    irradiance_model TEXT NOT NULL,
    hourly_json TEXT NOT NULL,
    PRIMARY KEY(run_id, provider)
);
CREATE TABLE IF NOT EXISTS forecast_provider_results (
    run_id INTEGER NOT NULL,
    provider TEXT NOT NULL,
    forecast_time TEXT NOT NULL,
    predicted_energy_kwh REAL NOT NULL,
    cell_temperature REAL NOT NULL,
    clipping_loss_kwh REAL NOT NULL,
    PRIMARY KEY(run_id, provider, forecast_time),
    FOREIGN KEY(run_id, provider) REFERENCES forecast_weather_snapshots(run_id, provider) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS forecast_physical_baselines (
    run_id INTEGER NOT NULL,
    provider TEXT NOT NULL,
    forecast_time TEXT NOT NULL,
    model_version TEXT NOT NULL,
    predicted_energy_kwh REAL NOT NULL,
    PRIMARY KEY(run_id, provider, forecast_time),
    FOREIGN KEY(run_id, provider) REFERENCES forecast_weather_snapshots(run_id, provider) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS met_response_cache (
    location_key TEXT PRIMARY KEY,
    request_id INTEGER NOT NULL REFERENCES api_requests(id),
    refresh_after TEXT NOT NULL,
    last_modified TEXT
);

CREATE VIEW IF NOT EXISTS provider_hourly_comparison AS
WITH predictions AS (
    SELECT run_id, forecast_time, 'open_meteo' AS provider, predicted_energy_kwh
    FROM forecast_results
    UNION ALL
    SELECT run_id, forecast_time, provider, predicted_energy_kwh FROM forecast_provider_results
)
SELECT p.run_id, r.site_id, p.provider,
       strftime('%Y-%m-%dT%H:%M', p.forecast_time, '-1 hour') AS hour_start,
       m.latitude, m.longitude, r.model_version, s.irradiance_model,
       p.predicted_energy_kwh, a.actual_energy_kwh,
       p.predicted_energy_kwh - a.actual_energy_kwh AS error_kwh
FROM predictions p
JOIN forecast_runs r ON r.id = p.run_id
JOIN forecast_metadata m ON m.run_id = p.run_id
JOIN forecast_weather_snapshots s ON s.run_id = p.run_id AND s.provider = p.provider
LEFT JOIN actual_production a ON a.site_id = r.site_id AND a.production_time = p.forecast_time;

CREATE TABLE IF NOT EXISTS met_layer_trials (
    run_id INTEGER NOT NULL REFERENCES forecast_runs(id) ON DELETE CASCADE,
    version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    hourly_json TEXT NOT NULL,
    PRIMARY KEY(run_id, version)
);
