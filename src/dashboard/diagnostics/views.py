from collections import Counter, defaultdict
from datetime import date, timedelta
from urllib.parse import urlencode

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.urls import reverse
from django.utils.formats import date_format
from django.utils.translation import gettext, gettext_lazy
from django.views import generic

from authentication.activity import local_today
from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE, AGENT_ROLE
from dashboard import statistics
from dashboard.activity import get_activities, months_before
from dashboard.diagnostics.forms import DiagnosticsForm
from dashboard.excel import excel_response
from dashboard.facilitators import listing
from dashboard.filters import LEVEL_LABELS
from dashboard.geo.map import get_map
from dashboard.geo.places import read_file
from dashboard.mixins import AJAXRequestMixin, PageMixin
from dashboard.utils import strip_accents

RECENT_DAYS = 30
BANDS = [  # label, more than, up to
    (gettext_lazy("30 % ou moins"), -1, 30),
    (gettext_lazy("30 à 50 %"), 30, 50),
    (gettext_lazy("50 à 80 %"), 50, 80),
    (gettext_lazy("Plus de 80 %"), 80, 100),
]
UNKNOWN = gettext_lazy("Localité inconnue")


class DashboardDiagnosticsCDDView(PageMixin, LoginRequiredMixin, generic.TemplateView):
    """The filters; the figures and the map are loaded by the browser."""

    template_name = "diagnostics/diagnostics.html"
    title = gettext_lazy("Diagnostics")
    active_level1 = "diagnostics"

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            form=DiagnosticsForm(initial=self.request.GET.dict()),
            **kwargs,
        )


class DiagnosticsMixin:
    """Figures of the chosen zone and tasks, for the page and for the file."""

    def get_figures(self):
        form = DiagnosticsForm(self.request.GET)
        if not form.is_valid():
            raise Http404
        task_ids = form.get_task_ids()
        levels = statistics.get_levels()
        zone = levels.get(form.level_id)

        agents = list(statistics.real_agents())
        data = statistics.get_agents_data(agents)
        unavailable = sum(1 for d in data.values() if not d.available)
        if zone:
            agents = listing.in_zone(agents, data, levels, zone.id)
        agents = [a for a in agents if data[a.no_sql_db_name].available]
        activities = get_activities(agents, data)

        # the tasks chosen, wherever they are, tell how far each agent is
        chosen = {
            agent.pk: [
                task
                for task in data[agent.no_sql_db_name].tasks
                if task_ids is None or task.sql_id in task_ids
            ]
            for agent in agents
        }
        zone_ids = levels.zone(zone.id) if zone else None
        pairs = [
            (agent, task)
            for agent in agents
            for task in chosen[agent.pk]
            if zone_ids is None or task.level_id in zone_ids
        ]
        progress = {
            pk: statistics.Progress.of(tasks) for pk, tasks in chosen.items() if tasks
        }
        inactive_agents = {
            agent.pk
            for agent in agents
            if listing.get_inactive_months(
                activities[agent.no_sql_db_name], data[agent.no_sql_db_name].progress
            )
        }
        months = self.get_active_agents_by_month(agents, activities)
        return dict(
            task_names=form.get_names(),
            query=self.request.GET.urlencode(),
            zone=zone,
            filtered=task_ids is not None,
            unavailable=unavailable,
            summary=statistics.split_by_role(pairs),
            roles=dict(Counter(agent.role for agent in agents)),
            nbr_agents=len(agents),
            nbr_villages=self.count_villages(pairs, levels, zone_ids),
            recent=self.count_recent(activities),
            inactive=self.count_inactive(activities, data),
            finished=sum(1 for name in activities if data[name].progress.is_done),
            low=sum(map(listing.is_low, progress.values())),
            not_sent=sum(task.not_sent for _, task in pairs),
            links=self.get_links(form),
            groups=self.get_groups(pairs, levels, zone),
            map=get_map(
                levels, zone, pairs, inactive_agents, self.request.GET.get("measure")
            ),
            sources=read_file()["sources"],
            bands=self.get_bands(progress.values()),
            done=sum(1 for p in progress.values() if p.is_done),
            months=list(reversed(months)),
            **self.get_chart(dict(months)),
        )

    @staticmethod
    def get_links(form):
        """The list of the agents behind each figure."""
        filters = {
            name: value
            for name, value in form.cleaned_data.items()
            if value and name in LEVEL_LABELS
        }
        url = reverse("dashboard:facilitators:list")
        return {
            state: f"{url}?{urlencode({**filters, 'state': state})}"
            for state in listing.STATES
            if state
        }

    @staticmethod
    def count_villages(pairs, levels, zone_ids):
        # without a filter on the zone, only the villages with tasks
        ids = {task.level_id for _, task in pairs} if zone_ids is None else zone_ids
        return sum(
            1
            for id in ids
            if id in levels and levels[id].type == ADMINISTRATIVE_LEVEL_TYPE.VILLAGE
        )

    @staticmethod
    def count_recent(activities):
        limit = local_today() - timedelta(days=RECENT_DAYS)
        return sum(1 for a in activities.values() if a.last_day and a.last_day >= limit)

    @staticmethod
    def count_inactive(activities, data):
        months = [
            listing.get_inactive_months(activity, data[name].progress)
            for name, activity in activities.items()
        ]
        return {
            "three": sum(1 for count in months if count >= 3),
            "six": sum(1 for count in months if count >= 6),
        }

    @staticmethod
    def get_groups(pairs, levels, zone):
        """Progress of each locality just below the zone, and of the zone itself."""
        if zone is None:
            below = levels.of_type(ADMINISTRATIVE_LEVEL_TYPE.DÉPARTEMENT)
        else:
            below = levels.children(zone.id)
        group_of = {id: level.id for level in below for id in levels.zone(level.id)}
        by_group = defaultdict(list)
        for agent, task in pairs:
            by_group[group_of.get(task.level_id)].append((agent, task))
        groups = [
            {
                "level": level,
                "name": level.name,
                "field": strip_accents(level.type),
                **statistics.split_by_role(by_group[level.id]),
            }
            for level in below
        ]
        if by_group[None]:
            name = f"{zone.name} ({gettext(zone.type)})" if zone else str(UNKNOWN)
            groups.append(
                {"name": name, **statistics.split_by_role(by_group[None])},
            )
        return groups

    @staticmethod
    def get_bands(progress):
        percentages = [p.percentage for p in progress]
        counts = [
            sum(1 for p in percentages if more_than < p <= up_to)
            for _, more_than, up_to in BANDS
        ]
        highest = max(counts) or 1
        return [
            {"label": label, "count": count, "width": round(count * 100 / highest)}
            for (label, _, _), count in zip(BANDS, counts)
        ]

    @staticmethod
    def get_active_agents_by_month(agents, activities):
        """[(month, {"total": n, "SC": n, "FC_Mme": n...})], the oldest first."""
        months = defaultdict(Counter)
        for agent in agents:
            # the full name starts with the title: M. or Mme
            title = (agent.fullname or "").split(" ")[0]
            for month in activities[agent.no_sql_db_name].months:
                months[month].update(["total", agent.role, f"{agent.role}_{title}"])
        return sorted(months.items())

    def get_chart(self, months):
        """Active agents of the asked year, or of the last 12 months."""
        years = sorted({month.year for month in months}, reverse=True)
        year = self.request.GET.get("year", "")
        year = int(year) if year.isdigit() and int(year) in years else None
        if year:
            shown = [date(year, month, 1) for month in range(1, 13)]
        else:
            this_month = local_today().replace(day=1)
            shown = [months_before(this_month, n) for n in range(11, -1, -1)]
        counts = [(month, months.get(month, Counter())) for month in shown]
        highest = max(count["total"] for _, count in counts)
        columns = []
        for month, count in counts:
            fc, sc = count[AGENT_ROLE.FC], count[AGENT_ROLE.SC]
            parts = [
                ("fc", "FC", fc),
                ("sc", "SC", sc),
                ("other", gettext("Autres"), count["total"] - fc - sc),
            ]
            columns.append(
                {
                    "month": month,
                    "total": count["total"],
                    "parts": [
                        (key, label, n, round(n * 100 / highest))
                        for key, label, n in parts
                        if n
                    ],
                }
            )
        others = any(key == "other" for c in columns for key, *_ in c["parts"])
        return {"columns": columns, "others": others, "years": years, "year": year}


class DiagnosticsResultsView(
    DiagnosticsMixin, AJAXRequestMixin, LoginRequiredMixin, generic.TemplateView
):
    template_name = "diagnostics/results.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(**self.get_figures(), **kwargs)


class DiagnosticsExportView(DiagnosticsMixin, LoginRequiredMixin, generic.View):
    """The tables of the page, one by sheet, with its filters."""

    def get(self, request):
        figures = self.get_figures()
        progress = [
            gettext("Localité"),
            *[
                f"{name}, {text}"
                for name in ("FC", "SC", gettext("Total"))
                for text in (gettext("tâches terminées"), gettext("tâches"), "%")
            ],
        ]
        sheets = [
            (
                gettext("Résumé"),
                [gettext("Indicateur"), gettext("Valeur")],
                self.get_summary(figures),
            ),
            (
                gettext("Progression par localité"),
                progress,
                [
                    [group["name"], *progress_cells(group)]
                    for group in figures["groups"]
                ],
            ),
            (
                gettext("Agents selon leur progression"),
                [gettext("Progression"), gettext("Agents")],
                [[str(band["label"]), band["count"]] for band in figures["bands"]],
            ),
        ]
        if figures["map"]:
            sheets.append(
                (
                    gettext("Communes"),
                    [
                        gettext("Commune"),
                        gettext("Progression (%)"),
                        gettext("Agents inactifs"),
                        gettext("Agents"),
                        gettext("Pièces non envoyées"),
                    ],
                    [
                        [
                            commune["name"],
                            commune["progress"] if commune["total"] else None,
                            commune["inactive"],
                            commune["agents"],
                            commune["not_sent"],
                        ]
                        for commune in figures["map"]["communes"]
                    ],
                )
            )
        sheets.append(
            (
                gettext("Agents actifs par mois"),
                [
                    gettext("Mois"),
                    gettext("SC (masculin)"),
                    gettext("SC (féminin)"),
                    gettext("FC (masculin)"),
                    gettext("FC (féminin)"),
                    gettext("Total"),
                ],
                [
                    [
                        date_format(month, "F Y").capitalize(),
                        *[
                            count[key]
                            for key in ("SC_M.", "SC_Mme", "FC_M.", "FC_Mme", "total")
                        ],
                    ]
                    for month, count in figures["months"]
                ],
            )
        )
        return excel_response(gettext("diagnostics"), sheets, figures["unavailable"])

    @staticmethod
    def get_summary(figures):
        zone, total = figures["zone"], figures["summary"]["total"]
        return [
            [
                gettext("Zone"),
                (
                    f"{zone.name} ({gettext(zone.type)})"
                    if zone
                    else gettext("tous les départements")
                ),
            ],
            *[[str(label), name] for label, name in figures["task_names"]],
            [gettext("Tâches terminées"), total.completed],
            [gettext("Tâches"), total.total],
            [gettext("Progression (%)"), total.percentage],
            [gettext("Agents"), figures["nbr_agents"]],
            *[[role, count] for role, count in figures["roles"].items()],
            [gettext("Villages"), figures["nbr_villages"]],
            [gettext("agents actifs ces 30 derniers jours"), figures["recent"]],
            [gettext("agents qui ont tout terminé"), figures["finished"]],
            [gettext("sans activité depuis 3 mois"), figures["inactive"]["three"]],
            [gettext("sans activité depuis 6 mois"), figures["inactive"]["six"]],
            [gettext("agents à 30 % ou moins"), figures["low"]],
            [gettext("pièces restées sur un téléphone"), figures["not_sent"]],
        ]


def progress_cells(group):
    return [
        value
        for key in ("fc", "sc", "total")
        for value in (
            group[key].completed,
            group[key].total,
            group[key].percentage if group[key].total else None,
        )
    ]
