from django.utils.translation import gettext_lazy

from dashboard import process
from dashboard.process_forms import ProjectForm
from process_manager.models import Project


class ProjectListView(process.ElementListView):
    template_name = "projects/list.html"
    title = gettext_lazy("Projets")
    active_level1 = "projects"
    breadcrumb = [{"url": "", "title": title}]
    queryset = Project.objects.order_by("name")


class Section:
    model = Project
    section = "projects"
    section_title = gettext_lazy("Projets")


class CreateProjectView(Section, process.ElementCreateView):
    title = gettext_lazy("Créer un projet")
    form_class = ProjectForm


class UpdateProjectView(Section, process.ElementUpdateView):
    title = gettext_lazy("Modifier le projet")
    form_class = ProjectForm


class DeleteProjectView(Section, process.ElementDeleteView):
    title = gettext_lazy("Supprimer le projet")
