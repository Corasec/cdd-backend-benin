from collections import defaultdict
from datetime import datetime
from urllib.parse import urlencode

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.urls import reverse
from django.utils.translation import gettext_lazy
from django.views import generic

from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE, AGENT_ROLE
from dashboard import statistics
from dashboard.mixins import PageMixin
from process_manager.models import Activity, Phase, Task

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


def count_warnings(zone, levels, in_charge):
    """Localities without an agent, or with several ones, in a zone."""
    warnings = []
    for level_type in ROLE_IN_CHARGE:
        counts = [
            len(in_charge.get(id, []))
            for id in zone
            if id in levels and levels[id].type == level_type
        ]
        for number, text in [
            (counts.count(0), "sans agent"),
            (sum(1 for n in counts if n > 1), "avec plusieurs agents"),
        ]:
            if number:
                warnings.append(
                    f"{number} {level_type}{'s' if number > 1 else ''} {text}"
                )
    return warnings


class ZoneProgressView(PageMixin, LoginRequiredMixin, generic.TemplateView):
    """Progress of a locality and of the localities just below it."""

    template_name = "zones/zone.html"
    title = gettext_lazy("Évolution par zone")
    active_level1 = "zones"

    def get_filters(self):
        """The asked filters; an unknown value is ignored."""
        params = self.request.GET
        filters = {}
        for name, model in [("phase", Phase), ("activity", Activity)]:
            value = params.get(name, "")
            if value.isdigit() and model.objects.filter(pk=value).exists():
                filters[name] = int(value)
        if params.get("status") in ("completed", "remaining"):
            filters["status"] = params["status"]
        return filters

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        levels = statistics.get_levels()
        level = None
        if "level_id" in self.kwargs:
            level = levels.get(self.kwargs["level_id"])
            if level is None or level.type not in ADMINISTRATIVE_LEVEL_TYPE.values:
                raise Http404
        filters = self.get_filters()
        query = f"?{urlencode(filters)}" if filters else ""

        def url(level_id=None):
            args = [level_id] if level_id else []
            name = "detail" if level_id else "list"
            return reverse(f"dashboard:zones:{name}", args=args) + query

        agents = list(statistics.real_agents())
        data = statistics.get_agents_data(agents)
        in_charge = get_agents_in_charge(agents, data, levels)

        models = Task.objects.select_related("phase", "activity")
        if "phase" in filters:
            models = models.filter(phase_id=filters["phase"])
        if "activity" in filters:
            models = models.filter(activity_id=filters["activity"])
        models = {model.id: model for model in models}
        filtered = "phase" in filters or "activity" in filters
        by_level = defaultdict(list)
        for agent in agents:
            for task in data[agent.no_sql_db_name].tasks:
                if not filtered or task.sql_id in models:
                    by_level[task.level_id].append((agent, task))

        def summary(zone):
            agent_tasks = [pair for id in zone for pair in by_level.get(id, [])]
            return {
                **statistics.split_by_role(agent_tasks),
                "last_activity": max(
                    (t.last_updated for _, t in agent_tasks if t.last_updated),
                    default=None,
                ),
            }

        if level:
            children = levels.children(level.id)
            zone = levels.zone(level.id)
        else:
            children = levels.of_type(ADMINISTRATIVE_LEVEL_TYPE.DÉPARTEMENT)
            zone = set().union(*(levels.zone(child.id) for child in children))

        rows = []
        for child in children:
            child_zone = levels.zone(child.id)
            rows.append(
                {
                    "level": child,
                    "url": url(child.id),
                    "agents": in_charge.get(child.id, []),
                    "warnings": count_warnings(child_zone, levels, in_charge),
                    **summary(child_zone),
                }
            )

        context.update(
            level=level,
            summary=summary(zone),
            warnings=count_warnings(zone, levels, in_charge),
            unavailable=sum(1 for d in data.values() if not d.available),
            rows=rows,
            # who is in charge is shown for these localities only
            show_agents=any(child.type in ROLE_IN_CHARGE for child in children),
            agents=in_charge.get(level.id, []) if level else [],
            has_agents=bool(level and level.type in ROLE_IN_CHARGE),
            tasks=(
                self.get_tasks(by_level.get(level.id, []), models, filters)
                if level
                else []
            ),
            has_tasks=bool(level and by_level.get(level.id)),
            filters=filters,
            phases=Phase.objects.order_by("order"),
            activities=Activity.objects.select_related("phase").order_by(
                "phase__order", "order"
            ),
            reset_url=self.request.path,
            breadcrumb=[{"url": url() if level else "", "title": "Bénin"}]
            + [
                {"url": url(lv.id) if lv.id != level.id else "", "title": lv.name}
                for lv in (levels.path(level.id) if level else [])
                if lv.type in ADMINISTRATIVE_LEVEL_TYPE.values
            ],
        )
        return context

    @staticmethod
    def get_tasks(agent_tasks, models, filters):
        """The tasks done in the locality itself, in the order of the process."""
        status = filters.get("status")
        tasks = []
        for agent, task in agent_tasks:
            if status and task.completed != (status == "completed"):
                continue
            model = models.get(task.sql_id)
            tasks.append(
                {
                    "agent": agent,
                    "model": model,
                    "sql_id": task.sql_id,
                    "completed": task.completed,
                    "date": (
                        task.completed_date if task.completed else task.last_updated
                    ),
                    "order": (
                        (model.phase.order, model.activity.order, model.order)
                        if model
                        else (float("inf"),)
                    ),
                }
            )
        return sorted(
            tasks,
            key=lambda t: (t["order"], t["sql_id"] or 0, t["date"] or datetime.min),
        )
