"""Single-call OSRM driving route client with caching."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

METERS_PER_MILE = 1609.344


class RoutingError(Exception):
    """Raised when the upstream routing provider fails or finds no route."""


@dataclass(frozen=True)
class RouteResult:
    distance_miles: float
    duration_minutes: float
    coordinates: list[list[float]]  # GeoJSON [lon, lat] pairs
    source: str


def fetch_driving_route(
    start_lat: float,
    start_lon: float,
    end_lat: float,
    end_lon: float,
) -> tuple[RouteResult, int]:
    """Fetch a driving route in ONE external OSRM HTTP call (0 on cache hit).

    Returns (RouteResult, external_api_calls_made).
    """
    cache_key = f"osrm:{start_lat:.4f},{start_lon:.4f}:{end_lat:.4f},{end_lon:.4f}"
    cached = cache.get(cache_key)
    if cached is not None:
        return RouteResult(**cached), 0

    url = (
        f"{settings.OSRM_BASE_URL}/route/v1/driving/"
        f"{start_lon:.6f},{start_lat:.6f};{end_lon:.6f},{end_lat:.6f}"
    )
    params = {
        "overview": "full",
        "geometries": "geojson",
        "steps": "false",
    }

    try:
        resp = requests.get(url, params=params, timeout=settings.HTTP_TIMEOUT_SECONDS)
        resp.raise_for_status()
        payload = resp.json()
    except requests.RequestException as exc:
        raise RoutingError(f"Routing service error: {exc}") from exc
    except ValueError as exc:
        raise RoutingError("Routing service returned invalid JSON.") from exc

    if payload.get("code") != "Ok" or not payload.get("routes"):
        message = payload.get("message", "No driving route found between the given locations.")
        raise RoutingError(message)

    best = payload["routes"][0]
    coords = best["geometry"]["coordinates"]
    if len(coords) < 2:
        raise RoutingError("Routing service returned an incomplete geometry.")

    result = RouteResult(
        distance_miles=float(best["distance"]) / METERS_PER_MILE,
        duration_minutes=float(best["duration"]) / 60.0,
        coordinates=coords,
        source="osrm",
    )
    cache.set(cache_key, result.__dict__, timeout=settings.ROUTE_CACHE_TTL_SECONDS)
    return result, 1
