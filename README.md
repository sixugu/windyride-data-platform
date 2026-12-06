# WindyRide: Ride-Share Data Platform on AWS

An end-to-end data platform for a simulated Chicago ride-share company, built on AWS RDS (MySQL) and Neo4j. It pulls real Chicago ride-share trips from a public API, runs them through a Bronze/Silver/Gold pipeline with data-quality checks and PII masking, loads a star schema for analytics, and models the rider-driver network as a graph.

Course project for *Cloud-Native Data Engineering*, M.S. in Applied Data Science, University of Chicago (Fall 2026). Individual work.

## Data

There are two sources:

| Source | What it is | Size |
|---|---|---|
| City of Chicago Data Portal, *Transportation Network Providers – Trips (2026)* ([SODA API, dataset `8bbv-3wbe`](https://data.cityofchicago.org/resource/8bbv-3wbe.json)) | **Real** Uber/Lyft/Via trips, anonymized by the city | 6,400 trips sampled from 32 one-hour slices, Aug–Sep 2026 |
| WindyRide operational export (`generate_windyride_data.py`) | **Synthetic** trips for the fictional company, generated with Faker. Messy on purpose: duplicates, inconsistent spellings, multi-valued columns, nulls | 8,040 rows (8,000 after de-duplication) |

Both are keyed by Chicago community area, so the Gold layer can compare WindyRide's supply with the real market in the same neighborhoods and hours.

## Architecture

```
 Chicago Data Portal API ──► ingest_tnp.py ──┐
   (pagination, retries,                      │
    exponential backoff, logging)             ▼
                                        ┌──────────┐
 generate_windyride_data.py ──────────► │  BRONZE  │  raw records + audit columns, nothing dropped
                                        └────┬─────┘
                                             │ pipeline.py
                                        ┌────▼─────┐
                                        │  SILVER  │  typed, cleaned, PII-masked;
                                        │          │  bad rows → *_quarantine with a reason
                                        └────┬─────┘
                                             │
                     ┌───────────────────────┼─────────────────────────┐
                     ▼                       ▼                         ▼
               ┌──────────┐      ┌───────────────────────┐    ┌────────────────┐
               │   GOLD   │      │ Star schema (RDS MySQL)│    │     Neo4j      │
               │ WindyRide│      │ fact_ride_request +    │    │ Driver, Rider, │
               │ vs market│      │ 7 dims, SCD2 driver    │    │ Vehicle, Zone  │
               └──────────┘      └───────────────────────┘    └────────────────┘
```

## What's in this repo

| Path | Purpose |
|---|---|
| `ingest_tnp.py` | Pulls trips from the Chicago Data Portal. Paginates with `$limit`/`$offset`, backs off exponentially on 429/5xx (honors `Retry-After`), and logs every call to `results/ingest_log.csv`. |
| `generate_windyride_data.py` | Generates the synthetic WindyRide export. |
| `pipeline.py` | Bronze → Silver → Gold: typing, cleaning, data-quality checks, quarantine, PII masking, and two Gold tables. |
| `load_layers.py` | Loads the layer CSVs into AWS RDS MySQL. |
| `sql/01_layers_ddl.sql` | Tables for the Bronze/Silver/Gold layers. |
| `sql/02_star_schema_elt.sql` | Star schema DDL and ELT from Silver, including an SCD Type 2 driver dimension. |
| `sql/03_part2_queries.sql` | Analysis queries with window functions and `ROLLUP`. |
| `sql/04_optimization.sql` | Query profiling with `EXPLAIN ANALYZE` and the summary-table optimization. |
| `sql/05_part4_sql_showcase.sql` | More analytical SQL. |
| `neo4j/` | Graph model (Cypher) and a loader script. |
| `run_explain.py` | Runs the `EXPLAIN ANALYZE` profiles and saves them to `results/explain/`. |
| `results/` | Outputs from my run: QC log, ingestion log, EXPLAIN plans, and the Gold tables. |
| `docs/` | Conceptual and logical ER diagrams. |

## Highlights

**Data quality.** Every Silver table passes through named checks. Rows that fail go to a quarantine table with the reason instead of being silently dropped. From my run (`results/qc_log.csv`):

| Check (Chicago TNP data) | Rows failed |
|---|---|
| required fields not null | 563 |
| community area in 1–77 | 559 |
| trip miles between 0 and 100 | 3 |
| fare non-negative | 6 |
| trip_id unique, timestamp in window, trip seconds > 0 | 0 |

566 of the 6,400 API rows ended up in quarantine, and 40 exact duplicate rows were removed from the WindyRide export.

**PII handling** happens before anything is written to Silver:
- names → salted SHA-256 tokens, so joins still work but identity is hidden
- emails → token plus a redacted display value (`r***@gmail.com`)
- phone numbers → last 4 digits only
- GPS coordinates → rounded to about 1 km

The salt comes from an environment variable or a local `.pii_salt` file, which is git-ignored.

**Star schema.** The fact table has one row per ride request (8,000 rows) with 7 dimensions: date, hour, zone, rider, driver, vehicle, weather. The driver dimension is SCD Type 2, so a driver's tier change creates a new version instead of overwriting history.

**Query optimization.** I profiled all five analysis queries with `EXPLAIN ANALYZE` on RDS. The slowest one, revenue by region × driver tier with `ROLLUP`, took **41.9 ms**. I replaced it with a pre-aggregated summary table at the (region, driver_tier) grain, which emulates a materialized view since MySQL doesn't have one. The same query then reads 27 rows instead of joining 8,000 and runs in **0.07 ms**. The plans before and after are in `results/explain/explain_1.txt` and `explain_6.txt`.

**Graph model.** Neo4j holds drivers, vehicles, vehicle classes, riders and zones (community area → region → Chicago), with `DROVE`, `RODE_WITH`, `BASED_IN` and `PART_OF` relationships. This is used for multi-hop questions, such as riders who share drivers, and simple recommendations.

## How to run

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python generate_windyride_data.py        # synthetic WindyRide export
python ingest_tnp.py                     # pull real trips from the Chicago Data Portal
python pipeline.py                       # Bronze -> Silver -> Gold

export WR_HOST=<your-rds-endpoint>       # WR_USER defaults to admin
python load_layers.py                    # asks for the password; never stored
# then run sql/01 ... sql/05 against the database

export NEO4J_URI=<your-neo4j-uri>
python neo4j/load_neo4j.py               # asks for the password
```

Credentials are read from environment variables or prompted for. None are stored in the code. An optional `SODA_APP_TOKEN` raises the API rate limit.

## Tools

Python (pandas, requests, SQLAlchemy), MySQL on AWS RDS, Neo4j AuraDB, Cypher
