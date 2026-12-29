from django.urls import path

from .views import HealthView, RoutePlanView, map_view

urlpatterns = [
    path("api/v1/health/", HealthView.as_view(), name="api-health"),
    path("api/v1/route-plan/", RoutePlanView.as_view(), name="api-route-plan"),
    path("map/", map_view, name="route-map"),
]
