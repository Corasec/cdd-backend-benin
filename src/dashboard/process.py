"""Common pages of the projects, phases, activities and tasks.

The four kinds of elements are saved twice: in the SQL database and in the CouchDB
database `process_design`, from which the documents of the agents are made.
"""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Max, Q
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils.translation import gettext
from django.views import generic
from django.views.decorators.http import require_POST

from authentication.permissions import AdminPermissionRequiredMixin, admin_required
from dashboard.history.record import element_values, record
from dashboard.mixins import PageMixin
from dashboard.models import Change
from dashboard.ordering import move
from fieldwork import sync
from fieldwork.models import AgentTask
from process_manager.models import Activity, Phase, Project, Task


def siblings(obj):
    """The elements ordered together with this one."""
    if isinstance(obj, Task):
        return Task.objects.filter(activity_id=obj.activity_id)
    if isinstance(obj, Activity):
        return Activity.objects.filter(phase_id=obj.phase_id)
    return type(obj).objects.all()


def next_order(obj):
    """The last place: an element deleted in the middle leaves an unused number."""
    return (siblings(obj).aggregate(last=Max("order"))["last"] or 0) + 1


def parent_url(obj):
    """The page which shows this element among the others."""
    if isinstance(obj, Task):
        return reverse("dashboard:activities:activity_Detail", args=[obj.activity_id])
    if isinstance(obj, Activity):
        return reverse("dashboard:phases:phase_Detail", args=[obj.phase_id])
    if isinstance(obj, Phase):
        return reverse("dashboard:phases:list")
    return reverse("dashboard:projects:list")


def contents(obj):
    """The phases, activities and tasks deleted together with this element."""
    lookup = {Project: "project", Phase: "phase", Activity: "activity"}.get(type(obj))
    if lookup is None:
        return [], [], []
    tasks = {
        "project": "activity__phase__project",
        "phase": "activity__phase",
        "activity": "activity",
    }
    activities = {"project": "phase__project", "phase": "phase"}
    return (
        list(Phase.objects.filter(project=obj)) if lookup == "project" else [],
        (
            list(Activity.objects.filter(**{activities[lookup]: obj}))
            if lookup in activities
            else []
        ),
        list(Task.objects.filter(**{tasks[lookup]: obj})),
    )


def has_work(tasks):
    """Whether an agent has worked on one of these tasks: deleting it deletes the work."""
    return (
        AgentTask.objects.filter(task__in=tasks)
        .filter(Q(completed=True) | Q(changed_at__isnull=False))
        .exists()
    )


class SectionMixin(PageMixin):
    """`section` is the name of the app, `section_title` its title in the menu."""

    section = None
    section_title = None
    menu = None  # the entry of the menu, when it is not the one of the section

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["active_level1"] = self.menu or self.section
        context["breadcrumb"] = [
            {
                "url": reverse_lazy(f"dashboard:{self.section}:list"),
                "title": self.section_title,
            },
            {"url": "", "title": self.title},
        ]
        return context


class AdminSectionMixin(SectionMixin, LoginRequiredMixin, AdminPermissionRequiredMixin):
    pass


class ElementListView(PageMixin, LoginRequiredMixin, generic.ListView):
    context_object_name = "elements"


class ElementDetailView(SectionMixin, LoginRequiredMixin, generic.DetailView):
    """An element and the ones it contains."""

    pk_url_kwarg = "id"
    context_object_name = "element"


class ElementCreateView(AdminSectionMixin, generic.CreateView):
    template_name = "process/form.html"

    def prepare(self, obj):
        """Set the fields which are not in the form."""

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instance"] = self.model()
        self.prepare(kwargs["instance"])
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        return {**context, "back_url": parent_url(context["form"].instance)}

    def form_valid(self, form):
        response = super().form_valid(form)
        if isinstance(self.object, Task):
            sync.refresh_forms()
        record(
            self.request.user,
            Change.CREATE,
            self.object,
            after=element_values(self.object),
        )
        return response

    def get_success_url(self):
        return parent_url(self.object)


class ElementUpdateView(AdminSectionMixin, generic.UpdateView):
    template_name = "process/form.html"

    def get_context_data(self, **kwargs):
        return {
            **super().get_context_data(**kwargs),
            "back_url": parent_url(self.object),
        }

    def form_valid(self, form):
        # the form has already changed `self.object`
        before = element_values(self.model.objects.get(pk=self.object.pk))
        self.object = form.save()
        self.object.update_document(**form.cleaned_data, sql_id=self.object.pk)
        record(
            self.request.user,
            Change.UPDATE,
            self.object,
            before,
            element_values(self.object),
        )
        return HttpResponseRedirect(parent_url(self.object))


class ElementDeleteView(AdminSectionMixin, generic.DetailView):
    template_name = "process/confirm_delete.html"
    pk_url_kwarg = "id"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        phases, activities, tasks = contents(self.object)
        context["contents"] = [
            (label, len(elements))
            for label, elements in (
                (gettext("phase(s)"), phases),
                (gettext("étape(s)"), activities),
                (gettext("tâche(s)"), tasks),
            )
            if elements
        ]
        context["back_url"] = parent_url(self.object)
        return context

    def post(self, request, *args, **kwargs):
        obj = self.get_object()
        url = parent_url(obj)
        phases, activities, tasks = contents(obj)
        if has_work([obj] if isinstance(obj, Task) else tasks):
            messages.error(
                request,
                gettext(
                    "Suppression refusée : des agents ont déjà travaillé sur ces tâches."
                ),
                extra_tags="danger",
            )
            return redirect(url)
        for element in (*tasks, *activities, *phases, obj):
            element.delete_document()
        deleted = {
            **element_values(obj),
            "phases": len(phases),
            "activities": len(activities),
            "tasks": len(tasks),
        }
        pk = obj.pk
        obj.delete()
        obj.pk = pk  # removed by the deletion
        record(request.user, Change.DELETE, obj, before=deleted)
        if isinstance(obj, Task):
            obj.activity.count_tasks()
        return redirect(url)


def move_view(model, step):
    """Move an element one place up (-1) or down (+1)."""

    @admin_required
    @require_POST
    def view(request, id):
        obj = get_object_or_404(model, id=id)
        before = {"order": obj.order}
        move(obj, siblings(obj), step)
        after = {"order": model.objects.get(pk=obj.pk).order}
        record(request.user, Change.MOVE, obj, before, after)
        return redirect(parent_url(obj))

    return view
