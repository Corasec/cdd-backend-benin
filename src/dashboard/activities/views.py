from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render

from dashboard import process
from dashboard.process_forms import ActivityForm
from process_manager.models import Activity, Phase


class ActivityListView(process.ElementListView):
    template_name = "activities/list.html"
    title = "Étapes"
    active_level1 = "activities"
    breadcrumb = [{"url": "", "title": title}]


class ActivityListTableView(process.ElementTableView):
    template_name = "activities/activity_list.html"
    context_object_name = "activities"
    queryset = Activity.objects.select_related("phase__project")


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


@login_required
def activity_detail_view(request, id):
    activity = get_object_or_404(Activity, id=id)
    tasks = activity.task_set.order_by("order")
    return render(
        request,
        "activities/activity_detail.html",
        {"activity": activity, "tasks": tasks},
    )
