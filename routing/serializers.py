from rest_framework import serializers


class RoutePlanRequestSerializer(serializers.Serializer):
    """Input payload for POST /api/v1/route-plan/."""

    start = serializers.CharField(
        max_length=200,
        trim_whitespace=True,
        help_text="Start location within the USA (e.g. 'Los Angeles, CA').",
    )
    finish = serializers.CharField(
        max_length=200,
        trim_whitespace=True,
        help_text="Finish location within the USA (e.g. 'New York, NY').",
    )
    corridor_miles = serializers.FloatField(
        required=False,
        default=15.0,
        min_value=1.0,
        max_value=75.0,
        help_text="Max distance (miles) off-route to search for fuel stations.",
    )
    start_full = serializers.BooleanField(
        required=False,
        default=True,
        help_text="Whether the truck begins the trip with a full 50-gallon tank (500 mi range).",
    )
    include_geometry = serializers.BooleanField(
        required=False,
        default=True,
        help_text="Whether to include the GeoJSON route LineString in the response.",
    )

    def validate(self, attrs: dict) -> dict:
        if attrs["start"].lower() == attrs["finish"].lower():
            raise serializers.ValidationError("Start and finish locations must differ.")
        return attrs
