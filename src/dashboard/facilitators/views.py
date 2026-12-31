from django.contrib import messages
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy
from django.views import generic

from process_manager.models import Phase, Activity
from authentication.models import Facilitator
from dashboard.facilitators import imports
from dashboard.facilitators.forms import (
    ImportAgentsForm,
    FacilitatorForm,
    FilterTaskForm,
    UpdateFacilitatorForm,
    FilterFacilitatorForm,
)
from dashboard import statistics
from dashboard.agents import (
    LEVEL_OF_ROLE,
    AgentError,
    create_agent,
    update_agent,
)
from dashboard.activity import bars, get_activities
from dashboard.mixins import AJAXRequestMixin, PageMixin
from no_sql_client import NoSQLClient
from authentication.permissions import (
    AdminPermissionRequiredMixin,
    admin_required,
)
from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE
from django.core.files.storage import default_storage
from django.http import FileResponse, HttpResponse, JsonResponse
from django.views.decorators.http import require_POST
from botocore.exceptions import BotoCoreError, ClientError
from attachments.utils import get_proof_of_work_key
import logging
import posixpath
from collections import Counter

logger = logging.getLogger(__name__)

LEVEL_FIELDS = ("village", "arrondissement", "commune", "departement")
COVERED_LEVELS = (
    ADMINISTRATIVE_LEVEL_TYPE.VILLAGE,
    ADMINISTRATIVE_LEVEL_TYPE.ARRONDISSEMENT,
)

# proofs of work displayed in the browser (not `mimetypes`: it depends on the system)
INLINE_CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".heic": "image/heic",
    ".bmp": "image/bmp",
    ".pdf": "application/pdf",
}


def get_agent_activity(agent):
    """Activity of one agent, always up to date (for its own page)."""
    data = {agent.no_sql_db_name: statistics.read_agent(agent)}
    return get_activities([agent], data)[agent.no_sql_db_name]


class FacilitatorListView(PageMixin, LoginRequiredMixin, generic.ListView):
    model = Facilitator
    queryset = Facilitator.objects.all()
    template_name = "facilitators/list.html"
    context_object_name = "facilitators"
    title = gettext_lazy("Facilitators")
    active_level1 = "facilitators"
    breadcrumb = [
        {"url": "", "title": title},
    ]

    def get_queryset(self):
        return super().get_queryset()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["form"] = FilterFacilitatorForm()
        context["is_training"] = bool(self.request.GET.get("training", "0") != "0")
        context["is_develop"] = bool(self.request.GET.get("develop", "0") != "0")
        user = self.request.user
        is_admin = user.is_superuser or user.groups.filter(name="Admin").exists()
        context["is_admin"] = is_admin

        return context


class FacilitatorMixin:
    doc = None
    obj = None
    facilitator_db = None
    facilitator_db_name = None

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        nsc = NoSQLClient()
        try:
            self.facilitator_db_name = kwargs["id"]
            self.facilitator_db = nsc.get_db(self.facilitator_db_name)
            query_result = self.facilitator_db.get_query_result(
                {"type": "facilitator"}
            )[:]
            self.doc = self.facilitator_db[query_result[0]["_id"]]
            self.obj = get_object_or_404(Facilitator, no_sql_db_name=kwargs["id"])
        except Exception:
            logger.warning("Page unavailable", exc_info=True)
            raise Http404
        return super().dispatch(request, *args, **kwargs)


class FacilitatorListTableView(LoginRequiredMixin, generic.ListView):
    template_name = "facilitators/facilitator_list.html"
    context_object_name = "facilitators"

    def get_results(self):
        params = self.request.GET
        facilitators = Facilitator.objects.filter(
            develop_mode=params.get("is_develop") == "True",
            training_mode=params.get("is_training") == "True",
        )
        if params.get("id_role"):
            facilitators = facilitators.filter(role=params["id_role"])
        facilitators = list(facilitators)
        data = statistics.get_agents_data(facilitators)

        # only one locality is selected at a time
        level_id = next(
            (
                params[f"id_{field}"]
                for field in LEVEL_FIELDS
                if params.get(f"id_{field}")
            ),
            None,
        )
        if level_id:
            levels = statistics.get_levels()
            # an agent also has the parents of its localities: only the levels
            # where the agents work tell who covers the zone
            zone = {
                id
                for id in levels.zone(level_id)
                if id in levels and levels[id].type in COVERED_LEVELS
            }
            facilitators = [
                f for f in facilitators if zone & data[f.no_sql_db_name].level_ids
            ]

        activities = get_activities(facilitators, data)
        for facilitator in facilitators:
            agent = data[facilitator.no_sql_db_name]
            facilitator.last_day = activities[facilitator.no_sql_db_name].last_day
            facilitator.task_completion_status = (
                agent.progress.percentage if agent.available else None
            )
        return facilitators

    def get_queryset(self):
        return self.get_results()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        is_admin = user.is_superuser or user.groups.filter(name="Admin").exists()
        context["is_admin"] = is_admin
        return context


class FacilitatorDetailView(
    FacilitatorMixin, PageMixin, LoginRequiredMixin, generic.DetailView
):
    template_name = "facilitators/profile.html"
    context_object_name = "facilitator_doc"
    title = gettext_lazy("Facilitator Profile")
    active_level1 = "facilitators"
    model = Facilitator
    breadcrumb = [
        {
            "url": reverse_lazy("dashboard:facilitators:list"),
            "title": gettext_lazy("Facilitators"),
        },
        {"url": "", "title": title},
    ]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["facilitator"] = self.obj
        context["form"] = FilterTaskForm(
            initial={"facilitator_db_name": self.facilitator_db_name}
        )

        context["activity"] = get_agent_activity(self.obj)

        return context

    def get_object(self, queryset=None):
        return self.doc


class FacilitatorTaskListView(
    FacilitatorMixin, AJAXRequestMixin, LoginRequiredMixin, generic.ListView
):
    template_name = "facilitators/task_list.html"
    context_object_name = "tasks"

    def get_results(self):
        """The tasks of the localities given to the agent, with the asked filters."""
        selector = {"type": "task"}
        for param, field in [
            ("administrative_level", "administrative_level_id"),
            ("phase", "phase_name"),
            ("activity", "activity_name"),
            ("task", "name"),
        ]:
            if self.request.GET.get(param):
                selector[field] = self.request.GET[param]
        level_ids = statistics.assigned_level_ids(self.doc)
        docs = self.facilitator_db.get_query_result(
            selector, raw_result=True, limit=statistics.MAX_DOCUMENTS
        )["docs"]
        return [
            doc for doc in docs if str(doc.get("administrative_level_id")) in level_ids
        ]

    def get_queryset(self):
        index = int(self.request.GET.get("index") or 0)
        offset = int(self.request.GET.get("offset") or 10)
        phases = dict(Phase.objects.values_list("name", "order"))
        activities = dict(Activity.objects.values_list("name", "order"))
        self.results = self.get_results()
        for task in self.results:
            task["phase_order"] = phases.get(task["phase_name"], 0)
            task["activity_order"] = activities.get(task["activity_name"], 0)
        return sorted(
            self.results,
            key=lambda task: (
                task["phase_order"],
                task["activity_order"],
                task["order"],
            ),
        )[index : index + offset]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        def summary(tasks):
            progress = statistics.Progress(
                sum(1 for task in tasks if task.get("completed")), len(tasks)
            )
            return {
                "total_tasks_completed": progress.completed,
                "total_tasks_uncompleted": progress.remaining,
                "percentage_tasks_completed": progress.percentage,
            }

        by_level = {}
        for level in self.doc["administrative_levels"]:
            tasks = [
                task
                for task in self.results
                if str(task.get("administrative_level_id")) == str(level.get("id"))
            ]
            if tasks:
                by_level[level.get("id")] = {
                    "name": level.get("name"),
                    **summary(tasks),
                }
        context.update(summary(self.results))
        context["total_tasks"] = len(self.results)
        context["administrative_levels_with_infos"] = list(by_level.values())
        activity = get_agent_activity(self.obj)
        last_months = activity.last_months()
        context["charts"] = [
            ("Tâches terminées", bars(last_months, "completed")),
            ("Jours actifs", bars(last_months, "days")),
        ]
        context["months"] = list(reversed(activity.months.items()))
        return context


class CreateFacilitatorFormView(
    PageMixin, LoginRequiredMixin, AdminPermissionRequiredMixin, generic.FormView
):
    template_name = "facilitators/create.html"
    title = gettext_lazy("Create Facilitator")
    active_level1 = "facilitators"
    form_class = FacilitatorForm
    success_url = reverse_lazy("dashboard:facilitators:list")
    breadcrumb = [
        {
            "url": reverse_lazy("dashboard:facilitators:list"),
            "title": gettext_lazy("Facilitators"),
        },
        {"url": "", "title": title},
    ]

    def form_valid(self, form):
        try:
            agent = create_agent(form.cleaned_data)
        except AgentError as error:
            form.add_error(None, f"{error} L'agent n'a pas été créé.")
            return self.form_invalid(form)
        messages.success(self.request, f"Agent {agent.username} créé avec ses tâches.")
        return super().form_valid(form)


class ImportAgentsView(
    PageMixin, LoginRequiredMixin, AdminPermissionRequiredMixin, generic.FormView
):
    """The file, then the preview of what would be created. Writes nothing."""

    template_name = "facilitators/import.html"
    title = "Importer des agents"
    active_level1 = "facilitators"
    form_class = ImportAgentsForm
    breadcrumb = [
        {
            "url": reverse_lazy("dashboard:facilitators:list"),
            "title": gettext_lazy("Facilitators"),
        },
        {"url": "", "title": title},
    ]

    def form_valid(self, form):
        role = form.cleaned_data["role"]
        try:
            rows = imports.read_rows(form.cleaned_data["file"], role)
        except imports.FileError as error:
            form.add_error("file", str(error))
            return self.form_invalid(form)
        plan = imports.read_plan(rows, role)
        return self.render_to_response(
            self.get_context_data(
                form=form,
                plan=plan,
                role=role,
                counts=Counter(entry["status"] for entry in plan),
                to_save=sum(1 for entry in plan if "token" in entry),
            )
        )


@admin_required
def import_template(request):
    """The Excel file to fill in, with the columns needed by the role."""
    role = request.GET.get("role")
    if role not in LEVEL_OF_ROLE:
        raise Http404
    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument"
        ".spreadsheetml.sheet"
    )
    response["Content-Disposition"] = f'attachment; filename="agents-{role}.xlsx"'
    imports.template(role).save(response)
    return response


@admin_required
@require_POST
def import_agent(request):
    """Save one agent of the preview: the page calls it for each of them."""
    password = request.POST.get("password", "")
    if password:
        try:
            validate_password(password)
        except ValidationError as error:
            # the same for every agent: the page stops there
            return JsonResponse(
                {"error": " ".join(error.messages), "stop": True}, status=400
            )
    try:
        return JsonResponse(imports.save(request.POST.get("token", ""), password))
    except AgentError as error:
        return JsonResponse({"error": str(error)}, status=400)


class UpdateFacilitatorView(
    PageMixin, LoginRequiredMixin, AdminPermissionRequiredMixin, generic.FormView
):
    template_name = "facilitators/update.html"
    title = gettext_lazy("Edit Facilitator")
    active_level1 = "facilitators"
    form_class = UpdateFacilitatorForm
    success_url = reverse_lazy("dashboard:facilitators:list")
    breadcrumb = [
        {
            "url": reverse_lazy("dashboard:facilitators:list"),
            "title": gettext_lazy("Facilitators"),
        },
        {"url": "", "title": title},
    ]

    def get_form_kwargs(self):
        self.agent = get_object_or_404(Facilitator, pk=self.kwargs["pk"])
        try:
            db = NoSQLClient().get_db(self.agent.no_sql_db_name)
            self.doc = db.get_query_result({"type": "facilitator"})[:][0]
        except Exception as error:
            logger.warning("Page unavailable", exc_info=True)
            raise Http404 from error
        return {**super().get_form_kwargs(), "agent": self.agent, "agent_doc": self.doc}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["facilitator"] = self.agent
        context["facilitator_doc"] = self.doc
        return context

    def form_valid(self, form):
        try:
            created = update_agent(self.agent, self.doc, form.cleaned_data)
        except AgentError as error:
            form.add_error(None, str(error))
            return self.form_invalid(form)
        text = f"Agent {self.agent.username} modifié."
        if created:
            text += f" {created} tâche(s) ajoutée(s)."
        messages.success(self.request, text)
        return super().form_valid(form)


@login_required
def serve_minio_file(request, file_path):
    """Serve a proof of work from our own storage.

    `file_path` is the url saved in the task document. Only the object key is used:
    the file is read from our bucket and the host of the url is never contacted.
    """
    key = get_proof_of_work_key(file_path)
    if not key:
        raise Http404
    try:
        stored_file = default_storage.open(key, "rb")
    except FileNotFoundError:
        raise Http404
    except (BotoCoreError, ClientError):
        logger.exception("Storage error while reading a proof of work")
        return HttpResponse(status=502)

    extension = posixpath.splitext(key)[1].lower()
    # any other type (html, svg...) could run scripts on our domain: download only
    content_type = INLINE_CONTENT_TYPES.get(extension)
    return FileResponse(
        stored_file,
        as_attachment=content_type is None,
        filename=posixpath.basename(key),
        content_type=content_type or "application/octet-stream",
    )
