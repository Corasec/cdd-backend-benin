from django.contrib.auth import views as auth_views
from django.urls import path

from dashboard.authentication.forms import EmailAuthenticationForm
from dashboard.authentication.views import OwnPasswordView

app_name = "authentication"
urlpatterns = [
    path(
        "",
        auth_views.LoginView.as_view(
            authentication_form=EmailAuthenticationForm,
            template_name="authentication/login.html",
            redirect_authenticated_user=True,
        ),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("my-password/", OwnPasswordView.as_view(), name="my_password"),
]
