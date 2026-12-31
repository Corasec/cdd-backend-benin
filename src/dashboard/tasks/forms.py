from django import forms
from django.utils.translation import gettext_lazy as _

from process_manager.models import Task
from cdd.constants import AGENT_ROLE


class TaskForm(forms.Form):
    error_messages = {
        "duplicated_task": _("An Task with this name is already registered."),
    }
    name = forms.CharField(label="Nom")
    description = forms.CharField(widget=forms.Textarea)
    manager_role = forms.ChoiceField(
        label="Responsable", choices=AGENT_ROLE, initial=AGENT_ROLE.FC
    )

    def _post_clean(self):
        super()._post_clean()

    def clean_name(self):
        name = self.cleaned_data["name"]
        if Task.objects.filter(name=name).exists():
            self.add_error("name", self.error_messages["duplicated_task"])
        return name

    def clean(self):
        return super().clean()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)


class UpdateTaskForm(forms.ModelForm):
    name = forms.CharField(label="Nom")
    description = forms.CharField(widget=forms.Textarea)
    manager_role = forms.ChoiceField(label="Responsable", choices=AGENT_ROLE)

    def clean(self):
        return super().clean()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    class Meta:
        model = Task
        fields = [
            "name",
            "description",
            "manager_role",
        ]  # specify the fields to be displayed
