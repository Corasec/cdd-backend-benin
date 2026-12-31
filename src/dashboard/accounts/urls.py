from django.urls import path

from dashboard.accounts import views

app_name = "accounts"
urlpatterns = [
    path("", views.AccountListView.as_view(), name="list"),
    path("bulk/", views.BulkAccountsView.as_view(), name="bulk"),
    path("create/", views.CreateAccountView.as_view(), name="create"),
    path("<int:pk>/update/", views.UpdateAccountView.as_view(), name="update"),
]
