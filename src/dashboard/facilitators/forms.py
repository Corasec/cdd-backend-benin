from django import forms
from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _
from django.shortcuts import get_object_or_404
from authentication.models import Facilitator
from dashboard.statistics import MAX_DOCUMENTS, get_levels
from dashboard.utils import strip_accents
from no_sql_client import NoSQLClient
from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE, AGENT_ROLE, AGENT_ROLE_CH


# where each role works
LEVEL_OF_ROLE = {
    AGENT_ROLE.FC: ADMINISTRATIVE_LEVEL_TYPE.VILLAGE,
    AGENT_ROLE.SC: ADMINISTRATIVE_LEVEL_TYPE.ARRONDISSEMENT,
    AGENT_ROLE.FT: ADMINISTRATIVE_LEVEL_TYPE.ARRONDISSEMENT,
    AGENT_ROLE.FGB: ADMINISTRATIVE_LEVEL_TYPE.COMMUNE,
    AGENT_ROLE.ACSDCC: ADMINISTRATIVE_LEVEL_TYPE.DÉPARTEMENT,
}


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
        for field, names in [("phase", phases), ("activity", activities), ("task", tasks)]:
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


class FacilitatorForm(forms.Form):
    error_messages = {
        "password_mismatch": _("The two password fields didn't match."),
        "duplicated_username": _(
            "A facilitator with that username is already registered."
        ),
        "administrative_level_required": _(
            "At least one administrative level is required."
        ),
    }
    name = forms.CharField(label=_("Name"))
    email = forms.EmailField(required=False)
    phone = forms.CharField(required=False, label=_("Phone"))
    username = forms.CharField(label=_("Username"))
    password1 = forms.CharField(
        label=_("Password"),
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text=password_validation.password_validators_help_text_html(),
    )
    password2 = forms.CharField(
        label=_("Password confirmation"),
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        strip=False,
        help_text=_("Enter the same password as before, for verification."),
    )
    administrative_level = forms.ChoiceField()
    administrative_levels = forms.JSONField(label="", required=False)
    sex = forms.ChoiceField(label="Genre", choices=(("M.", "M."), ("Mme", "Mme")))
    role = forms.ChoiceField(label="Rôle", choices=AGENT_ROLE)

    def clean_password2(self):
        password1 = self.cleaned_data.get("password1")
        password2 = self.cleaned_data.get("password2")
        if password1 and password2 and password1 != password2:
            raise ValidationError(
                self.error_messages["password_mismatch"],
                code="password_mismatch",
            )
        return password2

    def _post_clean(self):
        super()._post_clean()
        # Validate the password after self.instance is updated with form data
        # by super().
        password = self.cleaned_data.get("password2")
        if password:
            try:
                password_validation.validate_password(password)
            except ValidationError as error:
                self.add_error("password2", error)

    def clean_username(self):
        username = self.cleaned_data["username"]
        if Facilitator.objects.filter(username=username).exists():
            self.add_error("username", self.error_messages["duplicated_username"])
        return username

    def clean(self):
        administrative_levels = self.cleaned_data["administrative_levels"]
        if not administrative_levels:
            raise forms.ValidationError(
                self.error_messages["administrative_level_required"]
            )
        return super().clean()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        set_first_level(self)
        self.initial["role"] = AGENT_ROLE.FC


class UpdateFacilitatorForm(forms.ModelForm):
    error_messages = {
        "duplicated_username": _(
            "A facilitator with that username is already registered."
        ),
        "administrative_level_required": _(
            "At least one administrative level is required."
        ),
    }

    email = forms.EmailField(required=False)
    phone = forms.CharField(required=False)
    name = forms.CharField(required=False)
    # username = forms.CharField(label=_("Username"), required=False)
    administrative_level = forms.ChoiceField(required=False)
    administrative_levels = forms.JSONField(label="", required=False)
    sex = forms.ChoiceField(label="Genre", choices=(("M.", "M."), ("Mme", "Mme")))
    # role = forms.ChoiceField(label="Rôle", choices=AGENT_ROLE)

    def clean_username(self):
        username = self.cleaned_data["username"]
        if Facilitator.objects.filter(username=username).exists():
            self.add_error("username", self.error_messages["duplicated_username"])
        return username

    def clean(self):
        administrative_levels = self.cleaned_data["administrative_levels"]
        if not administrative_levels:
            raise forms.ValidationError(
                self.error_messages["administrative_level_required"]
            )
        return super().clean()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        set_first_level(self)

    class Meta:
        model = Facilitator
        fields = []  # specify the fields to be displayed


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


class FacilitatorRoleForm(forms.ModelForm):
    class Meta:
        model = Facilitator
        fields = ["role"]
