"""Tests for spatial polyline projection and corridor filtering."""

from __future__ import annotations

from types import SimpleNamespace

from routing.services.spatial import (
    downsample_polyline,
    find_corridor_stations,
    haversine_miles,
)


def test_haversine_known_distance():
    # LA to NYC is roughly 2,445 miles great-circle
    d = haversine_miles(34.0522, -118.2437, 40.7128, -74.0060)
    assert 2400 < d < 2500


def test_corridor_filter_picks_nearby_lowest_price_per_city():
    # Straight line east-west along lat 35.0 from lon -100.0 to -95.0
    coords = [[-100.0 + i * 0.1, 35.0] for i in range(51)]
    sampled = downsample_polyline(coords, min_spacing_miles=2.0)

    stations = [
        SimpleNamespace(
            opis_id=1, name="Expensive CityA", address="A", city="CityA", state="OK",
            retail_price=3.99, latitude=35.02, longitude=-98.0,
        ),
        SimpleNamespace(
            opis_id=2, name="Cheap CityA", address="A2", city="CityA", state="OK",
            retail_price=3.09, latitude=35.01, longitude=-98.0,
        ),
        SimpleNamespace(
            opis_id=3, name="Far Off Route", address="F", city="FarCity", state="OK",
            retail_price=2.00, latitude=36.50, longitude=-98.0,
        ),
    ]
    found = find_corridor_stations(stations, sampled, corridor_miles=15.0)
    assert len(found) == 1
    assert found[0].opis_id == 2
    assert found[0].retail_price == 3.09
    assert found[0].mile_marker > 0
