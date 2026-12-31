from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext_lazy
from django.views import generic

from dashboard import process
from dashboard.filters import ProcessFilterForm
from dashboard.mixins import AJAXRequestMixin, PageMixin
from dashboard.process_forms import TaskForm
from no_sql_client import NoSQLClient
from process_manager.models import Activity, Task
from process_manager.task_forms import describe_form


class TaskFilterForm(ProcessFilterForm):
    task = None  # the results are the tasks


class TaskListView(PageMixin, LoginRequiredMixin, generic.TemplateView):
    template_name = "tasks/list.html"
    title = gettext_lazy("Tâches")
    active_level1 = "activities"
    breadcrumb = [{"url": "", "title": title}]

    def get_context_data(self, **kwargs):
        form = TaskFilterForm(initial=self.request.GET.dict())
        return super().get_context_data(form=form, **kwargs)


class TaskResultsView(AJAXRequestMixin, LoginRequiredMixin, generic.ListView):
    template_name = "tasks/results.html"
    context_object_name = "tasks"

    def get_queryset(self):
        form = TaskFilterForm(self.request.GET)
        if not form.is_valid():
            raise Http404
        tasks = Task.objects.select_related("phase", "activity").order_by(
            "phase__order", "activity__order", "order"
        )
        ids = form.get_task_ids()
        if ids is not None:
            tasks = tasks.filter(pk__in=ids)
        return tasks.filter(name__icontains=self.request.GET.get("q", "").strip())


class Section:
    model = Task
    section = "tasks"
    section_title = gettext_lazy("Tâches")
    menu = "activities"


class CreateTaskView(Section, process.ElementCreateView):
    title = gettext_lazy("Créer une tâche")
    form_class = TaskForm

    def prepare(self, obj):
        obj.activity = get_object_or_404(Activity, id=self.kwargs["id"])
        obj.phase = obj.activity.phase
        obj.project = obj.phase.project
        obj.form = []
        obj.order = process.next_order(obj)


class UpdateTaskView(Section, process.ElementUpdateView):
    title = gettext_lazy("Modifier la tâche")
    form_class = TaskForm


class DeleteTaskView(Section, process.ElementDeleteView):
    title = gettext_lazy("Supprimer la tâche")


class TaskDetailView(Section, process.ElementDetailView):
    template_name = "tasks/task_detail.html"
    title = gettext_lazy("Détail de la tâche")
    queryset = Task.objects.select_related("activity__phase__project")

    def get_context_data(self, **kwargs):
        # the form and the files are written in CouchDB only
        try:
            doc = NoSQLClient().get_db("process_design")[self.object.couch_id]
        except KeyError:
            doc = {}
        return super().get_context_data(
            fields=describe_form(self.object.form or doc.get("form")),
            files=[file.get("name") for file in doc.get("attachments") or [] if file],
            missing=not doc,
            **kwargs,
        )
