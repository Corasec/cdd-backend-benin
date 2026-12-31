"""The list of the agents: progress, activity and what has to be checked."""

from django.utils.translation import gettext, gettext_lazy

from authentication.models import Facilitator
from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE
from dashboard import statistics
from dashboard.activity import INACTIVE_MONTHS, get_activities
from dashboard.agents import LEVEL_OF_ROLE
from dashboard.utils import strip_accents

COVERED_LEVELS = (
    ADMINISTRATIVE_LEVEL_TYPE.VILLAGE,
    ADMINISTRATIVE_LEVEL_TYPE.ARRONDISSEMENT,
)
LOW_PROGRESS = 30

# the test accounts are in their own list only: the other ones are the same as the
# figures of the diagnostics
STATES = {
    "": (gettext_lazy("Tous"), lambda a: not a.is_test),
    "inactive3": (
        gettext_lazy("Sans activité depuis 3 mois"),
        lambda a: not a.is_test and a.inactive_months >= 3,
    ),
    "inactive6": (
        gettext_lazy("Depuis 6 mois"),
        lambda a: not a.is_test and a.inactive_months >= 6,
    ),
    "low": (
        gettext_lazy("30 % ou moins"),
        lambda a: not a.is_test and a.progress and is_low(a.progress),
    ),
    "not_sent": (
        gettext_lazy("Pièces restées sur le téléphone"),
        lambda a: not a.is_test and a.not_sent,
    ),
    "done": (
        gettext_lazy("Terminé"),
        lambda a: not a.is_test and a.progress and a.progress.is_done,
    ),
    "test": (gettext_lazy("Comptes de test"), lambda a: a.is_test),
}


def is_low(progress):
    return progress.percentage <= LOW_PROGRESS


def get_sort_name(agent):
    """The full name without the title."""
    name = agent.fullname or agent.username
    for title in ("M. ", "Mme "):
        name = name.removeprefix(title)
    return strip_accents(name).lower()


SORTS = {
    "name": get_sort_name,
    "levels": lambda agent: agent.level_count,
    "progress": lambda agent: agent.progress and agent.progress.percentage,
    "activity": lambda agent: agent.last_day,
}
COLUMNS = [
    ("name", gettext_lazy("Agent")),
    ("", gettext_lazy("Rôle")),
    ("", gettext_lazy("Zone")),
    ("levels", gettext_lazy("Localités")),
    ("progress", gettext_lazy("Progression")),
    ("activity", gettext_lazy("Dernière activité")),
    ("", gettext_lazy("État")),
]
DEFAULT_SORT = "-activity"


def get_inactive_months(activity, progress):
    """0, or the largest limit without any activity.

    An agent who has completed everything has nothing left to do: never inactive.
    """
    if progress.is_done:
        return 0
    return max((m for m in INACTIVE_MONTHS if activity.is_inactive(m)), default=0)


def get_zones(agent, data, levels):
    """["Commune (Département)"] where the agent works."""
    zones = set()
    for id in get_working_level_ids(agent, data, levels):
        commune = levels.ancestor(id, ADMINISTRATIVE_LEVEL_TYPE.COMMUNE)
        departement = levels.ancestor(id, ADMINISTRATIVE_LEVEL_TYPE.DÉPARTEMENT)
        if commune and departement:
            zones.add(f"{commune.name} ({departement.name})")
        elif departement:
            zones.add(departement.name)
    return sorted(zones)


def get_working_level_ids(agent, data, levels):
    level_type = LEVEL_OF_ROLE.get(agent.role)
    return [
        id for id in data.level_ids if id in levels and levels[id].type == level_type
    ]


def in_zone(agents, data, levels, level_id):
    """The agents in charge of a part of the zone."""
    # an agent also has the parents of its localities: only the levels where the
    # agents work tell who covers the zone
    zone = {
        id
        for id in levels.zone(level_id)
        if id in levels and levels[id].type in COVERED_LEVELS
    }
    return [a for a in agents if zone & data[a.no_sql_db_name].level_ids]


def get_agents(role="", level_id=None, search="", **modes):
    agents = Facilitator.objects.filter(**modes)
    if role:
        agents = agents.filter(role=role)
    agents = list(agents)
    data = statistics.get_agents_data(agents)
    levels = statistics.get_levels()
    if level_id:
        agents = in_zone(agents, data, levels, level_id)
    # in the lists of test accounts, there is nothing to put aside
    real_ids = None
    if not any(modes.values()):
        real_ids = set(statistics.real_agents().values_list("pk", flat=True))
    activities = get_activities(agents, data)
    words = strip_accents(search).lower().split()
    result = []
    for agent in agents:
        agent_data = data[agent.no_sql_db_name]
        level_ids = get_working_level_ids(agent, agent_data, levels)
        if words:
            names = [agent.fullname or "", agent.username]
            names += [levels[id].name for id in level_ids]
            text = strip_accents(" ".join(names)).lower()
            if not all(word in text for word in words):
                continue
        activity = activities[agent.no_sql_db_name]
        agent.last_day = activity.last_day
        agent.inactive_months = (
            get_inactive_months(activity, agent_data.progress)
            if agent_data.available
            else 0
        )
        agent.progress = agent_data.progress if agent_data.available else None
        agent.not_sent = agent_data.not_sent
        agent.level_count = len(level_ids)
        agent.zones = get_zones(agent, agent_data, levels)
        agent.is_test = real_ids is not None and agent.pk not in real_ids
        result.append(agent)
    return result


def filter_state(agents, state):
    _, keep = STATES.get(state, STATES[""])
    return [agent for agent in agents if keep(agent)]


def count_states(agents, current):
    current = current if current in STATES else ""
    states = [
        {
            "key": key,
            "label": label,
            "count": len(filter_state(agents, key)),
            "current": key == current,
        }
        for key, (label, _) in STATES.items()
    ]
    return [s for s in states if s["key"] != "test" or s["count"] or s["current"]]


def split_sort(sort):
    key = sort.removeprefix("-")
    if key not in SORTS:
        sort, key = DEFAULT_SORT, DEFAULT_SORT.removeprefix("-")
    return key, sort.startswith("-")


def sort_agents(agents, sort):
    key, reverse = split_sort(sort)
    agents = sorted(agents, key=get_sort_name)
    known = [a for a in agents if SORTS[key](a) is not None]
    unknown = [a for a in agents if SORTS[key](a) is None]
    known.sort(key=SORTS[key], reverse=reverse)
    # never active is older than any date
    first = key == "activity" and not reverse
    return unknown + known if first else known + unknown


def get_columns(sort):
    current, reverse = split_sort(sort)
    columns = []
    for key, label in COLUMNS:
        order = None
        if key == current:
            order = "descending" if reverse else "ascending"
        columns.append(
            {
                "label": label,
                "order": order,
                "sort": key and (f"-{key}" if order == "ascending" else key),
            }
        )
    return columns


EXPORT_COLUMNS = [
    gettext_lazy("Agent"),
    gettext_lazy("Identifiant"),
    gettext_lazy("Rôle"),
    gettext_lazy("Zone"),
    gettext_lazy("Localités"),
    gettext_lazy("Tâches terminées"),
    gettext_lazy("Tâches"),
    gettext_lazy("Progression (%)"),
    gettext_lazy("Dernière activité"),
    gettext_lazy("Pièces non envoyées"),
    gettext_lazy("Compte actif"),
]


def export_row(agent):
    """The line of an agent of `get_agents` in an Excel file."""
    completed, total = agent.progress or (None, None)
    return [
        agent.fullname or agent.username,
        agent.username,
        agent.role,
        ", ".join(agent.zones),
        agent.level_count,
        completed,
        total,
        agent.progress and agent.progress.percentage,
        agent.last_day,
        agent.not_sent,
        gettext("Oui") if agent.active else gettext("Non"),
    ]
