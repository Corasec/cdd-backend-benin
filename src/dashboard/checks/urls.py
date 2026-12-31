from django.urls import path

from dashboard.checks import views

app_name = "checks"
urlpatterns = [
    path("", views.ChecksView.as_view(), name="list"),
    path("results/", views.ChecksResultsView.as_view(), name="results"),
    path("export/", views.ChecksExportView.as_view(), name="export"),
]
