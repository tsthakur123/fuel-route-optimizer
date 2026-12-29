"""Integration tests for DRF endpoints with mocked OSRM response."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from routing.models import FuelStation
from routing.services.geocoder import GeoPoint
from routing.services.osrm_client import RouteResult
from routing.views import clear_station_cache


@pytest.fixture(autouse=True)
def _clean_state():
    cache.clear()
    clear_station_cache()
    yield
    cache.clear()
    clear_station_cache()


@pytest.mark.django_db
def test_health_endpoint():
    client = APIClient()
    res = client.get("/api/v1/health/")
    assert res.status_code == 200
    assert res.data["status"] == "ok"
    assert res.data["vehicle"]["max_range_miles"] == 500.0
    assert res.data["vehicle"]["mpg"] == 10.0


@pytest.mark.django_db
def test_route_plan_returns_optimal_stops_and_uses_one_routing_call():
    FuelStation.objects.create(
        opis_id=101,
        name="Cheap Stop",
        address="I-40 Exit 1",
        city="Amarillo",
        state="TX",
        rack_id=1,
        retail_price=2.89,
        latitude=35.0,
        longitude=-98.0,
    )
    FuelStation.objects.create(
        opis_id=102,
        name="Pricey Stop",
        address="I-40 Exit 2",
        city="Tulsa",
        state="OK",
        rack_id=2,
        retail_price=3.99,
        latitude=35.0,
        longitude=-94.5,
    )

    mock_route = RouteResult(
        distance_miles=700.0,
        duration_minutes=630.0,
        coordinates=[[-101.0 + i * 0.2, 35.0] for i in range(60)],  # ~680 mi east-west
        source="osrm",
    )

    with (
        patch(
            "routing.views.geocode_us_location",
            side_effect=[
                (GeoPoint(35.0, -101.0, "Start, TX, USA", "offline_city_index"), 0),
                (GeoPoint(35.0, -89.2, "Finish, TN, USA", "offline_city_index"), 0),
            ],
        ),
        patch("routing.views.fetch_driving_route", return_value=(mock_route, 1)) as mock_osrm,
    ):
        client = APIClient()
        res = client.post(
            "/api/v1/route-plan/",
            {"start": "Start, TX", "finish": "Finish, TN"},
            format="json",
        )

    assert res.status_code == 200
    assert mock_osrm.call_count == 1
    assert res.data["meta"]["total_external_calls"] == 1
    assert res.data["fuel_summary"]["stops_count"] >= 1
    assert res.data["fuel_summary"]["total_fuel_cost_usd"] > 0
    assert res.data["geometry"]["type"] == "LineString"


@pytest.mark.django_db
def test_route_plan_rejects_identical_locations():
    client = APIClient()
    res = client.post(
        "/api/v1/route-plan/",
        {"start": "Dallas, TX", "finish": "dallas, tx"},
        format="json",
    )
    assert res.status_code == 400
