from django.db.models import Count

from dashboard import process
from dashboard.process_forms import PhaseForm
from process_manager.models import Phase, Project


class PhaseListView(process.ElementListView):
    template_name = "phases/list.html"
    title = "Phases"
    active_level1 = "phases"
    breadcrumb = [{"url": "", "title": title}]
    queryset = Phase.objects.annotate(
        activities=Count("activity", distinct=True), tasks=Count("task", distinct=True)
    ).order_by("order")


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


class PhaseDetailView(Section, process.ElementDetailView):
    template_name = "phases/phase_detail.html"
    title = "Détail de la phase"
    queryset = Phase.objects.select_related("project")

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            activities=self.object.activity_set.order_by("order"), **kwargs
        )
