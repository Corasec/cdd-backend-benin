"""Rights on the dashboard.

- superuser, or group `Admin`: reads and writes;
- group `Staff`: reads everything, writes nothing;
- any other account: no page of the dashboard (see cdd.middleware).
"""

from functools import wraps

from django.contrib.auth.mixins import UserPassesTestMixin
from django.contrib.auth.views import redirect_to_login
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.views.defaults import page_not_found

ADMIN = "Admin"
STAFF = "Staff"


def _groups(user):
    # read once by request: `user` is created again for each of them
    if not hasattr(user, "_dashboard_groups"):
        user._dashboard_groups = set(user.groups.values_list("name", flat=True))
    return user._dashboard_groups


def can_write(user):
    return user.is_authenticated and (user.is_superuser or ADMIN in _groups(user))


def can_read(user):
    return can_write(user) or (user.is_authenticated and STAFF in _groups(user))


def role_name(user):
    if user.is_superuser:
        return gettext("Administrateur principal")
    if can_write(user):
        return gettext("Administrateur")
    if can_read(user):
        return gettext("Consultation")
    return gettext("Aucun accès")


class AdminPermissionRequiredMixin(UserPassesTestMixin):
    def test_func(self):
        return can_write(self.request.user)

    def handle_no_permission(self):
        if self.request.user.is_authenticated:
            return page_not_found(self.request, str(_("Page not found")))
        return super().handle_no_permission()


def admin_required(view_func):
    """Function-view equivalent of AdminPermissionRequiredMixin.

    Anonymous users go to the login page, other non-admin users get a 404.
    """

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not can_write(request.user):
            return page_not_found(request, str(_("Page not found")))
        return view_func(request, *args, **kwargs)

    return wrapper
