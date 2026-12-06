-- =====================================================================
-- PART 1 - MEDALLION STAGING TABLES (Bronze / Silver / Gold) on RDS MySQL 8
-- Run this first; load_layers.py then fills every table from the pipeline CSVs.
-- =====================================================================
CREATE DATABASE IF NOT EXISTS windyride_dw;
USE windyride_dw;

-- ---------------------------------------------------------------------
-- BRONZE: raw, append-only, nothing cleaned. Audit columns on every row.
-- ---------------------------------------------------------------------
DROP TABLE IF EXISTS bronze_tnp_trips;
CREATE TABLE bronze_tnp_trips (
    bronze_id    BIGINT       NOT NULL AUTO_INCREMENT,
    source_name  VARCHAR(40)  NOT NULL,
    batch_id     CHAR(12)     NOT NULL,
    ingested_at  DATETIME     NOT NULL,
    slice_id     CHAR(13)     NOT NULL,        -- e.g. 2026-09-12T18 (sampled hour)
    hour_band    VARCHAR(8)   NOT NULL,
    page_offset  INT          NOT NULL,
    raw_json     JSON         NOT NULL,        -- the API record exactly as received
    PRIMARY KEY (bronze_id)
);

-- the Assignment 2 flat export, every column kept as text
DROP TABLE IF EXISTS bronze_windyride_trips;
CREATE TABLE bronze_windyride_trips (
    bronze_id BIGINT NOT NULL AUTO_INCREMENT,
    trip_id VARCHAR(20), request_time VARCHAR(30), pickup_time VARCHAR(30), dropoff_time VARCHAR(30),
    trip_status VARCHAR(30), rider_id VARCHAR(20), rider_name VARCHAR(100), rider_email VARCHAR(120),
    rider_phone VARCHAR(20), rider_signup_date VARCHAR(20), driver_id VARCHAR(20), driver_name VARCHAR(100),
    driver_email VARCHAR(120), driver_phone VARCHAR(20), driver_home_zone VARCHAR(40),
    driver_hire_date VARCHAR(20), vehicle_plate VARCHAR(20), vehicle_make VARCHAR(30),
    vehicle_model VARCHAR(30), vehicle_year VARCHAR(10), vehicle_color VARCHAR(20),
    vehicle_class VARCHAR(20), class_base_fare VARCHAR(10), class_per_mile VARCHAR(10),
    class_per_minute VARCHAR(10), class_seats VARCHAR(5), pickup_zone VARCHAR(40),
    pickup_region VARCHAR(40), dropoff_zone VARCHAR(40), dropoff_region VARCHAR(40),
    distance_miles VARCHAR(10), duration_min VARCHAR(10), surge_multiplier VARCHAR(10),
    fare_amount VARCHAR(10), promo_codes VARCHAR(40), promo_discount_pct VARCHAR(20),
    discount_amount VARCHAR(10), tip_amount VARCHAR(10), total_amount VARCHAR(10),
    payment_method VARCHAR(20), driver_rating_given VARCHAR(5), weather_condition VARCHAR(20),
    temperature_f VARCHAR(10), precip_in VARCHAR(10),
    source_name VARCHAR(40) NOT NULL,
    ingested_at DATETIME    NOT NULL,
    PRIMARY KEY (bronze_id)
);

-- ---------------------------------------------------------------------
-- SILVER: typed, cleaned, PII masked, conformed to WindyRide zones
-- ---------------------------------------------------------------------
DROP TABLE IF EXISTS qc_log;
CREATE TABLE qc_log (
    run_at DATETIME NOT NULL, source_name VARCHAR(40) NOT NULL, check_name VARCHAR(40) NOT NULL,
    rows_checked INT NOT NULL, rows_passed INT NOT NULL, rows_failed INT NOT NULL
);

DROP TABLE IF EXISTS silver_tnp_quarantine;
CREATE TABLE silver_tnp_quarantine (
    trip_id VARCHAR(64), slice_id CHAR(13), trip_start_timestamp VARCHAR(30),
    pickup_community_area VARCHAR(10), trip_miles VARCHAR(20), fare VARCHAR(20),
    failed_checks VARCHAR(200) NOT NULL, quarantined_at DATETIME NOT NULL
);

DROP TABLE IF EXISTS silver_windyride_quarantine;
CREATE TABLE silver_windyride_quarantine (
    trip_id CHAR(7), request_time DATETIME, rider_id CHAR(6),
    failed_checks VARCHAR(200) NOT NULL, quarantined_at DATETIME NOT NULL
);

DROP TABLE IF EXISTS silver_zone;
CREATE TABLE silver_zone (
    zone_id SMALLINT PRIMARY KEY, zone_name VARCHAR(40) NOT NULL,
    zone_type ENUM('city','region','community_area') NOT NULL,
    parent_zone_id SMALLINT NULL, ca_number TINYINT NULL      -- city's community area number (API join key)
);

DROP TABLE IF EXISTS silver_tnp_trip;
CREATE TABLE silver_tnp_trip (
    trip_token CHAR(16) PRIMARY KEY,              -- city trip_id re-tokenized (salted SHA-256)
    start_ts DATETIME NOT NULL, end_ts DATETIME NULL, trip_date DATE NOT NULL,
    hour_band VARCHAR(8) NOT NULL, pickup_area_no TINYINT NOT NULL, dropoff_area_no TINYINT NULL,
    trip_seconds INT NOT NULL, trip_miles DECIMAL(6,2) NOT NULL, fare DECIMAL(8,2) NOT NULL,
    tip DECIMAL(8,2) NOT NULL, additional_charges DECIMAL(8,2) NOT NULL, trip_total DECIMAL(8,2) NULL,
    pickup_lat_2dp DECIMAL(5,2) NULL, pickup_lon_2dp DECIMAL(5,2) NULL,   -- GPS generalized to ~1 km
    pickup_zone_id SMALLINT NULL, dropoff_zone_id SMALLINT NULL,          -- NULL = outside WindyRide's areas
    in_windyride_area BOOLEAN NOT NULL, loaded_at DATETIME NOT NULL
);

DROP TABLE IF EXISTS silver_rider;
CREATE TABLE silver_rider (
    rider_id CHAR(6) PRIMARY KEY, name_token CHAR(16) NOT NULL, email_token CHAR(16) NOT NULL,
    email_masked VARCHAR(60) NOT NULL, phone_masked CHAR(12) NULL, signup_date DATE NOT NULL
);

DROP TABLE IF EXISTS silver_driver;
CREATE TABLE silver_driver (
    driver_id CHAR(5) PRIMARY KEY, name_token CHAR(16) NOT NULL, email_token CHAR(16) NOT NULL,
    email_masked VARCHAR(60) NOT NULL, phone_masked CHAR(12) NOT NULL,
    home_zone_id SMALLINT NOT NULL, hire_date DATE NOT NULL
);

DROP TABLE IF EXISTS silver_vehicle_class;
CREATE TABLE silver_vehicle_class (
    class_id TINYINT PRIMARY KEY, class_name VARCHAR(20) NOT NULL, base_fare DECIMAL(5,2) NOT NULL,
    per_mile DECIMAL(5,2) NOT NULL, per_minute DECIMAL(5,2) NOT NULL, seats TINYINT NOT NULL
);

DROP TABLE IF EXISTS silver_vehicle;
CREATE TABLE silver_vehicle (
    vehicle_id INT PRIMARY KEY, plate VARCHAR(10) NOT NULL, make VARCHAR(30) NOT NULL,
    model VARCHAR(30) NOT NULL, model_year SMALLINT NOT NULL, color VARCHAR(15) NOT NULL,
    class_id TINYINT NOT NULL
);

DROP TABLE IF EXISTS silver_driver_vehicle;
CREATE TABLE silver_driver_vehicle (
    driver_id CHAR(5) NOT NULL, vehicle_id INT NOT NULL, first_trip_at DATETIME NOT NULL,
    trips INT NOT NULL, PRIMARY KEY (driver_id, vehicle_id)
);

DROP TABLE IF EXISTS silver_weather_hour;
CREATE TABLE silver_weather_hour (
    hour_ts DATETIME PRIMARY KEY, weather_condition VARCHAR(15) NOT NULL,
    temp_f DECIMAL(4,1) NOT NULL, precip_in DECIMAL(4,2) NOT NULL
);

DROP TABLE IF EXISTS silver_promo;
CREATE TABLE silver_promo (promo_code VARCHAR(15) PRIMARY KEY, discount_pct DECIMAL(4,2) NOT NULL);

DROP TABLE IF EXISTS silver_trip_promo;
CREATE TABLE silver_trip_promo (
    trip_id CHAR(7) NOT NULL, promo_code VARCHAR(15) NOT NULL, discount_amount DECIMAL(7,2) NOT NULL,
    PRIMARY KEY (trip_id, promo_code)
);

DROP TABLE IF EXISTS silver_trip;
CREATE TABLE silver_trip (
    trip_id CHAR(7) PRIMARY KEY, rider_id CHAR(6) NOT NULL, driver_id CHAR(5) NULL, vehicle_id INT NULL,
    pickup_zone_id SMALLINT NOT NULL, dropoff_zone_id SMALLINT NULL, weather_hour DATETIME NOT NULL,
    request_ts DATETIME NOT NULL, pickup_ts DATETIME NULL, dropoff_ts DATETIME NULL,
    trip_status VARCHAR(20) NOT NULL, distance_miles DECIMAL(6,2) NULL, duration_min DECIMAL(6,1) NULL,
    surge_multiplier DECIMAL(3,1) NOT NULL, fare_amount DECIMAL(8,2) NULL, tip_amount DECIMAL(7,2) NULL,
    payment_method VARCHAR(12) NULL, driver_rating_given TINYINT NULL
);

-- ---------------------------------------------------------------------
-- GOLD: analytics tables combining WindyRide with the live market data
-- ---------------------------------------------------------------------
DROP TABLE IF EXISTS gold_area_supply_vs_market;
CREATE TABLE gold_area_supply_vs_market (
    zone_id SMALLINT PRIMARY KEY, community_area VARCHAR(40) NOT NULL, region VARCHAR(40) NOT NULL,
    wr_requests INT, wr_no_driver_pct DECIMAL(5,1), wr_avg_surge DECIMAL(4,2), wr_avg_miles DECIMAL(6,2),
    mkt_sample_trips INT, mkt_avg_miles DECIMAL(6,2), mkt_avg_fare DECIMAL(8,2), mkt_min_per_mile DECIMAL(6,2),
    wr_share_pct DECIMAL(5,2), mkt_share_pct DECIMAL(5,2), share_gap_pct DECIMAL(6,2)
);

DROP TABLE IF EXISTS gold_hour_slice_supply_vs_market;
CREATE TABLE gold_hour_slice_supply_vs_market (
    slice_id CHAR(13) PRIMARY KEY, slice_date DATE NOT NULL, hour_band VARCHAR(8) NOT NULL,
    mkt_sample_trips INT, mkt_avg_fare DECIMAL(8,2), mkt_fare_per_mile DECIMAL(6,2),
    mkt_min_per_mile DECIMAL(6,2), wr_requests INT, wr_avg_surge DECIMAL(4,2),
    wr_no_driver_pct DECIMAL(5,1), is_weekend BOOLEAN NOT NULL
);
