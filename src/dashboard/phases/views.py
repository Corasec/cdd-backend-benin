from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render

from dashboard import process
from dashboard.process_forms import PhaseForm
from process_manager.models import Phase, Project


class PhaseListView(process.ElementListView):
    template_name = "phases/list.html"
    title = "Phases"
    active_level1 = "phases"
    breadcrumb = [{"url": "", "title": title}]


class PhaseListTableView(process.ElementTableView):
    template_name = "phases/phase_list.html"
    context_object_name = "phases"
    queryset = Phase.objects.order_by("order")


class Section:
    model = Phase
    section = "phases"
    section_title = "Phases"


class CreatePhaseView(Section, process.ElementCreateView):
    title = "Créer une phase"
    form_class = PhaseForm

    def prepare(self, obj):
        obj.project = Project.objects.first()
        obj.order = process.next_order(obj)


class UpdatePhaseView(Section, process.ElementUpdateView):
    title = "Modifier la phase"
    form_class = PhaseForm


class DeletePhaseView(Section, process.ElementDeleteView):
    title = "Supprimer la phase"


@login_required
def phase_detail_view(request, id):
    phase = get_object_or_404(Phase, id=id)
    activities = phase.activity_set.order_by("order")
    return render(
        request, "phases/phase_detail.html", {"phase": phase, "activities": activities}
    )
