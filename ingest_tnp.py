"""
WindyRide - Assignment 3, Part 1a: live API ingestion

Source: City of Chicago Data Portal, "Transportation Network Providers - Trips (2026)"
        (real Uber/Lyft/Via trips, anonymized by the city), SODA API, dataset 8bbv-3wbe
        https://data.cityofchicago.org/resource/8bbv-3wbe.json

Why this API: WindyRide is a simulated Chicago ride-share; this is the real Chicago
ride-share market for the same weeks (Aug-Sep 2026), keyed by the same community areas.

Sampling plan: 8 dates x 4 hour bands = 32 one-hour "slices". Inside each slice the
rows are ordered by trip_id (a SHA-1 hash, so effectively a random sample) and pulled
page by page with $limit/$offset until the slice cap is reached or the API runs out.

Robustness:
  - pagination: $limit / $offset per slice, stops on a short or empty page
  - rate limiting: fixed pause between calls + exponential backoff on 429 / 5xx,
    honoring the Retry-After header when the server sends one
  - error handling: timeouts, connection errors, bad status codes, non-JSON bodies,
    empty pages and records with missing keys never crash the run; they are logged
  - output is Bronze: the raw JSON of every record, untouched, plus audit metadata

Usage:
    pip install requests
    python ingest_tnp.py                 # writes bronze/tnp_trips_raw.jsonl + bronze/ingest_log.csv
    export SODA_APP_TOKEN=...            # optional: higher rate limits (never commit it)
"""

import csv
import json
import os
import random
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE_URL = "https://data.cityofchicago.org/resource/8bbv-3wbe.json"
SOURCE_NAME = "chicago_tnp_trips_2026"
PAGE_SIZE = 100
SLICE_CAP = 200                 # rows per one-hour slice -> 32 x 200 = 6,400 max
PAUSE_S = 0.5                   # polite pause between successful calls
MAX_RETRIES = 5
TIMEOUT_S = (10, 60)            # (connect, read)

# one weekday + one weekend day per week, Aug 1 - Sep 30 2026
DATES = ["2026-08-04", "2026-08-08", "2026-08-13", "2026-08-22",
         "2026-09-02", "2026-09-12", "2026-09-17", "2026-09-26"]
HOURS = {"am_rush": 8, "midday": 13, "pm_rush": 18, "night": 23}

OUT = Path("bronze")
OUT.mkdir(exist_ok=True)
RAW_FILE = OUT / "tnp_trips_raw.jsonl"
LOG_FILE = OUT / "ingest_log.csv"


def get_page(session, params, log):
    """One GET with retries. Returns a list of records ([] if the page is unusable)."""
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            r = session.get(BASE_URL, params=params, timeout=TIMEOUT_S)
        except (requests.Timeout, requests.ConnectionError) as e:
            wait = 2 ** attempt + random.random()
            log(status="network_error", detail=type(e).__name__, attempt=attempt, wait_s=round(wait, 1))
            time.sleep(wait)
            continue

        if r.status_code == 429 or r.status_code >= 500:
            retry_after = r.headers.get("Retry-After")
            wait = float(retry_after) if retry_after and retry_after.isdigit() else 2 ** attempt + random.random()
            log(status=r.status_code, detail="retrying", attempt=attempt, wait_s=round(wait, 1))
            time.sleep(wait)
            continue
        if r.status_code != 200:                       # 400/403/404: retrying will not help
            log(status=r.status_code, detail=r.text[:120].replace("\n", " "), attempt=attempt)
            return []

        try:
            data = r.json()
        except ValueError:
            log(status=200, detail="body is not JSON", attempt=attempt)
            return []
        if not isinstance(data, list):
            log(status=200, detail="unexpected payload shape", attempt=attempt)
            return []
        return data

    log(status="gave_up", detail=f"{MAX_RETRIES} attempts failed")
    return []


def main():
    batch_id = uuid.uuid4().hex[:12]
    session = requests.Session()
    session.headers["Accept"] = "application/json"
    if os.environ.get("SODA_APP_TOKEN"):
        session.headers["X-App-Token"] = os.environ["SODA_APP_TOKEN"]

    log_rows = []
    total, missing_key_rows, calls = 0, 0, 0

    with open(RAW_FILE, "w") as raw:
        for day in DATES:
            for band, hour in HOURS.items():
                slice_id = f"{day}T{hour:02d}"
                start = f"{day}T{hour:02d}:00:00"
                end = f"{day}T{hour:02d}:59:59"
                offset, got = 0, 0

                while got < SLICE_CAP:
                    params = {
                        "$where": f"trip_start_timestamp between '{start}' and '{end}'",
                        "$order": "trip_id",
                        "$limit": min(PAGE_SIZE, SLICE_CAP - got),
                        "$offset": offset,
                    }

                    def log(**kw):
                        log_rows.append({"batch_id": batch_id, "slice": slice_id, "offset": offset,
                                         "logged_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                         **kw})

                    page = get_page(session, params, log)
                    calls += 1
                    if not page:
                        log(status="empty_page", detail="end of slice")
                        break

                    ingested_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")  # UTC
                    for rec in page:
                        if "trip_id" not in rec or "trip_start_timestamp" not in rec:
                            missing_key_rows += 1          # kept in Bronze, flagged later in Silver
                        raw.write(json.dumps({
                            "source_name": SOURCE_NAME, "batch_id": batch_id, "ingested_at": ingested_at,
                            "slice_id": slice_id, "hour_band": band, "page_offset": offset,
                            "payload": rec,                # raw record, untouched
                        }) + "\n")

                    got += len(page)
                    offset += len(page)
                    log(status=200, detail="ok", rows=len(page))
                    if len(page) < params["$limit"]:      # short page = no more rows in this slice
                        break
                    time.sleep(PAUSE_S)

                total += got
                print(f"{slice_id} ({band:7s}) {got:4d} rows   running total {total:,}")

    with open(LOG_FILE, "w", newline="") as f:
        cols = ["batch_id", "slice", "offset", "logged_at", "status", "detail", "rows", "attempt", "wait_s"]
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(log_rows)

    print(f"\nbatch {batch_id}: {total:,} records from {calls} API calls "
          f"({missing_key_rows} missing a key field) -> {RAW_FILE}")
    if total < 500:
        raise SystemExit("fewer than 500 records pulled - check bronze/ingest_log.csv")


if __name__ == "__main__":
    main()
