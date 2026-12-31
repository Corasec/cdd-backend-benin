from unittest import mock

from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import Group, User
from django.core.cache import caches
from django.test import Client, TestCase
from django.utils import translation

from authentication.models import Facilitator
from dashboard import agents
from fieldwork.models import AgentRecord, AgentTask
from fieldwork.couchdb import copy_levels
from fieldwork.sync import copy_all
from process_manager.models import Activity, FormField, FormType, Phase, Project, Task
from tests.fakes import FakeCloudantDocument, FakeCouchDB, MemoryStorage


def sync_tasks(**filters):
    """What the button of the dashboard does for every agent, with the updates."""
    copy_levels(write=True)
    for agent in Facilitator.objects.filter(**filters):
        levels = agents.get_agent_doc(agent)["administrative_levels"]
        agents.plan_tasks(agent, levels, update=True).write()


class CopyingClient(Client):
    """Before each page, does what cron does every few minutes."""

    copy = None

    def request(self, **request):
        if self.copy:
            self.copy()
        return super().request(**request)


class ProjectTestCase(TestCase):
    """Test case with a small process design and no access to real services."""

    client_class = CopyingClient

    def setUp(self):
        self.couch = FakeCouchDB()
        patcher = mock.patch(
            "no_sql_client.NoSQLClient.get_client", return_value=self.couch
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        document = mock.patch("cloudant.document.Document", FakeCloudantDocument)
        document.start()
        self.addCleanup(document.stop)
        MemoryStorage.files.clear()
        caches["login_limit"].clear()
        caches["statistics"].clear()
        caches["thumbnails"].clear()
        translation.activate("fr")
        self.client.copy = self.copy_work
        self.addCleanup(translation.deactivate)

    def copy_work(self):
        """Copy CouchDB to MySQL. The tests change the documents without changing their
        revision: everything is read again."""
        AgentTask.objects.update(couch_rev="")
        AgentRecord.objects.update(couch_sequence="")
        copy_all()

    def create_process(self):
        self.project = Project(name="COSO", description="d")
        self.project.save()
        self.phase = Phase(name="Ph1", description="d", project=self.project, order=1)
        self.phase.save()
        self.phase2 = Phase(name="Ph2", description="d", project=self.project, order=2)
        self.phase2.save()
        self.activities = []
        for order in (1, 2):
            activity = Activity(
                name=f"A{order}",
                description="d",
                project=self.project,
                phase=self.phase,
                total_tasks=0,
                order=order,
            )
            activity.save()
            self.activities.append(activity)
        self.tasks = []
        for order in (1, 2):
            task = Task(
                name=f"T{order}",
                description="d",
                project=self.project,
                phase=self.phase,
                activity=self.activities[0],
                order=order,
            )
            task.save()
            self.tasks.append(task)
        self.form_type = FormType.objects.create(name="Formulaire")
        self.form_field = FormField.objects.create(
            form=self.form_type, name="champ", label="Champ", field_type="string"
        )

    def create_facilitator(self, password="mot-de-passe", **kwargs):
        fields = {
            "username": "AGENT_Test",
            "password": make_password(password),
            "active": True,
            "code": "code-test",
            "no_sql_user": "1700000000",
            "no_sql_pass": "couch-pass-secret",
            "no_sql_db_name": "facilitator_1700000000",
            **kwargs,
        }
        # bulk_create: does not create the CouchDB account and database
        Facilitator.objects.bulk_create([Facilitator(**fields)])
        facilitator = Facilitator.objects.get(username=fields["username"])
        self.couch[facilitator.no_sql_db_name].create_document(
            {"type": "facilitator", "name": "Agent", "administrative_levels": []}
        )
        return facilitator

    def login(self, admin=False, group="Staff"):
        """Log in as an administrator, or as an account which can only read."""
        user = User.objects.create_user("admin" if admin else "lecteur")
        if admin or group:
            user.groups.add(Group.objects.get(name="Admin" if admin else group))
        self.client.force_login(user)
        return user
