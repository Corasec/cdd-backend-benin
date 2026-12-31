"""The copy started by cron, and the one that follows a change made by the dashboard."""

import json
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import CommandError, call_command
from django.urls import reverse
from django.utils import timezone

from dashboard import statistics
from fieldwork import sync
from fieldwork.couchdb import AgentCopy
from fieldwork.models import AgentRecord, AgentTask, CopyState, FormVersion, Level
from tests.test_statistics import StatisticsTestCase


class SyncTestCase(StatisticsTestCase):
    def setUp(self):
        super().setUp()
        self.client.copy = None  # nothing is copied behind the back of these tests
        self.login(admin=True)

    def finish_a_task(self, agent):
        """Sent by the phone."""
        docs = self.couch[agent.no_sql_db_name].values()
        doc = next(d for d in docs if d["type"] == "task" and not d["completed"])
        doc.update(completed=True, _rev="2-b", last_updated="2025-12-1 8:0:0")

    def progress(self, agent):
        return statistics.get_agents_data([agent])[agent.no_sql_db_name].progress


class CopyAllTests(SyncTestCase):
    def test_only_the_databases_that_changed(self):
        self.assertEqual(sync.copy_all(), (0, 4, 0))
        self.assertEqual(self.progress(self.fc), (4, 6))
        self.finish_a_task(self.fc)
        self.assertEqual(sync.copy_all(), (1, 3, 0))
        self.assertEqual(self.progress(self.fc), (5, 6))

    def test_one_copy_at_a_time(self):
        self.assertIsNotNone(CopyState.start())
        self.assertIsNone(sync.copy_all())
        old = timezone.now() - timedelta(minutes=16)
        CopyState.objects.update(running_since=old)
        self.assertIsNotNone(sync.copy_all())
        self.assertIsNone(CopyState.objects.get().running_since)

    def test_failure_of_an_agent_does_not_stop_the_others(self):
        self.finish_a_task(self.fc)
        self.finish_a_task(self.fc2)
        write = AgentCopy.write

        def fail(copy):
            if copy.agent == self.fc:
                raise OSError
            write(copy)

        with mock.patch.object(AgentCopy, "write", fail):
            with self.assertLogs("fieldwork.sync", "ERROR"):
                self.assertEqual(sync.copy_all(), (1, 2, 1))
        self.assertContains(
            self.client.get(reverse("dashboard:projects:list")), "de 1 agent(s)"
        )
        # tried again the next time
        self.assertEqual(sync.copy_all(), (1, 3, 0))

    def test_couchdb_does_not_answer(self):
        before = CopyState.objects.get().copied_at
        with mock.patch.object(sync, "copy_levels", side_effect=OSError):
            with self.assertRaises(OSError):
                sync.copy_all()
        state = CopyState.objects.get()
        self.assertEqual((state.copied_at, state.running_since), (before, None))

    def test_empty_list_of_localities_deletes_nothing(self):
        count = Level.objects.count()
        docs = dict(self.couch["administrative_levels"])
        self.couch["administrative_levels"].clear()
        sync.copy_all()
        self.assertEqual(Level.objects.count(), count)
        docs.popitem()
        self.couch["administrative_levels"].update(docs)
        sync.copy_all()
        self.assertEqual(Level.objects.count(), count - 1)

    def test_command(self):
        out = StringIO()
        call_command("copy_couchdb", stdout=out)
        self.assertIn("inchangés : 4", out.getvalue())
        with mock.patch.object(sync, "_copy_agents", return_value=sync.Result(0, 0, 1)):
            with self.assertRaises(CommandError):
                call_command("copy_couchdb", stdout=out)
        CopyState.start()
        call_command("copy_couchdb", stdout=out)
        self.assertIn("en cours", out.getvalue())


class CopyStateTests(SyncTestCase):
    def test_age_of_the_copy(self):
        url = reverse("dashboard:projects:list")
        self.assertContains(self.client.get(url), "Travail des agents à jour")
        old = timezone.now() - timedelta(hours=2)
        CopyState.objects.update(copied_at=old)
        self.assertContains(self.client.get(url), "copie automatique est arrêtée")
        CopyState.objects.all().delete()
        self.assertContains(self.client.get(url), "pas encore été copié")


class RefreshTests(SyncTestCase):
    def update(self, level_ids, **data):
        levels = [{"id": id, "name": id} for id in level_ids]
        url = reverse("dashboard:facilitators:update", args=[self.fc.pk])
        data = {
            "name": "ALI",
            "sex": "M.",
            "role": "FC",
            "active": "on",
            "administrative_levels": json.dumps(levels),
            **data,
        }
        self.assertEqual(self.client.post(url, data).status_code, 302)

    def test_change_is_shown_at_once(self):
        self.progress(self.fc)  # in the cache
        with self.captureOnCommitCallbacks(execute=True):
            self.update(["10", "11", "12", "13"], phone="0197")
        self.assertEqual(self.progress(self.fc), (3, 3))
        url = reverse("dashboard:facilitators:detail", args=[self.fc.no_sql_db_name])
        self.assertContains(self.client.get(url), "0197")
        self.assertEqual(sync.copy_all().copied, 0)

    def test_failure_is_left_to_cron(self):
        with mock.patch.object(sync, "copy_agent", side_effect=OSError):
            with self.assertLogs("fieldwork.sync", "ERROR"):
                self.update(["10", "11", "12", "13"])
        self.assertEqual(self.progress(self.fc), (4, 6))
        self.assertEqual(sync.copy_all().copied, 1)
        self.assertEqual(self.progress(self.fc), (3, 3))

    def test_new_task_has_its_form(self):
        url = reverse("dashboard:tasks:create_task", args=[self.activities[0].pk])
        data = {"name": "T9", "description": "d", "manager_role": "FC"}
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertTrue(FormVersion.objects.filter(task__name="T9", current=True))

    def test_pages_do_not_read_couchdb(self):
        name = self.fc.no_sql_db_name
        pages = [("facilitators:detail", [name]), ("facilitators:task_list", [name])]
        pages += [("tasks:task_detail", [self.tasks[0].pk])]
        lists = "facilitators:facilitators_list facilitators:export zones:results"
        lists += " zones:list checks:results checks:export diagnostics:results"
        lists += " diagnostics:diagnostics tasks:results projects:list phases:list"
        pages += [(page, []) for page in lists.split()]
        with mock.patch(
            "no_sql_client.NoSQLClient.get_client", side_effect=AssertionError
        ):
            for page, args in pages:
                with self.subTest(page):
                    response = self.client.get(
                        reverse(f"dashboard:{page}", args=args),
                        headers={"X-Requested-With": "XMLHttpRequest"},
                    )
                    self.assertEqual(response.status_code, 200)

    def test_answers_keep_the_order_of_the_questions(self):
        docs = self.couch[self.fc.no_sql_db_name].values()
        doc = next(d for d in docs if d["type"] == "task" and d["completed"])
        doc["form_response"] = [{"zz": 1, "a": 2, "mm": 3}]
        self.copy_work()
        task = AgentTask.objects.get(couch_id=doc["_id"])
        self.assertEqual(list(task.answers[0]), ["zz", "a", "mm"])
        self.assertTrue(AgentRecord.objects.filter(agent=self.fc).exists())
