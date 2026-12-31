"""Records the days when the agents use the mobile app."""

import logging
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.db import DatabaseError, transaction
from django.utils import timezone

from authentication.models import AgentActivity

logger = logging.getLogger(__name__)

# the dates written by the app are in the time of the phone
LOCAL_TIME = ZoneInfo("Africa/Porto-Novo")


def local_today():
    return timezone.now().astimezone(LOCAL_TIME).date()


def record(agent, kind, days=None, app_version=""):
    """Record one line by day. Never raises: the app must work without it.

    `days` may hold past days, when the app was opened offline. The version 1.0.0
    sends no `app_version`.
    """
    today = local_today()
    # the clock of a phone may be a little ahead, or completely wrong
    days = {day for day in days or [today] if day <= today + timedelta(days=1)}
    try:
        with transaction.atomic():
            for day in days:
                AgentActivity.objects.update_or_create(
                    facilitator=agent,
                    day=day,
                    kind=kind,
                    defaults={"app_version": app_version[:32]},
                )
    except DatabaseError:
        logger.exception("Activity of the agent %s not recorded", agent.pk)
