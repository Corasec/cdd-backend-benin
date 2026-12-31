from django.urls import path

from dashboard.checks import views

app_name = "checks"
urlpatterns = [
    path("", views.ChecksView.as_view(), name="list"),
    path("results/", views.ChecksResultsView.as_view(), name="results"),
    path("export/", views.ChecksExportView.as_view(), name="export"),
    path(
        "versions/recent/", views.RecentVersionsView.as_view(), name="versions_recent"
    ),
    path("versions/<int:pk>/", views.VersionsView.as_view(), name="versions"),
    path(
        "versions/<int:pk>/cancel/",
        views.VersionsCancelView.as_view(),
        name="versions_cancel",
    ),
]
