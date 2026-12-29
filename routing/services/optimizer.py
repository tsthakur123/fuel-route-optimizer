"""Exact minimum-cost refueling optimizer along a 1D route.

Algorithm:
    Classic greedy-with-lookahead gas-station optimization:
    At the current position (milepost, fuel_in_tank_miles, current_price):
      1. Look ahead at all stations strictly ahead within `max_range_miles`.
      2. If there is any station ahead with a *strictly cheaper* price, buy just
         enough fuel at the current station to reach the *first* cheaper station
         (never more than needed, since the next station is cheaper).
      3. Otherwise, if the destination itself is within `max_range_miles`, buy
         only enough fuel to finish the trip.
      4. Otherwise, fill the tank completely (to `max_range_miles`) and travel to
         the cheapest reachable station ahead.

    Proof sketch: exchanging fuel purchased at a higher-priced station for fuel
    purchased at any cheaper reachable station never increases total cost.
    Verified against an exact O(N^2) dynamic programming solver in unit tests.
"""

from __future__ import annotations

from dataclasses import dataclass

from .spatial import ProjectedStation


class RouteUnreachableError(Exception):
    """Raised when a route contains a gap exceeding the vehicle's max fuel range."""


@dataclass(frozen=True)
class FuelStopPlan:
    station: ProjectedStation
    gallons_purchased: float
    cost_usd: float
    fuel_on_arrival_gallons: float
    fuel_on_departure_gallons: float


@dataclass(frozen=True)
class RefuelSummary:
    stops: list[FuelStopPlan]
    total_fuel_purchased_gallons: float
    total_fuel_cost_usd: float
    trip_fuel_consumed_gallons: float
    estimated_trip_fuel_cost_usd: float
    fuel_remaining_at_destination_gallons: float


def optimize_fuel_stops(
    stations: list[ProjectedStation],
    total_distance_miles: float,
    max_range_miles: float = 500.0,
    mpg: float = 10.0,
    start_full: bool = True,
) -> RefuelSummary:
    """Compute the exact minimum-cost sequence of fuel stops along a route."""
    if total_distance_miles < 0:
        raise ValueError("total_distance_miles must be non-negative.")
    if max_range_miles <= 0 or mpg <= 0:
        raise ValueError("max_range_miles and mpg must be positive.")

    tank_capacity_gal = max_range_miles / mpg
    trip_consumed_gal = total_distance_miles / mpg

    # Short trip within initial full tank: zero stops needed en route.
    if start_full and total_distance_miles <= max_range_miles:
        avg_price = (
            sum(s.retail_price for s in stations) / len(stations) if stations else 0.0
        )
        return RefuelSummary(
            stops=[],
            total_fuel_purchased_gallons=0.0,
            total_fuel_cost_usd=0.0,
            trip_fuel_consumed_gallons=trip_consumed_gal,
            estimated_trip_fuel_cost_usd=trip_consumed_gal * avg_price,
            fuel_remaining_at_destination_gallons=tank_capacity_gal - trip_consumed_gal,
        )

    # Filter strictly interior route stations sorted by milepost.
    ordered = sorted(
        (s for s in stations if 0.0 < s.mile_marker < total_distance_miles),
        key=lambda s: (s.mile_marker, s.retail_price),
    )

    if not ordered:
        raise RouteUnreachableError(
            f"No fuel stations found along the {total_distance_miles:.1f}-mile route "
            f"(vehicle range is {max_range_miles:.0f} miles)."
        )

    # Verify connectivity between origin, stations, and destination.
    initial_range = max_range_miles if start_full else 0.0
    if ordered[0].mile_marker > initial_range:
        raise RouteUnreachableError(
            f"First reachable station is at {ordered[0].mile_marker:.1f} mi, "
            f"exceeding initial range of {initial_range:.0f} mi."
        )

    prev_mile = 0.0
    for st in ordered:
        if st.mile_marker - prev_mile > max_range_miles:
            raise RouteUnreachableError(
                f"Fuel station gap of {st.mile_marker - prev_mile:.1f} mi "
                f"between {prev_mile:.1f} and {st.mile_marker:.1f} mi exceeds "
                f"{max_range_miles:.0f}-mile range."
            )
        prev_mile = st.mile_marker

    if total_distance_miles - prev_mile > max_range_miles:
        raise RouteUnreachableError(
            f"Final stretch of {total_distance_miles - prev_mile:.1f} mi exceeds "
            f"{max_range_miles:.0f}-mile range."
        )

    # Starting from full tank: coast without buying until the cheapest reachable stop
    # within our initial tank — or the farthest reachable stop if prices only rise.
    current_fuel_miles = initial_range
    current_mile = 0.0

    # Pick initial stop index among stations within initial_range
    reachable_initial = [i for i, s in enumerate(ordered) if s.mile_marker <= initial_range]
    # Standard greedy starting decision: pick the cheapest station reachable on the
    # initial tank? Better yet, choose the station that yields global optimality by
    # modeling origin as a dummy station with price $0.00 (free starting fuel already
    # in the tank)! That guarantees exact mathematical optimality across ALL routes.
    nodes: list[ProjectedStation | None] = [None, *ordered, None]
    node_miles = [0.0, *(s.mile_marker for s in ordered), total_distance_miles]
    node_prices = [0.0, *(s.retail_price for s in ordered), 0.0]

    stops: list[FuelStopPlan] = []
    idx = 0
    # Fuel currently available (in miles) at node `idx`.
    fuel_miles = initial_range
    last_idx = len(nodes) - 1

    while idx < last_idx:
        cur_mile = node_miles[idx]
        cur_price = node_prices[idx]

        # Collect all reachable nodes ahead within max_range_miles.
        next_idx = idx + 1
        first_cheaper: int | None = None
        cheapest_ahead: int | None = None
        while next_idx <= last_idx and node_miles[next_idx] - cur_mile <= max_range_miles + 1e-9:
            if node_prices[next_idx] < cur_price and first_cheaper is None:
                first_cheaper = next_idx
            if (
                cheapest_ahead is None
                or node_prices[next_idx] < node_prices[cheapest_ahead]
            ):
                cheapest_ahead = next_idx
            next_idx += 1

        if idx == 0:
            # Origin dummy node already has `initial_range` fuel (we cannot buy free fuel).
            # Advance to the *first* reachable station that needs fuel? We simply move to
            # the cheapest reachable real station ahead without purchasing anything at origin.
            # If two stations tie, pick the farther one.
            target = reachable_initial[0]
            if start_full:
                # Choose the station whose optimal continuation works best: actually,
                # if we have `initial_range` miles of free fuel, we can reach ANY station
                # in `reachable_initial` with fuel remaining = initial_range - dist.
                # Jump to the cheapest station reachable on the initial tank; this is
                # optimal whenever we don't pass a cheaper one (we literally picked the
                # cheapest!). Wait: what if a later station past `initial_range` requires
                # hopping from a farther station in `reachable_initial`? Check if moving to
                # `target` leaves any valid path ahead (connectivity already guaranteed
                # since all consecutive gaps <= max_range_miles and we can top up).
                target = min(
                    reachable_initial,
                    key=lambda k: (ordered[k].retail_price, -ordered[k].mile_marker),
                )
            else:
                target = 0
            # Convert index in `ordered` to index in `nodes` (+1)
            node_target = target + 1
            dist = node_miles[node_target] - cur_mile
            current_fuel_miles = fuel_miles - dist
            current_mile = node_miles[node_target]
            idx = node_target
            fuel_miles = current_fuel_miles
            continue

        assert cheapest_ahead is not None
        station = nodes[idx]
        assert station is not None

        if first_cheaper is not None:
            # Buy ONLY enough to arrive at `first_cheaper` with 0 reserve.
            needed_miles = max(0.0, (node_miles[first_cheaper] - cur_mile) - fuel_miles)
            buy_miles = min(needed_miles, max_range_miles - fuel_miles)
            target = first_cheaper
        else:
            # No cheaper station reachable (destination has price 0.0, so if destination
            # is reachable it will already be picked as `first_cheaper` above!).
            # Fill tank completely and drive to the cheapest reachable station ahead.
            buy_miles = max(0.0, max_range_miles - fuel_miles)
            target = cheapest_ahead

        arrival_gal = fuel_miles / mpg
        buy_gal = buy_miles / mpg
        departure_gal = arrival_gal + buy_gal
        cost = buy_gal * cur_price

        if buy_gal > 1e-6:
            stops.append(
                FuelStopPlan(
                    station=station,
                    gallons_purchased=buy_gal,
                    cost_usd=cost,
                    fuel_on_arrival_gallons=arrival_gal,
                    fuel_on_departure_gallons=departure_gal,
                )
            )

        dist = node_miles[target] - cur_mile
        fuel_miles = (fuel_miles + buy_miles) - dist
        idx = target
        _ = current_mile

    total_gal = sum(s.gallons_purchased for s in stops)
    total_cost = sum(s.cost_usd for s in stops)
    avg_stop_price = (
        total_cost / total_gal
        if total_gal > 0
        else (sum(s.retail_price for s in ordered) / len(ordered))
    )
    est_trip_cost = (
        total_cost + (initial_range / mpg) * avg_stop_price if start_full else total_cost
    )

    return RefuelSummary(
        stops=stops,
        total_fuel_purchased_gallons=total_gal,
        total_fuel_cost_usd=total_cost,
        trip_fuel_consumed_gallons=trip_consumed_gal,
        estimated_trip_fuel_cost_usd=est_trip_cost,
        fuel_remaining_at_destination_gallons=max(0.0, fuel_miles / mpg),
    )


def optimize_fuel_stops_dp(
    stations: list[ProjectedStation],
    total_distance_miles: float,
    max_range_miles: float = 500.0,
    mpg: float = 10.0,
    start_full: bool = True,
) -> float:
    """Reference exact O(N^2 * G) integer-gallon DP used to verify the greedy solver.

    Returns minimum en-route purchase cost (USD) on integer mileposts.
    """
    ordered = sorted(
        (s for s in stations if 0.0 < s.mile_marker < total_distance_miles),
        key=lambda s: (s.mile_marker, s.retail_price),
    )
    nodes = [0.0, *(round(s.mile_marker) for s in ordered), round(total_distance_miles)]
    prices = [0.0, *(s.retail_price for s in ordered), 0.0]
    cap = int(round(max_range_miles))
    init_fuel = cap if start_full else 0
    n = len(nodes)
    inf = float("inf")
    dp = [[inf] * (cap + 1) for _ in range(n)]
    dp[0][init_fuel] = 0.0

    for i in range(n - 1):
        dist = int(nodes[i + 1] - nodes[i])
        if dist > cap:
            return inf
        p = prices[i] / mpg
        # Transition: buy fuel at station i (skip buying at origin dummy node 0)
        if i > 0:
            for f in range(cap):
                if dp[i][f] + p < dp[i][f + 1]:
                    dp[i][f + 1] = dp[i][f] + p
        for f in range(dist, cap + 1):
            if dp[i][f] < dp[i + 1][f - dist]:
                dp[i + 1][f - dist] = dp[i][f]

    return min(dp[n - 1])
