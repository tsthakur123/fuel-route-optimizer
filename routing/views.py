"""DRF API views and interactive Leaflet map view."""

from __future__ import annotations

import logging
import time
from urllib.parse import urlencode

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import FuelStation
from .serializers import RoutePlanRequestSerializer
from .services.geocoder import GeocodingError, geocode_us_location
from .services.optimizer import RouteUnreachableError, optimize_fuel_stops
from .services.osrm_client import RoutingError, fetch_driving_route
from .services.spatial import downsample_polyline, find_corridor_stations

logger = logging.getLogger(__name__)

# Process-local cache of station objects to avoid repeated SQLite full scans.
_STATION_CACHE: list[dict] | None = None


def _get_all_stations() -> list[object]:
    """Return lightweight in-memory station records for fast spatial lookup."""
    global _STATION_CACHE
    if _STATION_CACHE is None:
        rows = list(
            FuelStation.objects.all().only(
                "opis_id",
                "name",
                "address",
                "city",
                "state",
                "retail_price",
                "latitude",
                "longitude",
            )
        )
        if rows:
            _STATION_CACHE = rows
        return rows
    return _STATION_CACHE


def clear_station_cache() -> None:
    """Reset the in-memory station cache (useful after re-seeding or in tests)."""
    global _STATION_CACHE
    _STATION_CACHE = None


class HealthView(APIView):
    """Lightweight readiness endpoint reporting station count and config."""

    def get(self, request: Request) -> Response:
        return Response(
            {
                "status": "ok",
                "fuel_stations_loaded": FuelStation.objects.count(),
                "vehicle": {
                    "max_range_miles": settings.VEHICLE_MAX_RANGE_MILES,
                    "mpg": settings.VEHICLE_MPG,
                    "tank_capacity_gallons": (
                        settings.VEHICLE_MAX_RANGE_MILES / settings.VEHICLE_MPG
                    ),
                },
            }
        )


class RoutePlanView(APIView):
    """Compute optimal route geometry, fuel stops, and total fuel cost."""

    def post(self, request: Request) -> Response:
        t0 = time.perf_counter()
        serializer = RoutePlanRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        start_query: str = data["start"]
        finish_query: str = data["finish"]
        corridor_miles: float = data["corridor_miles"]
        start_full: bool = data["start_full"]
        include_geometry: bool = data["include_geometry"]

        api_calls = {"geocoding": 0, "routing": 0}

        try:
            start_pt, g1 = geocode_us_location(start_query)
            finish_pt, g2 = geocode_us_location(finish_query)
            api_calls["geocoding"] = g1 + g2
        except GeocodingError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            route, r_calls = fetch_driving_route(
                start_pt.latitude,
                start_pt.longitude,
                finish_pt.latitude,
                finish_pt.longitude,
            )
            api_calls["routing"] = r_calls
        except RoutingError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)

        stations = _get_all_stations()
        if not stations:
            return Response(
                {
                    "error": (
                        "Fuel station database is empty. Run "
                        "`python manage.py load_fuel_stations` first."
                    )
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        sampled = downsample_polyline(route.coordinates, min_spacing_miles=2.0)

        # Adaptive corridor widening if sparse highway stretch leaves >500 mi gap.
        used_corridor = corridor_miles
        plan = None
        last_error: Exception | None = None
        for radius in (corridor_miles, max(corridor_miles, 25.0), max(corridor_miles, 45.0)):
            candidates = find_corridor_stations(
                stations=stations,
                sampled_route=sampled,
                corridor_miles=radius,
                total_distance_miles=route.distance_miles,
            )
            try:
                plan = optimize_fuel_stops(
                    stations=candidates,
                    total_distance_miles=route.distance_miles,
                    max_range_miles=settings.VEHICLE_MAX_RANGE_MILES,
                    mpg=settings.VEHICLE_MPG,
                    start_full=start_full,
                )
                used_corridor = radius
                break
            except RouteUnreachableError as exc:
                last_error = exc

        if plan is None:
            return Response(
                {"error": str(last_error) if last_error else "No feasible fuel plan found."},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        map_qs = urlencode({"start": start_query, "finish": finish_query})
        map_url = request.build_absolute_uri(f"/map/?{map_qs}")

        response_payload: dict = {
            "route": {
                "start": {
                    "query": start_query,
                    "display_name": start_pt.display_name,
                    "latitude": round(start_pt.latitude, 6),
                    "longitude": round(start_pt.longitude, 6),
                },
                "finish": {
                    "query": finish_query,
                    "display_name": finish_pt.display_name,
                    "latitude": round(finish_pt.latitude, 6),
                    "longitude": round(finish_pt.longitude, 6),
                },
                "distance_miles": round(route.distance_miles, 2),
                "duration_minutes": round(route.duration_minutes, 1),
                "corridor_miles_used": used_corridor,
                "map_url": map_url,
            },
            "vehicle": {
                "max_range_miles": settings.VEHICLE_MAX_RANGE_MILES,
                "mpg": settings.VEHICLE_MPG,
                "tank_capacity_gallons": settings.VEHICLE_MAX_RANGE_MILES / settings.VEHICLE_MPG,
                "started_full": start_full,
            },
            "fuel_summary": {
                "stops_count": len(plan.stops),
                "total_fuel_purchased_gallons": round(plan.total_fuel_purchased_gallons, 2),
                "total_fuel_cost_usd": round(plan.total_fuel_cost_usd, 2),
                "trip_fuel_consumed_gallons": round(plan.trip_fuel_consumed_gallons, 2),
                "estimated_trip_fuel_cost_usd": round(plan.estimated_trip_fuel_cost_usd, 2),
                "fuel_remaining_at_destination_gallons": round(
                    plan.fuel_remaining_at_destination_gallons, 2
                ),
            },
            "fuel_stops": [
                {
                    "stop_number": idx,
                    "opis_id": stop.station.opis_id,
                    "name": stop.station.name,
                    "address": stop.station.address,
                    "city": stop.station.city,
                    "state": stop.station.state,
                    "latitude": round(stop.station.latitude, 6),
                    "longitude": round(stop.station.longitude, 6),
                    "mile_marker": round(stop.station.mile_marker, 1),
                    "distance_from_route_miles": round(stop.station.distance_from_route_miles, 1),
                    "retail_price_per_gallon": round(stop.station.retail_price, 3),
                    "gallons_purchased": round(stop.gallons_purchased, 2),
                    "cost_usd": round(stop.cost_usd, 2),
                    "fuel_on_arrival_gallons": round(stop.fuel_on_arrival_gallons, 2),
                    "fuel_on_departure_gallons": round(stop.fuel_on_departure_gallons, 2),
                }
                for idx, stop in enumerate(plan.stops, start=1)
            ],
            "meta": {
                "external_api_calls": api_calls,
                "total_external_calls": api_calls["geocoding"] + api_calls["routing"],
                "stations_considered": len(candidates),
                "response_time_ms": round(elapsed_ms, 1),
            },
        }

        if include_geometry:
            # Keep payload compact while preserving full shape (every coordinate if <= 1500 pts).
            coords = route.coordinates
            if len(coords) > 1500:
                step = max(1, len(coords) // 1500)
                coords = coords[::step]
                if coords[-1] != route.coordinates[-1]:
                    coords.append(route.coordinates[-1])
            response_payload["geometry"] = {
                "type": "LineString",
                "coordinates": [[round(c[0], 5), round(c[1], 5)] for c in coords],
            }

        return Response(response_payload, status=status.HTTP_200_OK)


def map_view(request: HttpRequest) -> HttpResponse:
    """Simple interactive Leaflet map UI backed by POST /api/v1/route-plan/."""
    return render(
        request,
        "routing/map.html",
        {
            "default_start": request.GET.get("start", "Los Angeles, CA"),
            "default_finish": request.GET.get("finish", "New York, NY"),
        },
    )
