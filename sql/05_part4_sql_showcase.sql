-- =====================================================================
-- PART 4a - RELATIONAL WAREHOUSE SHOWCASE (3 queries)
-- Things a key-value or graph store would make painful: time-series windows,
-- hierarchical rollups, and point-in-time history through the SCD2 dimension.
-- =====================================================================
USE windyride_dw;

-- ---------------------------------------------------------------------
-- P4-SQL1. Is revenue trending up? Daily net revenue with a 7-day moving average
--          and the change versus the same weekday one week earlier.
-- ---------------------------------------------------------------------
WITH daily AS (
    SELECT  dt.full_date, dt.day_name,
            SUM(f.net_revenue)                AS net_revenue,
            ROUND(100 * AVG(f.is_no_driver), 1) AS no_driver_pct
    FROM    fact_ride_request f
    JOIN    dim_date dt ON dt.date_key = f.date_key
    GROUP BY dt.full_date, dt.day_name
)
SELECT  full_date, day_name,
        ROUND(net_revenue, 0)                                                      AS net_revenue,
        ROUND(AVG(net_revenue) OVER (ORDER BY full_date
              ROWS BETWEEN 6 PRECEDING AND CURRENT ROW), 0)                        AS revenue_7d_avg,
        ROUND(net_revenue - LAG(net_revenue, 7) OVER (ORDER BY full_date), 0)      AS vs_same_day_last_week,
        no_driver_pct
FROM    daily
ORDER BY full_date;

-- ---------------------------------------------------------------------
-- P4-SQL2. Where along the zone hierarchy do riders wait longest? Requests, wait and
--          no-driver rate per community area, rolled up to region and to the whole city.
--          (ROLLUP over the region -> community area hierarchy, GROUPING() labels)
-- ---------------------------------------------------------------------
SELECT  CASE WHEN GROUPING(z.region) THEN 'CITY TOTAL'
             WHEN GROUPING(z.community_area) THEN CONCAT(z.region, ' (region total)')
             ELSE z.region END                                 AS region,
        IF(GROUPING(z.community_area), '', z.community_area)    AS community_area,
        COUNT(*)                                               AS requests,
        ROUND(AVG(f.wait_min), 2)                              AS avg_wait_min,
        ROUND(100 * AVG(f.is_no_driver), 1)                    AS no_driver_pct
FROM    fact_ride_request f
JOIN    dim_zone z ON z.zone_key = f.pickup_zone_key
GROUP BY z.region, z.community_area WITH ROLLUP;

-- ---------------------------------------------------------------------
-- P4-SQL3. Did the Sep 1 re-tiering match real behaviour? For each kind of tier change,
--          compare the drivers' August version (expired SCD2 row) with their September
--          version (current row): trips per day and revenue per trip.
--          Pairs the two versions of each driver through the business key.
-- ---------------------------------------------------------------------
WITH version_stats AS (
    SELECT  d.driver_key, d.driver_id, d.driver_tier, d.valid_from, d.is_current,
            COUNT(f.request_key)  AS trips,
            SUM(f.net_revenue)    AS revenue
    FROM    dim_driver d
    LEFT JOIN fact_ride_request f
           ON f.driver_key = d.driver_key AND f.is_completed
    GROUP BY d.driver_key, d.driver_id, d.driver_tier, d.valid_from, d.is_current
)
SELECT  CONCAT(old_v.driver_tier, ' -> ', new_v.driver_tier)   AS tier_change,
        COUNT(*)                                               AS drivers,
        ROUND(SUM(old_v.trips) / COUNT(*) / 31, 2)             AS aug_trips_per_day,
        ROUND(SUM(new_v.trips) / COUNT(*) / 30, 2)             AS sep_trips_per_day,
        ROUND(SUM(old_v.revenue) / SUM(old_v.trips), 2)        AS aug_revenue_per_trip,
        ROUND(SUM(new_v.revenue) / SUM(new_v.trips), 2)        AS sep_revenue_per_trip
FROM    version_stats old_v
JOIN    version_stats new_v
        ON  new_v.driver_id = old_v.driver_id
        AND old_v.is_current = FALSE                -- expired row (Aug 1 - Aug 31)
        AND new_v.is_current = TRUE                 -- active row (from Sep 1)
GROUP BY tier_change
ORDER BY tier_change;
