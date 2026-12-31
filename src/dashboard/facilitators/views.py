import hashlib
from itertools import filterfalse

from django.contrib import messages
from django.contrib.auth.password_validation import validate_password
from django.core.cache import caches
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse_lazy
from django.utils.cache import patch_cache_control
from django.utils.translation import gettext, gettext_lazy
from django.views import generic

from process_manager.models import Phase, Activity
from authentication.models import Facilitator
from dashboard.facilitators import imports, listing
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
from dashboard.excel import excel_response
from dashboard.history.record import agent_values, record_agent
from dashboard.mixins import AJAXRequestMixin, PageMixin
from dashboard.models import Change
from no_sql_client import NoSQLClient
from authentication.permissions import (
    AdminPermissionRequiredMixin,
    admin_required,
)
from django.core.files.storage import default_storage
from django.http import FileResponse, HttpResponse, JsonResponse
from django.views.decorators.http import require_POST
from botocore.exceptions import BotoCoreError, ClientError
from attachments.images import make_thumbnail
from attachments.utils import get_proof_of_work_key, is_photo
from dashboard.templatetags.custom_tags import file_uri
import logging
import posixpath
from collections import Counter, defaultdict

logger = logging.getLogger(__name__)

AGENTS_BY_PAGE = 20
TASKS_BY_PAGE = 15
TASK_FILTER_FIELDS = [
    "_id",
    "type",
    "name",
    "order",
    "phase_id",
    "phase_name",
    "activity_name",
    "administrative_levels",
]
LAST_PHOTO_FIELDS = [
    "attachments",
    "completed",
    "completed_date",
    "administrative_level_id",
    "administrative_level_name",
]
THUMBNAILS_BY_TASK = 4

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


def has_file_not_sent(task):
    return any(map(statistics.is_not_sent, task.get("attachments") or []))


def get_files(task):
    """(photos, other files) that can be opened: received, and not empty."""
    uris = [
        uri
        for attachment in task.get("attachments") or []
        if isinstance(attachment, dict) and not statistics.is_not_sent(attachment)
        for uri in [file_uri(attachment)]
        if uri
    ]
    return list(filter(is_photo, uris)), list(filterfalse(is_photo, uris))


def count_files(task):
    photos, others = get_files(task)
    return len(photos), len(others)


def get_last_photo(tasks, level_ids):
    """The photo of the last completed task that has one, for the top of the page."""
    completed = [
        (date, task)
        for task in tasks
        if task.get("type") == "task" and task.get("completed")
        if str(task.get("administrative_level_id")) in level_ids
        for date in [statistics.parse_date(task.get("completed_date"))]
        if date
    ]
    for date, task in sorted(completed, key=lambda item: item[0], reverse=True):
        photos, _ = get_files(task)
        if photos:
            return {"uri": photos[0], "task": task, "date": date}
    return None


TASK_STATUS_TESTS = {
    "completed": lambda task: task.get("completed"),
    "remaining": lambda task: not task.get("completed"),
    "with_photos": lambda task: count_files(task)[0],
    "with_files": lambda task: any(count_files(task)),
    "not_sent": has_file_not_sent,
}


class FacilitatorListView(PageMixin, LoginRequiredMixin, generic.TemplateView):
    """The filters; the list itself is loaded by the browser."""

    template_name = "facilitators/list.html"
    title = gettext_lazy("Facilitators")
    active_level1 = "facilitators"

    def get_context_data(self, **kwargs):
        params = self.request.GET
        return super().get_context_data(
            form=FilterFacilitatorForm(initial=params.dict()),
            is_training=params.get("training", "0") != "0",
            is_develop=params.get("develop", "0") != "0",
            **kwargs,
        )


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


class AgentListMixin:
    """The agents asked by the filters of the list, on the page and in the file."""

    def get_agents(self):
        params = self.request.GET
        form = FilterFacilitatorForm(params)
        if not form.is_valid():
            raise Http404
        return listing.get_agents(
            role=form.cleaned_data["role"],
            level_id=form.level_id,
            search=params.get("q", ""),
            develop_mode=params.get("is_develop") == "True",
            training_mode=params.get("is_training") == "True",
        )

    def choose(self, agents):
        """The agents of the chosen state, sorted."""
        params = self.request.GET
        agents = listing.filter_state(agents, params.get("state", ""))
        return listing.sort_agents(agents, params.get("sort", ""))


class FacilitatorListTableView(
    AgentListMixin, LoginRequiredMixin, generic.TemplateView
):
    template_name = "facilitators/facilitator_list.html"

    def get_context_data(self, **kwargs):
        params = self.request.GET
        everyone = self.get_agents()
        agents = self.choose(everyone)
        page = Paginator(agents, AGENTS_BY_PAGE).get_page(params.get("page"))
        return super().get_context_data(
            facilitators=page.object_list,
            page=page,
            states=listing.count_states(everyone, params.get("state", "")),
            columns=listing.get_columns(params.get("sort", "")),
            query=params.urlencode(),
            **kwargs,
        )


class FacilitatorExportView(AgentListMixin, LoginRequiredMixin, generic.View):
    """All the pages of the list, with its filters."""

    def get(self, request):
        everyone = self.get_agents()
        agents = self.choose(everyone)
        return excel_response(
            gettext("agents"),
            [
                (
                    gettext("Agents"),
                    listing.EXPORT_COLUMNS,
                    map(listing.export_row, agents),
                )
            ],
            sum(1 for a in everyone if a.progress is None and not a.is_test),
        )


class FacilitatorDetailView(
    FacilitatorMixin, PageMixin, LoginRequiredMixin, generic.DetailView
):
    template_name = "facilitators/profile.html"
    context_object_name = "facilitator_doc"
    title = gettext_lazy("Fiche de l'agent")
    active_level1 = "facilitators"
    breadcrumb = [
        {
            "url": reverse_lazy("dashboard:facilitators:list"),
            "title": gettext_lazy("Facilitators"),
        },
        {"url": "", "title": title},
    ]

    def get_object(self, queryset=None):
        return self.doc

    def get_context_data(self, **kwargs):
        data = statistics.read_agent(self.obj)
        activity = get_activities([self.obj], {self.facilitator_db_name: data})[
            self.facilitator_db_name
        ]
        last_months = activity.last_months()
        docs = self.facilitator_db.get_query_result(
            {"type": {"$in": ["facilitator", "phase", "activity", "task"]}},
            fields=TASK_FILTER_FIELDS + LAST_PHOTO_FIELDS,
            raw_result=True,
            limit=statistics.MAX_DOCUMENTS,
        )["docs"]
        return super().get_context_data(
            facilitator=self.obj,
            form=FilterTaskForm(agent=self.obj, docs=docs),
            data=data,
            last_photo=get_last_photo(docs, statistics.assigned_level_ids(self.doc)),
            activity=activity,
            inactive_months=listing.get_inactive_months(activity, data.progress),
            zones=listing.get_zones(self.obj, data, statistics.get_levels()),
            levels=self.get_progress_by_level(data),
            charts=[
                (gettext("Tâches terminées par mois"), bars(last_months, "completed")),
                (gettext("Jours actifs par mois"), bars(last_months, "days")),
            ],
            months=list(reversed(activity.months.items())),
            **kwargs,
        )

    def get_progress_by_level(self, data):
        """[(name, Progress, id)] of the localities with tasks, the least advanced first."""
        tasks = defaultdict(list)
        for task in data.tasks:
            tasks[task.level_id].append(task)
        result = [
            (
                level.get("name"),
                statistics.Progress.of(tasks[str(level.get("id"))]),
                str(level.get("id")),
            )
            for level in self.doc["administrative_levels"]
            if str(level.get("id")) in tasks
        ]
        return sorted(result, key=lambda item: (item[1].percentage, item[0] or ""))


class FacilitatorTaskListView(
    FacilitatorMixin, AJAXRequestMixin, LoginRequiredMixin, generic.TemplateView
):
    template_name = "facilitators/task_list.html"

    def get_tasks(self):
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
        keep = TASK_STATUS_TESTS.get(self.request.GET.get("status"), lambda task: True)
        return [
            task
            for task in docs
            if str(task.get("administrative_level_id")) in level_ids and keep(task)
        ]

    def get_context_data(self, **kwargs):
        phases = dict(Phase.objects.values_list("name", "order"))
        activities = dict(Activity.objects.values_list("name", "order"))
        rows = [
            {
                "task": task,
                "number": (
                    phases.get(task["phase_name"], 0),
                    activities.get(task["activity_name"], 0),
                    task["order"],
                ),
                "completed_date": statistics.parse_date(task.get("completed_date")),
                "not_sent": has_file_not_sent(task),
                "files": (len(photos), len(others)),
                "thumbnails": photos[:THUMBNAILS_BY_TASK],
                "more_photos": len(photos[THUMBNAILS_BY_TASK:]),
            }
            for task in self.get_tasks()
            for photos, others in [get_files(task)]
        ]
        rows.sort(
            key=lambda row: (
                row["number"],
                row["task"].get("administrative_level_name") or "",
            )
        )
        page = Paginator(rows, TASKS_BY_PAGE).get_page(self.request.GET.get("page"))
        return super().get_context_data(rows=page.object_list, page=page, **kwargs)


class CreateFacilitatorFormView(
    PageMixin, LoginRequiredMixin, AdminPermissionRequiredMixin, generic.FormView
):
    template_name = "facilitators/form.html"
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
            form.add_error(
                None, gettext("{error} L'agent n'a pas été créé.").format(error=error)
            )
            return self.form_invalid(form)
        record_agent(self.request.user, Change.CREATE, agent)
        messages.success(
            self.request,
            gettext("Agent {agent} créé avec ses tâches.").format(agent=agent.username),
        )
        return super().form_valid(form)


class ImportAgentsView(
    PageMixin, LoginRequiredMixin, AdminPermissionRequiredMixin, generic.FormView
):
    """The file, then the preview of what would be created. Writes nothing."""

    template_name = "facilitators/import.html"
    title = gettext_lazy("Importer des agents")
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
        return JsonResponse(
            imports.save(request.POST.get("token", ""), request.user, password)
        )
    except AgentError as error:
        return JsonResponse({"error": str(error)}, status=400)


class UpdateFacilitatorView(
    PageMixin, LoginRequiredMixin, AdminPermissionRequiredMixin, generic.FormView
):
    template_name = "facilitators/form.html"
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
        before = agent_values(self.agent, self.doc)
        try:
            created = update_agent(self.agent, self.doc, form.cleaned_data)
        except AgentError as error:
            form.add_error(None, str(error))
            return self.form_invalid(form)
        record_agent(
            self.request.user,
            Change.UPDATE,
            self.agent,
            before,
            new_password=bool(form.cleaned_data["password"]),
        )
        text = gettext("Agent {agent} modifié.").format(agent=self.agent.username)
        if created:
            text += gettext(" {created} tâche(s) ajoutée(s).").format(created=created)
        messages.success(self.request, text)
        return super().form_valid(form)


@login_required
def serve_minio_file(request, file_path):
    """Serve a proof of work from our own storage.

    `file_path` is the url saved in the task document. Only the object key is used:
    the file is read from our bucket and the host of the url is never contacted.
    With `?small=1`, a photo is served as a thumbnail.
    """
    key = get_proof_of_work_key(file_path)
    if not key:
        raise Http404
    small = "small" in request.GET and is_photo(key)
    cache_key = hashlib.sha256(key.encode()).hexdigest()
    if small and (thumbnail := caches["thumbnails"].get(cache_key)):
        return serve_thumbnail(thumbnail)
    try:
        stored_file = default_storage.open(key, "rb")
    except FileNotFoundError:
        raise Http404
    except (BotoCoreError, ClientError):
        logger.exception("Storage error while reading a proof of work")
        return HttpResponse(status=502)

    if small:
        thumbnail = make_thumbnail(stored_file)
        if thumbnail:
            stored_file.close()
            caches["thumbnails"].set(cache_key, thumbnail)
            return serve_thumbnail(thumbnail)
        stored_file.seek(0)  # not readable here: the browser may still show it

    extension = posixpath.splitext(key)[1].lower()
    # any other type (html, svg...) could run scripts on our domain: download only
    content_type = INLINE_CONTENT_TYPES.get(extension)
    return FileResponse(
        stored_file,
        as_attachment=content_type is None,
        filename=posixpath.basename(key),
        content_type=content_type or "application/octet-stream",
    )


def serve_thumbnail(content):
    """A stored file never changes: a new version of a photo has another name."""
    response = HttpResponse(content, content_type="image/jpeg")
    patch_cache_control(response, private=True, max_age=60 * 60 * 24 * 7)
    return response
