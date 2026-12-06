-- =====================================================================
-- PART 2b - ANALYTICAL QUERIES ON THE STAR SCHEMA (fact_ride_request + dims)
-- =====================================================================
USE windyride_dw;

-- ---------------------------------------------------------------------
-- P2-Q1. How much net revenue does each region bring in, split by the tier the driver held
--        at the time of the ride, with subtotals per region and a grand total?
--        (multi-dimensional aggregation: WITH ROLLUP + GROUPING(); SCD2 point-in-time tier)
-- ---------------------------------------------------------------------
SELECT  IF(GROUPING(z.region), 'ALL REGIONS', z.region)        AS region,
        IF(GROUPING(d.driver_tier), 'all tiers', d.driver_tier) AS driver_tier,
        COUNT(*)                                                AS completed_trips,
        ROUND(SUM(f.net_revenue), 0)                            AS net_revenue,
        ROUND(AVG(f.net_revenue), 2)                            AS revenue_per_trip
FROM    fact_ride_request f
JOIN    dim_zone   z ON z.zone_key   = f.pickup_zone_key
JOIN    dim_driver d ON d.driver_key = f.driver_key
WHERE   f.is_completed
GROUP BY z.region, d.driver_tier WITH ROLLUP;

-- ---------------------------------------------------------------------
-- P2-Q2. When is supply weakest? No-driver rate and average surge by hour band,
--        weekday vs weekend.
-- ---------------------------------------------------------------------
SELECT  h.hour_band,
        IF(dt.is_weekend, 'weekend', 'weekday')                AS day_type,
        COUNT(*)                                               AS requests,
        ROUND(100 * AVG(f.is_no_driver), 1)                    AS no_driver_pct,
        ROUND(AVG(f.surge_multiplier), 2)                      AS avg_surge
FROM    fact_ride_request f
JOIN    dim_hour h  ON h.hour_key = f.hour_key
JOIN    dim_date dt ON dt.date_key = f.date_key
GROUP BY h.hour_band, day_type
ORDER BY no_driver_pct DESC;

-- ---------------------------------------------------------------------
-- P2-Q3. How much does severe weather hurt riders in each region?
--        Average wait and no-driver rate by region and weather severity.
-- ---------------------------------------------------------------------
SELECT  z.region,
        w.severity,
        COUNT(*)                                               AS requests,
        ROUND(AVG(f.wait_min), 1)                              AS avg_wait_min,
        ROUND(100 * AVG(f.is_no_driver), 1)                    AS no_driver_pct
FROM    fact_ride_request f
JOIN    dim_zone    z ON z.zone_key    = f.pickup_zone_key
JOIN    dim_weather w ON w.weather_key = f.weather_key
GROUP BY z.region, w.severity
HAVING  COUNT(*) >= 20
ORDER BY z.region, FIELD(w.severity, 'none', 'mild', 'severe');

-- ---------------------------------------------------------------------
-- P2-Q4. Do shared fleet cars earn as much per trip as private cars, by vehicle class,
--        and what share of total revenue does each slice bring? (window SUM OVER)
-- ---------------------------------------------------------------------
SELECT  v.class_name,
        IF(v.is_fleet_car, 'fleet', 'private')                 AS ownership,
        COUNT(*)                                               AS completed_trips,
        ROUND(AVG(f.net_revenue), 2)                           AS revenue_per_trip,
        ROUND(100 * SUM(f.net_revenue) / SUM(SUM(f.net_revenue)) OVER (), 1) AS pct_of_revenue
FROM    fact_ride_request f
JOIN    dim_vehicle v ON v.vehicle_key = f.vehicle_key
WHERE   f.is_completed
GROUP BY v.class_name, ownership
ORDER BY revenue_per_trip DESC;

-- ---------------------------------------------------------------------
-- P2-Q5. Which 3 community areas in each region earn the most per ride request?
--        (CTE + RANK window)
-- ---------------------------------------------------------------------
WITH area AS (
    SELECT  z.region, z.community_area,
            COUNT(*)                         AS requests,
            SUM(f.net_revenue) / COUNT(*)    AS revenue_per_request
    FROM    fact_ride_request f
    JOIN    dim_zone z ON z.zone_key = f.pickup_zone_key
    GROUP BY z.region, z.community_area
)
SELECT  region, community_area, requests,
        ROUND(revenue_per_request, 2) AS revenue_per_request,
        rnk                           AS rank_in_region
FROM (SELECT area.*, RANK() OVER (PARTITION BY region ORDER BY revenue_per_request DESC) AS rnk
      FROM area) ranked
WHERE rnk <= 3
ORDER BY region, rnk;
