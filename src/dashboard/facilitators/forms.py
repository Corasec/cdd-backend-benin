from django import forms
from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError
from django.utils.translation import gettext, gettext_lazy
from authentication.models import Facilitator
from dashboard.filters import (
    LEVEL_LABELS,
    PROCESS_LABELS,
    LevelFilterForm,
    cascade_field,
    set_cascade,
)
from dashboard.statistics import get_levels
from dashboard.utils import strip_accents
from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE, AGENT_ROLE, AGENT_ROLE_CH
from dashboard.agents import (
    LEVEL_OF_ROLE,
    has_started,
    with_parents,
    working_level_ids,
)

TASK_STATUS = [
    ("", gettext_lazy("Tous les statuts")),
    ("completed", gettext_lazy("Terminées")),
    ("remaining", gettext_lazy("À faire")),
    ("with_photos", gettext_lazy("Avec photos")),
    ("with_files", gettext_lazy("Avec pièces jointes")),
    ("not_sent", gettext_lazy("Pièce non envoyée")),
]


def get_all_label(role):
    """The level is in the first choice: all the localities of an agent have the same."""
    level_type = LEVEL_OF_ROLE.get(role)
    if level_type is None:
        return gettext("Toutes les localités")
    return LEVEL_LABELS[strip_accents(level_type)]


class FilterTaskForm(forms.Form):
    administrative_level = forms.ChoiceField(label=gettext_lazy("Localité"))
    phase = cascade_field("phase")
    activity = cascade_field("activity")
    task = cascade_field("task")
    status = forms.ChoiceField(label=gettext_lazy("Statut"), choices=TASK_STATUS)

    def __init__(self, *args, agent, docs, **kwargs):
        """`docs`: the documents of the agent; its tasks are filtered by name."""
        super().__init__(*args, **kwargs)
        by_type = {"facilitator": [], "phase": [], "activity": [], "task": []}
        for doc in docs:
            by_type.get(doc["type"], []).append(doc)

        phases = {doc["_id"]: doc for doc in by_type["phase"]}
        phase_orders = {doc["name"]: doc["order"] for doc in by_type["phase"]}
        # {(name, name of the parent): place in the list}
        activities = {}
        for doc in by_type["activity"]:
            phase = phases.get(doc["phase_id"], {})
            key = (doc["name"], phase.get("name", ""))
            activities[key] = (phase.get("order", 0), doc["order"])
        tasks = {}
        for doc in by_type["task"]:
            activity = (doc["activity_name"], doc["phase_name"])
            place = activities.get(
                activity, (phase_orders.get(doc["phase_name"], 0), 0)
            )
            tasks[doc["name"], doc["activity_name"]] = place + (doc["order"],)

        def links(places):
            return [
                (name, name, parent)
                for name, parent in sorted(places, key=lambda key: places[key])
            ]

        set_cascade(
            self,
            {
                "phase": [
                    (name, name, "")
                    for name in sorted(phase_orders, key=phase_orders.get)
                ],
                "activity": links(activities),
                "task": links(tasks),
            },
            PROCESS_LABELS,
        )

        levels = get_levels()
        assigned = {
            level["id"]: level["name"]
            for doc in by_type["facilitator"][:1]
            for level in doc["administrative_levels"]
            if str(level["id"]) in levels
            and levels[str(level["id"])].type == LEVEL_OF_ROLE.get(agent.role)
        }
        self.fields["administrative_level"].choices = [
            ("", get_all_label(agent.role))
        ] + sorted(assigned.items(), key=lambda item: item[1])


def set_first_level(form):
    """The departments, first of the lists used to choose a locality."""
    level_type = ADMINISTRATIVE_LEVEL_TYPE.DÉPARTEMENT
    field = form.fields["administrative_level"]
    field.label = gettext(level_type).upper()
    field.choices = get_levels().choices(level_type)
    field.widget.attrs["class"] = "region"
    form.fields["administrative_levels"].widget.attrs["class"] = "hidden"


class AgentForm(forms.Form):
    """Fields common to the creation and to the edit pages."""

    name = forms.CharField(label=gettext_lazy("Nom et prénoms"))
    email = forms.EmailField(required=False, label=gettext_lazy("E-mail"))
    phone = forms.CharField(required=False, label=gettext_lazy("Téléphone"))
    sex = forms.ChoiceField(
        label=gettext_lazy("Genre"), choices=(("M.", "M."), ("Mme", "Mme"))
    )
    role = forms.ChoiceField(
        label=gettext_lazy("Rôle"), choices=AGENT_ROLE, initial=AGENT_ROLE.FC
    )
    password1 = forms.CharField(
        label=gettext_lazy("Mot de passe"),
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text=password_validation.password_validators_help_text_html(),
    )
    password2 = forms.CharField(
        label=gettext_lazy("Confirmation du mot de passe"),
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    administrative_level = forms.ChoiceField(required=False)
    administrative_levels = forms.JSONField(label="", required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        set_first_level(self)

    def clean_administrative_levels(self):
        """Only the ids are used: the names come from the list of localities."""
        value = self.cleaned_data["administrative_levels"]
        if not isinstance(value, list) or not value:
            raise ValidationError(gettext("Choisissez au moins une localité."))
        try:
            ids = list(dict.fromkeys(str(level["id"]) for level in value))
        except (KeyError, TypeError) as error:
            raise ValidationError(
                gettext("La liste des localités est illisible.")
            ) from error
        return self.get_assigned(ids)

    def get_assigned(self, ids):
        raise NotImplementedError

    def check_level_of_role(self, data):
        role, assigned = data.get("role"), data.get("administrative_levels")
        if role and assigned and not working_level_ids(role, assigned):
            self.add_error(
                "administrative_level",
                gettext(
                    "Un agent {role} doit avoir au moins un niveau « {value} »."
                ).format(role=role, value=gettext(LEVEL_OF_ROLE[role])),
            )

    def clean(self):
        data = super().clean()
        password = data.get("password1")
        if password != data.get("password2"):
            self.add_error(
                "password2", gettext("Les deux mots de passe sont différents.")
            )
        elif password:
            try:
                password_validation.validate_password(password)
            except ValidationError as error:
                self.add_error("password1", error)
        data["password"] = password
        return data


class FacilitatorForm(AgentForm):
    username = forms.CharField(label=gettext_lazy("Nom d'utilisateur"), max_length=150)

    def clean_username(self):
        username = self.cleaned_data["username"]
        if Facilitator.objects.filter(username=username).exists():
            raise ValidationError(gettext("Ce nom d'utilisateur est déjà utilisé."))
        return username

    def get_assigned(self, ids):
        levels = get_levels()
        if any(id not in levels for id in ids):
            raise ValidationError(gettext("Une localité n'existe plus."))
        return with_parents(ids)

    def clean(self):
        data = super().clean()
        self.check_level_of_role(data)
        return data


class UpdateFacilitatorForm(AgentForm):
    active = forms.BooleanField(
        required=False,
        label=gettext_lazy("Compte actif"),
        help_text=gettext_lazy(
            "Un compte désactivé ne peut plus se connecter. Un téléphone déjà "
            "connecté continue d'envoyer son travail."
        ),
    )

    def __init__(self, *args, agent, agent_doc, **kwargs):
        self.agent = agent
        self.agent_doc = agent_doc
        kwargs["initial"] = {
            **{k: agent_doc.get(k) for k in ("name", "email", "phone", "sex")},
            "role": agent.role,
            "active": agent.active,
            "administrative_levels": agent_doc.get("administrative_levels") or [],
        }
        super().__init__(*args, **kwargs)
        for name in ("password1", "password2"):
            self.fields[name].required = False
        self.fields["password1"].label = gettext("Nouveau mot de passe")
        self.fields["password1"].help_text = gettext("Laisser vide pour le garder.")
        self.fields["role"].help_text = gettext(
            "Le rôle ne peut changer que si l'agent n'a commencé aucune tâche."
        )

    def get_assigned(self, ids):
        # a locality already given is kept as it is, even if it has been removed
        levels = get_levels()
        assigned = {
            str(level["id"]): level
            for level in self.agent_doc.get("administrative_levels") or []
        }
        if any(id not in levels and id not in assigned for id in ids):
            raise ValidationError(gettext("Une localité n'existe plus."))
        return [assigned.get(id) or {"name": levels[id].name, "id": id} for id in ids]

    def clean(self):
        data = super().clean()
        role = data.get("role")
        if role and role != self.agent.role:
            self.check_level_of_role(data)
            if has_started(self.agent):
                self.add_error(
                    "role",
                    gettext(
                        "Cet agent a déjà travaillé : son rôle ne peut plus changer."
                    ),
                )
        return data


class ImportAgentsForm(forms.Form):
    role = forms.ChoiceField(
        label=gettext_lazy("Rôle"), choices=AGENT_ROLE, initial=AGENT_ROLE.FC
    )
    file = forms.FileField(label=gettext_lazy("Fichier Excel (.xlsx)"))

    def clean_file(self):
        file = self.cleaned_data["file"]
        if file.size > 2 * 1024 * 1024:
            raise ValidationError(gettext("Ce fichier dépasse 2 Mo."))
        return file


class FilterFacilitatorForm(LevelFilterForm):
    role = forms.ChoiceField(
        required=False,
        label=gettext_lazy("Rôle"),
        choices=[("", gettext_lazy("Tous les rôles"))]
        + [(role, role) for role, _ in AGENT_ROLE_CH[1:]],
    )
