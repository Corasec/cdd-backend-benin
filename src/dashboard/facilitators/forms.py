from django import forms
from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from authentication.models import Facilitator
from dashboard.statistics import MAX_DOCUMENTS, get_levels
from dashboard.utils import strip_accents
from no_sql_client import NoSQLClient
from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE, AGENT_ROLE, AGENT_ROLE_CH
from dashboard.agents import (
    LEVEL_OF_ROLE,
    has_started,
    with_parents,
    working_level_ids,
)


class FilterTaskForm(forms.Form):
    administrative_level = forms.ChoiceField()
    phase = forms.ChoiceField()
    activity = forms.ChoiceField()
    task = forms.ChoiceField()

    def __init__(self, *args, **kwargs):
        facilitator_db_name = kwargs["initial"]["facilitator_db_name"]
        super().__init__(*args, **kwargs)
        facilitator = get_object_or_404(Facilitator, no_sql_db_name=facilitator_db_name)

        # the names come from the documents of the agent: the list is filtered with them
        docs = (
            NoSQLClient()
            .get_db(facilitator_db_name)
            .get_query_result(
                {"type": {"$in": ["facilitator", "phase", "activity", "task"]}},
                fields=[
                    "_id",
                    "type",
                    "name",
                    "order",
                    "phase_id",
                    "phase_name",
                    "activity_name",
                    "administrative_levels",
                ],
                raw_result=True,
                limit=MAX_DOCUMENTS,
            )["docs"]
        )
        by_type = {"facilitator": [], "phase": [], "activity": [], "task": []}
        for doc in docs:
            by_type[doc["type"]].append(doc)

        phases = {doc["name"]: (doc["order"],) for doc in by_type["phase"]}
        phase_orders = {doc["_id"]: (doc["order"],) for doc in by_type["phase"]}
        activities = {
            doc["name"]: phase_orders.get(doc["phase_id"], (0,)) + (doc["order"],)
            for doc in by_type["activity"]
        }
        tasks = {
            doc["name"]: phases.get(doc["phase_name"], (0,))
            + activities.get(doc["activity_name"], (0, 0))[-1:]
            + (doc["order"],)
            for doc in by_type["task"]
        }
        for field, names in [
            ("phase", phases),
            ("activity", activities),
            ("task", tasks),
        ]:
            self.fields[field].widget.choices = [("", "")] + [
                (name, name) for name in sorted(names, key=names.get)
            ]

        levels = get_levels()
        assigned = {
            level["id"]: level["name"]
            for doc in by_type["facilitator"][:1]
            for level in doc["administrative_levels"]
            if str(level["id"]) in levels
            and levels[str(level["id"])].type == LEVEL_OF_ROLE.get(facilitator.role)
        }
        self.fields["administrative_level"].widget.choices = [("", "")] + sorted(
            assigned.items(), key=lambda item: item[1]
        )


def set_first_level(form):
    """The departments, first of the lists used to choose a locality."""
    level_type = ADMINISTRATIVE_LEVEL_TYPE.DÉPARTEMENT
    field = form.fields["administrative_level"]
    field.label = level_type.upper()
    field.choices = get_levels().choices(level_type)
    field.widget.attrs["class"] = "region"
    form.fields["administrative_levels"].widget.attrs["class"] = "hidden"


class AgentForm(forms.Form):
    """Fields common to the creation and to the edit pages."""

    name = forms.CharField(label="Nom et prénoms")
    email = forms.EmailField(required=False, label="E-mail")
    phone = forms.CharField(required=False, label="Téléphone")
    sex = forms.ChoiceField(label="Genre", choices=(("M.", "M."), ("Mme", "Mme")))
    role = forms.ChoiceField(label="Rôle", choices=AGENT_ROLE, initial=AGENT_ROLE.FC)
    password1 = forms.CharField(
        label="Mot de passe",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text=password_validation.password_validators_help_text_html(),
    )
    password2 = forms.CharField(
        label="Confirmation du mot de passe",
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
            raise ValidationError("Choisissez au moins une localité.")
        try:
            ids = list(dict.fromkeys(str(level["id"]) for level in value))
        except (KeyError, TypeError) as error:
            raise ValidationError("La liste des localités est illisible.") from error
        return self.get_assigned(ids)

    def get_assigned(self, ids):
        raise NotImplementedError

    def check_level_of_role(self, data):
        role, assigned = data.get("role"), data.get("administrative_levels")
        if role and assigned and not working_level_ids(role, assigned):
            self.add_error(
                "administrative_level",
                f"Un agent {role} doit avoir au moins un niveau « "
                f"{LEVEL_OF_ROLE[role]} ».",
            )

    def clean(self):
        data = super().clean()
        password = data.get("password1")
        if password != data.get("password2"):
            self.add_error("password2", "Les deux mots de passe sont différents.")
        elif password:
            try:
                password_validation.validate_password(password)
            except ValidationError as error:
                self.add_error("password1", error)
        data["password"] = password
        return data


class FacilitatorForm(AgentForm):
    username = forms.CharField(label="Nom d'utilisateur", max_length=150)

    def clean_username(self):
        username = self.cleaned_data["username"]
        if Facilitator.objects.filter(username=username).exists():
            raise ValidationError("Ce nom d'utilisateur est déjà utilisé.")
        return username

    def get_assigned(self, ids):
        levels = get_levels()
        if any(id not in levels for id in ids):
            raise ValidationError("Une localité n'existe plus.")
        return with_parents(ids)

    def clean(self):
        data = super().clean()
        self.check_level_of_role(data)
        return data


class UpdateFacilitatorForm(AgentForm):
    active = forms.BooleanField(
        required=False,
        label="Compte actif",
        help_text="Un compte désactivé ne peut plus se connecter. Un téléphone déjà "
        "connecté continue d'envoyer son travail.",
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
        self.fields["password1"].label = "Nouveau mot de passe"
        self.fields["password1"].help_text = "Laisser vide pour le garder."
        self.fields["role"].help_text = (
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
            raise ValidationError("Une localité n'existe plus.")
        return [assigned.get(id) or {"name": levels[id].name, "id": id} for id in ids]

    def clean(self):
        data = super().clean()
        role = data.get("role")
        if role and role != self.agent.role:
            self.check_level_of_role(data)
            if has_started(self.agent):
                self.add_error(
                    "role",
                    "Cet agent a déjà travaillé : son rôle ne peut plus changer.",
                )
        return data


class ImportAgentsForm(forms.Form):
    role = forms.ChoiceField(label="Rôle", choices=AGENT_ROLE, initial=AGENT_ROLE.FC)
    file = forms.FileField(label="Fichier Excel (.xlsx)")

    def clean_file(self):
        file = self.cleaned_data["file"]
        if file.size > 2 * 1024 * 1024:
            raise ValidationError("Ce fichier dépasse 2 Mo.")
        return file


class FilterFacilitatorForm(forms.Form):
    departement = forms.ChoiceField()
    commune = forms.ChoiceField()
    arrondissement = forms.ChoiceField()
    village = forms.ChoiceField()
    role = forms.ChoiceField()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        levels = get_levels()
        for level_type in ADMINISTRATIVE_LEVEL_TYPE.values:
            field = self.fields[strip_accents(level_type)]
            field.widget.choices = levels.choices(level_type)

        self.fields["role"].widget.choices = AGENT_ROLE_CH
