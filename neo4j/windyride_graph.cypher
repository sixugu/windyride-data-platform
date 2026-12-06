// =====================================================================
// WindyRide - Assignment 3, Part 3 + Part 4b: Neo4j property graph
//
// Slice of the domain: who drives which car, who rides with whom, where drivers are based.
//   Nodes:  (:Driver) (:Vehicle) (:VehicleClass) (:Rider) (:Zone)
//   Rels:   (:Driver)-[:DROVE {trips, first_trip_at}]->(:Vehicle)
//           (:Vehicle)-[:OF_CLASS]->(:VehicleClass)
//           (:Driver)-[:BASED_IN]->(:Zone)
//           (:Zone)-[:PART_OF]->(:Zone)                community area -> region -> Chicago
//           (:Rider)-[:RODE_WITH {trips, last_ride}]->(:Driver)
//
// Loading: load_neo4j.py reads the Silver CSVs and runs the statements in section 1
// with UNWIND $rows batches (no PII: riders and drivers are ids + masked/derived fields).
// =====================================================================

// ---------------------------------------------------------------------
// 1. SCHEMA + LOAD (parameterized; $rows is sent by load_neo4j.py)
// ---------------------------------------------------------------------
CREATE CONSTRAINT driver_id  IF NOT EXISTS FOR (d:Driver)       REQUIRE d.driver_id  IS UNIQUE;
CREATE CONSTRAINT vehicle_id IF NOT EXISTS FOR (v:Vehicle)      REQUIRE v.vehicle_id IS UNIQUE;
CREATE CONSTRAINT class_name IF NOT EXISTS FOR (c:VehicleClass) REQUIRE c.name       IS UNIQUE;
CREATE CONSTRAINT rider_id   IF NOT EXISTS FOR (r:Rider)        REQUIRE r.rider_id   IS UNIQUE;
CREATE CONSTRAINT zone_id    IF NOT EXISTS FOR (z:Zone)         REQUIRE z.zone_id    IS UNIQUE;

// zones + hierarchy
UNWIND $rows AS row
MERGE (z:Zone {zone_id: row.zone_id})
SET z.name = row.zone_name, z.type = row.zone_type;

UNWIND $rows AS row
MATCH (child:Zone {zone_id: row.zone_id}), (parent:Zone {zone_id: row.parent_zone_id})
MERGE (child)-[:PART_OF]->(parent);

// vehicle classes, vehicles
UNWIND $rows AS row
MERGE (c:VehicleClass {name: row.class_name})
SET c.base_fare = row.base_fare, c.per_mile = row.per_mile, c.seats = row.seats;

UNWIND $rows AS row
MERGE (v:Vehicle {vehicle_id: row.vehicle_id})
SET v.plate = row.plate, v.make = row.make, v.model = row.model, v.is_fleet = row.is_fleet
WITH v, row
MATCH (c:VehicleClass {name: row.class_name})
MERGE (v)-[:OF_CLASS]->(c);

// drivers (no names, emails or phones in the graph)
UNWIND $rows AS row
MERGE (d:Driver {driver_id: row.driver_id})
SET d.hire_year = row.hire_year, d.completed_trips = row.completed_trips
WITH d, row
MATCH (z:Zone {zone_id: row.home_zone_id})
MERGE (d)-[:BASED_IN]->(z);

UNWIND $rows AS row
MATCH (d:Driver {driver_id: row.driver_id}), (v:Vehicle {vehicle_id: row.vehicle_id})
MERGE (d)-[r:DROVE]->(v)
SET r.trips = row.trips, r.first_trip_at = datetime(row.first_trip_at);

// riders + who they rode with (completed trips only)
UNWIND $rows AS row
MERGE (r:Rider {rider_id: row.rider_id})
SET r.signup_year = row.signup_year;

UNWIND $rows AS row
MATCH (r:Rider {rider_id: row.rider_id}), (d:Driver {driver_id: row.driver_id})
MERGE (r)-[x:RODE_WITH]->(d)
SET x.trips = row.trips, x.last_ride = datetime(row.last_ride);


// ---------------------------------------------------------------------
// 2. PART 3 QUERIES
// ---------------------------------------------------------------------

// P3-C1. Which drivers share the busiest fleet car, and where is each of them based?
//        (filter + projection, 2 hops: car <- driver -> zone -> region)
MATCH (v:Vehicle {is_fleet: true})<-[dr:DROVE]-(:Driver)
WITH v, sum(dr.trips) AS car_trips ORDER BY car_trips DESC LIMIT 1
MATCH (v)<-[dr:DROVE]-(d:Driver)-[:BASED_IN]->(a:Zone)-[:PART_OF]->(reg:Zone)
RETURN v.plate AS fleet_car, d.driver_id AS driver, dr.trips AS trips_in_car,
       a.name AS home_area, reg.name AS home_region
ORDER BY trips_in_car DESC;

// P3-C2. If fleet driver D0053 calls in sick, who could cover? Every driver reachable through
//        1 or 2 shared cars (multi-hop traversal; in SQL this is a self-join of
//        driver_vehicle four times, or a recursive CTE).
MATCH path = (me:Driver {driver_id: 'D0053'})-[:DROVE*2..4]-(other:Driver)
WHERE other <> me
WITH other, min(length(path)) / 2 AS shared_car_hops
MATCH (other)-[:BASED_IN]->(:Zone)-[:PART_OF]->(reg:Zone)
RETURN shared_car_hops, count(other) AS drivers, collect(other.driver_id)[0..8] AS sample,
       collect(DISTINCT reg.name) AS regions
ORDER BY shared_car_hops;

// P3-C3. How are two drivers in different regions connected? Shortest path through
//        shared cars or shared riders.
MATCH (a:Driver {driver_id: 'D0053'}), (b:Driver {driver_id: 'D0300'})
MATCH p = shortestPath((a)-[:DROVE|RODE_WITH*..8]-(b))
RETURN [n IN nodes(p) | coalesce(n.driver_id, n.plate, n.rider_id)] AS path_nodes,
       [r IN relationships(p) | type(r)] AS path_rels, length(p) AS hops;


// ---------------------------------------------------------------------
// 3. PART 4b SHOWCASE QUERIES (what the graph does naturally)
// ---------------------------------------------------------------------

// P4-N1. Driver recommendation for a rider: drivers that riders with the same taste
//        rode with, but this rider has not tried yet (collaborative filtering, 3 hops).
MATCH (me:Rider {rider_id: 'R00060'})-[:RODE_WITH]->(d:Driver)<-[:RODE_WITH]-(peer:Rider)
WITH me, peer, count(DISTINCT d) AS shared_drivers
WHERE shared_drivers >= 1
MATCH (peer)-[rw:RODE_WITH]->(rec:Driver)
WHERE NOT (me)-[:RODE_WITH]->(rec)
RETURN rec.driver_id AS recommended_driver,
       count(DISTINCT peer) AS similar_riders,
       sum(rw.trips) AS their_trips
ORDER BY similar_riders DESC, their_trips DESC
LIMIT 10;

// P4-N2. Fleet coverage up the zone hierarchy: for each region, how many distinct fleet
//        cars are driven by drivers based anywhere inside it? (variable-length PART_OF)
MATCH (reg:Zone {type: 'region'})<-[:PART_OF*1..2]-(area:Zone)<-[:BASED_IN]-(d:Driver)
      -[:DROVE]->(v:Vehicle {is_fleet: true})
RETURN reg.name AS region,
       count(DISTINCT d) AS fleet_drivers,
       count(DISTINCT v) AS fleet_cars_reachable
ORDER BY fleet_cars_reachable DESC;

// P4-N3. Which drivers serve almost the same riders as D0169 (the busiest driver)? Rider-overlap similarity
//        (Jaccard) over the rider-driver network.
MATCH (me:Driver {driver_id: 'D0169'})<-[:RODE_WITH]-(r:Rider)-[:RODE_WITH]->(other:Driver)
WITH me, other, count(DISTINCT r) AS shared_riders
MATCH (me)<-[:RODE_WITH]-(r1:Rider)
WITH me, other, shared_riders, count(DISTINCT r1) AS my_riders
MATCH (other)<-[:RODE_WITH]-(r2:Rider)
WITH other, shared_riders, my_riders, count(DISTINCT r2) AS their_riders
RETURN other.driver_id AS driver, shared_riders, my_riders, their_riders,
       round(1.0 * shared_riders / (my_riders + their_riders - shared_riders), 3) AS jaccard
ORDER BY jaccard DESC
LIMIT 10;
