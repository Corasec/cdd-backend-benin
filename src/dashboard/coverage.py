"""Which agents are in charge of each locality."""

from collections import defaultdict

from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE, AGENT_ROLE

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
