from django import forms
from django.utils.translation import gettext, gettext_lazy

from process_manager.models import Activity, Phase, Project, Task


class ElementForm(forms.ModelForm):
    def clean_name(self):
        name = self.cleaned_data["name"]
        if "name" in self.changed_data:
            others = self._meta.model.objects.filter(name=name)
            if others.exclude(pk=self.instance.pk).exists():
                raise forms.ValidationError(gettext("Ce nom est déjà utilisé."))
        return name


LABELS = {
    "name": gettext_lazy("Nom"),
    "description": gettext_lazy("Description"),
    "manager_role": gettext_lazy("Responsable"),
}


class ProjectForm(ElementForm):
    class Meta:
        model = Project
        fields = ["name", "description"]
        labels = LABELS


class PhaseForm(ElementForm):
    class Meta:
        model = Phase
        fields = ["name", "description"]
        labels = LABELS


class ActivityForm(ElementForm):
    class Meta:
        model = Activity
        fields = ["name", "description"]
        labels = LABELS


class TaskForm(ElementForm):
    class Meta:
        model = Task
        fields = ["name", "description", "manager_role"]
        labels = LABELS
