"""Filters that depend on each other: department > ... > village, phase > step > task.

Every choice carries the value of its parent; static/js/filters.js keeps the lists
consistent in the browser.
"""

from django import forms
from django.utils.translation import gettext_lazy

from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE
from dashboard.statistics import get_levels
from dashboard.utils import strip_accents
from process_manager.models import Activity, Phase, Task

LEVEL_LABELS = {
    "departement": gettext_lazy("Tous les départements"),
    "commune": gettext_lazy("Toutes les communes"),
    "arrondissement": gettext_lazy("Tous les arrondissements"),
    "village": gettext_lazy("Tous les villages"),
}
PROCESS_LABELS = {
    "phase": gettext_lazy("Toutes les phases"),
    "activity": gettext_lazy("Toutes les étapes"),
    "task": gettext_lazy("Toutes les tâches"),
}
NAMES = {
    "departement": gettext_lazy("Département"),
    "commune": gettext_lazy("Commune"),
    "arrondissement": gettext_lazy("Arrondissement"),
    "village": gettext_lazy("Village"),
    "phase": gettext_lazy("Phase"),
    "activity": gettext_lazy("Étape"),
    "task": gettext_lazy("Tâche"),
}


class CascadeSelect(forms.Select):
    """`links`: [(value, label, value of the parent)]."""

    parent_field = None
    links = ()

    def set_links(self, links, empty_label, parent_field=None):
        self.links = list(links)
        self.parent_field = parent_field
        if parent_field:
            self.attrs["data-parent"] = parent_field
        self.choices = [("", empty_label)] + [link[:2] for link in self.links]

    def create_option(self, name, value, label, selected, index, **kwargs):
        option = super().create_option(name, value, label, selected, index, **kwargs)
        # the first option is the empty one
        if self.parent_field and index:
            option["attrs"]["data-parent"] = str(self.links[index - 1][2])
        return option


def cascade_field(name):
    return forms.ChoiceField(required=False, label=NAMES[name], widget=CascadeSelect)


def set_cascade(form, links, labels):
    """`links`: {field: links}, from the first list to the last one."""
    parent = None
    for name, values in links.items():
        field = form.fields[name]
        field.widget.set_links(values, labels[name], parent)
        field.choices = field.widget.choices
        parent = name


class LevelFilterForm(forms.Form):
    departement = cascade_field("departement")
    commune = cascade_field("commune")
    arrondissement = cascade_field("arrondissement")
    village = cascade_field("village")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        levels = get_levels()
        set_cascade(
            self,
            {
                strip_accents(level_type): [
                    (level.id, level.name, level.parent_id)
                    for level in levels.of_type(level_type)
                ]
                for level_type in ADMINISTRATIVE_LEVEL_TYPE.values
            },
            LEVEL_LABELS,
        )

    @property
    def level_id(self):
        """The smallest locality chosen, or None."""
        return last_value(self.cleaned_data, LEVEL_LABELS)


class ProcessFilterForm(forms.Form):
    phase = cascade_field("phase")
    activity = cascade_field("activity")
    task = cascade_field("task")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        querysets = {
            "phase": Phase.objects.order_by("order").values_list("id", "name", "id"),
            "activity": Activity.objects.order_by("phase__order", "order").values_list(
                "id", "name", "phase_id"
            ),
            "task": Task.objects.order_by(
                "phase__order", "activity__order", "order"
            ).values_list("id", "name", "activity_id"),
        }
        links = {name: rows for name, rows in querysets.items() if name in self.fields}
        set_cascade(self, links, PROCESS_LABELS)

    def get_task_ids(self):
        """The tasks chosen, or None without a filter."""
        filters = {
            lookup: self.cleaned_data[name]
            for name, lookup in [
                ("phase", "phase_id"),
                ("activity", "activity_id"),
                ("task", "id"),
            ]
            if self.cleaned_data.get(name)
        }
        if not filters:
            return None
        return set(Task.objects.filter(**filters).values_list("id", flat=True))

    def get_names(self):
        """[(label, name)] of the phase, step and task chosen."""
        return [
            (NAMES[name], dict(self.fields[name].choices)[int(self.cleaned_data[name])])
            for name in PROCESS_LABELS
            if self.cleaned_data.get(name)
        ]


def last_value(data, names):
    return next((data[name] for name in reversed(names) if data.get(name)), None)
