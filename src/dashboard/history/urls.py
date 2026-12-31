from django.urls import path

from dashboard.history import views

app_name = "history"
urlpatterns = [
    path("", views.HistoryView.as_view(), name="list"),
    path("results/", views.HistoryResultsView.as_view(), name="results"),
]
