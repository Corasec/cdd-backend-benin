from django.urls import path

from dashboard.maintenance import views

app_name = "maintenance"
urlpatterns = [
    path("", views.CommandListView.as_view(), name="list"),
    path("run/<int:pk>/", views.RunView.as_view(), name="run"),
    path("run/<int:pk>/step/", views.StepView.as_view(), name="step"),
    path("run/<int:pk>/execute/", views.ExecuteView.as_view(), name="execute"),
    path("<slug:key>/", views.StartTrialView.as_view(), name="start"),
]
