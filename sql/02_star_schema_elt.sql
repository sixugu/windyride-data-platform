-- =====================================================================
-- PART 2 - STAR SCHEMA: DDL + SQL ELT from the Silver tables + SCD Type 2
--
-- Grain of the fact table: ONE ROW PER WINDYRIDE RIDE REQUEST
-- (completed, cancelled or no-driver-found), 8,000 rows for Aug 1 - Sep 30 2026.
-- =====================================================================
USE windyride_dw;

DROP TABLE IF EXISTS fact_ride_request;
DROP TABLE IF EXISTS dim_date;
DROP TABLE IF EXISTS dim_hour;
DROP TABLE IF EXISTS dim_zone;
DROP TABLE IF EXISTS dim_rider;
DROP TABLE IF EXISTS dim_driver;
DROP TABLE IF EXISTS dim_vehicle;
DROP TABLE IF EXISTS dim_weather;

-- ---------------------------------------------------------------------
-- Dimensions (surrogate keys everywhere; business keys kept for lookups)
-- ---------------------------------------------------------------------
CREATE TABLE dim_date (
    date_key      INT          PRIMARY KEY,     -- yyyymmdd
    full_date     DATE         NOT NULL UNIQUE,
    day_name      VARCHAR(9)   NOT NULL,
    day_of_week   TINYINT      NOT NULL,        -- 1 = Sunday (MySQL DAYOFWEEK)
    is_weekend    BOOLEAN      NOT NULL,
    week_of_year  TINYINT      NOT NULL,
    month_num     TINYINT      NOT NULL,
    month_name    VARCHAR(9)   NOT NULL
);

CREATE TABLE dim_hour (
    hour_key      TINYINT      PRIMARY KEY,     -- 0..23
    hour_band     VARCHAR(8)   NOT NULL,        -- am_rush / midday / pm_rush / night
    is_peak       BOOLEAN      NOT NULL
);

-- the zone hierarchy flattened into one row per community area (star, not snowflake)
CREATE TABLE dim_zone (
    zone_key      SMALLINT     PRIMARY KEY AUTO_INCREMENT,
    zone_id       SMALLINT     NOT NULL UNIQUE, -- business key from silver_zone
    community_area VARCHAR(40) NOT NULL,
    ca_number     TINYINT      NOT NULL,
    region        VARCHAR(40)  NOT NULL,
    city          VARCHAR(20)  NOT NULL
);

CREATE TABLE dim_rider (
    rider_key     INT          PRIMARY KEY AUTO_INCREMENT,
    rider_id      CHAR(6)      NOT NULL UNIQUE,
    email_domain  VARCHAR(40)  NOT NULL,        -- from the masked email, no identity
    signup_date   DATE         NOT NULL,
    signup_year   SMALLINT     NOT NULL
);

-- SCD TYPE 2: one row per version of a driver; tier is re-evaluated monthly
CREATE TABLE dim_driver (
    driver_key    INT          PRIMARY KEY AUTO_INCREMENT,  -- surrogate key (one per version)
    driver_id     CHAR(5)      NOT NULL,                    -- business key
    driver_tier   ENUM('Bronze','Silver','Gold') NOT NULL,  -- the tracked (type 2) attribute
    home_area     VARCHAR(40)  NOT NULL,
    home_region   VARCHAR(40)  NOT NULL,
    hire_date     DATE         NOT NULL,
    valid_from    DATE         NOT NULL,
    valid_to      DATE         NOT NULL,                    -- 9999-12-31 for the open version
    is_current    BOOLEAN      NOT NULL,
    KEY idx_driver_bk (driver_id, valid_from)
);

-- vehicle class rates folded into the vehicle dimension
CREATE TABLE dim_vehicle (
    vehicle_key   INT          PRIMARY KEY AUTO_INCREMENT,
    vehicle_id    INT          NOT NULL UNIQUE,
    plate         VARCHAR(10)  NOT NULL,
    make          VARCHAR(30)  NOT NULL,
    model         VARCHAR(30)  NOT NULL,
    model_year    SMALLINT     NOT NULL,
    class_name    VARCHAR(20)  NOT NULL,
    seats         TINYINT      NOT NULL,
    base_fare     DECIMAL(5,2) NOT NULL,
    per_mile      DECIMAL(5,2) NOT NULL,
    is_fleet_car  BOOLEAN      NOT NULL                     -- driven by 2+ drivers
);

CREATE TABLE dim_weather (
    weather_key   INT          PRIMARY KEY AUTO_INCREMENT,
    hour_ts       DATETIME     NOT NULL UNIQUE,
    weather_condition VARCHAR(15) NOT NULL,
    severity      ENUM('none','mild','severe') NOT NULL,
    temp_f        DECIMAL(4,1) NOT NULL,
    precip_in     DECIMAL(4,2) NOT NULL
);

-- ---------------------------------------------------------------------
-- Fact table
-- ---------------------------------------------------------------------
CREATE TABLE fact_ride_request (
    request_key      INT          PRIMARY KEY AUTO_INCREMENT,
    trip_id          CHAR(7)      NOT NULL UNIQUE,          -- degenerate dimension
    date_key         INT          NOT NULL,
    hour_key         TINYINT      NOT NULL,
    pickup_zone_key  SMALLINT     NOT NULL,
    dropoff_zone_key SMALLINT     NULL,
    rider_key        INT          NOT NULL,
    driver_key       INT          NULL,                     -- the driver VERSION valid at request time
    vehicle_key      INT          NULL,
    weather_key      INT          NOT NULL,
    trip_status      VARCHAR(20)  NOT NULL,
    is_completed     BOOLEAN      NOT NULL,
    is_no_driver     BOOLEAN      NOT NULL,
    surge_multiplier DECIMAL(3,1) NOT NULL,
    fare_amount      DECIMAL(8,2) NOT NULL DEFAULT 0,
    discount_amount  DECIMAL(7,2) NOT NULL DEFAULT 0,
    tip_amount       DECIMAL(7,2) NOT NULL DEFAULT 0,
    net_revenue      DECIMAL(8,2) NOT NULL DEFAULT 0,       -- fare - discount (tips go to the driver)
    distance_miles   DECIMAL(6,2) NULL,
    duration_min     DECIMAL(6,1) NULL,
    wait_min         DECIMAL(6,1) NULL,
    CONSTRAINT fk_f_date    FOREIGN KEY (date_key)         REFERENCES dim_date (date_key),
    CONSTRAINT fk_f_hour    FOREIGN KEY (hour_key)         REFERENCES dim_hour (hour_key),
    CONSTRAINT fk_f_pickup  FOREIGN KEY (pickup_zone_key)  REFERENCES dim_zone (zone_key),
    CONSTRAINT fk_f_dropoff FOREIGN KEY (dropoff_zone_key) REFERENCES dim_zone (zone_key),
    CONSTRAINT fk_f_rider   FOREIGN KEY (rider_key)        REFERENCES dim_rider (rider_key),
    CONSTRAINT fk_f_driver  FOREIGN KEY (driver_key)       REFERENCES dim_driver (driver_key),
    CONSTRAINT fk_f_vehicle FOREIGN KEY (vehicle_key)      REFERENCES dim_vehicle (vehicle_key),
    CONSTRAINT fk_f_weather FOREIGN KEY (weather_key)      REFERENCES dim_weather (weather_key)
);

-- =====================================================================
-- ELT: populate the dimensions from Silver
-- =====================================================================
INSERT INTO dim_date
WITH RECURSIVE d AS (
    SELECT DATE('2026-08-01') AS dt
    UNION ALL SELECT dt + INTERVAL 1 DAY FROM d WHERE dt < '2026-09-30'
)
SELECT DATE_FORMAT(dt, '%Y%m%d') + 0, dt, DAYNAME(dt), DAYOFWEEK(dt),
       DAYOFWEEK(dt) IN (1, 7), WEEK(dt, 3), MONTH(dt), MONTHNAME(dt)
FROM d;

INSERT INTO dim_hour
WITH RECURSIVE h AS (SELECT 0 AS hr UNION ALL SELECT hr + 1 FROM h WHERE hr < 23)
SELECT hr,
       CASE WHEN hr BETWEEN 6 AND 9 THEN 'am_rush' WHEN hr BETWEEN 10 AND 15 THEN 'midday'
            WHEN hr BETWEEN 16 AND 19 THEN 'pm_rush' ELSE 'night' END,
       hr BETWEEN 6 AND 9 OR hr BETWEEN 16 AND 19
FROM h;

INSERT INTO dim_zone (zone_id, community_area, ca_number, region, city)
SELECT a.zone_id, a.zone_name, a.ca_number, r.zone_name, c.zone_name
FROM silver_zone a
JOIN silver_zone r ON r.zone_id = a.parent_zone_id
JOIN silver_zone c ON c.zone_id = r.parent_zone_id
WHERE a.zone_type = 'community_area'
ORDER BY a.zone_id;

INSERT INTO dim_rider (rider_id, email_domain, signup_date, signup_year)
SELECT rider_id, SUBSTRING_INDEX(email_masked, '@', -1), signup_date, YEAR(signup_date)
FROM silver_rider ORDER BY rider_id;

INSERT INTO dim_vehicle (vehicle_id, plate, make, model, model_year, class_name, seats,
                         base_fare, per_mile, is_fleet_car)
SELECT v.vehicle_id, v.plate, v.make, v.model, v.model_year, c.class_name, c.seats,
       c.base_fare, c.per_mile,
       (SELECT COUNT(*) FROM silver_driver_vehicle dv WHERE dv.vehicle_id = v.vehicle_id) >= 2
FROM silver_vehicle v
JOIN silver_vehicle_class c ON c.class_id = v.class_id
ORDER BY v.vehicle_id;

INSERT INTO dim_weather (hour_ts, weather_condition, severity, temp_f, precip_in)
SELECT hour_ts, weather_condition,
       CASE WHEN weather_condition = 'Thunderstorm' OR precip_in >= 0.20 THEN 'severe'
            WHEN weather_condition IN ('Rain', 'Fog') THEN 'mild' ELSE 'none' END,
       temp_f, precip_in
FROM silver_weather_hour ORDER BY hour_ts;

-- ---------------------------------------------------------------------
-- dim_driver, SCD TYPE 2
-- Step 1: initial load as of Aug 1 2026. Tier from tenure (Gold >= 3 yrs, Silver >= 1 yr).
-- ---------------------------------------------------------------------
INSERT INTO dim_driver (driver_id, driver_tier, home_area, home_region, hire_date,
                        valid_from, valid_to, is_current)
SELECT d.driver_id,
       CASE WHEN d.hire_date <= '2023-08-01' THEN 'Gold'
            WHEN d.hire_date <= '2025-08-01' THEN 'Silver' ELSE 'Bronze' END,
       z.community_area, z.region, d.hire_date,
       '2026-08-01', '9999-12-31', TRUE
FROM silver_driver d
JOIN dim_zone z ON z.zone_id = d.home_zone_id
ORDER BY d.driver_id;

-- Step 2: monthly re-tiering on Sep 1 2026, based on each driver's August performance.
-- Tiers move one step only when performance clearly disagrees with the current tier:
--   Gold   -> Silver  fewer than 5 completed trips in August
--   Silver -> Gold    20+ completed trips and average rating >= 4.5
--   Silver -> Bronze  fewer than 3 completed trips
--   Bronze -> Silver  12+ completed trips and average rating >= 4.4
DROP TEMPORARY TABLE IF EXISTS stg_driver_tier_2026_09;
CREATE TEMPORARY TABLE stg_driver_tier_2026_09 AS
SELECT c.driver_id, c.driver_tier AS old_tier, a.trips AS aug_trips, ROUND(a.rating, 2) AS aug_rating,
       CASE WHEN c.driver_tier = 'Gold'   AND a.trips < 5                       THEN 'Silver'
            WHEN c.driver_tier = 'Silver' AND a.trips >= 20 AND a.rating >= 4.5 THEN 'Gold'
            WHEN c.driver_tier = 'Silver' AND a.trips < 3                       THEN 'Bronze'
            WHEN c.driver_tier = 'Bronze' AND a.trips >= 12 AND a.rating >= 4.4 THEN 'Silver'
            ELSE c.driver_tier END AS new_tier
FROM dim_driver c
JOIN (SELECT d.driver_id, COUNT(t.trip_id) AS trips, AVG(t.driver_rating_given) AS rating
      FROM silver_driver d
      LEFT JOIN silver_trip t
             ON t.driver_id = d.driver_id
            AND t.trip_status = 'completed'
            AND t.request_ts >= '2026-08-01' AND t.request_ts < '2026-09-01'
      GROUP BY d.driver_id) a ON a.driver_id = c.driver_id
WHERE c.is_current = TRUE;

-- the tier changes this run will apply
SELECT old_tier, new_tier, COUNT(*) AS drivers
FROM stg_driver_tier_2026_09 WHERE old_tier <> new_tier
GROUP BY old_tier, new_tier;

-- Step 3: expire the current version of every driver whose tier changed ...
UPDATE dim_driver dd
JOIN stg_driver_tier_2026_09 s ON s.driver_id = dd.driver_id
SET dd.valid_to = '2026-08-31', dd.is_current = FALSE
WHERE dd.is_current = TRUE AND dd.driver_tier <> s.new_tier;

-- ... and insert the new active version (same business key, new surrogate key)
INSERT INTO dim_driver (driver_id, driver_tier, home_area, home_region, hire_date,
                        valid_from, valid_to, is_current)
SELECT old.driver_id, s.new_tier, old.home_area, old.home_region, old.hire_date,
       '2026-09-01', '9999-12-31', TRUE
FROM dim_driver old
JOIN stg_driver_tier_2026_09 s ON s.driver_id = old.driver_id
WHERE old.valid_to = '2026-08-31' AND old.is_current = FALSE;

-- =====================================================================
-- ELT: populate the fact table (each request picks the driver version valid that day)
-- =====================================================================
INSERT INTO fact_ride_request (trip_id, date_key, hour_key, pickup_zone_key, dropoff_zone_key,
       rider_key, driver_key, vehicle_key, weather_key, trip_status, is_completed, is_no_driver,
       surge_multiplier, fare_amount, discount_amount, tip_amount, net_revenue,
       distance_miles, duration_min, wait_min)
SELECT t.trip_id,
       DATE_FORMAT(t.request_ts, '%Y%m%d') + 0,
       HOUR(t.request_ts),
       zp.zone_key, zd.zone_key, r.rider_key, dd.driver_key, v.vehicle_key, w.weather_key,
       t.trip_status,
       t.trip_status = 'completed',
       t.trip_status = 'no_driver_found',
       t.surge_multiplier,
       COALESCE(t.fare_amount, 0),
       COALESCE(p.discount, 0),
       COALESCE(t.tip_amount, 0),
       COALESCE(t.fare_amount, 0) - COALESCE(p.discount, 0),
       t.distance_miles, t.duration_min,
       ROUND(TIMESTAMPDIFF(SECOND, t.request_ts, t.pickup_ts) / 60, 1)
FROM silver_trip t
JOIN dim_zone zp      ON zp.zone_id = t.pickup_zone_id
LEFT JOIN dim_zone zd ON zd.zone_id = t.dropoff_zone_id
JOIN dim_rider r      ON r.rider_id = t.rider_id
LEFT JOIN dim_driver dd
       ON dd.driver_id = t.driver_id
      AND DATE(t.request_ts) BETWEEN dd.valid_from AND dd.valid_to     -- point-in-time SCD2 lookup
LEFT JOIN dim_vehicle v ON v.vehicle_id = t.vehicle_id
JOIN dim_weather w    ON w.hour_ts = t.weather_hour
LEFT JOIN (SELECT trip_id, SUM(discount_amount) AS discount
           FROM silver_trip_promo GROUP BY trip_id) p ON p.trip_id = t.trip_id
ORDER BY t.trip_id;

-- =====================================================================
-- Checks: row counts and the SCD2 proof
-- =====================================================================
SELECT 'fact_ride_request' AS tbl, COUNT(*) AS n FROM fact_ride_request
UNION ALL SELECT 'dim_date', COUNT(*) FROM dim_date
UNION ALL SELECT 'dim_hour', COUNT(*) FROM dim_hour
UNION ALL SELECT 'dim_zone', COUNT(*) FROM dim_zone
UNION ALL SELECT 'dim_rider', COUNT(*) FROM dim_rider
UNION ALL SELECT 'dim_driver (all versions)', COUNT(*) FROM dim_driver
UNION ALL SELECT 'dim_driver (current)', SUM(is_current) FROM dim_driver
UNION ALL SELECT 'dim_vehicle', COUNT(*) FROM dim_vehicle
UNION ALL SELECT 'dim_weather', COUNT(*) FROM dim_weather;

-- SCD2 proof: a driver with an expired row and a new active row
SELECT driver_key, driver_id, driver_tier, valid_from, valid_to, is_current
FROM dim_driver
WHERE driver_id IN (SELECT driver_id FROM dim_driver GROUP BY driver_id HAVING COUNT(*) > 1)
ORDER BY driver_id, valid_from
LIMIT 6;
