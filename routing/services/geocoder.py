"""Offline US city geocoder with cached Nominatim fallback."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI",
    "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN",
    "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH",
    "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA",
    "WV", "WI", "WY",
}

STATE_NAME_TO_ABBR = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR",
    "CALIFORNIA": "CA", "COLORADO": "CO", "CONNECTICUT": "CT", "DELAWARE": "DE",
    "DISTRICT OF COLUMBIA": "DC", "FLORIDA": "FL", "GEORGIA": "GA", "HAWAII": "HI",
    "IDAHO": "ID", "ILLINOIS": "IL", "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS",
    "KENTUCKY": "KY", "LOUISIANA": "LA", "MAINE": "ME", "MARYLAND": "MD",
    "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN", "MISSISSIPPI": "MS",
    "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY",
    "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK",
    "OREGON": "OR", "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI",
    "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD", "TENNESSEE": "TN", "TEXAS": "TX",
    "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA", "WASHINGTON": "WA",
    "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY",
}

_CITY_INDEX: dict[tuple[str, str], tuple[float, float]] | None = None
_STATE_CENTROIDS: dict[str, tuple[float, float]] | None = None


class GeocodingError(Exception):
    """Raised when a US location cannot be geocoded."""


@dataclass(frozen=True)
class GeoPoint:
    latitude: float
    longitude: float
    display_name: str
    source: str


def normalize_city(city: str) -> str:
    """Normalize a city string for reliable offline matching."""
    cleaned = city.strip().upper()
    cleaned = re.sub(r"\s+\([^)]*\)", "", cleaned)
    cleaned = re.sub(r"[^A-Z0-9\s]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = re.sub(r"^ST\s+", "SAINT ", cleaned)
    cleaned = re.sub(r"^FT\s+", "FORT ", cleaned)
    cleaned = re.sub(r"^MT\s+", "MOUNT ", cleaned)
    return cleaned


def load_offline_city_index(
    cities_path: Path | None = None,
) -> tuple[dict[tuple[str, str], tuple[float, float]], dict[str, tuple[float, float]]]:
    """Load the pre-bundled US city coordinates JSON into memory."""
    global _CITY_INDEX, _STATE_CENTROIDS
    if _CITY_INDEX is not None and _STATE_CENTROIDS is not None and cities_path is None:
        return _CITY_INDEX, _STATE_CENTROIDS

    path = cities_path or Path(settings.US_CITIES_PATH)
    city_index: dict[tuple[str, str], tuple[float, float]] = {}
    state_sums: dict[str, list[float]] = {}

    if path.exists():
        with path.open("r", encoding="utf-8") as fh:
            records = json.load(fh)
        for rec in records:
            state = str(rec["state"]).strip().upper()
            city = normalize_city(str(rec["city"]))
            lat = float(rec["lat"])
            lon = float(rec["lon"])
            city_index[(city, state)] = (lat, lon)
            bucket = state_sums.setdefault(state, [0.0, 0.0, 0.0])
            bucket[0] += lat
            bucket[1] += lon
            bucket[2] += 1.0
    else:
        logger.warning("Offline US cities dataset not found at %s", path)

    centroids = {
        st: (vals[0] / vals[2], vals[1] / vals[2])
        for st, vals in state_sums.items()
        if vals[2] > 0
    }

    if cities_path is None:
        _CITY_INDEX = city_index
        _STATE_CENTROIDS = centroids
    return city_index, centroids


def lookup_city_offline(city: str, state: str) -> tuple[float, float] | None:
    """Resolve (city, state) against the offline US city table."""
    city_index, _ = load_offline_city_index()
    state_code = state.strip().upper()
    norm_city = normalize_city(city)
    if (norm_city, state_code) in city_index:
        return city_index[(norm_city, state_code)]
    # Secondary heuristic: first segment before hyphen/slash
    for alt in (norm_city.replace("SAINT ", "ST "), norm_city.replace("FORT ", "FT ")):
        if (alt, state_code) in city_index:
            return city_index[(alt, state_code)]
    return None


def _parse_location_query(query: str) -> tuple[str | None, str | None]:
    """Parse 'City, ST' or 'City, State' into normalized parts."""
    cleaned = re.sub(r",?\s*(USA|US|UNITED STATES)\s*$", "", query.strip(), flags=re.I)
    if "," not in cleaned:
        return None, None
    parts = [p.strip() for p in cleaned.split(",") if p.strip()]
    if len(parts) < 2:
        return None, None
    city = parts[0]
    raw_state = parts[-1].upper()
    state = raw_state if raw_state in US_STATES else STATE_NAME_TO_ABBR.get(raw_state)
    if not state:
        return None, None
    return city, state


def geocode_us_location(query: str) -> tuple[GeoPoint, int]:
    """Geocode a USA location string. Returns (GeoPoint, external_api_calls_made)."""
    cleaned = query.strip()
    if not cleaned:
        raise GeocodingError("Location query cannot be empty.")

    cache_key = f"geo:{hashlib.sha1(cleaned.lower().encode('utf-8')).hexdigest()}"
    cached = cache.get(cache_key)
    if cached is not None:
        return GeoPoint(**cached), 0

    # 1. Try offline 'City, ST' lookup first (0 external API calls)
    city, state = _parse_location_query(cleaned)
    if city and state:
        coords = lookup_city_offline(city, state)
        if coords is not None:
            point = GeoPoint(
                latitude=coords[0],
                longitude=coords[1],
                display_name=f"{city.title()}, {state}, USA",
                source="offline_city_index",
            )
            cache.set(cache_key, point.__dict__, timeout=settings.ROUTE_CACHE_TTL_SECONDS)
            return point, 0

    # 2. Cached Nominatim fallback for arbitrary street addresses or small towns
    try:
        resp = requests.get(
            f"{settings.NOMINATIM_BASE_URL}/search",
            params={"q": cleaned, "countrycodes": "us", "format": "json", "limit": 1},
            headers={"User-Agent": settings.NOMINATIM_USER_AGENT},
            timeout=settings.HTTP_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        results = resp.json()
    except requests.RequestException as exc:
        raise GeocodingError(f"Failed to geocode '{cleaned}': {exc}") from exc

    if not results:
        raise GeocodingError(f"Could not find US location matching '{cleaned}'.")

    top = results[0]
    point = GeoPoint(
        latitude=float(top["lat"]),
        longitude=float(top["lon"]),
        display_name=top.get("display_name", cleaned),
        source="nominatim",
    )
    cache.set(cache_key, point.__dict__, timeout=settings.ROUTE_CACHE_TTL_SECONDS)
    return point, 1
