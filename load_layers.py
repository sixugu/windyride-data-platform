"""
WindyRide - Assignment 3: create the Bronze / Silver / Gold tables on RDS MySQL and load them.

    export WR_HOST=<your-rds-endpoint>      # WR_USER defaults to admin
    python load_layers.py                   # asks for the password, never stores it

Step 1 runs sql/01_layers_ddl.sql (CREATE DATABASE windyride_dw + all staging tables).
Step 2 appends every pipeline CSV into its table, parents before children.
"""

import os
import re
from getpass import getpass
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

TABLES = [  # (folder, table)
    ("bronze", "bronze_tnp_trips"), ("bronze", "bronze_windyride_trips"),
    ("silver", "qc_log"), ("silver", "silver_tnp_quarantine"), ("silver", "silver_windyride_quarantine"),
    ("silver", "silver_zone"), ("silver", "silver_tnp_trip"), ("silver", "silver_rider"),
    ("silver", "silver_driver"), ("silver", "silver_vehicle_class"), ("silver", "silver_vehicle"),
    ("silver", "silver_driver_vehicle"), ("silver", "silver_weather_hour"), ("silver", "silver_promo"),
    ("silver", "silver_trip_promo"), ("silver", "silver_trip"),
    ("gold", "gold_area_supply_vs_market"), ("gold", "gold_hour_slice_supply_vs_market"),
]

password = os.environ.get("WR_PASS") or getpass("RDS master password: ")


def engine(db=None):
    url = URL.create("mysql+pymysql", username=os.environ.get("WR_USER", "admin"), password=password,
                     host=os.environ["WR_HOST"], port=3306, database=db)
    return create_engine(url)


# step 1: DDL (strip comments, run statement by statement)
ddl = Path("sql/01_layers_ddl.sql").read_text()
ddl = re.sub(r"--[^\n]*", "", ddl)
with engine().begin() as con:
    for stmt in (s.strip() for s in ddl.split(";")):
        if stmt:
            con.execute(text(stmt))
print("created database windyride_dw + bronze/silver/gold tables")

# step 2: load
with engine("windyride_dw").begin() as con:
    for folder, table in TABLES:
        df = pd.read_csv(Path(folder) / f"{table}.csv")
        df.to_sql(table, con, if_exists="append", index=False, chunksize=1000, method="multi")
        print(f"loaded {table:36s} {len(df):6,} rows")
print("all layers loaded")
