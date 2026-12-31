from django.urls import path

from fieldwork import export

app_name = "export"
urlpatterns = [
    path("localities/", export.LocalitiesView.as_view(), name="localities"),
    path("process/", export.ProcessView.as_view(), name="process"),
    path("work/", export.WorkView.as_view(), name="work"),
]
