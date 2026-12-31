"""Records who changed what in the dashboard.

The pages call `record` with the values before and after a change: only the differences
are saved. A password is never given, only the fact that it changed.
"""

import logging

from django.contrib.auth.models import User
from django.db import DatabaseError, transaction

from authentication.models import Facilitator
from authentication.permissions import ADMIN, STAFF
from dashboard.agents import get_agent_doc
from dashboard.models import Change
from process_manager.models import Activity, Phase, Project, Task

logger = logging.getLogger(__name__)

KIND_OF_MODEL = {
    Facilitator: "agent",
    User: "account",
    Project: "project",
    Phase: "phase",
    Activity: "activity",
    Task: "task",
}
LEVELS = "levels"
PASSWORD = "password"


def differences(before, after):
    """[field, before, after] of the values which are not the same."""
    result = []
    for field in dict.fromkeys([*before, *after]):
        old, new = before.get(field), after.get(field)
        if field == LEVELS:
            # {id: name}: what was added and removed says more than two long lists
            old, new = old or {}, new or {}
            added = [name for id, name in new.items() if id not in old]
            removed = [name for id, name in old.items() if id not in new]
            if added:
                result.append(["levels_added", None, ", ".join(added)])
            if removed:
                result.append(["levels_removed", ", ".join(removed), None])
        elif (old or None) != (new or None):
            result.append([field, old, new])
    return result


def record(user, action, obj, before=None, after=None, new_password=False):
    """Save one line. Nothing is saved when nothing changed."""
    values = differences(before or {}, after or {})
    if new_password:
        values.append([PASSWORD, None, True])
    if not values and action in (Change.UPDATE, Change.MOVE):
        return
    # not type(obj): `request.user` is wrapped in another class
    save(user, action, KIND_OF_MODEL[obj._meta.model], obj.pk, get_name(obj), values)


def record_agent(user, action, agent, before=None, new_password=False):
    """The values are read again: the line tells what is really in CouchDB."""
    try:
        after = agent_values(agent)
    except Exception:
        logger.exception("History: agent %s not read", agent.pk)
        save(user, action, "agent", agent.pk, get_name(agent), [])
        return
    record(user, action, agent, before, after, new_password)


def record_run(run):
    """The execution of a maintenance command: the details are in its own page."""
    values = [["summary", None, run.summary]] if run.summary else []
    save(run.user, Change.RUN, "maintenance", run.pk, run.command, values)


def save(user, action, kind, object_id, object_name, values):
    try:
        with transaction.atomic():
            Change.objects.create(
                user=user,
                user_name=user.get_full_name() or user.username,
                action=action,
                kind=kind,
                object_id=str(object_id),
                object_name=object_name[:255],
                values=values,
            )
    except DatabaseError:
        # the change itself is already done: the page must not say the contrary
        logger.exception("History: %s of %s %s not recorded", action, kind, object_id)


def get_name(obj):
    return obj.username if isinstance(obj, (Facilitator, User)) else obj.name


def agent_values(agent, doc=None):
    """The values of an agent, read again in CouchDB when `doc` is not given."""
    doc = doc or get_agent_doc(agent)
    return {
        **{field: doc.get(field) for field in ("name", "sex", "phone", "email")},
        "role": agent.role,
        "active": agent.active,
        LEVELS: {
            str(level["id"]): level["name"]
            for level in doc.get("administrative_levels") or []
        },
    }


def account_values(user):
    groups = set(user.groups.values_list("name", flat=True))
    return {
        **{field: getattr(user, field) for field in ("first_name", "last_name")},
        "email": user.email,
        "active": user.is_active,
        "access": next((name for name in (ADMIN, STAFF) if name in groups), None),
    }


def element_values(obj):
    """The fields of a project, phase, activity or task that the pages can change."""
    fields = ("name", "description", "manager_role")
    return {field: getattr(obj, field) for field in fields if hasattr(obj, field)}
