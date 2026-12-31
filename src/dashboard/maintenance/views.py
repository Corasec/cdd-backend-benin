from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.utils.translation import gettext, gettext_lazy
from django.views import generic

from authentication.permissions import AdminPermissionRequiredMixin
from dashboard.maintenance import runs
from dashboard.maintenance.commands import COMMANDS
from dashboard.mixins import PageMixin
from dashboard.models import MaintenanceRun

LIST_URL = reverse_lazy("dashboard:maintenance:list")
RUN_URL = "dashboard:maintenance:run"


class MaintenanceMixin(PageMixin, AdminPermissionRequiredMixin):
    active_level1 = "maintenance"


class CommandListView(MaintenanceMixin, generic.ListView):
    template_name = "maintenance/list.html"
    title = gettext_lazy("Entretien")
    breadcrumb = [{"url": "", "title": title}]
    paginate_by = 20
    # the details are only needed in the page of a run
    queryset = MaintenanceRun.objects.all()

    def get_queryset(self):
        runs.stop_abandoned()
        return super().get_queryset()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        for run in context["object_list"]:
            run.title = COMMANDS[run.command].title
        return {**context, "commands": COMMANDS.values()}


class CommandMixin(MaintenanceMixin):
    @property
    def command(self):
        try:
            return COMMANDS[self.kwargs["key"]]
        except KeyError:
            raise Http404

    @property
    def title(self):
        return self.command.title

    @property
    def breadcrumb(self):
        return [
            {"url": LIST_URL, "title": gettext("Entretien")},
            {"url": "", "title": self.title},
        ]


class StartTrialView(CommandMixin, generic.FormView):
    template_name = "maintenance/form.html"

    def get(self, request, *args, **kwargs):
        if self.command.form_class is None:
            return redirect(LIST_URL)
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        if self.command.form_class is None:
            return self.start({})
        return super().post(request, *args, **kwargs)

    def get_initial(self):
        # other pages link to a command with some fields already chosen
        return self.request.GET.dict()

    def get_form_class(self):
        return self.command.form_class

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "command": self.command}

    def form_valid(self, form):
        return self.start(self.command.get_options(form), self.command.summary(form))

    def start(self, options, summary=""):
        run = runs.start_trial(self.command, self.request.user, options, summary)
        return redirect(RUN_URL, run.pk)


class RunView(CommandMixin, generic.DetailView):
    template_name = "maintenance/run.html"
    model = MaintenanceRun
    context_object_name = "run"

    @property
    def command(self):
        return COMMANDS[self.object.command]

    def get_object(self, queryset=None):
        runs.stop_abandoned()
        return super().get_object(queryset)

    def get_context_data(self, **kwargs):
        run, user = self.object, self.request.user
        return {
            **super().get_context_data(**kwargs),
            "command": self.command,
            "refusal": runs.refusal(run, user) if run.is_trial else None,
            # another administrator only reads the progress
            "drives": run.status == run.RUNNING and run.user_id == user.pk,
        }


class StepView(MaintenanceMixin, generic.View):
    http_method_names = ["post"]

    def post(self, request, pk):
        get_object_or_404(MaintenanceRun, pk=pk, user=request.user)
        run = runs.step(pk)
        return JsonResponse(
            {
                "running": run.status == run.RUNNING,
                "treated": run.treated,
                "size": run.size,
                "changes": run.changes,
            }
        )


class ExecuteView(MaintenanceMixin, generic.View):
    http_method_names = ["post"]

    def post(self, request, pk):
        trial = get_object_or_404(MaintenanceRun, pk=pk)
        try:
            run = runs.execute(trial, request.user)
        except runs.RunError as error:
            messages.error(request, str(error), extra_tags="danger")
            return redirect(RUN_URL, pk)
        return redirect(RUN_URL, run.pk)
