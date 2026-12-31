from django.conf.urls import include
from django.urls import path

app_name = "dashboard"
urlpatterns = [
    path("", include("dashboard.authentication.urls")),
    path("facilitators/", include("dashboard.facilitators.urls")),
    path("administrative-levels/", include("dashboard.administrative_levels.urls")),
    path("diagnostics/", include("dashboard.diagnostics.urls")),
    path("zones/", include("dashboard.zones.urls")),
    path("checks/", include("dashboard.checks.urls")),
    path("projects/", include("dashboard.projects.urls")),
    path("phases/", include("dashboard.phases.urls")),
    path("activities/", include("dashboard.activities.urls")),
    path("tasks/", include("dashboard.tasks.urls")),
    path("accounts/", include("dashboard.accounts.urls")),
    path("history/", include("dashboard.history.urls")),
    path("maintenance/", include("dashboard.maintenance.urls")),
    path("builder/", include("dashboard.form_builder.urls")),
]
