# Spotter Backend Django Assessment — ≤5-Minute Loom Script

## 0:00–0:30 · Problem & Architecture Overview
- "Hi Spotter team, I'm Tarun. Here's my **Fuel Route Optimizer** API built in the latest stable **Django + DRF**."
- Key design goal: **fast responses and minimal external API calls** — zero geocoding calls at runtime, **1 single OSRM routing call** per trip (`0` on cache hit), and an **exact cost-optimal refueling algorithm** verified against dynamic programming.

## 0:30–2:00 · Live Postman Demo
1. Run **`GET /api/v1/health/`** — show station count loaded offline and `500 mi / 10 mpg` config.
2. Run **`POST /api/v1/route-plan/`** for **`Los Angeles, CA` → `New York, NY`**:
   - Point out `meta.total_external_calls: 1` and fast `response_time_ms`.
   - Point out `fuel_stops` (cheapest stops, mile markers, gallons purchased, arrival/departure tank levels) and `fuel_summary.total_fuel_cost_usd`.
3. Run the **same request again** — show `meta.total_external_calls: 0` (cache hit!).
4. Run **`Austin, TX` → `Dallas, TX`** — show `0` stops needed on a `<500 mi` trip.

## 2:00–3:00 · Interactive Map (`/map/`)
- Open the returned `map_url` in the browser to show the route polyline and green fuel stop pins with price/gallon popups.

## 3:00–4:30 · Quick Code Walkthrough
- `routing/management/commands/load_fuel_stations.py` — idempotent CSV ingestion + offline city geocoding (lowest price per unique OPIS ID).
- `routing/services/osrm_client.py` — single-call OSRM client with timeout + caching.
- `routing/services/spatial.py` — spatial grid corridor filter + polyline milepost projection.
- `routing/services/optimizer.py` — greedy-with-lookahead solver + reference DP verifier.
- `routing/tests/test_optimizer.py` — 60-route randomized fuzz test proving optimality and tank invariants.
