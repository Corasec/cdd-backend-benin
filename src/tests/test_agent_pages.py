import json
from unittest import mock

from django.contrib.auth.hashers import check_password
from django.urls import reverse

from authentication.models import Facilitator
from cdd.constants import AGENT_ROLE
from dashboard import agents, statistics
from dashboard.utils import sync_tasks
from process_manager.models import Task
from tests.fakes import FakeDatabase
from tests.test_statistics import StatisticsTestCase

GENERATED = ("_id", "_rev", "phase_id", "activity_id")


def contents(db):
    """The documents without their generated ids, in a comparable form."""
    names = {id: (d["type"], d.get("name")) for id, d in db.items()}
    return sorted(
        json.dumps(
            [
                {k: v for k, v in doc.items() if k not in GENERATED},
                [names.get(doc.get(k)) for k in ("phase_id", "activity_id")],
            ],
            sort_keys=True,
        )
        for doc in db.values()
        if doc["type"] != "facilitator"
    )


class AgentPagesTestCase(StatisticsTestCase):
    def setUp(self):
        super().setUp()
        Task.objects.filter(pk=self.tasks[1].pk).update(manager_role=AGENT_ROLE.SC)
        self.login(admin=True)
        output = mock.patch("builtins.print")
        output.start()
        self.addCleanup(output.stop)

    def form(self, level_ids, **kwargs):
        return {
            "name": "N'DAH Awa",
            "email": "",
            "phone": "97 00 00 00",
            "sex": "Mme",
            "role": "FC",
            "password1": "",
            "password2": "",
            "administrative_levels": json.dumps(
                [{"id": id, "name": "nom reçu"} for id in level_ids]
            ),
            **kwargs,
        }

    def create(self, level_ids=("13", "14"), **kwargs):
        password = {"password1": "Zk4-tulipe", "password2": "Zk4-tulipe"}
        data = {"username": "NDAH_A", **password, **kwargs}
        url = reverse("dashboard:facilitators:create")
        return self.client.post(url, self.form(level_ids, **data))

    def update(self, agent, level_ids, **kwargs):
        url = reverse("dashboard:facilitators:update", args=[agent.pk])
        data = {"active": "on", **kwargs}
        return self.client.post(url, self.form(level_ids, **data))

    def db(self, agent):
        return self.couch[agent.no_sql_db_name]

    def doc(self, agent):
        return next(d for d in self.db(agent).values() if d["type"] == "facilitator")

    def task_names(self, agent):
        return sorted(
            (d["administrative_level_id"], d["name"])
            for d in self.db(agent).values()
            if d["type"] == "task"
        )


class CreateAgentTests(AgentPagesTestCase):
    def test_agent_is_ready_to_use(self):
        self.assertEqual(self.create().status_code, 302)
        agent = Facilitator.objects.get(username="NDAH_A")
        self.assertTrue(check_password("Zk4-tulipe", agent.password))
        self.assertEqual(agent.fullname, "Mme N'DAH Awa")
        # parents included, the largest first, with the names of the server
        self.assertEqual(
            [(lv["id"], lv["name"]) for lv in self.doc(agent)["administrative_levels"]],
            [
                ("10", "BORGOU"),
                ("11", "NIKKI"),
                ("12", "OUENOU"),
                ("13", "GAH"),
                ("14", "TASSO"),
            ],
        )
        self.assertEqual(
            self.task_names(agent),
            [("13", "T1"), ("13", "T3"), ("14", "T1"), ("14", "T3")],
        )

    def test_same_documents_as_the_function_used_until_now(self):
        for role, level in [("FC", "13"), ("SC", "12")]:
            with self.subTest(role=role):
                self.create([level], role=role, username=f"NEUF_{role}")
                new = Facilitator.objects.get(username=f"NEUF_{role}")
                old = self.create_agent(f"ANCIEN_{role}", role, "Mme X", [level])
                sync_tasks(no_sql_db=old.no_sql_db_name)
                self.assertTrue(contents(self.db(old)))
                self.assertEqual(contents(self.db(new)), contents(self.db(old)))
                # and this function finds nothing to add
                count = len(self.db(new))
                sync_tasks(no_sql_db=new.no_sql_db_name)
                self.assertEqual(len(self.db(new)), count)

    def test_nothing_is_left_after_a_failure(self):
        with mock.patch.object(
            FakeDatabase, "bulk_docs", return_value=[{"error": "forbidden"}]
        ):
            with self.assertLogs("dashboard.agents", "ERROR"):
                response = self.create()
        self.assertContains(response, "pas été créé")
        self.assertFalse(Facilitator.objects.filter(username="NDAH_A").exists())
        self.assertEqual(len(self.couch["_users"]), 0)

    def test_errors(self):
        cases = [
            ({"username": "ALI_A"}, "déjà utilisé"),
            ({"password2": "autre"}, "sont différents"),
            ({"level_ids": []}, "au moins une localité"),
            ({"level_ids": ["99"]}, "existe plus"),
            ({"level_ids": ["12"]}, "au moins un niveau"),
            ({"administrative_levels": "[1]"}, "illisible"),
        ]
        for data, message in cases:
            with self.subTest(message=message):
                self.assertContains(self.create(**data), message)
        self.assertEqual(Facilitator.objects.count(), 4)

    def test_agents_created_in_the_same_second(self):
        with mock.patch("authentication.models.time.time", return_value=1900000000):
            self.create()
            self.create(username="AUTRE")
        numbers = Facilitator.objects.filter(no_sql_user__startswith="19")
        self.assertEqual(numbers.count(), 2)


class UpdateAgentTests(AgentPagesTestCase):
    def test_added_locality_gets_its_tasks_and_the_others_do_not_change(self):
        ids = [*("10", "11", "12"), "13", "14"]
        before = {k: dict(v) for k, v in self.db(self.fc).items()}
        self.assertEqual(self.update(self.fc, [*ids, "23"]).status_code, 302)
        self.assertEqual(
            [name for name in self.task_names(self.fc) if name[0] == "23"],
            [("23", "T1"), ("23", "T3")],
        )
        agent_doc = self.doc(self.fc)
        for id, doc in before.items():
            if id != agent_doc["_id"]:
                self.assertEqual(dict(self.db(self.fc)[id]), doc)
        self.assertEqual(agent_doc["administrative_levels"][-1]["name"], "PARTAGO")
        self.assertEqual(statistics.read_agent(self.fc).progress.total, 8)

    def test_removed_locality_keeps_its_tasks_in_the_database(self):
        count = len(self.db(self.fc))
        self.update(self.fc, ["10", "11", "12", "13"])
        self.assertEqual(len(self.db(self.fc)), count)
        self.assertEqual(statistics.read_agent(self.fc).progress.total, 3)

    def test_password_and_active(self):
        ids = ["10", "11", "12", "13", "14"]
        old = Facilitator.objects.get(pk=self.fc.pk).password
        self.update(self.fc, ids)
        self.fc.refresh_from_db()
        self.assertEqual((self.fc.password, self.fc.active), (old, True))
        self.assertEqual(self.fc.fullname, "Mme N'DAH Awa")
        self.update(self.fc, ids, active="", password1="Zk4-rose", password2="Zk4-rose")
        self.fc.refresh_from_db()
        self.assertFalse(self.fc.active)
        self.assertTrue(check_password("Zk4-rose", self.fc.password))

    def test_role_of_an_agent_who_worked_does_not_change(self):
        before = contents(self.db(self.fc))
        response = self.update(self.fc, ["10", "11", "12", "13"], role="SC")
        self.assertContains(response, "ne peut plus changer")
        self.fc.refresh_from_db()
        self.assertEqual(self.fc.role, "FC")
        self.assertEqual(contents(self.db(self.fc)), before)

    def test_role_of_a_new_agent(self):
        self.create()
        agent = Facilitator.objects.get(username="NDAH_A")
        self.update(agent, ["10", "11", "12"], role="SC")
        agent.refresh_from_db()
        self.assertEqual((agent.role, self.doc(agent)["role"]), ("SC", "SC"))
        self.assertEqual(self.task_names(agent), [("12", "T2")])

    def test_work_started_in_any_way(self):
        for change in [
            {"completed": True},
            {"form_response": [{"a": 1}]},
            {"last_updated": "2025-9-5 8:3:12"},
            {"attachments": [{"name": "A", "attachment": {"uri": "file://a"}}]},
        ]:
            self.assertTrue(agents._is_started(change), change)
        self.assertFalse(
            agents._is_started(
                {"last_updated": "0000-00-00 00:00:00", "attachments": [{"name": "A"}]}
            )
        )

    def test_failure_leaves_the_localities_unchanged(self):
        with mock.patch.object(
            FakeDatabase, "bulk_docs", return_value=[{"error": "forbidden"}]
        ):
            with self.assertLogs("dashboard.agents", "ERROR"):
                response = self.update(self.fc, ["10", "11", "12", "13", "23"])
        self.assertContains(response, "pas pu être enregistrées")
        self.assertEqual(len(self.doc(self.fc)["administrative_levels"]), 5)

    def test_page_shows_the_agent(self):
        self.doc(self.fc)["name"] = "N'DAH"
        url = reverse("dashboard:facilitators:update", args=[self.fc.pk])
        response = self.client.get(url)
        self.assertContains(response, 'value="N&#x27;DAH"')
        self.assertContains(response, '{"id": "13", "name": "GAH", "type": "village"}')
