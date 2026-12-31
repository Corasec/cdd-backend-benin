from django.urls import path

from dashboard.diagnostics import views

app_name = "diagnostics"
urlpatterns = [
    path("", views.DashboardDiagnosticsCDDView.as_view(), name="diagnostics"),
    path(
        "results",
        views.DiagnosticsResultsView.as_view(),
        name="results",
    ),
    path("export/", views.DiagnosticsExportView.as_view(), name="export"),
]
