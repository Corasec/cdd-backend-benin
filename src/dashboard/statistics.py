"""Progress of the agents, computed from their tasks in MySQL (see fieldwork.models).

The result is kept a few minutes in a cache shared by all the server processes.
"""

from datetime import datetime
from typing import NamedTuple, Optional
from zoneinfo import ZoneInfo

from django.core.cache import caches
from django.db.models import Count, Q
from django.utils.translation import gettext

from authentication.models import Facilitator
from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE, AGENT_ROLE
from fieldwork import models as work
from fieldwork.models import AgentFile, AgentLevel, AgentRecord

# the phones write their own time, without its zone
PHONE_ZONE = ZoneInfo("Africa/Porto-Novo")


class AgentTask(NamedTuple):
    sql_id: int  # Task.id
    level_id: str
    completed: bool
    completed_date: Optional[datetime]
    last_updated: Optional[datetime]
    not_sent: int = 0  # files still on the phone


class AgentData(NamedTuple):
    level_ids: frozenset  # localities given to the agent, and their parents
    tasks: tuple  # only the tasks of these localities
    available: bool = True  # False: never copied from CouchDB

    @property
    def progress(self):
        return Progress.of(self.tasks)

    @property
    def not_sent(self):
        return sum(task.not_sent for task in self.tasks)


UNAVAILABLE = AgentData(frozenset(), (), available=False)


class Progress(NamedTuple):
    completed: int
    total: int

    @classmethod
    def of(cls, tasks):
        return cls(sum(1 for t in tasks if t.completed), len(tasks))

    @property
    def remaining(self):
        return self.total - self.completed

    @property
    def is_done(self):
        return self.total > 0 and self.completed == self.total

    @property
    def percentage(self):
        return round(self.completed * 100 / self.total, 2) if self.total else 0

    def as_dict(self):
        return {
            "completed": self.completed,
            "total": self.total,
            "percentage": self.percentage,
        }


def parse_date(value):
    """The app writes "2025-9-5 8:3:12", or "0000-00-00 00:00:00" for no date."""
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def is_not_sent(attachment):
    """The file is still at its place on the phone."""
    if not isinstance(attachment, dict):
        return False
    file = attachment.get("attachment")
    uri = file.get("uri") if isinstance(file, dict) else None
    return str(uri or "").startswith("file:")


def assigned_level_ids(agent_doc):
    levels = agent_doc.get("administrative_levels") or []
    return frozenset(str(level.get("id")) for level in levels)


def real_agents():
    """The agents counted in the statistics: every account but the test ones."""
    return Facilitator.objects.exclude(
        Q(develop_mode=True)
        | Q(training_mode=True)
        | Q(username__icontains="test")
        | Q(username__icontains="FC_")
    )


def local_date(date):
    """The time of the phone, as the app shows it."""
    return date and date.astimezone(PHONE_ZONE).replace(tzinfo=None)


def _read_agents(agents):
    """{database name: AgentData} of the agents already copied to MySQL."""
    names = {agent.pk: agent.no_sql_db_name for agent in agents}
    levels = {
        pk: set()
        for pk in AgentRecord.objects.filter(
            agent__in=names, copied_at__isnull=False
        ).values_list("agent_id", flat=True)
    }
    for pk, level_id in AgentLevel.objects.filter(agent__in=levels).values_list(
        "agent_id", "level_id"
    ):
        levels[pk].add(level_id)
    not_sent = dict(
        AgentFile.objects.filter(agent_task__agent__in=levels, status=AgentFile.PHONE)
        .values_list("agent_task")
        .annotate(Count("pk"))
    )
    tasks = {pk: [] for pk in levels}
    for pk, agent_id, sql_id, level_id, completed, completed_at, changed_at in (
        work.AgentTask.objects.filter(agent__in=levels, removed=False)
        .order_by("pk")
        .values_list(
            "pk",
            "agent_id",
            "task_id",
            "level_id",
            "completed",
            "completed_at",
            "changed_at",
        )
    ):
        # a locality given to another agent keeps its old tasks here
        if level_id in levels[agent_id]:
            tasks[agent_id].append(
                AgentTask(
                    sql_id,
                    level_id,
                    completed,
                    local_date(completed_at),
                    local_date(changed_at),
                    not_sent.get(pk, 0),
                )
            )
    return {
        names[pk]: AgentData(frozenset(levels[pk]), tuple(tasks[pk])) for pk in levels
    }


def get_agents_data(agents):
    """{database name: AgentData} of the agents."""
    cache = caches["statistics"]
    data = cache.get_many([agent.no_sql_db_name for agent in agents])
    missing = [agent for agent in agents if agent.no_sql_db_name not in data]
    if missing:
        read = _read_agents(missing)
        cache.set_many(read)
        for agent in missing:
            data[agent.no_sql_db_name] = read.get(agent.no_sql_db_name, UNAVAILABLE)
    return data


def read_agent(agent):
    """AgentData of one agent, always up to date (for its own page)."""
    forget_agent(agent.no_sql_db_name)
    return get_agents_data([agent])[agent.no_sql_db_name]


def forget_agent(db_name):
    """To call when the work or the localities of an agent change."""
    caches["statistics"].delete(db_name)


class Level(NamedTuple):
    id: str
    name: str
    type: str
    parent_id: str


class Levels(dict):
    """The localities by id."""

    def children(self, level_id):
        return sorted(
            (level for level in self.values() if level.parent_id == str(level_id)),
            key=lambda level: level.name,
        )

    def of_type(self, level_type):
        return sorted(
            (level for level in self.values() if level.type == level_type),
            key=lambda level: level.name,
        )

    def choices(self, level_type):
        """For a drop-down list, with an empty first line."""
        return [("", "")] + [(lv.id, lv.name) for lv in self.of_type(level_type)]

    def path(self, level_id):
        """The locality and its parents, the largest first."""
        path = []
        level = self.get(str(level_id))
        while level and level not in path:
            path.insert(0, level)
            level = self.get(level.parent_id)
        return path

    def full_name(self, level):
        """With the level and the commune: several localities have the same name."""
        commune = self.ancestor(level.id, ADMINISTRATIVE_LEVEL_TYPE.COMMUNE)
        details = [gettext(level.type)] if level.type else []
        if commune and commune.id != level.id:
            details.append(commune.name)
        return f"{level.name} ({', '.join(details)})" if details else level.name

    def ancestor(self, level_id, level_type):
        return next((lv for lv in self.path(level_id) if lv.type == level_type), None)

    def zone(self, level_id):
        """Ids of the locality and of everything below it."""
        by_parent = {}
        for level in self.values():
            by_parent.setdefault(level.parent_id, []).append(level.id)
        zone, waiting = set(), [str(level_id)]
        while waiting:
            current = waiting.pop()
            if current not in zone:
                zone.add(current)
                waiting += by_parent.get(current, [])
        return zone


def get_levels():
    cache = caches["statistics"]
    levels = cache.get("levels")
    if levels is None:
        fields = ("pk", "name", "type", "parent_id")
        levels = [Level(*row) for row in work.Level.objects.values_list(*fields)]
        cache.set("levels", levels)
    return Levels((level.id, level) for level in levels)


def split_by_role(agent_tasks):
    """Progress of the FC, of the SC and of everyone, from (agent, task) pairs."""
    agent_tasks = list(agent_tasks)

    def progress(role=None):
        return Progress.of([t for a, t in agent_tasks if role in (None, a.role)])

    return {
        "fc": progress(AGENT_ROLE.FC),
        "sc": progress(AGENT_ROLE.SC),
        "total": progress(),
    }
