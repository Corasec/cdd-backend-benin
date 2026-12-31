"""What needs a decision or a call: localities badly covered, agents to contact."""

from collections import defaultdict
from datetime import date
from typing import NamedTuple, Optional

from django.db.models import Prefetch

from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE
from dashboard import statistics
from dashboard.coverage import ROLE_IN_CHARGE, find_namesake, get_agents_in_charge
from dashboard.facilitators import listing
from fieldwork.models import AgentTask, OtherVersion


class Share(NamedTuple):
    """The work of one agent in a locality."""

    agent: object
    progress: statistics.Progress
    last_work: Optional[object]
    namesake: Optional[statistics.Level]  # the one it should probably have instead
    namesake_name: str


class Place(NamedTuple):
    level: statistics.Level
    commune: str
    departement: str
    shares: tuple = ()


class HiddenWork(NamedTuple):
    task: AgentTask
    agent: object
    level: statistics.Level
    files: list
    answers: int
    completed: bool

    @classmethod
    def of(cls, task, levels, status):
        missing = [
            version.missing
            for version in task.other_versions.all()
            if version.status == status
        ]
        return cls(
            task,
            task.agent,
            levels[task.level_id],
            sorted({name for m in missing for name in m.get("files", {})}),
            len({path for m in missing for path in m.get("answers", [])}),
            any(m.get("completed") for m in missing),
        )


class Checks:
    """The lists of the page, for a zone or for the whole country."""

    def __init__(self, level_id=None):
        self.levels = statistics.get_levels()
        self.zone = self.levels.zone(level_id) if level_id else set(self.levels)
        # the zone does not hide an agent who shares a locality: every agent is read
        everyone = list(statistics.real_agents())
        self.data = statistics.get_agents_data(everyone)
        self.unavailable = sum(1 for d in self.data.values() if not d.available)
        self.tasks = defaultdict(list)  # {(database, locality): tasks}
        for name, agent_data in self.data.items():
            for task in agent_data.tasks:
                self.tasks[name, task.level_id].append(task)
        self.in_charge = get_agents_in_charge(everyone, self.data, self.levels)

        agents = [a for a in listing.get_agents(level_id=level_id) if not a.is_test]
        self.inactive = sorted(
            (a for a in agents if a.inactive_months),
            key=lambda a: (a.last_day or date.min, listing.get_sort_name(a)),
        )
        self.not_sent = sorted(
            (a for a in agents if a.not_sent),
            key=lambda a: (-a.not_sent, listing.get_sort_name(a)),
        )
        places = self.get_places()
        self.uncovered = [p for p in places if not p.shares]
        self.shared = [p for p in places if len(p.shares) > 1]
        ids = [agent.pk for agent in everyone]
        self.hidden = self.get_hidden(ids, OtherVersion.TO_REVIEW)
        waiting = {row.task.pk for row in self.hidden}
        reviewed = self.get_hidden(ids, OtherVersion.REVIEWED)
        self.reviewed = [row for row in reviewed if row.task.pk not in waiting]

    def get_hidden(self, agent_ids, status):
        """The tasks with some work received that the dashboard does not show."""
        tasks = (
            AgentTask.objects.filter(
                agent__in=agent_ids,
                level_id__in=self.zone,
                removed=False,
                other_versions__status=status,
            )
            .distinct()
            .select_related("agent", "task")
            .prefetch_related(
                Prefetch("other_versions", OtherVersion.objects.defer("content"))
            )
            .defer("answers", "task__form")
        )
        rows = [HiddenWork.of(task, self.levels, status) for task in tasks]
        return sorted(
            rows, key=lambda row: (listing.get_sort_name(row.agent), row.level.name)
        )

    def get_places(self):
        """The localities where an agent is expected, the largest first."""
        places = []
        for level_type in reversed(ROLE_IN_CHARGE):
            found = [
                self.get_place(level)
                for level in self.levels.of_type(level_type)
                if level.id in self.zone
            ]
            places += sorted(
                found, key=lambda p: (p.departement, p.commune, p.level.name)
            )
        return places

    def get_place(self, level):
        def name(level_type):
            parent = self.levels.ancestor(level.id, level_type)
            return parent.name if parent else ""

        return Place(
            level,
            name(ADMINISTRATIVE_LEVEL_TYPE.COMMUNE),
            name(ADMINISTRATIVE_LEVEL_TYPE.DÉPARTEMENT),
            tuple(self.get_share(a, level) for a in self.in_charge.get(level.id, [])),
        )

    def get_share(self, agent, level):
        tasks = self.tasks[agent.no_sql_db_name, level.id]
        dates = [t.last_updated for t in tasks if t.last_updated]
        ids = self.data[agent.no_sql_db_name].level_ids
        namesake = find_namesake(level, ids, self.levels)
        return Share(
            agent,
            statistics.Progress.of(tasks),
            max(dates, default=None),
            namesake,
            self.levels.full_name(namesake) if namesake else "",
        )
