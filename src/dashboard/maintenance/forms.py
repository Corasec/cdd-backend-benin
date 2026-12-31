from django import forms
from django.contrib.auth.password_validation import validate_password
from django.utils.translation import gettext, gettext_lazy

from authentication.models import Facilitator
from dashboard.agents import LEVEL_OF_ROLE, get_agent_doc, working_level_ids
from dashboard.statistics import get_levels, real_agents
from process_manager.models import Task


class AgentChoice:
    def label_from_instance(self, agent):
        name = f" - {agent.fullname}" if agent.fullname else ""
        return f"{agent.username} ({agent.role}){name}"


class AgentField(AgentChoice, forms.ModelChoiceField):
    pass


class AgentsField(AgentChoice, forms.ModelMultipleChoiceField):
    pass


def all_agents():
    return Facilitator.objects.order_by("username")


def all_tasks():
    return Task.objects.select_related("phase", "activity").order_by(
        "phase__order", "activity__order", "order"
    )


class AgentsForm(forms.Form):
    agents = AgentsField(
        label=gettext_lazy("Agents"),
        queryset=None,
        required=False,
        help_text=gettext_lazy(
            "Vide : tous les agents, sauf les comptes de test et de formation."
        ),
    )
    tasks = forms.ModelMultipleChoiceField(queryset=None, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["agents"].queryset = all_agents()
        self.fields["tasks"].queryset = all_tasks()


class CompleteTasksForm(AgentsForm):
    update = forms.BooleanField(
        required=False,
        label=gettext_lazy(
            "Mettre aussi à jour les tâches existantes (noms, formulaires, pièces)"
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tasks"].label = gettext("Seulement ces tâches")
        self.fields["tasks"].help_text = gettext(
            "Vide : toutes les tâches du rôle de l'agent."
        )


class ReopenTasksForm(AgentsForm):
    absent = forms.BooleanField(
        required=False,
        label=gettext_lazy(
            "Rouvrir aussi les tâches dont une pièce obligatoire n'a jamais été jointe"
        ),
        help_text=gettext_lazy(
            "Beaucoup de tâches. Les pièces facultatives, par exemple « Si… », ne comptent pas."
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tasks"].label = gettext("Sauf ces tâches")
        self.fields["tasks"].help_text = gettext(
            "Par exemple celles où une pièce est facultative."
        )


class RepairFormsForm(forms.Form):
    TEST, ALL = "test", "all"

    scope = forms.ChoiceField(
        label=gettext_lazy("Pour qui"),
        choices=[
            (
                TEST,
                gettext_lazy(
                    "Comptes de test et de formation seulement, pour vérifier"
                ),
            ),
            (ALL, gettext_lazy("Modèles des tâches et tous les agents")),
        ],
        help_text=gettext_lazy(
            "Commencez par les comptes de test et regardez le résultat sur un "
            "téléphone."
        ),
    )
    completed = forms.BooleanField(
        required=False,
        label=gettext_lazy("Corriger aussi les tâches déjà terminées"),
        help_text=gettext_lazy(
            "Sans cette option, seules les tâches à faire sont renvoyées aux "
            "téléphones."
        ),
    )


def level_choices():
    """The localities where agents work, with their commune."""
    levels = get_levels()
    return [("", "")] + [
        (level.id, levels.full_name(level))
        for level_type in dict.fromkeys(LEVEL_OF_ROLE.values())
        for level in levels.of_type(level_type)
    ]


class CorrectLevelForm(forms.Form):
    agent = AgentField(label=gettext_lazy("Agent"), queryset=None, empty_label="")
    wrong = forms.ChoiceField(label=gettext_lazy("Localité reçue par erreur"))
    right = forms.ChoiceField(
        label=gettext_lazy("Localité où l'agent a réellement travaillé")
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["agent"].queryset = all_agents()
        for name in ("wrong", "right"):
            self.fields[name].choices = level_choices()

    def clean(self):
        data = super().clean()
        agent, wrong, right = (data.get(k) for k in ("agent", "wrong", "right"))
        levels = get_levels()
        if agent and wrong and right:
            if levels[wrong].type != LEVEL_OF_ROLE.get(agent.role):
                self.add_error(
                    "wrong", gettext("Cette localité n'est pas confiée à cet agent.")
                )
            elif wrong == right or levels[right].type != levels[wrong].type:
                self.add_error(
                    "right", gettext("Choisissez une autre localité du même type.")
                )
        return data


class TransferLevelForm(forms.Form):
    source = AgentField(
        label=gettext_lazy("Agent actuel"), queryset=None, empty_label=""
    )
    level = forms.ChoiceField(label=gettext_lazy("Localité"))
    target = AgentField(
        label=gettext_lazy("Nouvel agent"),
        queryset=None,
        empty_label="",
        help_text=gettext_lazy("Il doit avoir le même rôle et un compte actif."),
    )
    without_files = forms.BooleanField(
        required=False,
        label=gettext_lazy("Continuer sans les pièces non envoyées"),
        help_text=gettext_lazy(
            "Seulement si l'ancien agent ne peut plus les envoyer, par exemple si son "
            "téléphone est perdu."
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["source"].queryset = all_agents()
        self.fields["target"].queryset = all_agents().filter(active=True)
        self.fields["level"].choices = level_choices()

    def clean(self):
        data = super().clean()
        source, target = data.get("source"), data.get("target")
        if source and data.get("level"):
            if data["level"] not in working_level_ids(
                source.role, get_agent_doc(source).get("administrative_levels") or []
            ):
                self.add_error(
                    "level", gettext("Cette localité n'est pas confiée à cet agent.")
                )
        if source and target:
            real = real_agents().filter(pk__in=[source.pk, target.pk]).count()
            if source == target or source.role != target.role:
                self.add_error(
                    "target", gettext("Choisissez un autre agent, avec le même rôle.")
                )
            elif real == 1:
                self.add_error(
                    "target",
                    gettext(
                        "Pas de transfert entre un agent et un compte de test : le "
                        "travail sortirait des statistiques, ou y entrerait."
                    ),
                )
        return data


class TrainingAccountsForm(forms.Form):
    model = AgentField(
        label=gettext_lazy("Même rôle et mêmes localités que"),
        queryset=None,
        empty_label="",
    )
    number = forms.IntegerField(
        label=gettext_lazy("Nombre de comptes"), min_value=1, max_value=50, initial=1
    )
    password = forms.CharField(
        label=gettext_lazy("Mot de passe de ces comptes"),
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text=gettext_lazy("Au moins 8 caractères, pas uniquement des chiffres."),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["model"].queryset = all_agents()

    def clean_password(self):
        password = self.cleaned_data["password"]
        validate_password(password)
        return password


class DeleteTrainingAccountsForm(forms.Form):
    agents = AgentsField(label=gettext_lazy("Comptes de formation"), queryset=None)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["agents"].queryset = all_agents().filter(training_mode=True)
