from django.conf import settings

from authentication.permissions import can_write


def settings_vars(request):
    # the handlers of the errors may be called before the user is known
    user = getattr(request, "user", None)
    return {
        "OTHER_LANGUAGES": settings.OTHER_LANGUAGES,
        "can_write": bool(user and can_write(user)),
    }
