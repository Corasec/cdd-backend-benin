"""The work of the agents given to the other sites (LDP)."""

from unittest import mock

from django.test import Client, override_settings
from django.urls import reverse

from fieldwork import export
from fieldwork.models import AgentTask, CopyState
from tests.test_statistics import StatisticsTestCase

KEY = "k" * 40


@override_settings(EXPORT_API_KEY=KEY)
class ExportTests(StatisticsTestCase):
    def setUp(self):
        super().setUp()
        self.site = Client()

    def get(self, name, key=KEY, **params):
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        return self.site.get(reverse(f"export:{name}"), params, headers=headers)

    def read_work(self):
        work, after = [], 0
        while after is not None:
            data = self.get("work", after=after).json()
            work += data["work"]
            after = data["next"]
        self.assertEqual(len(work), data["total"])
        return work

    def test_key_is_required(self):
        for name in ("localities", "process", "work"):
            with self.subTest(name):
                for key in ("", "faux", KEY + "x", "clé"):
                    self.assertEqual(self.get(name, key=key).status_code, 401)
                response = self.get(name)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Cache-Control"], "no-store, private")
                with override_settings(EXPORT_API_KEY=""):
                    self.assertEqual(self.get(name, key="").status_code, 404)
        # an account of the dashboard is not a key
        self.login(admin=True)
        self.assertEqual(self.client.get(reverse("export:work")).status_code, 401)

    def test_nothing_can_be_sent(self):
        headers = {"Authorization": f"Bearer {KEY}"}
        response = self.site.post(reverse("export:work"), headers=headers)
        self.assertEqual(response.status_code, 405)

    def test_work_of_the_real_agents_in_their_localities(self):
        work = self.read_work()
        found = {}
        for task in work:
            place = (task["agent"], task["locality_id"])
            found[place] = found.get(place, 0) + 1
        self.assertEqual(
            found,
            {
                (self.fc.no_sql_db_name, "13"): 3,
                (self.fc.no_sql_db_name, "14"): 3,
                (self.fc2.no_sql_db_name, "15"): 3,
                (self.fc2.no_sql_db_name, "23"): 3,
                (self.sc.no_sql_db_name, "12"): 1,
            },
        )

    def test_pages(self):
        whole = self.read_work()
        with mock.patch.object(export, "PAGE_SIZE", 4):
            self.assertEqual(len(self.get("work").json()["work"]), 4)
            self.assertEqual(self.read_work(), whole)
        self.assertEqual(self.get("work", after="x").status_code, 404)

    def test_content_of_a_task(self):
        self.add_file(self.fc, "https://storage/cdd/proof_of_work/a.jpg?signature=1")
        self.add_file(self.fc, "file:///data/b.jpg")
        self.copy_work()
        (task,) = [t for t in self.read_work() if t["files"]]
        saved = AgentTask.objects.get(couch_id=task["key"])
        self.assertEqual(task["answers"], saved.answers)
        self.assertEqual(task["completed"], saved.completed)
        self.assertEqual(
            [(f["status"], f["path"]) for f in task["files"]],
            [("received", "proof_of_work/a.jpg"), ("phone", None)],
        )
        process = self.get("process").json()
        self.assertIn(task["task_id"], [t["id"] for t in process["tasks"]])
        self.assertIn(task["form_id"], [f["id"] for f in process["forms"]])

    def test_task_without_couchdb_has_a_key(self):
        AgentTask.objects.update(couch_id="")
        keys = [task["key"] for task in self.read_work()]
        self.assertEqual(len(set(keys)), len(keys))
        self.assertTrue(all(keys))

    def test_localities_and_process(self):
        data = self.get("localities").json()
        self.assertIn("GAH", [level["name"] for level in data["localities"]])
        self.assertFalse(data["copy_is_late"])
        process = self.get("process").json()
        phases = {phase["id"] for phase in process["phases"]}
        self.assertLessEqual({a["phase_id"] for a in process["activities"]}, phases)

    def test_no_data_before_the_first_copy(self):
        CopyState.objects.all().delete()
        self.assertEqual(self.get("work").status_code, 503)
