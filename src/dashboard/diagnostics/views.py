from collections import defaultdict

from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.utils.translation import gettext_lazy
from django.views.generic import FormView, View as GenericView

from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE, AGENT_ROLE
from dashboard import statistics
from dashboard.activity import get_activities
from dashboard.diagnostics.forms import DiagnosticsForm
from dashboard.mixins import AJAXRequestMixin, JSONResponseMixin, PageMixin
from process_manager.models import Task

LEVEL_TYPES = {
    "departement": ADMINISTRATIVE_LEVEL_TYPE.DÉPARTEMENT,
    "commune": ADMINISTRATIVE_LEVEL_TYPE.COMMUNE,
    "arrondissement": ADMINISTRATIVE_LEVEL_TYPE.ARRONDISSEMENT,
    "village": ADMINISTRATIVE_LEVEL_TYPE.VILLAGE,
}
TASK_LOOKUPS = {"phase": "phase_id", "activity": "activity_id", "task": "id"}


class DashboardDiagnosticsCDDView(PageMixin, LoginRequiredMixin, FormView):
    template_name = "diagnostics/diagnostics.html"
    context_object_name = "Diagnostics"
    title = gettext_lazy("diagnostics")
    active_level1 = "diagnostics"
    form_class = DiagnosticsForm
    breadcrumb = [
        {"url": "", "title": title},
    ]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["access_token"] = settings.MAPBOX_ACCESS_TOKEN
        context["lat"] = settings.DIAGNOSTIC_MAP_LATITUDE
        context["lng"] = settings.DIAGNOSTIC_MAP_LONGITUDE
        context["zoom"] = settings.DIAGNOSTIC_MAP_ZOOM
        context["country_iso_code"] = settings.DIAGNOSTIC_MAP_ISO_CODE
        context["list_fields"] = [*TASK_LOOKUPS, *LEVEL_TYPES]

        agents = list(statistics.real_agents())
        data = statistics.get_agents_data(agents)
        context["total_fc"] = sum(1 for a in agents if a.role == AGENT_ROLE.FC)
        context["total_sc"] = sum(1 for a in agents if a.role == AGENT_ROLE.SC)

        read = [data[a.no_sql_db_name] for a in agents]
        percentages = [d.progress.percentage for d in read if d.available]
        context["unavailable"] = len(read) - len(percentages)
        context["percent_le_30"] = sum(1 for p in percentages if p <= 30)
        context["percent_in_30_50"] = sum(1 for p in percentages if 30 < p <= 50)
        context["percent_in_50_80"] = sum(1 for p in percentages if 50 < p <= 80)
        context["percent_gt_80"] = sum(1 for p in percentages if p > 80)
        context["percent_at_100"] = sum(1 for p in percentages if p == 100)
        context["monthly_activity"] = self.get_active_agents_by_month(agents, data)
        return context

    @staticmethod
    def get_active_agents_by_month(agents, data):
        """[(month, {"total": n, "SC_M.": n, "FC_Mme": n...})], the oldest first."""
        activities = get_activities(agents, data)
        months = defaultdict(lambda: defaultdict(int))
        for agent in agents:
            # the full name starts with the title: M. or Mme
            title = (agent.fullname or "").split(" ")[0]
            for month in activities[agent.no_sql_db_name].months:
                months[month]["total"] += 1
                months[month][f"{agent.role}_{title}"] += 1
        return [(month, dict(counts)) for month, counts in sorted(months.items())]


class GetTasksDiagnosticsView(
    AJAXRequestMixin, LoginRequiredMixin, JSONResponseMixin, GenericView
):
    """Progress of a zone, or of a phase, an activity or a task by department."""

    def get(self, request, *args, **kwargs):
        field = request.GET.get("type")
        value = request.GET.get("sql_id") or ""
        agents = list(statistics.real_agents())
        data = statistics.get_agents_data(agents)
        levels = statistics.get_levels()
        agent_tasks = [(a, t) for a in agents for t in data[a.no_sql_db_name].tasks]

        if field in LEVEL_TYPES and value in levels:
            zone = levels.zone(value)
            agent_tasks = [(a, t) for a, t in agent_tasks if t.level_id in zone]
            villages = zone
            groups = [(levels[value].name, agent_tasks)]
        elif field in TASK_LOOKUPS and value.isdigit():
            sql_ids = set(
                Task.objects.filter(**{TASK_LOOKUPS[field]: value}).values_list(
                    "id", flat=True
                )
            )
            agent_tasks = [(a, t) for a, t in agent_tasks if t.sql_id in sql_ids]
            villages = {t.level_id for _, t in agent_tasks}
            by_departement = defaultdict(list)
            for agent, task in agent_tasks:
                departement = levels.ancestor(
                    task.level_id, ADMINISTRATIVE_LEVEL_TYPE.DÉPARTEMENT
                )
                by_departement[departement and departement.id].append((agent, task))
            groups = [
                (departement.name, by_departement[departement.id])
                for departement in levels.of_type(ADMINISTRATIVE_LEVEL_TYPE.DÉPARTEMENT)
            ]
            if by_departement[None]:
                groups.append(("Localité inconnue", by_departement[None]))
        else:
            raise Http404

        return self.render_to_json_response(
            {
                "type": field,
                "rows": [
                    {
                        "name": name,
                        **{
                            role: progress.as_dict()
                            for role, progress in statistics.split_by_role(
                                tasks
                            ).items()
                        },
                    }
                    for name, tasks in groups
                ],
                "nbr_facilitators": len({agent.pk for agent, _ in agent_tasks}),
                "nbr_tasks": len(agent_tasks),
                "nbr_villages": sum(
                    1
                    for id in villages
                    if id in levels
                    and levels[id].type == ADMINISTRATIVE_LEVEL_TYPE.VILLAGE
                ),
                "unavailable": sum(1 for d in data.values() if not d.available),
            }
        )
