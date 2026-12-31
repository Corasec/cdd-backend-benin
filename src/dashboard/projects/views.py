from dashboard import process
from dashboard.process_forms import ProjectForm
from process_manager.models import Project


class ProjectListView(process.ElementListView):
    template_name = "projects/list.html"
    title = "Projets"
    active_level1 = "projects"
    breadcrumb = [{"url": "", "title": title}]


class ProjectListTableView(process.ElementTableView):
    template_name = "projects/project_list.html"
    context_object_name = "projects"
    queryset = Project.objects.all()


class Section:
    model = Project
    section = "projects"
    section_title = "Projets"


class CreateProjectView(Section, process.ElementCreateView):
    title = "Créer un projet"
    form_class = ProjectForm


class UpdateProjectView(Section, process.ElementUpdateView):
    title = "Modifier le projet"
    form_class = ProjectForm


class DeleteProjectView(Section, process.ElementDeleteView):
    title = "Supprimer le projet"
