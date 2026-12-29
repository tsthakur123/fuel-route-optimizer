from django.db import models


class FuelStation(models.Model):
    """Geocoded US truck stop with retail diesel price."""

    opis_id = models.IntegerField(unique=True, db_index=True)
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=120, db_index=True)
    state = models.CharField(max_length=10, db_index=True)
    rack_id = models.IntegerField(null=True, blank=True)
    retail_price = models.FloatField(db_index=True)
    latitude = models.FloatField(db_index=True)
    longitude = models.FloatField(db_index=True)
    geocode_source = models.CharField(max_length=40, default="city_lookup")

    class Meta:
        indexes = [
            models.Index(fields=["latitude", "longitude"], name="idx_station_lat_lon"),
            models.Index(fields=["state", "city"], name="idx_station_state_city"),
        ]
        ordering = ["retail_price", "opis_id"]

    def __str__(self) -> str:
        return f"{self.name} ({self.city}, {self.state}) - ${self.retail_price:.3f}/gal"
