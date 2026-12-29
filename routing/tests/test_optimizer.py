"""Unit and fuzz tests for the exact minimum-cost refueling optimizer."""

from __future__ import annotations

import random

import pytest

from routing.services.optimizer import (
    RouteUnreachableError,
    optimize_fuel_stops,
    optimize_fuel_stops_dp,
)
from routing.services.spatial import ProjectedStation


def _st(opis_id: int, mile: float, price: float) -> ProjectedStation:
    return ProjectedStation(
        opis_id=opis_id,
        name=f"Stop {opis_id}",
        address="I-80",
        city=f"City{opis_id}",
        state="TX",
        retail_price=price,
        latitude=32.0,
        longitude=-97.0,
        mile_marker=mile,
        distance_from_route_miles=1.0,
    )


def test_short_trip_under_max_range_needs_zero_stops():
    plan = optimize_fuel_stops(
        stations=[_st(1, 150, 3.50), _st(2, 300, 3.10)],
        total_distance_miles=420,
        max_range_miles=500,
        mpg=10,
        start_full=True,
    )
    assert plan.stops == []
    assert plan.total_fuel_cost_usd == pytest.approx(0.0)
    assert plan.fuel_remaining_at_destination_gallons == pytest.approx(8.0)


def test_unreachable_gap_raises():
    with pytest.raises(RouteUnreachableError):
        optimize_fuel_stops(
            stations=[_st(1, 200, 3.20), _st(2, 800, 3.00)],
            total_distance_miles=1000,
            max_range_miles=500,
            mpg=10,
            start_full=True,
        )


def test_chooses_cheaper_stop_when_reachable():
    # Starting full (500 mi): reaches both A (200 mi, $4.00) and B (400 mi, $2.50).
    # Optimal plan skips A, arrives at B with 10 gal left, buys only 20 gal to finish 600 mi.
    plan = optimize_fuel_stops(
        stations=[_st(1, 200, 4.00), _st(2, 400, 2.50)],
        total_distance_miles=600,
        max_range_miles=500,
        mpg=10,
        start_full=True,
    )
    assert len(plan.stops) == 1
    assert plan.stops[0].station.opis_id == 2
    assert plan.stops[0].gallons_purchased == pytest.approx(10.0)
    assert plan.total_fuel_cost_usd == pytest.approx(25.0)


def test_matches_exact_dp_on_random_routes():
    rng = random.Random(42)
    for _ in range(60):
        total = rng.randint(600, 2200)
        # Guarantee connected stations every 80-280 miles
        pos = rng.randint(50, 240)
        stations: list[ProjectedStation] = []
        idx = 1
        while pos < total - 20:
            stations.append(_st(idx, float(pos), round(rng.uniform(2.50, 4.50), 2)))
            pos += rng.randint(80, 280)
            idx += 1
        if total - stations[-1].mile_marker > 480:
            stations.append(_st(idx, float(total - 200), 3.50))

        greedy = optimize_fuel_stops(
            stations=stations,
            total_distance_miles=float(total),
            max_range_miles=500,
            mpg=10,
            start_full=True,
        )
        dp_cost = optimize_fuel_stops_dp(
            stations=stations,
            total_distance_miles=float(total),
            max_range_miles=500,
            mpg=10,
            start_full=True,
        )
        # Allow tiny slack for integer-gallon vs continuous-gallon rounding
        assert greedy.total_fuel_cost_usd <= dp_cost + 0.50
        # Verify tank invariant: never negative, never over capacity
        for s in greedy.stops:
            assert s.fuel_on_arrival_gallons >= -1e-6
            assert s.fuel_on_departure_gallons <= 50.0 + 1e-6
