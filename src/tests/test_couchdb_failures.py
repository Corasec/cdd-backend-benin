import io
from unittest import mock

from django.core.management import call_command
from django.urls import reverse

from cdd.middleware import COUCHDB_FAILURE_MESSAGE
from no_sql_client import NoSQLClient, pop_failures
from process_manager.models import Phase, Task
from tests.base import ProjectTestCase
from tests.fakes import FakeDocument


class UpdateDocTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.db = self.couch["base"]
        self.doc = self.db.create_document({"phone": "97000000", "order": 2, "n": "x"})
        pop_failures()

    def test_empty_values_are_written_but_not_none(self):
        NoSQLClient().update_doc(
            self.db, self.doc["_id"], {"phone": "", "order": 0, "n": None}
        )
        doc = self.db[self.doc["_id"]]
        self.assertEqual((doc["phone"], doc["order"], doc["n"]), ("", 0, "x"))
        self.assertEqual(pop_failures(), 0)

    def test_failure_is_logged_and_remembered(self):
        with self.assertLogs("no_sql_client", "ERROR"):
            self.assertEqual(NoSQLClient().update_doc(self.db, "inconnu", {"n": 1}), {})
        self.assertEqual(pop_failures(), 1)

    def test_deleting_a_missing_document_is_not_a_failure(self):
        with self.assertLogs("no_sql_client", "WARNING"):
            NoSQLClient().delete_document(self.db, "inconnu")
        self.assertEqual(pop_failures(), 0)


class DashboardTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.create_process()
        self.login(admin=True)

    def move_phase(self):
        url = reverse("dashboard:phases:MoveUp", args=[self.phase2.pk])
        return self.client.post(url, follow=True)

    def test_user_is_told_when_couchdb_is_not_updated(self):
        with mock.patch.object(FakeDocument, "save", side_effect=OSError("panne")):
            with self.assertLogs("no_sql_client", "ERROR"):
                response = self.move_phase()
        self.assertContains(response, COUCHDB_FAILURE_MESSAGE, html=False)

    def test_no_message_when_everything_is_saved(self):
        self.assertNotContains(self.move_phase(), "alert-danger")

    def test_deleting_a_task_updates_the_total_of_the_activity(self):
        activity = self.activities[0]
        self.client.post(f"/fr/tasks/delete/{self.tasks[0].pk}")
        self.assertFalse(Task.objects.filter(pk=self.tasks[0].pk).exists())
        activity.refresh_from_db()
        doc = self.couch["process_design"][activity.couch_id]
        self.assertEqual((activity.total_tasks, doc["total_tasks"]), (1, 1))


class CompareCommandTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.create_process()
        self.facilitator = self.create_facilitator()
        self.couch["_users"].create_document(
            {"_id": f"org.couchdb.user:{self.facilitator.no_sql_user}"}
        )

    def run_command(self):
        output = io.StringIO()
        call_command("compare_couchdb", stdout=output)
        return output.getvalue()

    def test_identical(self):
        self.assertIn("Différences : 0", self.run_command())

    def test_differences_are_listed_and_nothing_is_changed(self):
        Phase.objects.filter(pk=self.phase.pk).update(name="Autre nom")
        design = self.couch["process_design"]
        del design[Task.objects.get(pk=self.tasks[1].pk).couch_id]
        design.create_document({"type": "task", "name": "orpheline"})
        self.couch["facilitator_9"]
        self.couch["_users"].clear()
        before = {name: dict(db) for name, db in self.couch.items()}
        output = self.run_command()
        for expected in (
            "name différent, MySQL 'Autre nom', CouchDB 'Ph1'",
            "(T2) : absent de CouchDB",
            "absent de MySQL",
            "compte CouchDB absent",
            "base facilitator_9 : aucun agent",
            "Différences : 5",
        ):
            self.assertIn(expected, output)
        self.assertEqual(before, {name: dict(db) for name, db in self.couch.items()})
