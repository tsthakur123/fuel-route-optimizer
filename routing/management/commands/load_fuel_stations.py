"""Idempotent management command to geocode and load truck stop CSV data."""

from __future__ import annotations

import csv
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from routing.models import FuelStation
from routing.services.geocoder import US_STATES, lookup_city_offline
from routing.views import clear_station_cache


class Command(BaseCommand):
    help = "Load and offline-geocode fuel-prices CSV into the FuelStation table."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--csv",
            type=str,
            default=str(settings.FUEL_CSV_PATH),
            help="Path to the fuel prices CSV file.",
        )
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Delete existing FuelStation records before importing.",
        )

    def handle(self, *args, **options) -> None:
        csv_path = Path(options["csv"])
        if not csv_path.exists():
            self.stderr.write(self.style.ERROR(f"CSV file not found: {csv_path}"))
            return

        # Keep the lowest retail price per unique OPIS Truckstop ID.
        best_rows: dict[int, dict] = {}
        invalid_rows = 0
        non_us_rows = 0
        total_rows = 0

        with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                total_rows += 1
                try:
                    opis_id = int(row["OPIS Truckstop ID"].strip())
                    price = float(row["Retail Price"].strip())
                    rack_raw = (row.get("Rack ID") or "").strip()
                    rack_id = int(rack_raw) if rack_raw.isdigit() else None
                except (KeyError, ValueError, AttributeError):
                    invalid_rows += 1
                    continue

                if price <= 0 or price > 20:
                    invalid_rows += 1
                    continue

                state = (row.get("State") or "").strip().upper()
                if state not in US_STATES:
                    non_us_rows += 1
                    continue

                city = (row.get("City") or "").strip()
                existing = best_rows.get(opis_id)
                if existing is None or price < existing["retail_price"]:
                    best_rows[opis_id] = {
                        "opis_id": opis_id,
                        "name": (row.get("Truckstop Name") or "").strip(),
                        "address": (row.get("Address") or "").strip(),
                        "city": city,
                        "state": state,
                        "rack_id": rack_id,
                        "retail_price": price,
                    }

        stations_to_create: list[FuelStation] = []
        unmatched = 0
        for rec in best_rows.values():
            coords = lookup_city_offline(rec["city"], rec["state"])
            if coords is None:
                unmatched += 1
                continue
            stations_to_create.append(
                FuelStation(
                    opis_id=rec["opis_id"],
                    name=rec["name"],
                    address=rec["address"],
                    city=rec["city"],
                    state=rec["state"],
                    rack_id=rec["rack_id"],
                    retail_price=rec["retail_price"],
                    latitude=coords[0],
                    longitude=coords[1],
                    geocode_source="offline_city_index",
                )
            )

        with transaction.atomic():
            if options["reset"]:
                FuelStation.objects.all().delete()
            FuelStation.objects.bulk_create(
                stations_to_create,
                batch_size=500,
                update_conflicts=True,
                unique_fields=["opis_id"],
                update_fields=[
                    "name",
                    "address",
                    "city",
                    "state",
                    "rack_id",
                    "retail_price",
                    "latitude",
                    "longitude",
                    "geocode_source",
                ],
            )

        clear_station_cache()
        self.stdout.write(
            self.style.SUCCESS(
                f"Processed {total_rows} rows -> {len(best_rows)} unique US stations -> "
                f"loaded {len(stations_to_create)} geocoded stations "
                f"(unmatched={unmatched}, non_us={non_us_rows}, invalid={invalid_rows})."
            )
        )
