"""
WindyRide - Assignment 2, Part 1 (Option A: synthetic data)

Generates ONE flat, denormalized trip table for the WindyRide ride-share
platform (supply side: surge pricing + driver supply), Aug 1 - Sep 30 2026.

Each row = one ride request. Rider, driver, vehicle, vehicle-class rates,
zone/region and hourly weather are all copied onto every row, the way an
operational export would look before normalization.

Anomalies are added on purpose so Part 2 has something real to fix:
  - repeated rider / driver / vehicle / zone info on every row (redundancy)
  - inconsistent casing and extra spaces in names and zone names
  - "Lakeview" vs "Lake View" style spelling variants
  - multi-valued columns (promo_codes = "FALL10;CHIRIDE5", promo_discount_pct = "0.10;0.05")
  - some drivers changed their phone number mid-period, so older rows
    still carry the old number (update anomaly)
  - nulls: rider phone, tip, rating, and all trip-detail fields for
    cancelled / no-driver-found requests
  - ~0.5% exact duplicate rows (double-written by the ingestion job)

Usage:
    pip install faker pandas numpy
    python generate_windyride_data.py            # writes windyride_trips_flat.csv
"""

import random
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from faker import Faker

SEED = 31011
random.seed(SEED)
np.random.seed(SEED)
fake = Faker("en_US")
Faker.seed(SEED)

N_REQUESTS = 8000
N_RIDERS = 1500
N_DRIVERS = 320
START = datetime(2026, 8, 1)
END = datetime(2026, 10, 1)  # exclusive

# ------------------------------------------------------------------
# Zones: community areas grouped into Chicago's "sides" (regions)
# weight = how much ride demand the area pulls
# ------------------------------------------------------------------
ZONES = {
    "Central": [("Loop", 10), ("Near North Side", 12), ("Near South Side", 4)],
    "North Side": [("Lincoln Park", 6), ("Lake View", 7), ("North Center", 2),
                   ("Logan Square", 4), ("Avondale", 1.5)],
    "Far North Side": [("Uptown", 3), ("Edgewater", 2.5), ("Rogers Park", 2),
                       ("Lincoln Square", 1.5), ("O'Hare", 6), ("Albany Park", 1)],
    "Northwest Side": [("Irving Park", 1.2), ("Portage Park", 1), ("Belmont Cragin", 0.8)],
    "West Side": [("West Town", 6), ("Near West Side", 7), ("Humboldt Park", 1.5),
                  ("Lower West Side", 1.5), ("Austin", 1), ("East Garfield Park", 0.6)],
    "South Side": [("Hyde Park", 2.5), ("Bridgeport", 1.2), ("Douglas", 1),
                   ("Kenwood", 0.8), ("Woodlawn", 0.8), ("South Shore", 0.8)],
    "Southwest Side": [("Garfield Ridge", 2.5), ("Brighton Park", 0.6),
                       ("Chicago Lawn", 0.5), ("Englewood", 0.4)],
    "Far Southeast Side": [("Chatham", 0.6), ("South Chicago", 0.4), ("Pullman", 0.3)],
    "Far Southwest Side": [("Beverly", 0.5), ("Ashburn", 0.4), ("Morgan Park", 0.3)],
}
ZONE_TO_REGION = {z: r for r, zs in ZONES.items() for z, _ in zs}
ZONE_NAMES = list(ZONE_TO_REGION)
ZONE_W = np.array([w for zs in ZONES.values() for _, w in zs])
ZONE_P = ZONE_W / ZONE_W.sum()
# messy spellings that show up in the raw export
ZONE_VARIANTS = {"Lake View": ["Lakeview", "LAKE VIEW"], "O'Hare": ["OHare", "O'HARE"],
                 "Near North Side": ["Near North", "near north side"],
                 "West Town": ["WEST TOWN", "west town "]}

# ------------------------------------------------------------------
# Vehicle classes and their pricing (supply-side lever)
# ------------------------------------------------------------------
CLASSES = {  # name: (base_fare, per_mile, per_minute, seats, share of fleet)
    "Standard": (2.50, 1.15, 0.30, 4, 0.62),
    "Comfort": (3.50, 1.45, 0.38, 4, 0.18),
    "XL": (4.00, 1.95, 0.45, 6, 0.14),
    "Black": (7.00, 3.10, 0.65, 4, 0.06),
}
MAKES = {"Standard": [("Toyota", "Camry"), ("Toyota", "Corolla"), ("Honda", "Civic"),
                      ("Hyundai", "Elantra"), ("Nissan", "Altima"), ("Kia", "K5")],
         "Comfort": [("Toyota", "Prius"), ("Honda", "Accord"), ("Tesla", "Model 3"),
                     ("Hyundai", "Ioniq 5")],
         "XL": [("Toyota", "Sienna"), ("Honda", "Odyssey"), ("Chevrolet", "Suburban"),
                ("Kia", "Telluride")],
         "Black": [("Cadillac", "Escalade"), ("Lincoln", "Navigator"), ("BMW", "5 Series")]}
COLORS = ["Black", "White", "Silver", "Gray", "Blue", "Red"]

PROMOS = {  # code: discount pct (used inside promo_codes column only)
    "WELCOME15": 0.15, "FALL10": 0.10, "CHIRIDE5": 0.05,
    "BEARS20": 0.20, "AIRPORT10": 0.10,
}


def plate():
    return f"{random.choice('ABCDEFGHJKLMNPRSTUVWXYZ')}{random.choice('ABCDEFGHJKLMNPRSTUVWXYZ')}" \
           f"{random.randint(10000, 99999)}"


# ------------------------------------------------------------------
# Riders
# ------------------------------------------------------------------
riders = []
for i in range(1, N_RIDERS + 1):
    name = fake.name()
    riders.append({
        "rider_id": f"R{i:05d}",
        "rider_name": name,
        "rider_email": f"{name.lower().replace(' ', '.').replace('..', '.')}{random.randint(1, 99)}@{random.choice(['gmail.com', 'yahoo.com', 'outlook.com', 'uchicago.edu'])}",
        "rider_phone": None if random.random() < 0.15 else fake.numerify("312-###-####"),
        "rider_signup_date": fake.date_between(datetime(2022, 1, 1), datetime(2026, 7, 31)),
        "activity": np.random.pareto(1.6) + 0.2,   # a few heavy riders
    })
rider_p = np.array([r["activity"] for r in riders]); rider_p /= rider_p.sum()

# ------------------------------------------------------------------
# Vehicles (personal + a small shared fleet) and drivers
# ------------------------------------------------------------------
class_names = list(CLASSES)
class_p = [CLASSES[c][4] for c in class_names]


def make_vehicle():
    cls = np.random.choice(class_names, p=class_p)
    mk, md = random.choice(MAKES[cls])
    return {"vehicle_plate": plate(), "vehicle_make": mk, "vehicle_model": md,
            "vehicle_year": random.randint(2015, 2026), "vehicle_color": random.choice(COLORS),
            "vehicle_class": cls}


fleet = [make_vehicle() for _ in range(24)]          # rental-fleet cars shared by drivers
drivers = []
for i in range(1, N_DRIVERS + 1):
    name = fake.name()
    own = make_vehicle() if random.random() < 0.85 else None
    cars = [own] if own else []
    # fleet drivers (no own car) rotate 2-3 fleet cars; some owners also rent one
    if own is None:
        cars += random.sample(fleet, k=random.choice([2, 3]))
    elif random.random() < 0.12:
        cars.append(random.choice(fleet))
    home = np.random.choice(ZONE_NAMES, p=ZONE_P)
    phone = fake.numerify("773-###-####")
    d = {
        "driver_id": f"D{i:04d}",
        "driver_name": name,
        "driver_email": f"{name.split()[0].lower()}.{name.split()[-1].lower()}{i}@windyride-drivers.com",
        "driver_phone": phone,
        "driver_home_zone": home,
        "driver_hire_date": fake.date_between(datetime(2021, 6, 1), datetime(2026, 7, 15)),
        "cars": cars,
        "activity": np.random.gamma(2.0, 1.0),
        # ~3% of drivers change their phone during the period
        "new_phone": fake.numerify("872-###-####") if random.random() < 0.03 else None,
        "phone_change_at": START + timedelta(days=random.randint(15, 45)),
    }
    drivers.append(d)
driver_p = np.array([d["activity"] for d in drivers]); driver_p /= driver_p.sum()
drivers_by_home = {}
for idx, d in enumerate(drivers):
    drivers_by_home.setdefault(ZONE_TO_REGION[d["driver_home_zone"]], []).append(idx)

# ------------------------------------------------------------------
# Hourly weather (rain spells, cooling into September)
# ------------------------------------------------------------------
weather = {}
h = START
state = "Clear"
while h < END:
    day = (h - START).days
    base_t = 82 - 0.35 * day + 8 * np.sin((h.hour - 9) / 24 * 2 * np.pi)
    r = random.random()
    if state in ("Rain", "Thunderstorm"):
        state = state if r < 0.75 else random.choice(["Cloudy", "Clear"])
    else:
        if r < 0.025:
            state = "Thunderstorm" if day < 35 and random.random() < 0.4 else "Rain"
        elif r < 0.12:
            state = random.choice(["Clear", "Cloudy", "Cloudy", "Fog" if h.hour < 9 else "Cloudy"])
    precip = {"Rain": round(random.uniform(0.02, 0.25), 2),
              "Thunderstorm": round(random.uniform(0.2, 0.9), 2)}.get(state, 0.0)
    weather[h] = (state, round(base_t - (6 if precip else 0) + random.gauss(0, 2), 1), precip)
    h += timedelta(hours=1)

# ------------------------------------------------------------------
# Ride requests
# ------------------------------------------------------------------
HOUR_W = np.array([2, 1.3, 1, .6, .4, .5, 1.2, 3, 4.2, 3.2, 2.4, 2.5,
                   2.9, 2.7, 2.6, 3, 3.8, 4.6, 4.4, 3.8, 3.4, 3.3, 3.2, 2.7])
days = [(START + timedelta(days=i)) for i in range((END - START).days)]
day_w = np.array([1.35 if d.weekday() in (4, 5) else (0.9 if d.weekday() == 6 else 1.0) for d in days])
day_w /= day_w.sum()

rows = []
for n in range(1, N_REQUESTS + 1):
    d = days[np.random.choice(len(days), p=day_w)]
    hr = np.random.choice(24, p=HOUR_W / HOUR_W.sum())
    req = d + timedelta(hours=int(hr), minutes=random.randint(0, 59), seconds=random.randint(0, 59))
    wx, temp, precip = weather[req.replace(minute=0, second=0)]
    pz = np.random.choice(ZONE_NAMES, p=ZONE_P)
    dz = np.random.choice(ZONE_NAMES, p=ZONE_P)
    region = ZONE_TO_REGION[pz]

    # --- surge: demand pressure vs. supply ---
    peak = HOUR_W[hr] / HOUR_W.max()
    late_weekend = req.weekday() in (4, 5) and (hr >= 22 or hr <= 2)
    pressure = 0.55 * peak + (0.45 if late_weekend else 0) \
        + {"Rain": 0.35, "Thunderstorm": 0.7, "Fog": 0.1}.get(wx, 0) \
        + (0.25 if pz in ("O'Hare", "Loop", "Near North Side") else 0) \
        + (0.2 if region in ("Far Southeast Side", "Far Southwest Side") else 0) \
        + random.gauss(0, 0.15)
    surge = round(min(3.0, max(1.0, 0.75 + pressure)), 1)

    # supply shortfall -> some requests never get a driver
    p_nodriver = 0.01 + 0.06 * (surge - 1) + (0.06 if region.startswith("Far South") else 0)
    r = random.random()
    if r < p_nodriver:
        status = "no_driver_found"
    elif r < p_nodriver + 0.05:
        status = "cancelled_by_rider"
    elif r < p_nodriver + 0.075:
        status = "cancelled_by_driver"
    else:
        status = "completed"

    rider = riders[np.random.choice(N_RIDERS, p=rider_p)]
    row = {
        "trip_id": f"T{n:06d}", "request_time": req, "trip_status": status,
        "rider_id": rider["rider_id"], "rider_name": rider["rider_name"],
        "rider_email": rider["rider_email"], "rider_phone": rider["rider_phone"],
        "rider_signup_date": rider["rider_signup_date"],
        "pickup_zone": pz, "pickup_region": region,
        "dropoff_zone": None, "dropoff_region": None,
        "surge_multiplier": surge,
        "weather_condition": wx, "temperature_f": temp, "precip_in": precip,
    }
    if status != "no_driver_found":
        # drivers mostly work near home
        if random.random() < 0.55 and drivers_by_home.get(region):
            di = random.choice(drivers_by_home[region])
        else:
            di = np.random.choice(N_DRIVERS, p=driver_p)
        drv = drivers[di]
        car = random.choice(drv["cars"])
        phone = drv["new_phone"] if drv["new_phone"] and req >= drv["phone_change_at"] else drv["driver_phone"]
        cls = car["vehicle_class"]
        base, per_mile, per_min, seats, _ = CLASSES[cls]
        row.update({
            "driver_id": drv["driver_id"], "driver_name": drv["driver_name"],
            "driver_email": drv["driver_email"], "driver_phone": phone,
            "driver_home_zone": drv["driver_home_zone"], "driver_hire_date": drv["driver_hire_date"],
            **{k: car[k] for k in ("vehicle_plate", "vehicle_make", "vehicle_model",
                                   "vehicle_year", "vehicle_color", "vehicle_class")},
            "class_base_fare": base, "class_per_mile": per_mile,
            "class_per_minute": per_min, "class_seats": seats,
        })
        wait = max(1.0, np.random.gamma(2.2, 2.0) * (1 + 0.6 * (surge - 1)))
        row["pickup_time"] = req + timedelta(minutes=round(wait, 1))
        if status == "completed":
            dist = round(max(0.4, np.random.lognormal(1.2, 0.6) + (12 if "O'Hare" in (pz, dz) else 0)), 2)
            dur = round(dist * random.uniform(2.6, 4.2) + random.uniform(2, 6), 1)
            fare = round((base + per_mile * dist + per_min * dur) * surge, 2)
            codes = []
            if random.random() < 0.14:
                codes = random.sample(list(PROMOS), k=1 if random.random() < 0.85 else 2)
            disc = round(sum(fare * PROMOS[c] for c in codes), 2)
            tip = None if random.random() < 0.2 else round(random.choice([0, 0, 1, 2, 3, fare * 0.15, fare * 0.2]), 2)
            row.update({
                "dropoff_time": row["pickup_time"] + timedelta(minutes=dur),
                "dropoff_zone": dz, "dropoff_region": ZONE_TO_REGION[dz],
                "distance_miles": dist, "duration_min": dur, "fare_amount": fare,
                "promo_codes": ";".join(codes) if codes else None,
                "promo_discount_pct": ";".join(f"{PROMOS[c]:.2f}" for c in codes) if codes else None,
                "discount_amount": disc,
                "tip_amount": tip,
                "total_amount": round(fare - disc + (tip or 0), 2),
                "payment_method": random.choices(["card", "apple_pay", "google_pay", "paypal", "cash"],
                                                 [55, 22, 10, 8, 5])[0],
                "driver_rating_given": None if random.random() < 0.3 else
                random.choices([5, 4, 3, 2, 1], [62, 24, 8, 3, 3])[0],
            })
        else:
            row["pickup_time"] = None
            if status == "cancelled_by_rider" and random.random() < 0.5:
                row.update({"fare_amount": 5.00, "total_amount": 5.00, "payment_method": "card"})  # cancel fee
    rows.append(row)

COLS = ["trip_id", "request_time", "pickup_time", "dropoff_time", "trip_status",
        "rider_id", "rider_name", "rider_email", "rider_phone", "rider_signup_date",
        "driver_id", "driver_name", "driver_email", "driver_phone", "driver_home_zone", "driver_hire_date",
        "vehicle_plate", "vehicle_make", "vehicle_model", "vehicle_year", "vehicle_color", "vehicle_class",
        "class_base_fare", "class_per_mile", "class_per_minute", "class_seats",
        "pickup_zone", "pickup_region", "dropoff_zone", "dropoff_region",
        "distance_miles", "duration_min", "surge_multiplier",
        "fare_amount", "promo_codes", "promo_discount_pct", "discount_amount", "tip_amount", "total_amount",
        "payment_method", "driver_rating_given",
        "weather_condition", "temperature_f", "precip_in"]
df = pd.DataFrame(rows).reindex(columns=COLS)
# trip ids in time order, whole-number columns stay whole numbers in the CSV
df = df.sort_values("request_time").reset_index(drop=True)
df["trip_id"] = [f"T{i:06d}" for i in range(1, len(df) + 1)]
for c in ("vehicle_year", "class_seats", "driver_rating_given"):
    df[c] = df[c].astype("Int64")

# ------------------------------------------------------------------
# Inject "real export" mess
# ------------------------------------------------------------------
n = len(df)
idx = df.sample(frac=0.04, random_state=1).index
df.loc[idx, "rider_name"] = df.loc[idx, "rider_name"].map(lambda s: random.choice([s.upper(), s.lower(), f"  {s}"]))
idx = df[df.driver_name.notna()].sample(frac=0.03, random_state=2).index
df.loc[idx, "driver_name"] = df.loc[idx, "driver_name"].map(lambda s: random.choice([s.upper(), s.lower(), f"{s} "]))
idx = df[df.driver_email.notna()].sample(frac=0.02, random_state=3).index
df.loc[idx, "driver_email"] = df.loc[idx, "driver_email"].str.upper()
for col in ("pickup_zone", "dropoff_zone", "driver_home_zone"):
    mask = df[col].isin(ZONE_VARIANTS.keys()) & (np.random.rand(n) < 0.08)
    df.loc[mask, col] = df.loc[mask, col].map(lambda z: random.choice(ZONE_VARIANTS[z]))
mask = df.vehicle_class.notna() & (np.random.rand(n) < 0.03)
df.loc[mask, "vehicle_class"] = df.loc[mask, "vehicle_class"].str.lower()

# exact duplicate rows from a double-written ingestion batch
dups = df.sample(n=40, random_state=4)
df = pd.concat([df, dups]).sort_values(["request_time", "trip_id"]).reset_index(drop=True)

df.to_csv("windyride_trips_flat.csv", index=False)
print(f"wrote windyride_trips_flat.csv: {len(df):,} rows x {df.shape[1]} columns")
