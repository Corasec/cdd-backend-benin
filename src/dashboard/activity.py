"""Activity of the agents, by month.

A day is active when the agent logged in, opened the app, or worked on a task of its
localities. The logins and openings are in AgentActivity, the work in CouchDB.
"""

from collections import Counter, defaultdict
from datetime import date
from typing import NamedTuple

from authentication.activity import local_today
from authentication.models import AgentActivity


class Month(NamedTuple):
    completed: int  # tasks completed
    days: int  # active days


class Activity:
    def __init__(self, tasks, connections=()):
        """`connections`: the days when the agent logged in or opened the app."""
        self.completed = Counter()
        self.days = set(connections)
        moments = []
        for task in tasks:
            if task.completed and task.completed_date:
                self.completed[task.completed_date.date().replace(day=1)] += 1
            for moment in (task.completed_date, task.last_updated):
                if moment:
                    moments.append(moment)
                    self.days.add(moment.date())
        self.last_work = max(moments, default=None)
        self.last_connection = max(connections, default=None)

    @property
    def last_day(self):
        return max(self.days, default=None)

    @property
    def months(self):
        """{first day of the month: Month}, the oldest first, active months only."""
        days = Counter(day.replace(day=1) for day in self.days)
        return {
            month: Month(self.completed[month], days[month]) for month in sorted(days)
        }

    def last_months(self, count=12, today=None):
        """[(first day, Month)] of the last months, the empty ones included."""
        today = today or local_today()
        active = self.months
        number = today.year * 12 + today.month - 1
        result = []
        for n in range(number - count + 1, number + 1):
            month = date(n // 12, n % 12 + 1, 1)
            result.append((month, active.get(month, Month(0, 0))))
        return result


def get_activities(agents, data):
    """{database name: Activity}, from the result of statistics.get_agents_data."""
    connections = defaultdict(set)
    for pk, day in AgentActivity.objects.filter(
        facilitator__in=[agent.pk for agent in agents]
    ).values_list("facilitator_id", "day"):
        connections[pk].add(day)
    return {
        agent.no_sql_db_name: Activity(
            data[agent.no_sql_db_name].tasks, connections[agent.pk]
        )
        for agent in agents
    }


def bars(months, field):
    """What the template needs to draw one bar by month."""
    values = [getattr(month, field) for _, month in months]
    highest = max(values, default=0)
    return {
        "highest": highest,
        "bars": [
            {
                "month": month,
                "value": value,
                "height": round(value * 100 / highest) if highest else 0,
                # one label is enough: the other values are in the table
                "label": bool(highest) and index == values.index(highest),
            }
            for index, ((month, _), value) in enumerate(zip(months, values))
        ],
    }
