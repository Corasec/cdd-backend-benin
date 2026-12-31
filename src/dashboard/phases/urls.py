from django.urls import path

from dashboard.phases import views
from dashboard.process import move_view
from process_manager.models import Phase

app_name = "phases"
urlpatterns = [
    path("", views.PhaseListView.as_view(), name="list"),
    path("phases-list/", views.PhaseListTableView.as_view(), name="phases_list"),
    path("create/", views.CreatePhaseView.as_view(), name="create"),
    path("<int:pk>/update/", views.UpdatePhaseView.as_view(), name="update"),
    path("delete/<int:id>", views.DeletePhaseView.as_view(), name="delete"),
    path("MoveUp/<int:id>", move_view(Phase, -1), name="MoveUp"),
    path("MoveDown/<int:id>", move_view(Phase, 1), name="MoveDown"),
    path("Detail/<int:id>", views.phase_detail_view, name="phase_Detail"),
]
