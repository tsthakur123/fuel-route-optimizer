"""Fast polyline milepost projection and corridor station filtering."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

EARTH_RADIUS_MILES = 3958.7613
MILES_PER_DEG_LAT = 69.0


@dataclass(frozen=True)
class ProjectedStation:
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    retail_price: float
    latitude: float
    longitude: float
    mile_marker: float
    distance_from_route_miles: float


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two (lat, lon) points in statute miles."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_MILES * math.asin(min(1.0, math.sqrt(a)))


def downsample_polyline(
    coordinates: list[list[float]],
    min_spacing_miles: float = 2.0,
) -> list[tuple[float, float, float]]:
    """Convert GeoJSON [lon, lat] polyline into sampled (lat, lon, cumulative_miles)."""
    if not coordinates:
        return []

    first_lon, first_lat = coordinates[0]
    sampled: list[tuple[float, float, float]] = [(first_lat, first_lon, 0.0)]
    cumulative = 0.0
    last_kept_mile = 0.0
    prev_lat, prev_lon = first_lat, first_lon

    for lon, lat in coordinates[1:]:
        step = haversine_miles(prev_lat, prev_lon, lat, lon)
        cumulative += step
        prev_lat, prev_lon = lat, lon
        if cumulative - last_kept_mile >= min_spacing_miles:
            sampled.append((lat, lon, cumulative))
            last_kept_mile = cumulative

    last_lon, last_lat = coordinates[-1]
    if sampled[-1][0] != last_lat or sampled[-1][1] != last_lon:
        sampled.append((last_lat, last_lon, cumulative))
    return sampled


def _grid_cell(lat: float, lon: float, cell_deg: float) -> tuple[int, int]:
    return (math.floor(lat / cell_deg), math.floor(lon / cell_deg))


def find_corridor_stations(
    stations: Iterable[object],
    sampled_route: list[tuple[float, float, float]],
    corridor_miles: float = 15.0,
    total_distance_miles: float | None = None,
) -> list[ProjectedStation]:
    """Return stations within `corridor_miles` of the route, projected to mileposts.

    Uses a coarse spatial grid over sampled route points so querying ~8,000 stations
    takes only a few milliseconds in pure Python.
    """
    if len(sampled_route) < 2:
        return []

    route_end = total_distance_miles if total_distance_miles is not None else sampled_route[-1][2]
    # Scale cell size comfortably above corridor radius
    cell_deg = max(0.25, corridor_miles / 50.0)
    grid: dict[tuple[int, int], list[tuple[float, float, float]]] = {}
    for pt in sampled_route:
        grid.setdefault(_grid_cell(pt[0], pt[1], cell_deg), []).append(pt)

    min_lat = min(p[0] for p in sampled_route)
    max_lat = max(p[0] for p in sampled_route)
    min_lon = min(p[1] for p in sampled_route)
    max_lon = max(p[1] for p in sampled_route)
    lat_pad = corridor_miles / MILES_PER_DEG_LAT + 0.15
    cos_mid = max(0.2, math.cos(math.radians((min_lat + max_lat) / 2.0)))
    lon_pad = corridor_miles / (MILES_PER_DEG_LAT * cos_mid) + 0.15

    # Track best station per rounded ~5-mile bucket if multiple stations sit at the exact same city
    best_by_city_bucket: dict[tuple[str, str], ProjectedStation] = {}

    for st in stations:
        lat = float(st.latitude)
        lon = float(st.longitude)
        if not (min_lat - lat_pad <= lat <= max_lat + lat_pad):
            continue
        if not (min_lon - lon_pad <= lon <= max_lon + lon_pad):
            continue

        cy, cx = _grid_cell(lat, lon, cell_deg)
        best_dist = corridor_miles + 1e-6
        best_mile = 0.0
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for rlat, rlon, rmile in grid.get((cy + dy, cx + dx), ()):
                    d = haversine_miles(lat, lon, rlat, rlon)
                    if d < best_dist:
                        best_dist = d
                        best_mile = rmile

        if best_dist <= corridor_miles:
            clamped_mile = max(0.0, min(route_end, best_mile))
            candidate = ProjectedStation(
                opis_id=int(st.opis_id),
                name=str(st.name),
                address=str(st.address),
                city=str(st.city),
                state=str(st.state),
                retail_price=float(st.retail_price),
                latitude=lat,
                longitude=lon,
                mile_marker=clamped_mile,
                distance_from_route_miles=best_dist,
            )
            key = (candidate.city.upper(), candidate.state.upper())
            existing = best_by_city_bucket.get(key)
            if existing is None or candidate.retail_price < existing.retail_price:
                best_by_city_bucket[key] = candidate

    projected = sorted(best_by_city_bucket.values(), key=lambda s: (s.mile_marker, s.retail_price))
    return projected
