"""Keeps MySQL up to date with CouchDB, as long as some phones use the app 1.0.0.

`copy_all` is started by cron, every few minutes. `refresh_agent` follows a change made
by the dashboard: the pages must show it at once.
"""

import logging
from typing import NamedTuple

from django.db import transaction

from authentication.models import Facilitator
from dashboard import statistics
from fieldwork.couchdb import AgentCopy, copy_forms, copy_levels
from fieldwork.models import AgentRecord, CopyState
from no_sql_client import NoSQLClient

logger = logging.getLogger(__name__)


class Result(NamedTuple):
    copied: int
    unchanged: int
    failures: int


def copy_agent(agent, sequence=None):
    """`sequence`: the state of the CouchDB database, asked before reading it."""
    name = agent.no_sql_db_name
    if sequence is None:
        sequence = NoSQLClient().get_sequences([name]).get(name, "")
    with transaction.atomic():
        AgentRecord.objects.get_or_create(agent=agent)
        # cron and a page never copy the same agent together
        AgentRecord.objects.select_for_update().get(agent=agent)
        copy = AgentCopy(agent)
        copy.write()
        AgentRecord.objects.filter(agent=agent).update(couch_sequence=sequence)
    statistics.forget_agent(name)
    # again after the end of the caller: another process may have read the old data
    transaction.on_commit(lambda: statistics.forget_agent(name))
    return copy


def refresh_agent(agent):
    """The change is already saved in CouchDB: on failure, cron will copy it."""
    try:
        copy_agent(agent)
    except Exception:
        logger.exception("Agent %s not copied to MySQL", agent.pk)


def refresh_forms():
    try:
        copy_forms(write=True)
    except Exception:
        logger.exception("Forms not copied to MySQL")


def copy_all():
    """Copy what has changed. Returns None if another copy is running."""
    started_at = CopyState.start()
    if started_at is None:
        return None
    try:
        copy_levels(write=True)
        copy_forms(write=True)
        result = _copy_agents()
    except Exception:
        CopyState.stop()
        raise
    CopyState.stop(copied_at=started_at, failures=result.failures)
    return result


def _copy_agents():
    agents = list(Facilitator.objects.order_by("pk"))
    sequences = NoSQLClient().get_sequences([a.no_sql_db_name for a in agents])
    known = dict(AgentRecord.objects.values_list("agent_id", "couch_sequence"))
    copied = unchanged = failures = 0
    for agent in agents:
        sequence = sequences.get(agent.no_sql_db_name)
        if sequence is None:
            # no database: announced by « Vérifier les données »
            continue
        if known.get(agent.pk) == sequence:
            unchanged += 1
            continue
        try:
            copy_agent(agent, sequence)
            copied += 1
        except Exception:
            logger.exception("Agent %s not copied to MySQL", agent.pk)
            failures += 1
        CopyState.keep()
    return Result(copied, unchanged, failures)
