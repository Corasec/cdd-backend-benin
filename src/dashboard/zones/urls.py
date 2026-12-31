from django.urls import path

from dashboard.zones import views

app_name = "zones"
urlpatterns = [
    path("", views.ZoneProgressView.as_view(), name="list"),
    path("<slug:level_id>/", views.ZoneProgressView.as_view(), name="detail"),
]
