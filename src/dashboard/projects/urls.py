from django.urls import path

from dashboard.projects import views

app_name = "projects"
urlpatterns = [
    path("", views.ProjectListView.as_view(), name="list"),
    path("projects-list/", views.ProjectListTableView.as_view(), name="projects_list"),
    path("create/", views.CreateProjectView.as_view(), name="create"),
    path("<int:pk>/update/", views.UpdateProjectView.as_view(), name="update"),
    path("delete/<int:id>", views.DeleteProjectView.as_view(), name="delete"),
]
