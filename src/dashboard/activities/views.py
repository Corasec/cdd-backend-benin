from django.shortcuts import get_object_or_404

from dashboard import process
from dashboard.process_forms import ActivityForm
from process_manager.models import Activity, Phase


class ActivityListView(process.ElementListView):
    template_name = "activities/list.html"
    title = "Étapes"
    active_level1 = "activities"
    breadcrumb = [{"url": "", "title": title}]
    queryset = Activity.objects.select_related("phase").order_by(
        "phase__order", "order"
    )


class Section:
    model = Activity
    section = "activities"
    section_title = "Étapes"


class CreateActivityView(Section, process.ElementCreateView):
    title = "Créer une étape"
    form_class = ActivityForm

    def prepare(self, obj):
        obj.phase = get_object_or_404(Phase, id=self.kwargs["id"])
        obj.project = obj.phase.project
        obj.total_tasks = 0
        obj.order = process.next_order(obj)


class UpdateActivityView(Section, process.ElementUpdateView):
    title = "Modifier l'étape"
    form_class = ActivityForm


class DeleteActivityView(Section, process.ElementDeleteView):
    title = "Supprimer l'étape"


class ActivityDetailView(Section, process.ElementDetailView):
    template_name = "activities/activity_detail.html"
    title = "Détail de l'étape"
    queryset = Activity.objects.select_related("phase__project")

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            tasks=self.object.task_set.order_by("order"), **kwargs
        )
