from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render

from dashboard import process
from dashboard.process_forms import TaskForm
from process_manager.models import Activity, Task


class TaskListView(process.ElementListView):
    template_name = "tasks/list.html"
    title = "Tâches"
    active_level1 = "tasks"
    breadcrumb = [{"url": "", "title": title}]


class TaskListTableView(process.ElementTableView):
    template_name = "tasks/task_list.html"
    context_object_name = "tasks"
    queryset = Task.objects.select_related("project", "phase", "activity__phase")


class Section:
    model = Task
    section = "tasks"
    section_title = "Tâches"


class CreateTaskView(Section, process.ElementCreateView):
    title = "Créer une tâche"
    form_class = TaskForm

    def prepare(self, obj):
        obj.activity = get_object_or_404(Activity, id=self.kwargs["id"])
        obj.phase = obj.activity.phase
        obj.project = obj.phase.project
        obj.form = []
        obj.order = process.next_order(obj)


class UpdateTaskView(Section, process.ElementUpdateView):
    title = "Modifier la tâche"
    form_class = TaskForm


class DeleteTaskView(Section, process.ElementDeleteView):
    title = "Supprimer la tâche"


@login_required
def task_detail_view(request, id):
    return render(
        request, "tasks/task_detail.html", {"task": get_object_or_404(Task, id=id)}
    )
