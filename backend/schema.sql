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
