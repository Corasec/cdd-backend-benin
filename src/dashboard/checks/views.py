from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.utils.translation import gettext, gettext_lazy
from django.views import generic

from authentication.activity import local_today
from dashboard.checks.checks import Checks
from dashboard.excel import excel_response
from dashboard.filters import LevelFilterForm
from dashboard.mixins import AJAXRequestMixin, PageMixin

# {key: (title, explanation)}, in the order of the page; the key is an attribute of Checks
LISTS = {
    "uncovered": (
        gettext_lazy("Localités sans agent"),
        gettext_lazy(
            "Aucun agent n'est chargé de ces localités : leurs tâches n'existent "
            "chez personne."
        ),
    ),
    "shared": (
        gettext_lazy("Localités avec plusieurs agents"),
        gettext_lazy(
            "Leurs tâches sont comptées une fois par agent. Gardez l'agent qui y "
            "travaille et retirez la localité à l'autre."
        ),
    ),
    "inactive": (
        gettext_lazy("Agents sans activité"),
        gettext_lazy(
            "Aucune activité depuis au moins 3 mois, alors qu'il reste des tâches."
        ),
    ),
    "not_sent": (
        gettext_lazy("Pièces restées sur le téléphone"),
        gettext_lazy(
            "Ces photos et documents n'ont jamais été envoyés : ils sont perdus si "
            "le téléphone est perdu ou l'application désinstallée."
        ),
    ),
}


def get_checks(params):
    form = LevelFilterForm(params)
    if not form.is_valid():
        raise Http404
    return Checks(form.level_id)


class ChecksView(PageMixin, LoginRequiredMixin, generic.TemplateView):
    """The filters; the lists are loaded by the browser."""

    template_name = "checks/list.html"
    title = gettext_lazy("À vérifier")
    active_level1 = "checks"

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            form=LevelFilterForm(initial=self.request.GET.dict()), **kwargs
        )


class ChecksResultsView(AJAXRequestMixin, LoginRequiredMixin, generic.TemplateView):
    template_name = "checks/results.html"

    def get_context_data(self, **kwargs):
        checks = get_checks(self.request.GET)
        current = self.request.GET.get("list")
        if current not in LISTS:
            current = next(iter(LISTS))
        title, help_text = LISTS[current]
        return super().get_context_data(
            lists=[
                (key, label, len(getattr(checks, key)), key == current)
                for key, (label, _) in LISTS.items()
            ],
            current=current,
            title=title,
            help_text=help_text,
            rows=getattr(checks, current),
            unavailable=checks.unavailable,
            query=self.request.GET.urlencode(),
            **kwargs,
        )


class ChecksExportView(LoginRequiredMixin, generic.View):
    """The four lists, one by sheet, with the filters of the page."""

    def get(self, request):
        checks = get_checks(request.GET)
        place = [
            gettext("Localité"),
            gettext("Type"),
            gettext("Commune"),
            gettext("Département"),
        ]
        work = [
            gettext("Tâches terminées"),
            gettext("Tâches"),
            gettext("Dernier travail"),
        ]
        agent = [gettext("Agent"), gettext("Identifiant"), gettext("Rôle")]
        agent_columns = [
            *agent,
            gettext("Zone"),
            gettext("Localités"),
            gettext("Progression (%)"),
            gettext("Dernière activité"),
            gettext("Pièces non envoyées"),
        ]
        rows = {
            "uncovered": (place, [place_cells(p) for p in checks.uncovered]),
            "shared": (
                [*place, *agent, *work],
                [
                    [
                        *place_cells(p),
                        *agent_cells(share.agent),
                        share.progress.completed,
                        share.progress.total,
                        share.last_work and share.last_work.date(),
                    ]
                    for p in checks.shared
                    for share in p.shares
                ],
            ),
            "inactive": (agent_columns, list(map(agent_row, checks.inactive))),
            "not_sent": (agent_columns, list(map(agent_row, checks.not_sent))),
        }
        filename = f"{gettext('a-verifier')}-{local_today():%Y-%m-%d}.xlsx"
        sheets = [(str(LISTS[key][0]), *rows[key]) for key in LISTS]
        if checks.unavailable:
            text = gettext(
                "Les données de {n} agent(s) n'ont pas pu être lues : les listes "
                "sont incomplètes."
            ).format(n=checks.unavailable)
            sheets.insert(0, (gettext("Attention"), [gettext("Attention")], [[text]]))
        return excel_response(filename, sheets)


def place_cells(place):
    level = place.level
    return [level.name, gettext(level.type), place.commune, place.departement]


def agent_cells(agent):
    return [agent.fullname or agent.username, agent.username, agent.role]


def agent_row(agent):
    return [
        *agent_cells(agent),
        ", ".join(agent.zones),
        agent.level_count,
        agent.progress and agent.progress.percentage,
        agent.last_day,
        agent.not_sent,
    ]
