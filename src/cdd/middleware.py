from django.contrib import messages

from no_sql_client import pop_failures

COUCHDB_FAILURE_MESSAGE = (
    "Attention : la modification n'a pas été entièrement enregistrée pour "
    "l'application mobile. Réessayez, puis prévenez l'administrateur si le message revient."
)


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
