from django.urls import path

from dashboard.tasks import views
from dashboard.process import move_view
from process_manager.models import Task

app_name = "tasks"
urlpatterns = [
    path("", views.TaskListView.as_view(), name="list"),
    path("tasks-list/", views.TaskListTableView.as_view(), name="tasks_list"),
    path("create/<int:id>", views.CreateTaskView.as_view(), name="create_task"),
    path("<int:pk>/update/", views.UpdateTaskView.as_view(), name="update"),
    path("delete/<int:id>", views.DeleteTaskView.as_view(), name="delete"),
    path("MoveUp/<int:id>", move_view(Task, -1), name="MoveUp"),
    path("MoveDown/<int:id>", move_view(Task, 1), name="MoveDown"),
    path("Detail/<int:id>", views.task_detail_view, name="task_detail"),
]
