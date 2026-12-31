from django.contrib import messages
from django.shortcuts import render
from django.utils.translation import gettext_lazy
from django.views.defaults import page_not_found

from authentication.permissions import can_read, can_write
from no_sql_client import pop_failures

COUCHDB_FAILURE_MESSAGE = gettext_lazy(
    "Attention : la modification n'a pas été entièrement enregistrée pour "
    "l'application mobile. Réessayez, puis prévenez l'administrateur si le message revient."
)


class PrivateResponsesMiddleware:
    """No proxy between us and the browser may keep a page: it would be out of date.

    A view can still choose something else for its own response.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault("Cache-Control", "no-store, private")
        return response


class CouchDBFailureMiddleware:
    """Tell the user when a write to CouchDB failed during the request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        pop_failures()  # nothing must remain from a previous request
        response = self.get_response(request)
        if pop_failures() and request.user.is_authenticated:
            messages.error(request, COUCHDB_FAILURE_MESSAGE, extra_tags="danger")
        return response


class DashboardAccessMiddleware:
    """Rights checked for every page of the dashboard, the future ones included.

    The writing views also check them: this is the second lock. Anonymous users are
    sent to the login page by the views.
    """

    SAFE_METHODS = ("GET", "HEAD", "OPTIONS")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        namespaces = request.resolver_match.namespaces
        if namespaces[:1] != ["dashboard"] or "authentication" in namespaces:
            return None
        user = request.user
        if not user.is_authenticated:
            return None
        if not can_read(user):
            return render(request, "common/no_access.html", status=403)
        if request.method not in self.SAFE_METHODS and not can_write(user):
            return page_not_found(request, "")
        return None
