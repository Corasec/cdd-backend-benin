from django import forms

from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE
from dashboard.statistics import get_levels
from dashboard.utils import strip_accents
from process_manager.models import Activity, Phase, Task


class DiagnosticsForm(forms.Form):
    phase = forms.ChoiceField(label="")
    activity = forms.ChoiceField(label="")
    task = forms.ChoiceField(label="")

    departement = forms.ChoiceField(label="")
    commune = forms.ChoiceField(label="")
    arrondissement = forms.ChoiceField(label="")
    village = forms.ChoiceField(label="")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        levels = get_levels()
        choices = {
            "phase": Phase.objects.order_by("order"),
            "activity": Activity.objects.order_by("phase__order", "order"),
            "task": Task.objects.order_by("phase__order", "activity__order", "order"),
        }
        choices = {
            name: [("", "")] + list(queryset.values_list("id", "name"))
            for name, queryset in choices.items()
        }
        for level_type in ADMINISTRATIVE_LEVEL_TYPE.values:
            choices[strip_accents(level_type)] = levels.choices(level_type)
        for name, field in self.fields.items():
            field.choices = choices[name]
            field.widget.attrs["class"] = name
