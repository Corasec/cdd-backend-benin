from django.contrib.auth.hashers import make_password
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.shortcuts import redirect
from django.shortcuts import get_object_or_404
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy
from django.views import generic

from process_manager.models import Phase, Activity
from authentication.models import Facilitator
from dashboard.facilitators.forms import (
    FacilitatorForm,
    FilterTaskForm,
    UpdateFacilitatorForm,
    FilterFacilitatorForm,
)
from dashboard import statistics
from dashboard.activity import bars, get_activities
from dashboard.mixins import AJAXRequestMixin, PageMixin
from no_sql_client import NoSQLClient
from authentication.permissions import (
    AdminPermissionRequiredMixin,
)
from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE
from django.core.files.storage import default_storage
from django.http import FileResponse, HttpResponse
from botocore.exceptions import BotoCoreError, ClientError
from attachments.utils import get_proof_of_work_key
import logging
import posixpath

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
        data = form.cleaned_data
        password = make_password(data["password1"], salt=None, hasher="default")
        facilitator = Facilitator(
            username=data["username"],
            password=password,
            active=True,
            role=data["role"],
        )
        facilitator.save(replicate_design=False)
        doc = {
            "name": data["name"],
            "email": data["email"],
            "phone": data["phone"],
            "sex": data["sex"],
            "role": data["role"],
            "administrative_levels": data["administrative_levels"],
            "type": "facilitator",
        }
        nsc = NoSQLClient()
        facilitator_database = nsc.get_db(facilitator.no_sql_db_name)
        nsc.create_document(facilitator_database, doc)
        return super().form_valid(form)


class UpdateFacilitatorView(
    PageMixin, LoginRequiredMixin, AdminPermissionRequiredMixin, generic.UpdateView
):
    model = Facilitator
    template_name = "facilitators/update.html"
    title = gettext_lazy("Edit Facilitator")
    active_level1 = "facilitators"
    form_class = UpdateFacilitatorForm
    breadcrumb = [
        {
            "url": reverse_lazy("dashboard:facilitators:list"),
            "title": gettext_lazy("Facilitators"),
        },
        {"url": "", "title": title},
    ]

    facilitator_db = None
    facilitator = None
    doc = None
    facilitator_db_name = None

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        nsc = NoSQLClient()
        try:
            self.facilitator = self.get_object()
            self.facilitator_db_name = self.facilitator.no_sql_db_name
            self.facilitator_db = nsc.get_db(self.facilitator_db_name)
            query_result = self.facilitator_db.get_query_result(
                {"type": "facilitator"}
            )[:]
            self.doc = self.facilitator_db[query_result[0]["_id"]]
        except Exception:
            logger.warning("Page unavailable", exc_info=True)
            raise Http404
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super(UpdateFacilitatorView, self).get_context_data(**kwargs)
        form = ctx.get("form")
        ctx.setdefault("facilitator_doc", self.doc)
        if self.doc:
            if form:
                for label, _field in form.fields.items():
                    try:
                        form.fields[label].value = self.doc[label]
                    except Exception:
                        pass

                ctx.setdefault("form", form)
            ctx.setdefault(
                "facilitator_administrative_levels", self.doc["administrative_levels"]
            )

        return ctx

    def post(self, request, *args, **kwargs):
        if not self.facilitator_db_name:
            raise Http404("We don't find the database name for the facilitators.")

        form = UpdateFacilitatorForm(request.POST, instance=self.facilitator)
        if form.is_valid():
            return self.form_valid(form)
        return self.get(request, *args, **kwargs)

    def form_valid(self, form):
        data = form.cleaned_data
        facilitator = form.save(commit=False)
        facilitator = facilitator.simple_save()

        _administrative_levels = []
        for elt in data["administrative_levels"]:
            exists = False
            for _elt in _administrative_levels:
                if _elt.get("id") == elt.get("id"):
                    exists = True
            if not exists:
                _administrative_levels.append(elt)

        doc = {
            "phone": data["phone"],
            "email": data["email"],
            "name": data["name"] or None,  # an agent always keeps a name
            "sex": data["sex"],
            "administrative_levels": _administrative_levels,
        }
        nsc = NoSQLClient()
        nsc.update_doc(self.facilitator_db, self.doc["_id"], doc)
        statistics.forget_agent(self.facilitator_db_name)
        return redirect("dashboard:facilitators:list")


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
