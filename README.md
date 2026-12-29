# Spotter Fuel Route Optimizer

A fast, production-grade **Django REST Framework** API that accepts a USA origin and destination, calls a free routing API (**OSRM**) **once per trip**, and computes the **minimum-cost fuel stops** along the route using the provided truck-stop diesel price dataset (`8,151` rows).

## Vehicle Constraints & Assumptions
- **Max range:** `500 miles`
- **Fuel efficiency:** `10 mpg` (`50-gallon` tank)
- **Starting fuel:** Assumes a full `50-gallon` tank at origin (`start_full=true` by default; toggleable to `false`). Both en-route `total_fuel_cost_usd` and full `estimated_trip_fuel_cost_usd` are returned for clarity.

## Architecture & Performance
1. **Zero runtime geocoding calls:** `load_fuel_stations` offline-geocodes all unique US truck stops against `data/us_cities.json` once into SQLite (`FuelStation`, indexed on `latitude`, `longitude`, `state`, `city`, `retail_price`).
2. **One external API call per trip:** Calls the free OSRM public endpoint once (`overview=full&geometries=geojson`); subsequent identical requests hit Django's cache (`0` external calls).
3. **Fast spatial corridor projection:** Downsamples the route polyline and builds a coarse spatial grid to filter nearby stops (`corridor_miles=15`, auto-widening to `25`/`45` mi on sparse stretches) in a few milliseconds.
4. **Exact cost-optimal refueling algorithm:** Classic greedy-with-lookahead solver (`O(N)`):
   - If a strictly cheaper station is reachable within `500 mi`, buy only enough fuel to reach it.
   - Otherwise, fill to `500 mi` and drive to the cheapest reachable station ahead.
   - Fuzz-tested against an exact `O(N² · G)` dynamic programming reference solver in `routing/tests/test_optimizer.py`.

## Quickstart

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

python manage.py migrate
python manage.py load_fuel_stations
python manage.py runserver
```

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/health/` | Readiness check, loaded station count, vehicle config |
| `POST` | `/api/v1/route-plan/` | Optimal route, fuel stops, costs, GeoJSON geometry, API call metrics |
| `GET` | `/map/` | Interactive Leaflet map visualizing the route and fuel stops |

### Example Request
```bash
curl -X POST http://127.0.0.1:8000/api/v1/route-plan/ \
  -H "Content-Type: application/json" \
  -d '{"start": "Los Angeles, CA", "finish": "New York, NY"}'
```

Import `postman/spotter_fuel_route.postman_collection.json` into Postman for ready-to-run demos.

## Testing & Linting
```bash
pytest
ruff check .
```
