"""Limit of the failed logins, by account.

Not by IP address: several agents often share the same connection. An account is refused,
even with the right password, once it has too many failures in the period.
"""

import time

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.core.cache import caches
from django.core.exceptions import PermissionDenied
from django.utils.translation import gettext_noop

# also sent to the mobile app: translated by the pages of the dashboard only
BLOCKED_MESSAGE = gettext_noop(
    "Trop de tentatives de connexion. Réessayez dans 15 minutes."
)


def _cache():
    return caches["login_limit"]


def _key(kind, account_id):
    return f"{kind}-{account_id}"


def _failures(key):
    """Number of failures and end of the period."""
    count, end = _cache().get(key, (0, 0))
    now = time.time()
    return (count, end) if end > now else (0, now + settings.LOGIN_LIMIT_PERIOD)


def is_blocked(kind, account_id):
    return _failures(_key(kind, account_id))[0] >= settings.LOGIN_LIMIT_FAILURES


def add_failure(kind, account_id):
    key = _key(kind, account_id)
    count, end = _failures(key)
    # the end of the period does not move: a blocked account is always released
    _cache().set(key, (count + 1, end), timeout=max(1, end - time.time()))


def reset(kind, account_id):
    _cache().delete(_key(kind, account_id))


# Dashboard and Django admin


def _user_id(username):
    # the database decides which spellings are the same account
    users = get_user_model().objects.filter(username=username)
    return users.values_list("pk", flat=True).first() if username else None


class LoginLimitBackend:
    """First of AUTHENTICATION_BACKENDS: stops the login of a blocked account."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        user_id = _user_id(username)
        if user_id and is_blocked("user", user_id):
            raise PermissionDenied


def _on_login_failed(sender, credentials, **kwargs):
    user_id = _user_id(credentials.get("username"))
    if user_id:
        add_failure("user", user_id)


def _on_logged_in(sender, user, **kwargs):
    reset("user", user.pk)


def connect_signals():
    user_login_failed.connect(_on_login_failed, dispatch_uid="login_limit_failed")
    user_logged_in.connect(_on_logged_in, dispatch_uid="login_limit_logged_in")
