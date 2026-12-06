"""
WindyRide - Assignment 3, Part 1b: Medallion pipeline (Bronze -> Silver -> Gold)

Inputs
  bronze/tnp_trips_raw.jsonl     live API pull (ingest_tnp.py)
  windyride_trips_flat.csv       WindyRide operational export from Assignment 2

Outputs (CSV per table, loaded into MySQL by load_layers.py)
  bronze/   raw records + audit columns, nothing dropped or changed
  silver/   typed, cleaned, PII-masked, conformed to the WindyRide zone table;
            failed rows go to *_quarantine with the reason; qc_log.csv has pass/fail counts
  gold/     2 analytics tables that combine WindyRide records with the live market data

PII handling (before anything is written to Silver)
  names            -> dropped; replaced by a salted SHA-256 token (keeps joins, hides identity)
  emails           -> salted SHA-256 token + partially redacted display value (r***@gmail.com)
  phone numbers    -> last 4 digits only (***-***-7221)
  GPS coordinates  -> rounded to 2 decimals (~1 km), census tracts dropped (generalization)
The salt is read from the PII_SALT environment variable, or created once in .pii_salt
(a local file that is never submitted), so tokens stay stable across runs.

Usage:  python pipeline.py
"""

import hashlib
import json
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

RUN_AT = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
BRONZE, SILVER, GOLD = Path("bronze"), Path("silver"), Path("gold")
for p in (BRONZE, SILVER, GOLD):
    p.mkdir(exist_ok=True)


def save(df, folder, name):
    df.to_csv(folder / f"{name}.csv", index=False)
    print(f"  {folder.name}/{name:28s} {len(df):6,} rows")
    return df


# ---------------------------------------------------------------------------
# PII helpers
# ---------------------------------------------------------------------------
def load_salt():
    if os.environ.get("PII_SALT"):
        return os.environ["PII_SALT"]
    f = Path(".pii_salt")
    if not f.exists():
        f.write_text(secrets.token_hex(16))
    return f.read_text().strip()


SALT = load_salt()


def token(value):
    """Salted SHA-256, first 16 hex chars. Same input -> same token, not reversible."""
    if pd.isna(value):
        return None
    return hashlib.sha256((SALT + str(value).strip().lower()).encode()).hexdigest()[:16]


def redact_email(e):
    if pd.isna(e) or "@" not in str(e):
        return None
    user, domain = str(e).strip().lower().split("@", 1)
    return f"{user[0]}***@{domain}"


def redact_phone(p):
    if pd.isna(p):
        return None
    return "***-***-" + str(p)[-4:]


# ===========================================================================
# BRONZE: land both sources as-is + audit metadata
# ===========================================================================
print("BRONZE")
raw = [json.loads(line) for line in open(BRONZE / "tnp_trips_raw.jsonl")]
bronze_tnp = pd.DataFrame({
    "source_name": [r["source_name"] for r in raw],
    "batch_id": [r["batch_id"] for r in raw],
    "ingested_at": [r["ingested_at"] for r in raw],
    "slice_id": [r["slice_id"] for r in raw],
    "hour_band": [r["hour_band"] for r in raw],
    "page_offset": [r["page_offset"] for r in raw],
    "raw_json": [json.dumps(r["payload"], separators=(",", ":")) for r in raw],
})
save(bronze_tnp, BRONZE, "bronze_tnp_trips")

flat = pd.read_csv("windyride_trips_flat.csv", dtype=str, keep_default_na=False)  # strings, untouched
bronze_wr = flat.assign(source_name="windyride_ops_export", ingested_at=RUN_AT)
save(bronze_wr, BRONZE, "bronze_windyride_trips")

# ===========================================================================
# QUALITY CHECKS on the API data (before any transformation)
# ===========================================================================
print("\nQUALITY CHECKS (live API data)")
tnp = pd.json_normalize([r["payload"] for r in raw])
tnp["hour_band"] = bronze_tnp["hour_band"].values
tnp["slice_id"] = bronze_tnp["slice_id"].values
for c in ["trip_id", "trip_start_timestamp", "trip_end_timestamp", "trip_seconds", "trip_miles",
          "pickup_community_area", "dropoff_community_area", "fare", "tip", "additional_charges",
          "trip_total", "percent_distance_chicago", "pickup_centroid_latitude",
          "pickup_centroid_longitude", "dropoff_centroid_latitude", "dropoff_centroid_longitude"]:
    if c not in tnp.columns:                     # a key the API never sent at all
        tnp[c] = np.nan

num = lambda c: pd.to_numeric(tnp[c], errors="coerce")
start_ts = pd.to_datetime(tnp.trip_start_timestamp, errors="coerce")

checks = {
    # 1. null check: fields every downstream join or metric needs
    "not_null_required": tnp[["trip_id", "trip_start_timestamp", "pickup_community_area",
                              "trip_miles", "fare"]].notna().all(axis=1),
    # 2. duplicate detection on the API's own key
    "unique_trip_id": ~tnp.trip_id.duplicated(keep="first"),
    # 3. range / format validation
    "valid_timestamp_in_window": start_ts.between("2026-08-01", "2026-10-01"),
    "community_area_1_to_77": num("pickup_community_area").between(1, 77),
    "trip_seconds_positive": num("trip_seconds") > 0,
    "trip_miles_0_to_100": num("trip_miles").between(0.01, 100),
    "fare_non_negative": num("fare") >= 0,
}
qc_rows = []
for name, ok in checks.items():
    ok = ok.fillna(False)
    qc_rows.append({"run_at": RUN_AT, "source_name": "chicago_tnp_trips_2026", "check_name": name,
                    "rows_checked": len(tnp), "rows_passed": int(ok.sum()), "rows_failed": int((~ok).sum())})
    print(f"  {name:28s} pass {ok.sum():5,}  fail {(~ok).sum():4,}")

passed = pd.concat(checks, axis=1).fillna(False)
tnp["failed_checks"] = passed.apply(lambda r: ";".join(c for c in passed.columns if not r[c]), axis=1)

# ===========================================================================
# SILVER (1): live API data - quarantine, type-cast, mask, conform to WindyRide zones
# ===========================================================================
print("\nSILVER")
bad = tnp.failed_checks != ""
quarantine = tnp.loc[bad, ["trip_id", "slice_id", "trip_start_timestamp", "pickup_community_area",
                           "trip_miles", "fare", "failed_checks"]].assign(quarantined_at=RUN_AT)
save(quarantine, SILVER, "silver_tnp_quarantine")

# Chicago community area number -> name, for the 39 areas WindyRide serves
CA_NAME = {
    32: "Loop", 8: "Near North Side", 33: "Near South Side", 7: "Lincoln Park", 6: "Lake View",
    5: "North Center", 22: "Logan Square", 21: "Avondale", 3: "Uptown", 77: "Edgewater",
    1: "Rogers Park", 4: "Lincoln Square", 76: "O'Hare", 14: "Albany Park", 16: "Irving Park",
    15: "Portage Park", 19: "Belmont Cragin", 24: "West Town", 28: "Near West Side",
    23: "Humboldt Park", 31: "Lower West Side", 25: "Austin", 27: "East Garfield Park",
    41: "Hyde Park", 60: "Bridgeport", 35: "Douglas", 39: "Kenwood", 42: "Woodlawn",
    43: "South Shore", 56: "Garfield Ridge", 58: "Brighton Park", 66: "Chicago Lawn",
    68: "Englewood", 44: "Chatham", 46: "South Chicago", 50: "Pullman", 72: "Beverly",
    70: "Ashburn", 75: "Morgan Park",
}

good = tnp[~bad].copy()
t = pd.DataFrame({
    "trip_token": good.trip_id.map(token),        # city id re-tokenized with our salt
    "start_ts": pd.to_datetime(good.trip_start_timestamp),
    "end_ts": pd.to_datetime(good.trip_end_timestamp, errors="coerce"),
    "trip_date": pd.to_datetime(good.trip_start_timestamp).dt.date,
    "hour_band": good.hour_band,
    "pickup_area_no": pd.to_numeric(good.pickup_community_area).astype(int),
    "dropoff_area_no": pd.to_numeric(good.dropoff_community_area, errors="coerce").astype("Int64"),
    "trip_seconds": pd.to_numeric(good.trip_seconds),
    "trip_miles": pd.to_numeric(good.trip_miles),
    "fare": pd.to_numeric(good.fare),
    "tip": pd.to_numeric(good.tip, errors="coerce").fillna(0),
    "additional_charges": pd.to_numeric(good.additional_charges, errors="coerce").fillna(0),
    "trip_total": pd.to_numeric(good.trip_total, errors="coerce"),
    # GPS generalized to ~1 km; exact centroids and census tracts are not carried into Silver
    "pickup_lat_2dp": pd.to_numeric(good.pickup_centroid_latitude, errors="coerce").round(2),
    "pickup_lon_2dp": pd.to_numeric(good.pickup_centroid_longitude, errors="coerce").round(2),
})

# ===========================================================================
# SILVER (2): WindyRide records - clean, quarantine duplicates, normalize, mask
# ===========================================================================
df = pd.read_csv("windyride_trips_flat.csv", parse_dates=["request_time", "pickup_time", "dropoff_time"])
dups = df[df.duplicated(keep="first")]
save(dups[["trip_id", "request_time", "rider_id"]].assign(failed_checks="exact_duplicate_row",
                                                          quarantined_at=RUN_AT),
     SILVER, "silver_windyride_quarantine")
qc_rows.append({"run_at": RUN_AT, "source_name": "windyride_ops_export", "check_name": "exact_duplicate_row",
                "rows_checked": len(df), "rows_passed": len(df) - len(dups), "rows_failed": len(dups)})
df = df.drop_duplicates()

ZONE_FIX = {"lakeview": "Lake View", "lake view": "Lake View", "ohare": "O'Hare", "o'hare": "O'Hare",
            "near north": "Near North Side", "near north side": "Near North Side", "west town": "West Town"}


def clean_zone(z):
    if pd.isna(z):
        return z
    z = " ".join(str(z).split())
    return ZONE_FIX.get(z.lower(), z)


for c in ("pickup_zone", "dropoff_zone", "driver_home_zone"):
    df[c] = df[c].map(clean_zone)
df["vehicle_class"] = df.vehicle_class.str.strip().str.lower().map(
    {"standard": "Standard", "comfort": "Comfort", "xl": "XL", "black": "Black"})
df["driver_email"] = df.driver_email.str.strip().str.lower()
latest_phone = (df.dropna(subset=["driver_id"]).sort_values("request_time")
                  .groupby("driver_id").driver_phone.last())
df.loc[df.driver_id.notna(), "driver_phone"] = df.driver_id.map(latest_phone)

# zone hierarchy: Chicago (1) -> 9 regions (2..10) -> 39 community areas (101..)
pairs = (pd.concat([df[["pickup_zone", "pickup_region"]].set_axis(["z", "r"], axis=1),
                    df[["dropoff_zone", "dropoff_region"]].set_axis(["z", "r"], axis=1)])
         .dropna().drop_duplicates().sort_values(["r", "z"]))
regions = sorted(pairs.r.unique())
rid = {r: i for i, r in enumerate(regions, start=2)}
zone = pd.DataFrame(
    [{"zone_id": 1, "zone_name": "Chicago", "zone_type": "city", "parent_zone_id": None, "ca_number": None}]
    + [{"zone_id": i, "zone_name": r, "zone_type": "region", "parent_zone_id": 1, "ca_number": None}
       for r, i in rid.items()]
    + [{"zone_id": 100 + k, "zone_name": z, "zone_type": "community_area", "parent_zone_id": rid[r],
        "ca_number": {v: k for k, v in CA_NAME.items()}[z]}
       for k, (z, r) in enumerate(pairs.itertuples(index=False), start=1)])
zone["parent_zone_id"] = zone.parent_zone_id.astype("Int64")
zone["ca_number"] = zone.ca_number.astype("Int64")
zid = dict(zip(zone.zone_name, zone.zone_id))
save(zone, SILVER, "silver_zone")

# conform the API data to the same zone ids (the enrichment join)
ca_to_zone = dict(zip(zone.ca_number.dropna().astype(int), zone.zone_id[zone.ca_number.notna()]))
t["pickup_zone_id"] = t.pickup_area_no.map(ca_to_zone).astype("Int64")      # NULL = area WindyRide doesn't serve
t["dropoff_zone_id"] = t.dropoff_area_no.map(ca_to_zone).astype("Int64")
t["in_windyride_area"] = t.pickup_zone_id.notna()
t["loaded_at"] = RUN_AT
save(t, SILVER, "silver_tnp_trip")

# riders / drivers, masked
canon = lambda col, key: df[key].map(df[col].str.strip().groupby(df[key]).agg(lambda s: s.value_counts().index[0]))
df["rider_name"] = canon("rider_name", "rider_id")
df["driver_name"] = canon("driver_name", "driver_id")

r = df[["rider_id", "rider_name", "rider_email", "rider_phone", "rider_signup_date"]].drop_duplicates("rider_id")
rider = pd.DataFrame({
    "rider_id": r.rider_id,
    "name_token": r.rider_name.map(token),
    "email_token": r.rider_email.map(token),
    "email_masked": r.rider_email.map(redact_email),
    "phone_masked": r.rider_phone.map(redact_phone),
    "signup_date": r.rider_signup_date,
})
save(rider, SILVER, "silver_rider")

d = df.dropna(subset=["driver_id"])
dd = d[["driver_id", "driver_name", "driver_email", "driver_phone", "driver_home_zone",
        "driver_hire_date"]].drop_duplicates("driver_id")
driver = pd.DataFrame({
    "driver_id": dd.driver_id,
    "name_token": dd.driver_name.map(token),
    "email_token": dd.driver_email.map(token),
    "email_masked": dd.driver_email.map(redact_email),
    "phone_masked": dd.driver_phone.map(redact_phone),
    "home_zone_id": dd.driver_home_zone.map(zid),
    "hire_date": dd.driver_hire_date,
})
save(driver, SILVER, "silver_driver")

vclass = (d[["vehicle_class", "class_base_fare", "class_per_mile", "class_per_minute", "class_seats"]]
          .drop_duplicates().sort_values("class_base_fare").reset_index(drop=True))
vclass.columns = ["class_name", "base_fare", "per_mile", "per_minute", "seats"]
vclass.insert(0, "class_id", range(1, len(vclass) + 1))
cid = dict(zip(vclass.class_name, vclass.class_id))
save(vclass, SILVER, "silver_vehicle_class")

veh = (d[["vehicle_plate", "vehicle_make", "vehicle_model", "vehicle_year", "vehicle_color", "vehicle_class"]]
       .drop_duplicates().sort_values("vehicle_plate").reset_index(drop=True))
veh.columns = ["plate", "make", "model", "model_year", "color", "class_id"]
veh["class_id"] = veh.class_id.map(cid)
veh["model_year"] = veh.model_year.astype(int)
veh.insert(0, "vehicle_id", range(1, len(veh) + 1))
vid = dict(zip(veh.plate, veh.vehicle_id))
save(veh, SILVER, "silver_vehicle")

dv = (d.assign(vehicle_id=d.vehicle_plate.map(vid)).groupby(["driver_id", "vehicle_id"])
       .request_time.agg(first_trip_at="min", trips="count").reset_index())
save(dv, SILVER, "silver_driver_vehicle")

df["weather_hour"] = df.request_time.dt.floor("h")
wh = (df[["weather_hour", "weather_condition", "temperature_f", "precip_in"]].drop_duplicates("weather_hour")
      .rename(columns={"weather_hour": "hour_ts", "temperature_f": "temp_f"}).sort_values("hour_ts"))
save(wh, SILVER, "silver_weather_hour")

p = df.dropna(subset=["promo_codes"])[["trip_id", "promo_codes", "promo_discount_pct", "fare_amount"]].copy()
p["promo_code"] = p.promo_codes.str.split(";")
p["pct"] = p.promo_discount_pct.astype(str).str.split(";")
p = p.explode(["promo_code", "pct"])
p["pct"] = p.pct.astype(float)
save(p[["promo_code", "pct"]].drop_duplicates("promo_code").rename(columns={"pct": "discount_pct"}),
     SILVER, "silver_promo")
tp = p.assign(discount_amount=(p.fare_amount * p.pct).round(2))[["trip_id", "promo_code", "discount_amount"]]
save(tp, SILVER, "silver_trip_promo")

trip = pd.DataFrame({
    "trip_id": df.trip_id, "rider_id": df.rider_id, "driver_id": df.driver_id,
    "vehicle_id": df.vehicle_plate.map(vid).astype("Int64"),
    "pickup_zone_id": df.pickup_zone.map(zid), "dropoff_zone_id": df.dropoff_zone.map(zid).astype("Int64"),
    "weather_hour": df.weather_hour, "request_ts": df.request_time, "pickup_ts": df.pickup_time,
    "dropoff_ts": df.dropoff_time, "trip_status": df.trip_status,
    "distance_miles": df.distance_miles, "duration_min": df.duration_min,
    "surge_multiplier": df.surge_multiplier, "fare_amount": df.fare_amount, "tip_amount": df.tip_amount,
    "payment_method": df.payment_method, "driver_rating_given": df.driver_rating_given.astype("Int64"),
}).sort_values("trip_id")
save(trip, SILVER, "silver_trip")

qc = pd.DataFrame(qc_rows)
save(qc, SILVER, "qc_log")

# ===========================================================================
# GOLD: WindyRide + live market, side by side
# ===========================================================================
print("\nGOLD")
area = zone[zone.zone_type == "community_area"][["zone_id", "zone_name", "parent_zone_id"]]
area = area.merge(zone[["zone_id", "zone_name"]].rename(columns={"zone_id": "parent_zone_id",
                                                                 "zone_name": "region"}), on="parent_zone_id")
hb = lambda h: np.select([h.between(6, 9), h.between(10, 15), h.between(16, 19)],
                         ["am_rush", "midday", "pm_rush"], "night")
trip["hour_band"] = hb(trip.request_ts.dt.hour)

# Gold 1: per community area - WindyRide supply health vs the real market's trip profile
wr_area = trip.groupby("pickup_zone_id").agg(
    wr_requests=("trip_id", "size"),
    wr_no_driver_pct=("trip_status", lambda s: round(100 * (s == "no_driver_found").mean(), 1)),
    wr_avg_surge=("surge_multiplier", lambda s: round(s.mean(), 2)),
    wr_avg_miles=("distance_miles", lambda s: round(s.mean(), 2)))
mk = t[t.in_windyride_area]
mk_area = mk.groupby("pickup_zone_id").agg(
    mkt_sample_trips=("trip_token", "size"),
    mkt_avg_miles=("trip_miles", lambda s: round(s.mean(), 2)),
    mkt_avg_fare=("fare", lambda s: round(s.mean(), 2)),
    mkt_min_per_mile=("trip_seconds", "sum"))
mk_area["mkt_min_per_mile"] = (mk_area.mkt_min_per_mile / 60
                               / mk.groupby("pickup_zone_id").trip_miles.sum()).round(2)
g1 = (area.merge(wr_area, left_on="zone_id", right_index=True, how="left")
          .merge(mk_area, left_on="zone_id", right_index=True, how="left"))
g1["wr_share_pct"] = (100 * g1.wr_requests / g1.wr_requests.sum()).round(2)
g1["mkt_share_pct"] = (100 * g1.mkt_sample_trips / g1.mkt_sample_trips.sum()).round(2)
g1["share_gap_pct"] = (g1.mkt_share_pct - g1.wr_share_pct).round(2)     # >0: market busier than our supply
g1 = g1.drop(columns="parent_zone_id").rename(columns={"zone_name": "community_area"})
save(g1, GOLD, "gold_area_supply_vs_market")

# Gold 2: per sampled hour slice - WindyRide surge/no-driver vs real congestion and fares
trip["slice_id"] = trip.request_ts.dt.strftime("%Y-%m-%dT%H")
wr_slice = trip.groupby("slice_id").agg(
    wr_requests=("trip_id", "size"),
    wr_avg_surge=("surge_multiplier", lambda s: round(s.mean(), 2)),
    wr_no_driver_pct=("trip_status", lambda s: round(100 * (s == "no_driver_found").mean(), 1)))
t["slice_id"] = t.start_ts.dt.strftime("%Y-%m-%dT%H")
mk_slice = t.groupby(["slice_id", "hour_band"]).agg(
    mkt_sample_trips=("trip_token", "size"),
    mkt_avg_fare=("fare", lambda s: round(s.mean(), 2)),
    mkt_fare_per_mile=("fare", "sum"),
    mkt_min_per_mile=("trip_seconds", "sum"),
    miles=("trip_miles", "sum")).reset_index()
mk_slice["mkt_fare_per_mile"] = (mk_slice.mkt_fare_per_mile / mk_slice.miles).round(2)
mk_slice["mkt_min_per_mile"] = (mk_slice.mkt_min_per_mile / 60 / mk_slice.miles).round(2)
g2 = mk_slice.drop(columns="miles").merge(wr_slice, left_on="slice_id", right_index=True, how="left")
g2.insert(1, "slice_date", g2.slice_id.str[:10])
g2["is_weekend"] = pd.to_datetime(g2.slice_date).dt.dayofweek >= 5
save(g2, GOLD, "gold_hour_slice_supply_vs_market")

print("\ndone.")
