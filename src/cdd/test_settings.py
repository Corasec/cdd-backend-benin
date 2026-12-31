"""Settings of the automated tests: `python manage.py test --settings=cdd.test_settings`.

Every external service gets a dummy value, set before cdd/.env is read (which does not
override existing variables): the tests can never reach a real database or storage.
"""

import os
import sys

os.environ.update(
    SECRET_KEY="tests",
    DEBUG="False",
    # TEST_DATABASE_URL: run the tests on a temporary MySQL server
    DATABASE_URL=os.environ.get("TEST_DATABASE_URL", "sqlite://:memory:"),
    NO_SQL_URL="http://couchdb.invalid",
    NO_SQL_USER="tests",
    NO_SQL_PASS="tests",
    S3_BUCKET="tests",
    S3_ACCESS="tests",
    S3_SECRET="tests",
    S3_ENDPOINT_URL="http://storage.invalid",
    KOBO_TOKEN="tests",
    MAPBOX_ACCESS_TOKEN="tests",
    DIAGNOSTIC_MAP_LATITUDE="0",
    DIAGNOSTIC_MAP_LONGITUDE="0",
    DIAGNOSTIC_MAP_ZOOM="1",
    DIAGNOSTIC_MAP_WS_BOUND="[0, 0]",
    DIAGNOSTIC_MAP_EN_BOUND="[1, 1]",
    DIAGNOSTIC_MAP_ISO_CODE="BJ",
)
# same configuration on every machine: ignore the developer's local_settings.py
sys.modules["cdd.local_settings"] = None

from cdd.settings import *  # noqa: E402, F401, F403

STORAGES["default"] = {"BACKEND": "tests.fakes.MemoryStorage"}  # noqa: F405
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
CACHES["login_limit"] = {  # noqa: F405
    "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    "LOCATION": "login-limit",
}
CACHES["statistics"] = {  # noqa: F405
    "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    "LOCATION": "statistics",
}

LOGGING["loggers"]["django"]["level"] = "CRITICAL"  # noqa: F405
