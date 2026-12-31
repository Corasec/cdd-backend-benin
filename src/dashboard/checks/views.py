from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views import generic

from authentication.permissions import AdminPermissionRequiredMixin
from dashboard import statistics
from dashboard.agents import AgentError
from dashboard.checks.checks import Checks
from dashboard.excel import excel_response
from dashboard.facilitators.listing import EXPORT_COLUMNS, export_row
from dashboard.filters import LevelFilterForm
from dashboard.history.record import save
from dashboard.mixins import AJAXRequestMixin, PageMixin
from dashboard.models import Change
from fieldwork import versions
from fieldwork.models import AgentTask, OtherVersion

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
            "Leurs tâches sont comptées une fois par agent. Vérifiez d'abord qu'il ne "
            "s'agit pas d'une localité du même nom, puis transférez la localité à "
            "l'agent qui la garde."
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
    "hidden": (
        gettext_lazy("Versions cachées"),
        gettext_lazy(
            "Deux versions de ces tâches ont été reçues et le site n'en montre qu'une. "
            "L'autre contient quelque chose de plus. La liste date de la dernière "
            "copie dans MySQL (Entretien)."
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
    """The lists, one by sheet, with the filters of the page."""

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
            gettext("Homonyme probable"),
        ]
        agent = [gettext("Agent"), gettext("Identifiant"), gettext("Rôle")]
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
                        share.namesake_name,
                    ]
                    for p in checks.shared
                    for share in p.shares
                ],
            ),
            "inactive": (EXPORT_COLUMNS, map(export_row, checks.inactive)),
            "not_sent": (EXPORT_COLUMNS, map(export_row, checks.not_sent)),
            "hidden": (
                [
                    *agent,
                    gettext("Localité"),
                    gettext("Tâche"),
                    gettext("Pièces"),
                    gettext("Réponses"),
                    gettext("Terminée"),
                ],
                [
                    [
                        *agent_cells(row.agent),
                        row.level.name,
                        row.task.task.name,
                        ", ".join(row.files),
                        row.answers,
                        gettext("Oui") if row.completed else gettext("Non"),
                    ]
                    for row in checks.hidden
                ],
            ),
        }
        return excel_response(
            gettext("a-verifier"),
            [(LISTS[key][0], *rows[key]) for key in LISTS],
            checks.unavailable,
        )


class VersionsMixin(AdminPermissionRequiredMixin):
    """One task of an agent, and its hidden versions."""

    def get_task(self):
        tasks = AgentTask.objects.select_related("agent", "task", "version")
        task = get_object_or_404(tasks, pk=self.kwargs["pk"], removed=False)
        level = statistics.get_levels().get(task.level_id)
        task.level_name = level.name if level else task.level_id
        return task

    def record(self, task, value):
        name = f"{task.task.name}, {task.level_name}, {task.agent.username}"
        values = [["taken", None, value]]
        save(self.request.user, Change.UPDATE, "task", task.pk, name, values)


class VersionsView(PageMixin, VersionsMixin, generic.TemplateView):
    """The two versions side by side; the choice is only written in MySQL."""

    template_name = "checks/versions.html"
    title = gettext_lazy("Versions cachées")
    active_level1 = "checks"

    @property
    def breadcrumb(self):
        return [
            {"url": reverse("dashboard:checks:list"), "title": gettext("À vérifier")},
            {"url": "", "title": self.title},
        ]

    def get_context_data(self, **kwargs):
        task = self.get_task()
        return super().get_context_data(
            task=task,
            questions=versions.get_questions(task),
            decided=task.other_versions.filter(status=OtherVersion.REVIEWED).exists(),
            **kwargs,
        )

    def post(self, request, pk):
        task = self.get_task()
        if request.POST.get("rev") != task.couch_rev:
            messages.error(
                request,
                gettext("La tâche a changé entre-temps. Vérifiez à nouveau."),
                extra_tags="danger",
            )
            return redirect("dashboard:checks:versions", pk)
        try:
            taken = versions.decide(task, request.POST)
        except AgentError as error:
            messages.error(request, str(error), extra_tags="danger")
            return redirect("dashboard:checks:versions", pk)
        names = [q.name or gettext("tâche terminée") for q in taken]
        self.record(task, ", ".join(names) or gettext("rien"))
        messages.success(request, gettext("Votre choix est enregistré."))
        return redirect(f"{reverse('dashboard:checks:list')}?list=hidden")


class VersionsCancelView(VersionsMixin, generic.View):
    http_method_names = ["post"]

    def post(self, request, pk):
        task = self.get_task()
        try:
            versions.cancel(task)
            self.record(task, gettext("choix annulé"))
        except AgentError as error:
            messages.error(request, str(error), extra_tags="danger")
        return redirect("dashboard:checks:versions", pk)


def place_cells(place):
    level = place.level
    return [level.name, gettext(level.type), place.commune, place.departement]


def agent_cells(agent):
    return [agent.fullname or agent.username, agent.username, agent.role]
