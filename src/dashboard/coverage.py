"""Which agents are in charge of each locality."""

import re
from collections import defaultdict

from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE, AGENT_ROLE
from dashboard.utils import strip_accents

# the agents also have the parents of their localities: the role tells who is in charge
ROLE_IN_CHARGE = {
    ADMINISTRATIVE_LEVEL_TYPE.VILLAGE: AGENT_ROLE.FC,
    ADMINISTRATIVE_LEVEL_TYPE.ARRONDISSEMENT: AGENT_ROLE.SC,
}


def get_agents_in_charge(agents, data, levels):
    """{locality id: agents}, for the villages and the arrondissements."""
    in_charge = defaultdict(list)
    for agent in agents:
        agent_data = data[agent.no_sql_db_name]
        with_tasks = {task.level_id for task in agent_data.tasks}
        for level_id in agent_data.level_ids:
            level = levels.get(level_id)
            if level and (
                ROLE_IN_CHARGE.get(level.type) == agent.role or level_id in with_tasks
            ):
                in_charge[level_id].append(agent)
    return in_charge


def find_namesake(level, level_ids, levels):
    """The locality that the agent should probably have instead of this one, or None.

    `level_ids`: localities of the agent, their parents included. A locality whose
    commune was not given to the agent is a mistake when another one, with the same
    name, is in a commune of the agent.
    """

    def has_parents(candidate):
        return all(
            parent.id in level_ids
            for parent in levels.path(candidate.id)
            if parent.id != candidate.id
            and parent.type in ADMINISTRATIVE_LEVEL_TYPE.values
        )

    if has_parents(level):
        return None
    name = simplify(level.name)
    candidates = [
        other
        for other in levels.of_type(level.type)
        if other.id != level.id and simplify(other.name) == name and has_parents(other)
    ]
    return candidates[0] if len(candidates) == 1 else None


def simplify(name):
    return re.sub(r"[^a-z0-9]", "", strip_accents(name).lower())
