from django.urls import path

from dashboard.activities import views
from dashboard.process import move_view
from process_manager.models import Activity

app_name = "activities"
urlpatterns = [
    path("", views.ActivityListView.as_view(), name="list"),
    path(
        "activities-list/",
        views.ActivityListTableView.as_view(),
        name="activities_list",
    ),
    path("create/<int:id>", views.CreateActivityView.as_view(), name="create_activity"),
    path("<int:pk>/update/", views.UpdateActivityView.as_view(), name="update"),
    path("delete/<int:id>", views.DeleteActivityView.as_view(), name="delete"),
    path("MoveUp/<int:id>", move_view(Activity, -1), name="MoveUp"),
    path("MoveDown/<int:id>", move_view(Activity, 1), name="MoveDown"),
    path("Detail/<int:id>", views.activity_detail_view, name="activity_Detail"),
]
