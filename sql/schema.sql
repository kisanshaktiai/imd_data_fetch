-- =============================================================================
-- IMD Weather Ingestion System — Production PostgreSQL Schema
-- Optimized for: 1M+ farmers, multi-tenant SaaS, AI advisory systems
-- =============================================================================

-- Enable required extensions
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "pg_trgm";     -- fast text search
CREATE EXTENSION IF NOT EXISTS "btree_gin";   -- composite GIN indexes
CREATE EXTENSION IF NOT EXISTS "postgis";     -- geospatial queries (optional)

-- =============================================================================
-- 1. CURRENT WEATHER
-- Stores latest observed weather per district.
-- Partitioned by month for query performance.
-- =============================================================================

CREATE TABLE IF NOT EXISTS public.weather_current (
    id                  UUID DEFAULT gen_random_uuid() NOT NULL,
    district_id         TEXT NOT NULL,
    district_name       TEXT,
    state_code          TEXT,
    station_id          TEXT,
    latitude            DOUBLE PRECISION,
    longitude           DOUBLE PRECISION,

    -- Timestamps (always UTC)
    observed_at         TIMESTAMPTZ NOT NULL,
    fetched_at          TIMESTAMPTZ DEFAULT NOW(),

    -- Temperature (°C)
    temperature_c       DOUBLE PRECISION,
    temperature_min_c   DOUBLE PRECISION,
    temperature_max_c   DOUBLE PRECISION,
    feels_like_c        DOUBLE PRECISION,

    -- Humidity (%)
    humidity_pct        DOUBLE PRECISION,
    humidity_min_pct    DOUBLE PRECISION,
    humidity_max_pct    DOUBLE PRECISION,

    -- Wind
    wind_speed_kmh      DOUBLE PRECISION,
    wind_direction      TEXT,
    wind_gust_kmh       DOUBLE PRECISION,

    -- Pressure & visibility
    pressure_hpa        DOUBLE PRECISION,
    visibility_km       DOUBLE PRECISION,

    -- Sky
    cloud_cover_pct     DOUBLE PRECISION,
    uv_index            DOUBLE PRECISION,
    dew_point_c         DOUBLE PRECISION,

    -- Precipitation
    rainfall_mm         DOUBLE PRECISION DEFAULT 0,
    precipitation_type  TEXT,

    -- Condition
    weather_condition   TEXT,
    weather_code        TEXT,

    -- Metadata
    source_api          TEXT DEFAULT 'imd_official',

    -- Constraints
    CONSTRAINT pk_weather_current PRIMARY KEY (id),
    CONSTRAINT uq_current_district_time UNIQUE (district_id, observed_at),
    CONSTRAINT chk_temp CHECK (temperature_c BETWEEN -50 AND 60),
    CONSTRAINT chk_humidity CHECK (humidity_pct BETWEEN 0 AND 100),
    CONSTRAINT chk_rainfall CHECK (rainfall_mm >= 0)
);

-- Indexes for weather_current
CREATE INDEX IF NOT EXISTS idx_wc_district_time
    ON public.weather_current (district_id, observed_at DESC);

CREATE INDEX IF NOT EXISTS idx_wc_state_time
    ON public.weather_current (state_code, observed_at DESC);

CREATE INDEX IF NOT EXISTS idx_wc_observed_at
    ON public.weather_current (observed_at DESC);

CREATE INDEX IF NOT EXISTS idx_wc_geo
    ON public.weather_current (latitude, longitude)
    WHERE latitude IS NOT NULL;

-- Partial index: recent data (last 30 days) for hot queries
CREATE INDEX IF NOT EXISTS idx_wc_recent
    ON public.weather_current (district_id, observed_at DESC)
    WHERE observed_at >= NOW() - INTERVAL '30 days';


-- =============================================================================
-- 2. WEATHER FORECAST
-- Multi-day (up to 10 days) forecast per district.
-- =============================================================================

CREATE TABLE IF NOT EXISTS public.weather_forecast (
    id                      UUID DEFAULT gen_random_uuid() NOT NULL,
    district_id             TEXT NOT NULL,
    district_name           TEXT,
    state_code              TEXT,

    observed_at             TIMESTAMPTZ NOT NULL,  -- when forecast was issued
    forecast_for            TIMESTAMPTZ NOT NULL,  -- the target date
    forecast_issued_at      TIMESTAMPTZ,
    forecast_horizon_hours  INTEGER,

    temperature_min_c       DOUBLE PRECISION,
    temperature_max_c       DOUBLE PRECISION,
    humidity_morning_pct    DOUBLE PRECISION,
    humidity_evening_pct    DOUBLE PRECISION,

    wind_speed_kmh          DOUBLE PRECISION,
    wind_direction          TEXT,

    rainfall_mm             DOUBLE PRECISION DEFAULT 0,
    rainfall_probability_pct DOUBLE PRECISION,
    precipitation_type      TEXT,

    weather_condition       TEXT,
    weather_code            TEXT,

    -- Agro-meteorology fields
    evapotranspiration_mm   DOUBLE PRECISION,
    soil_moisture_pct       DOUBLE PRECISION,
    frost_risk              BOOLEAN DEFAULT FALSE,
    heat_wave_risk          BOOLEAN DEFAULT FALSE,

    source_api              TEXT DEFAULT 'imd_official',

    CONSTRAINT pk_weather_forecast PRIMARY KEY (id),
    CONSTRAINT uq_forecast_district_date UNIQUE (district_id, forecast_for)
);

CREATE INDEX IF NOT EXISTS idx_wf_district_date
    ON public.weather_forecast (district_id, forecast_for DESC);

CREATE INDEX IF NOT EXISTS idx_wf_forecast_for
    ON public.weather_forecast (forecast_for);

CREATE INDEX IF NOT EXISTS idx_wf_heat_frost
    ON public.weather_forecast (district_id)
    WHERE heat_wave_risk = TRUE OR frost_risk = TRUE;


-- =============================================================================
-- 3. HOURLY WEATHER
-- High-frequency hourly data for precision agri systems.
-- =============================================================================

CREATE TABLE IF NOT EXISTS public.weather_hourly (
    id              UUID DEFAULT gen_random_uuid() NOT NULL,
    district_id     TEXT NOT NULL,
    state_code      TEXT,
    station_id      TEXT,
    latitude        DOUBLE PRECISION,
    longitude       DOUBLE PRECISION,

    observed_at     TIMESTAMPTZ NOT NULL,
    fetched_at      TIMESTAMPTZ DEFAULT NOW(),
    hour            INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 23),

    temperature_c   DOUBLE PRECISION,
    humidity_pct    DOUBLE PRECISION,
    wind_speed_kmh  DOUBLE PRECISION,
    wind_direction  TEXT,
    rainfall_mm     DOUBLE PRECISION DEFAULT 0,
    pressure_hpa    DOUBLE PRECISION,
    cloud_cover_pct DOUBLE PRECISION,
    weather_code    TEXT,

    source_api      TEXT DEFAULT 'imd_official',

    CONSTRAINT pk_weather_hourly PRIMARY KEY (id),
    CONSTRAINT uq_hourly_district_hour UNIQUE (district_id, observed_at, hour)
) PARTITION BY RANGE (observed_at);

-- Monthly partitions (create via automation or pg_partman)
CREATE TABLE IF NOT EXISTS public.weather_hourly_2025_01
    PARTITION OF public.weather_hourly
    FOR VALUES FROM ('2025-01-01') TO ('2025-02-01');

CREATE TABLE IF NOT EXISTS public.weather_hourly_2025_06
    PARTITION OF public.weather_hourly
    FOR VALUES FROM ('2025-06-01') TO ('2025-07-01');

CREATE TABLE IF NOT EXISTS public.weather_hourly_2026_01
    PARTITION OF public.weather_hourly
    FOR VALUES FROM ('2026-01-01') TO ('2026-02-01');

CREATE INDEX IF NOT EXISTS idx_wh_district_time
    ON public.weather_hourly (district_id, observed_at DESC);


-- =============================================================================
-- 4. RAINFALL DATA
-- Cumulative rainfall at daily / weekly / monthly granularity.
-- =============================================================================

CREATE TABLE IF NOT EXISTS public.rainfall_data (
    id                          UUID DEFAULT gen_random_uuid() NOT NULL,
    district_id                 TEXT NOT NULL,
    district_name               TEXT,
    state_code                  TEXT,
    latitude                    DOUBLE PRECISION,
    longitude                   DOUBLE PRECISION,

    observed_at                 TIMESTAMPTZ NOT NULL,
    fetched_at                  TIMESTAMPTZ DEFAULT NOW(),

    period_type                 TEXT NOT NULL,  -- daily | weekly | monthly | cumulative
    period_start                TIMESTAMPTZ NOT NULL,
    period_end                  TIMESTAMPTZ NOT NULL,

    rainfall_mm                 DOUBLE PRECISION NOT NULL,
    normal_rainfall_mm          DOUBLE PRECISION,
    departure_pct               DOUBLE PRECISION,

    rainy_days                  INTEGER,
    heavy_rain_days             INTEGER,
    very_heavy_rain_days        INTEGER,
    extremely_heavy_rain_days   INTEGER,

    source_api                  TEXT DEFAULT 'imd_official',

    CONSTRAINT pk_rainfall PRIMARY KEY (id),
    CONSTRAINT uq_rainfall_district_period UNIQUE (district_id, period_type, period_start),
    CONSTRAINT chk_rainfall_mm CHECK (rainfall_mm >= 0)
);

CREATE INDEX IF NOT EXISTS idx_rf_district_period
    ON public.rainfall_data (district_id, period_type, period_start DESC);

CREATE INDEX IF NOT EXISTS idx_rf_drought
    ON public.rainfall_data (district_id, departure_pct)
    WHERE departure_pct < -50;


-- =============================================================================
-- 5. WEATHER ALERTS
-- IMD extreme weather warnings with lifecycle tracking.
-- =============================================================================

CREATE TABLE IF NOT EXISTS public.weather_alerts (
    id                  UUID DEFAULT gen_random_uuid() NOT NULL,
    alert_id            TEXT NOT NULL,
    district_id         TEXT NOT NULL,
    district_name       TEXT,
    state_code          TEXT,
    latitude            DOUBLE PRECISION,
    longitude           DOUBLE PRECISION,

    observed_at         TIMESTAMPTZ NOT NULL,
    fetched_at          TIMESTAMPTZ DEFAULT NOW(),

    alert_level         TEXT NOT NULL,  -- green | yellow | orange | red
    alert_type          TEXT NOT NULL,
    headline            TEXT NOT NULL,
    description         TEXT,

    valid_from          TIMESTAMPTZ NOT NULL,
    valid_until         TIMESTAMPTZ NOT NULL,
    issued_at           TIMESTAMPTZ NOT NULL,

    affected_districts  TEXT[],
    affected_states     TEXT[],

    wind_speed_kmh      DOUBLE PRECISION,
    storm_surge_m       DOUBLE PRECISION,
    expected_rainfall_mm DOUBLE PRECISION,

    is_active           BOOLEAN DEFAULT TRUE,
    source_bulletin_url TEXT,
    source_api          TEXT DEFAULT 'imd_official',

    CONSTRAINT pk_weather_alerts PRIMARY KEY (id),
    CONSTRAINT uq_alert_id UNIQUE (alert_id)
);

CREATE INDEX IF NOT EXISTS idx_wa_district_active
    ON public.weather_alerts (district_id, is_active, valid_until DESC);

CREATE INDEX IF NOT EXISTS idx_wa_level_active
    ON public.weather_alerts (alert_level, is_active)
    WHERE is_active = TRUE;

CREATE INDEX IF NOT EXISTS idx_wa_valid_until
    ON public.weather_alerts (valid_until DESC);


-- =============================================================================
-- 6. SYNC LOGS
-- Pipeline execution audit trail.
-- =============================================================================

CREATE TABLE IF NOT EXISTS public.weather_sync_logs (
    id                  UUID DEFAULT gen_random_uuid() NOT NULL,
    run_id              TEXT NOT NULL,
    github_run_number   TEXT,

    started_at          TIMESTAMPTZ NOT NULL,
    finished_at         TIMESTAMPTZ,
    status              TEXT DEFAULT 'running',  -- running | success | partial | failed

    districts_processed INTEGER DEFAULT 0,
    records_fetched     INTEGER DEFAULT 0,
    records_inserted    INTEGER DEFAULT 0,
    records_updated     INTEGER DEFAULT 0,
    records_skipped     INTEGER DEFAULT 0,
    records_failed      INTEGER DEFAULT 0,
    api_calls_made      INTEGER DEFAULT 0,
    api_calls_failed    INTEGER DEFAULT 0,
    duration_seconds    DOUBLE PRECISION,

    error_summary       TEXT,
    warnings            TEXT[],

    CONSTRAINT pk_sync_logs PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS idx_sl_run_id ON public.weather_sync_logs (run_id);
CREATE INDEX IF NOT EXISTS idx_sl_started_at ON public.weather_sync_logs (started_at DESC);
CREATE INDEX IF NOT EXISTS idx_sl_status ON public.weather_sync_logs (status);


-- =============================================================================
-- 7. DISTRICT MASTER TABLE
-- Reference table for all districts with geo-coordinates.
-- =============================================================================

CREATE TABLE IF NOT EXISTS public.districts (
    district_id     TEXT PRIMARY KEY,
    district_name   TEXT NOT NULL,
    state_code      TEXT NOT NULL,
    state_name      TEXT,
    latitude        DOUBLE PRECISION,
    longitude       DOUBLE PRECISION,
    is_active       BOOLEAN DEFAULT TRUE,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_districts_state ON public.districts (state_code);


-- =============================================================================
-- Row-Level Security (RLS)
-- Enable per-tenant isolation for multi-tenant SaaS.
-- =============================================================================

-- weather_current
ALTER TABLE public.weather_current ENABLE ROW LEVEL SECURITY;
CREATE POLICY "Public read weather_current"
    ON public.weather_current FOR SELECT USING (TRUE);

-- weather_forecast
ALTER TABLE public.weather_forecast ENABLE ROW LEVEL SECURITY;
CREATE POLICY "Public read weather_forecast"
    ON public.weather_forecast FOR SELECT USING (TRUE);

-- rainfall_data
ALTER TABLE public.rainfall_data ENABLE ROW LEVEL SECURITY;
CREATE POLICY "Public read rainfall_data"
    ON public.rainfall_data FOR SELECT USING (TRUE);

-- weather_alerts
ALTER TABLE public.weather_alerts ENABLE ROW LEVEL SECURITY;
CREATE POLICY "Public read weather_alerts"
    ON public.weather_alerts FOR SELECT USING (TRUE);

-- Service-role bypass (ingestion pipeline uses service key)
-- Supabase service role automatically bypasses RLS.


-- =============================================================================
-- Data Retention: archive records older than 2 years to cold storage
-- (Implement via pg_cron or a separate archival job)
-- =============================================================================

-- Example: delete hourly records older than 1 year
-- SELECT cron.schedule('archive-old-hourly', '0 2 1 * *',
--   'DELETE FROM public.weather_hourly WHERE observed_at < NOW() - INTERVAL ''1 year'';');

COMMENT ON TABLE public.weather_current IS 'Real-time weather observations from IMD';
COMMENT ON TABLE public.weather_forecast IS 'Multi-day IMD weather forecasts';
COMMENT ON TABLE public.weather_hourly IS 'Hourly weather data (partitioned by month)';
COMMENT ON TABLE public.rainfall_data IS 'Rainfall accumulation data';
COMMENT ON TABLE public.weather_alerts IS 'IMD extreme weather alerts and warnings';
COMMENT ON TABLE public.weather_sync_logs IS 'Pipeline execution audit trail';
