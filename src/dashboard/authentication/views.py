from django.contrib import messages
from django.contrib.auth.views import PasswordChangeView
from django.shortcuts import render
from django.urls import reverse_lazy
from django.utils.translation import gettext, gettext_lazy
from rest_framework import status

from authentication.permissions import can_read
from dashboard.authentication.forms import OwnPasswordForm
from dashboard.history.record import record
from dashboard.mixins import PageMixin
from dashboard.models import Change


class OwnPasswordView(PageMixin, PasswordChangeView):
    """Every account changes its own password, the ones which only read included."""

    template_name = "process/form.html"
    form_class = OwnPasswordForm
    title = gettext_lazy("Mon mot de passe")
    active_level1 = "my_password"
    success_url = reverse_lazy("dashboard:facilitators:list")
    extra_context = {"back_url": success_url}

    def dispatch(self, request, *args, **kwargs):
        # the middleware does not check the pages of this section
        if request.user.is_authenticated and not can_read(request.user):
            return render(request, "common/no_access.html", status=403)
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        response = super().form_valid(form)
        user = self.request.user
        record(user, Change.UPDATE, user, new_password=True)
        messages.success(
            self.request,
            gettext(
                "Votre mot de passe est changé. "
                "Les autres appareils connectés à ce compte sont déconnectés."
            ),
        )
        return response


def handler400(request, exception):
    return render(
        request,
        template_name="common/400.html",
        status=status.HTTP_400_BAD_REQUEST,
        content_type="text/html",
    )


def handler403(request, exception):
    return render(
        request,
        template_name="common/403.html",
        status=status.HTTP_403_FORBIDDEN,
        content_type="text/html",
    )


def handler404(request, exception):
    return render(
        request,
        template_name="common/404.html",
        status=status.HTTP_404_NOT_FOUND,
        content_type="text/html",
    )


def handler500(request):
    return render(
        request,
        template_name="common/500.html",
        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content_type="text/html",
    )
