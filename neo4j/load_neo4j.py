"""
WindyRide - Assignment 3, Part 3: load the Silver tables into Neo4j Aura as a property graph.

    pip install neo4j pandas
    export NEO4J_URI=neo4j+s://<your-db-id>.databases.neo4j.io
    python neo4j/load_neo4j.py          # user defaults to neo4j; asks for the password

The Cypher statements here are the same ones listed in windyride_graph.cypher, section 1.
"""

import os
from getpass import getpass

import pandas as pd
from neo4j import GraphDatabase

S = "silver/"
zone = pd.read_csv(S + "silver_zone.csv")
vclass = pd.read_csv(S + "silver_vehicle_class.csv")
veh = pd.read_csv(S + "silver_vehicle.csv")
dv = pd.read_csv(S + "silver_driver_vehicle.csv")
drv = pd.read_csv(S + "silver_driver.csv")
rider = pd.read_csv(S + "silver_rider.csv")
trip = pd.read_csv(S + "silver_trip.csv")

done = trip[trip.trip_status == "completed"]
fleet = dv.groupby("vehicle_id").driver_id.nunique().ge(2)
veh = veh.merge(vclass[["class_id", "class_name"]], on="class_id")
veh["is_fleet"] = veh.vehicle_id.map(fleet).fillna(False).astype(bool)
drv["hire_year"] = drv.hire_date.str[:4].astype(int)
drv["completed_trips"] = drv.driver_id.map(done.groupby("driver_id").size()).fillna(0).astype(int)
rider["signup_year"] = rider.signup_date.str[:4].astype(int)
rode = (done.groupby(["rider_id", "driver_id"])
            .agg(trips=("trip_id", "size"), last_ride=("request_ts", "max")).reset_index())
rode["last_ride"] = rode.last_ride.str.replace(" ", "T")
dv["first_trip_at"] = dv.first_trip_at.str.replace(" ", "T")


def rows(df, cols):
    return df[cols].astype(object).where(df[cols].notna(), None).to_dict("records")


STEPS = [
    ("constraints", None, [
        "CREATE CONSTRAINT driver_id  IF NOT EXISTS FOR (d:Driver)       REQUIRE d.driver_id  IS UNIQUE",
        "CREATE CONSTRAINT vehicle_id IF NOT EXISTS FOR (v:Vehicle)      REQUIRE v.vehicle_id IS UNIQUE",
        "CREATE CONSTRAINT class_name IF NOT EXISTS FOR (c:VehicleClass) REQUIRE c.name       IS UNIQUE",
        "CREATE CONSTRAINT rider_id   IF NOT EXISTS FOR (r:Rider)        REQUIRE r.rider_id   IS UNIQUE",
        "CREATE CONSTRAINT zone_id    IF NOT EXISTS FOR (z:Zone)         REQUIRE z.zone_id    IS UNIQUE",
    ]),
    ("Zone", rows(zone, ["zone_id", "zone_name", "zone_type"]),
     "UNWIND $rows AS row MERGE (z:Zone {zone_id: row.zone_id}) SET z.name = row.zone_name, z.type = row.zone_type"),
    ("PART_OF", rows(zone.dropna(subset=["parent_zone_id"]).astype({"parent_zone_id": int}),
                     ["zone_id", "parent_zone_id"]),
     "UNWIND $rows AS row MATCH (child:Zone {zone_id: row.zone_id}), (parent:Zone {zone_id: row.parent_zone_id}) "
     "MERGE (child)-[:PART_OF]->(parent)"),
    ("VehicleClass", rows(vclass, ["class_name", "base_fare", "per_mile", "seats"]),
     "UNWIND $rows AS row MERGE (c:VehicleClass {name: row.class_name}) "
     "SET c.base_fare = row.base_fare, c.per_mile = row.per_mile, c.seats = row.seats"),
    ("Vehicle + OF_CLASS", rows(veh, ["vehicle_id", "plate", "make", "model", "is_fleet", "class_name"]),
     "UNWIND $rows AS row MERGE (v:Vehicle {vehicle_id: row.vehicle_id}) "
     "SET v.plate = row.plate, v.make = row.make, v.model = row.model, v.is_fleet = row.is_fleet "
     "WITH v, row MATCH (c:VehicleClass {name: row.class_name}) MERGE (v)-[:OF_CLASS]->(c)"),
    ("Driver + BASED_IN", rows(drv, ["driver_id", "hire_year", "completed_trips", "home_zone_id"]),
     "UNWIND $rows AS row MERGE (d:Driver {driver_id: row.driver_id}) "
     "SET d.hire_year = row.hire_year, d.completed_trips = row.completed_trips "
     "WITH d, row MATCH (z:Zone {zone_id: row.home_zone_id}) MERGE (d)-[:BASED_IN]->(z)"),
    ("DROVE", rows(dv, ["driver_id", "vehicle_id", "trips", "first_trip_at"]),
     "UNWIND $rows AS row MATCH (d:Driver {driver_id: row.driver_id}), (v:Vehicle {vehicle_id: row.vehicle_id}) "
     "MERGE (d)-[r:DROVE]->(v) SET r.trips = row.trips, r.first_trip_at = datetime(row.first_trip_at)"),
    ("Rider", rows(rider, ["rider_id", "signup_year"]),
     "UNWIND $rows AS row MERGE (r:Rider {rider_id: row.rider_id}) SET r.signup_year = row.signup_year"),
    ("RODE_WITH", rows(rode, ["rider_id", "driver_id", "trips", "last_ride"]),
     "UNWIND $rows AS row MATCH (r:Rider {rider_id: row.rider_id}), (d:Driver {driver_id: row.driver_id}) "
     "MERGE (r)-[x:RODE_WITH]->(d) SET x.trips = row.trips, x.last_ride = datetime(row.last_ride)"),
]

uri = os.environ["NEO4J_URI"]
auth = (os.environ.get("NEO4J_USER", "neo4j"), os.environ.get("NEO4J_PASS") or getpass("Neo4j password: "))

with GraphDatabase.driver(uri, auth=auth) as driver:
    driver.verify_connectivity()
    for name, data, cypher in STEPS:
        if data is None:
            for stmt in cypher:
                driver.execute_query(stmt)
            print(f"{name:20s} ok")
            continue
        for i in range(0, len(data), 1000):
            driver.execute_query(cypher, rows=data[i:i + 1000])
        print(f"{name:20s} {len(data):6,} rows")

    counts, _, _ = driver.execute_query(
        "CALL { MATCH (n) RETURN labels(n)[0] AS what, count(*) AS n "
        "UNION ALL MATCH ()-[r]->() RETURN type(r) AS what, count(*) AS n } RETURN what, n ORDER BY what")
    for rec in counts:
        print(f"  {rec['what']:14s} {rec['n']:6,}")
