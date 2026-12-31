from functools import wraps

from django.contrib.auth.mixins import UserPassesTestMixin
from django.contrib.auth.views import redirect_to_login
from django.views.defaults import page_not_found
from django.utils.translation import gettext_lazy as _

"""
All Groups permissions
    - SuperAdmin        : 
    - CDD Specialist    : CDDSpecialist
    - Admin             : Admin
    - Evaluator         : Evaluator
    - Accountant        : Accountant
"""


class AdminPermissionRequiredMixin(UserPassesTestMixin):
    permission_required = None

    def test_func(self):
        return (
            True
            if (
                self.request.user.is_authenticated
                and (
                    self.request.user.groups.filter(name="Admin").exists()
                    or bool(self.request.user.is_superuser)
                )
            )
            else False
        )

    def handle_no_permission(self):
        if self.request.user.is_authenticated:
            return page_not_found(self.request, _("Page not found").__str__())
        return super().handle_no_permission()

    def dispatch(self, request, *args, **kwargs):
        return super(AdminPermissionRequiredMixin, self).dispatch(
            request, *args, **kwargs
        )


def admin_required(view_func):
    """Function-view equivalent of AdminPermissionRequiredMixin.

    Anonymous users go to the login page, other non-admin users get a 404.
    """

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not (user.is_superuser or user.groups.filter(name="Admin").exists()):
            return page_not_found(request, str(_("Page not found")))
        return view_func(request, *args, **kwargs)

    return wrapper
