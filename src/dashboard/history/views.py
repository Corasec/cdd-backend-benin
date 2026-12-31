from datetime import datetime, time, timedelta

from django import forms
from django.core.paginator import Paginator
from django.http import Http404
from django.utils.translation import gettext, gettext_lazy
from django.views import generic

from authentication.activity import LOCAL_TIME
from authentication.permissions import ADMIN, STAFF, AdminPermissionRequiredMixin
from dashboard.history.record import PASSWORD
from dashboard.maintenance.commands import COMMANDS
from dashboard.mixins import AJAXRequestMixin, PageMixin
from dashboard.models import Change

CHANGES_BY_PAGE = 30
FIELDS = {
    "name": gettext_lazy("Nom"),
    "first_name": gettext_lazy("Prénoms"),
    "last_name": gettext_lazy("Nom"),
    "sex": gettext_lazy("Genre"),
    "phone": gettext_lazy("Téléphone"),
    "email": gettext_lazy("E-mail"),
    "role": gettext_lazy("Rôle"),
    "access": gettext_lazy("Rôle"),
    "active": gettext_lazy("Compte actif"),
    "levels_added": gettext_lazy("Localités ajoutées"),
    "levels_removed": gettext_lazy("Localités retirées"),
    "description": gettext_lazy("Description"),
    "manager_role": gettext_lazy("Responsable"),
    "order": gettext_lazy("Position"),
    "phases": gettext_lazy("Phases supprimées avec"),
    "activities": gettext_lazy("Étapes supprimées avec"),
    "tasks": gettext_lazy("Tâches supprimées avec"),
    "summary": gettext_lazy("Choix"),
    "taken": gettext_lazy("Repris de la version cachée"),
    PASSWORD: gettext_lazy("Mot de passe"),
}
ACCESS = {
    ADMIN: gettext_lazy("Administrateur"),
    STAFF: gettext_lazy("Consultation"),
    None: gettext_lazy("Aucun accès"),
}


class HistoryForm(forms.Form):
    user = forms.ChoiceField(required=False, label=gettext_lazy("Par"))
    kind = forms.ChoiceField(
        required=False,
        label=gettext_lazy("Type"),
        choices=[("", gettext_lazy("Tous les types")), *Change.KINDS],
    )
    start = forms.DateField(
        required=False,
        label=gettext_lazy("Du"),
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    end = forms.DateField(
        required=False,
        label=gettext_lazy("Au"),
        widget=forms.DateInput(attrs={"type": "date"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        users = Change.objects.exclude(user=None).order_by("user_name", "pk")
        # the last name of an account that has been renamed
        names = dict(users.values_list("user_id", "user_name"))
        self.fields["user"].choices = [
            ("", gettext("Toutes les personnes")),
            *names.items(),
        ]

    def get_filters(self):
        data = self.cleaned_data
        filters = {}
        if data["user"]:
            filters["user_id"] = data["user"]
        if data["kind"]:
            filters["kind"] = data["kind"]
        # the days are the ones of Benin
        if data["start"]:
            filters["created_at__gte"] = midnight(data["start"])
        if data["end"]:
            filters["created_at__lt"] = midnight(data["end"] + timedelta(days=1))
        return filters


def midnight(day):
    return datetime.combine(day, time(), tzinfo=LOCAL_TIME)


class HistoryView(PageMixin, AdminPermissionRequiredMixin, generic.TemplateView):
    template_name = "history/list.html"
    title = gettext_lazy("Historique")
    active_level1 = "history"

    def get_context_data(self, **kwargs):
        form = HistoryForm(initial=self.request.GET.dict())
        return super().get_context_data(form=form, **kwargs)


class HistoryResultsView(
    AJAXRequestMixin, AdminPermissionRequiredMixin, generic.TemplateView
):
    template_name = "history/results.html"

    def get_context_data(self, **kwargs):
        params = self.request.GET
        form = HistoryForm(params)
        if not form.is_valid():
            raise Http404
        changes = Change.objects.filter(
            object_name__icontains=params.get("q", "").strip(), **form.get_filters()
        )
        page = Paginator(changes, CHANGES_BY_PAGE).get_page(params.get("page"))
        for change in page.object_list:
            if change.kind == "maintenance" and change.object_name in COMMANDS:
                change.object_name = COMMANDS[change.object_name].title
            change.lines = [
                (
                    FIELDS.get(field, field),
                    "" if change.action == Change.CREATE else show(field, before),
                    show(field, after),
                )
                for field, before, after in change.values
            ]
        return super().get_context_data(page=page, **kwargs)


def show(field, value):
    if field == "access":
        return ACCESS.get(value, value)
    if field == PASSWORD:
        return gettext("changé") if value else ""
    if isinstance(value, bool):
        return gettext("Oui") if value else gettext("Non")
    return "" if value is None else value
