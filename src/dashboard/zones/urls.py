from django.urls import path

from dashboard.zones import views

app_name = "zones"
urlpatterns = [
    path("", views.ZoneProgressView.as_view(), name="list"),
    path("results/", views.ZoneResultsView.as_view(), name="results"),
    path("<slug:level_id>/", views.ZoneRedirectView.as_view(), name="detail"),
]
