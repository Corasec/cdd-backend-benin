from django.urls import path

from dashboard.facilitators import views

app_name = "facilitators"
urlpatterns = [
    path("", views.FacilitatorListView.as_view(), name="list"),
    path(
        "facilitators-list/",
        views.FacilitatorListTableView.as_view(),
        name="facilitators_list",
    ),
    path("export/", views.FacilitatorExportView.as_view(), name="export"),
    path("import/", views.ImportAgentsView.as_view(), name="import"),
    path("import/model/", views.import_template, name="import_template"),
    path("import/agent/", views.import_agent, name="import_agent"),
    path("create/", views.CreateFacilitatorFormView.as_view(), name="create"),
    path("<int:pk>/update/", views.UpdateFacilitatorView.as_view(), name="update"),
    path("<slug:id>/", views.FacilitatorDetailView.as_view(), name="detail"),
    path(
        "task-list/<slug:id>/",
        views.FacilitatorTaskListView.as_view(),
        name="task_list",
    ),
    path(
        "serve-minio-file/<path:file_path>/",
        views.serve_minio_file,
        name="serve_minio_file",
    ),
]
