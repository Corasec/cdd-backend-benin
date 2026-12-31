from collections import defaultdict
from datetime import datetime
from urllib.parse import urlencode

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views import generic

from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE, AGENT_ROLE
from dashboard import statistics
from dashboard.diagnostics.forms import DiagnosticsForm
from dashboard.filters import PROCESS_LABELS
from dashboard.mixins import AJAXRequestMixin, PageMixin
from dashboard.utils import strip_accents
from process_manager.models import Task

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
            (counts.count(0), gettext("sans agent")),
            (sum(1 for n in counts if n > 1), gettext("avec plusieurs agents")),
        ]:
            if number:
                name = level_type + "s" if number > 1 else level_type
                warnings.append(f"{number} {gettext(name)} {text}")
    return warnings


def level_field(level):
    """The name of the filter which chooses this locality."""
    return strip_accents(level.type)


class ZoneProgressView(PageMixin, LoginRequiredMixin, generic.TemplateView):
    """The filters; the figures are loaded by the browser."""

    template_name = "zones/zone.html"
    title = gettext_lazy("Évolution par zone")
    active_level1 = "zones"

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            form=DiagnosticsForm(initial=self.request.GET.dict()), **kwargs
        )


class ZoneRedirectView(LoginRequiredMixin, generic.View):
    """The former address of a locality."""

    def get(self, request, level_id):
        level = statistics.get_levels().get(level_id)
        if level is None or level.type not in ADMINISTRATIVE_LEVEL_TYPE.values:
            raise Http404
        query = {**request.GET.dict(), level_field(level): level.id}
        return redirect(f"{reverse('dashboard:zones:list')}?{urlencode(query)}")


class ZoneResultsView(AJAXRequestMixin, LoginRequiredMixin, generic.TemplateView):
    """Progress of a locality and of the localities just below it."""

    template_name = "zones/results.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        form = DiagnosticsForm(self.request.GET)
        if not form.is_valid():
            raise Http404
        task_ids = form.get_task_ids()
        levels = statistics.get_levels()
        level = levels.get(form.level_id)
        # the filters on the tasks follow the user from one level to the next
        filters = {
            name: form.cleaned_data[name]
            for name in PROCESS_LABELS
            if form.cleaned_data[name]
        }

        def url(level=None):
            query = {**({level_field(level): level.id} if level else {}), **filters}
            address = reverse("dashboard:zones:list")
            return f"{address}?{urlencode(query)}" if query else address

        agents = list(statistics.real_agents())
        data = statistics.get_agents_data(agents)
        in_charge = get_agents_in_charge(agents, data, levels)

        models = {
            model.id: model
            for model in Task.objects.select_related("phase", "activity")
        }
        by_level = defaultdict(list)
        for agent in agents:
            for task in data[agent.no_sql_db_name].tasks:
                if task_ids is None or task.sql_id in task_ids:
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
                    "url": url(child),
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
            # the villages only have the tasks of the FC: one column is enough
            split=all(any(row[role].total for row in rows) for role in ("fc", "sc")),
            # who is in charge is shown for these localities only
            show_agents=any(child.type in ROLE_IN_CHARGE for child in children),
            agents=in_charge.get(level.id, []) if level else [],
            has_agents=bool(level and level.type in ROLE_IN_CHARGE),
            has_tasks=bool(level and by_level.get(level.id)),
            path=[
                (parent.name, url(parent) if parent.id != level.id else "")
                for parent in (levels.path(level.id) if level else [])
                if parent.type in ADMINISTRATIVE_LEVEL_TYPE.values
            ],
            country_url=url(),
            filtered=task_ids is not None,
        )
        if context["has_tasks"]:
            pairs = by_level[level.id]
            done = sum(1 for _, task in pairs if task.completed)
            status = self.request.GET.get("status")
            context["states"] = [
                (key, label, count, key == (status or ""))
                for key, label, count in (
                    ("", gettext("Toutes"), len(pairs)),
                    ("remaining", gettext("Non terminées"), len(pairs) - done),
                    ("completed", gettext("Terminées"), done),
                )
            ]
            context["tasks"] = self.get_tasks(pairs, models, status)
        return context

    @staticmethod
    def get_tasks(agent_tasks, models, status):
        """The tasks done in the locality itself, in the order of the process."""
        tasks = []
        for agent, task in agent_tasks:
            if status in ("completed", "remaining") and task.completed != (
                status == "completed"
            ):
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
