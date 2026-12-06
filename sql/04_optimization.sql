-- =====================================================================
-- PART 2b - QUERY PROFILING & OPTIMIZATION (RDS MySQL: EXPLAIN ANALYZE)
-- =====================================================================
USE windyride_dw;
ANALYZE TABLE fact_ride_request, dim_zone, dim_driver, dim_hour, dim_date, dim_weather, dim_vehicle;

-- ---------------------------------------------------------------------
-- 1. Baseline: profile the five Part 2 queries, keep the most expensive one
-- ---------------------------------------------------------------------
EXPLAIN ANALYZE
SELECT  IF(GROUPING(z.region), 'ALL REGIONS', z.region) AS region,
        IF(GROUPING(d.driver_tier), 'all tiers', d.driver_tier) AS driver_tier,
        COUNT(*) AS completed_trips, ROUND(SUM(f.net_revenue), 0) AS net_revenue,
        ROUND(AVG(f.net_revenue), 2) AS revenue_per_trip
FROM    fact_ride_request f
JOIN    dim_zone   z ON z.zone_key   = f.pickup_zone_key
JOIN    dim_driver d ON d.driver_key = f.driver_key
WHERE   f.is_completed
GROUP BY z.region, d.driver_tier WITH ROLLUP;

EXPLAIN ANALYZE
SELECT  h.hour_band, IF(dt.is_weekend, 'weekend', 'weekday') AS day_type, COUNT(*) AS requests,
        ROUND(100 * AVG(f.is_no_driver), 1) AS no_driver_pct, ROUND(AVG(f.surge_multiplier), 2) AS avg_surge
FROM    fact_ride_request f
JOIN    dim_hour h  ON h.hour_key = f.hour_key
JOIN    dim_date dt ON dt.date_key = f.date_key
GROUP BY h.hour_band, day_type
ORDER BY no_driver_pct DESC;

EXPLAIN ANALYZE
SELECT  z.region, w.severity, COUNT(*) AS requests, ROUND(AVG(f.wait_min), 1) AS avg_wait_min,
        ROUND(100 * AVG(f.is_no_driver), 1) AS no_driver_pct
FROM    fact_ride_request f
JOIN    dim_zone    z ON z.zone_key    = f.pickup_zone_key
JOIN    dim_weather w ON w.weather_key = f.weather_key
GROUP BY z.region, w.severity
HAVING  COUNT(*) >= 20
ORDER BY z.region, FIELD(w.severity, 'none', 'mild', 'severe');

EXPLAIN ANALYZE
SELECT  v.class_name, IF(v.is_fleet_car, 'fleet', 'private') AS ownership, COUNT(*) AS completed_trips,
        ROUND(AVG(f.net_revenue), 2) AS revenue_per_trip,
        ROUND(100 * SUM(f.net_revenue) / SUM(SUM(f.net_revenue)) OVER (), 1) AS pct_of_revenue
FROM    fact_ride_request f
JOIN    dim_vehicle v ON v.vehicle_key = f.vehicle_key
WHERE   f.is_completed
GROUP BY v.class_name, ownership
ORDER BY revenue_per_trip DESC;

EXPLAIN ANALYZE
WITH area AS (
    SELECT z.region, z.community_area, COUNT(*) AS requests, SUM(f.net_revenue) / COUNT(*) AS revenue_per_request
    FROM fact_ride_request f JOIN dim_zone z ON z.zone_key = f.pickup_zone_key
    GROUP BY z.region, z.community_area
)
SELECT region, community_area, requests, ROUND(revenue_per_request, 2), rnk
FROM (SELECT area.*, RANK() OVER (PARTITION BY region ORDER BY revenue_per_request DESC) AS rnk FROM area) r
WHERE rnk <= 3 ORDER BY region, rnk;

-- ---------------------------------------------------------------------
-- 2. Optimization for the most expensive query (P2-Q1, the region x tier ROLLUP):
--    a materialized summary table at the (region, driver_tier) grain.
--    MySQL has no native materialized views, so this is the standard emulation:
--    an aggregate table rebuilt by the nightly ELT after the fact table loads.
-- ---------------------------------------------------------------------
DROP TABLE IF EXISTS mv_revenue_region_tier;
CREATE TABLE mv_revenue_region_tier (
    region          VARCHAR(40)   NOT NULL,
    driver_tier     VARCHAR(10)   NOT NULL,
    completed_trips INT           NOT NULL,
    net_revenue     DECIMAL(12,2) NOT NULL,
    PRIMARY KEY (region, driver_tier)
);
INSERT INTO mv_revenue_region_tier
SELECT z.region, d.driver_tier, COUNT(*), SUM(f.net_revenue)
FROM   fact_ride_request f
JOIN   dim_zone   z ON z.zone_key   = f.pickup_zone_key
JOIN   dim_driver d ON d.driver_key = f.driver_key
WHERE  f.is_completed
GROUP BY z.region, d.driver_tier;

-- same answer, now read from 27 pre-aggregated rows instead of joining 8,000 fact rows
EXPLAIN ANALYZE
SELECT  IF(GROUPING(region), 'ALL REGIONS', region)            AS region,
        IF(GROUPING(driver_tier), 'all tiers', driver_tier)    AS driver_tier,
        SUM(completed_trips)                                   AS completed_trips,
        ROUND(SUM(net_revenue), 0)                             AS net_revenue,
        ROUND(SUM(net_revenue) / SUM(completed_trips), 2)      AS revenue_per_trip
FROM    mv_revenue_region_tier
GROUP BY region, driver_tier WITH ROLLUP;

-- the optimized query itself (results must match P2-Q1)
SELECT  IF(GROUPING(region), 'ALL REGIONS', region)            AS region,
        IF(GROUPING(driver_tier), 'all tiers', driver_tier)    AS driver_tier,
        SUM(completed_trips)                                   AS completed_trips,
        ROUND(SUM(net_revenue), 0)                             AS net_revenue,
        ROUND(SUM(net_revenue) / SUM(completed_trips), 2)      AS revenue_per_trip
FROM    mv_revenue_region_tier
GROUP BY region, driver_tier WITH ROLLUP;
