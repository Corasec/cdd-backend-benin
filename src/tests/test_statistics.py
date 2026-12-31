from datetime import date, datetime
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from authentication.models import Facilitator
from dashboard import statistics
from dashboard.activity import get_activities
from process_manager.models import Activity, Task
from tests.base import ProjectTestCase
from tests.fakes import FakeDatabase

AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}

LEVELS = [
    # id, name, type, parent
    ("1", "BENIN", None, None),
    ("10", "BORGOU", "département", "1"),
    ("20", "DONGA", "département", "1"),
    ("11", "NIKKI", "commune", "10"),
    ("12", "OUENOU", "arrondissement", "11"),
    ("13", "GAH", "village", "12"),
    ("14", "TASSO", "village", "12"),
    ("15", "SANSI", "village", "12"),
    ("21", "BASSILA", "commune", "20"),
    ("22", "ALEDJO", "arrondissement", "21"),
    ("23", "PARTAGO", "village", "22"),
]
PARENTS = ["10", "11", "12"]


class StatisticsTestCase(ProjectTestCase):
    """An FC and an SC in one zone, an FC in another one, and a test account."""

    def setUp(self):
        super().setUp()
        self.create_process()
        other = Task(
            name="T3",
            description="d",
            project=self.project,
            phase=self.phase,
            activity=self.activities[1],
            order=1,
        )
        other.save()
        self.tasks.append(other)
        for id, name, level, parent in LEVELS:
            self.couch["administrative_levels"].create_document(
                {
                    "type": "administrative_level",
                    "administrative_id": id,
                    "name": name,
                    "administrative_level": level,
                    "parent_id": parent,
                }
            )
        # 3 tasks in each village, all completed in GAH, one in TASSO
        self.fc = self.create_agent("ALI_A", "FC", "M. ALI", ["13", "14"])
        self.add_tasks(self.fc, "13", [1, 1, 1], "2025-9-5 8:3:12")
        self.add_tasks(self.fc, "14", [1, 0, 0], "2025-10-12 18:30:2")
        # a village now given to another agent: its old tasks stay in this database
        self.add_tasks(self.fc, "15", [1, 1, 1], "2025-11-1 8:0:0")
        self.fc2 = self.create_agent("BIO_B", "FC", "Mme BIO", ["15", "23"])
        self.add_tasks(self.fc2, "15", [1, 1, 0], "2025-10-2 8:0:0")
        self.add_tasks(self.fc2, "23", [0, 0, 0], None)
        self.sc = self.create_agent("CHABI_C", "SC", "M. CHABI", ["12"])
        self.add_tasks(self.sc, "12", [1], "2025-9-1 8:0:0")
        self.test_agent = self.create_agent("testFC", "FC", "M. TEST", ["13"])
        self.add_tasks(self.test_agent, "13", [0, 0, 0], "2025-9-5 8:0:0")

    def create_agent(self, username, role, fullname, level_ids, **kwargs):
        number = str(1800000000 + Facilitator.objects.count())
        agent = self.create_facilitator(
            username=username,
            role=role,
            fullname=fullname,
            code=number,
            no_sql_user=number,
            no_sql_db_name=f"facilitator_{number}",
            **kwargs,
        )
        names = {id: name for id, name, *_ in LEVELS}
        ids = level_ids + [p for p in PARENTS if p not in level_ids]
        doc = next(iter(self.couch[agent.no_sql_db_name].values()))
        doc["administrative_levels"] = [{"id": i, "name": names[i]} for i in ids]
        return agent

    def add_tasks(self, agent, level_id, completed, last_updated):
        for task, done in zip(self.tasks, completed):
            self.couch[agent.no_sql_db_name].create_document(
                {
                    "type": "task",
                    "sql_id": task.id,
                    "name": task.name,
                    "phase_name": task.phase.name,
                    "activity_name": task.activity.name,
                    "order": task.order,
                    "administrative_level_id": level_id,
                    "administrative_level_name": level_id,
                    "completed": bool(done),
                    "completed_date": last_updated if done else "0000-00-00 00:00:00",
                    "last_updated": last_updated,
                    "attachments": [],
                    "form": [],
                    "form_response": [],
                }
            )


class AgentDataTests(StatisticsTestCase):
    def test_only_tasks_of_the_localities_given_to_the_agent(self):
        data = statistics.get_agents_data([self.fc])[self.fc.no_sql_db_name]
        self.assertEqual(data.progress, (4, 6))
        self.assertEqual(data.progress.percentage, 66.67)

    def test_dates_without_zeros_are_compared_as_dates(self):
        data = statistics.get_agents_data([self.fc])
        activity = get_activities([self.fc], data)[self.fc.no_sql_db_name]
        self.assertEqual(activity.last_work, datetime(2025, 10, 12, 18, 30, 2))
        # the open tasks changed in October are not completed
        self.assertEqual(
            activity.months, {date(2025, 9, 1): (3, 1), date(2025, 10, 1): (1, 1)}
        )
        self.assertIsNone(statistics.parse_date("0000-00-00 00:00:00"))

    def test_more_than_25_documents(self):
        for level_id in ["13"] * 20:
            self.add_tasks(self.fc, level_id, [0, 0, 0], None)
        self.assertEqual(statistics.read_agent(self.fc).progress.total, 66)

    def test_databases_are_read_once(self):
        agents = list(Facilitator.objects.all())
        query = FakeDatabase.get_query_result
        with mock.patch.object(
            FakeDatabase, "get_query_result", autospec=True, side_effect=query
        ) as reads:
            statistics.get_agents_data(agents)
            self.assertEqual(reads.call_count, 4)
            statistics.get_agents_data(agents)
            self.assertEqual(reads.call_count, 4)
            statistics.read_agent(self.fc)
            self.assertEqual(reads.call_count, 5)

    def test_unreadable_database_is_reported_and_not_cached(self):
        with mock.patch.object(FakeDatabase, "get_query_result", side_effect=OSError):
            with self.assertLogs("dashboard.statistics", "ERROR"):
                data = statistics.get_agents_data([self.fc])
        self.assertFalse(data[self.fc.no_sql_db_name].available)
        data = statistics.get_agents_data([self.fc])
        self.assertTrue(data[self.fc.no_sql_db_name].available)

    def test_test_accounts(self):
        self.create_agent("ZIME", "FC", "M. ZIME", [], training_mode=True)
        self.create_agent("YAROU", "FC", "M. YAROU", [], develop_mode=True)
        self.create_agent("FC_12", "FC", "M. X", [])
        self.assertEqual(
            {a.username for a in statistics.real_agents()},
            {"ALI_A", "BIO_B", "CHABI_C"},
        )


class DiagnosticsTests(StatisticsTestCase):
    def setUp(self):
        super().setUp()
        self.login()

    def ask(self, field, value, status=200):
        response = self.client.get(
            reverse("dashboard:diagnostics:get_tasks_diagnostics_view"),
            {"type": field, "sql_id": value},
            **AJAX,
        )
        self.assertEqual(response.status_code, status)
        return response.json() if status == 200 else None

    def counts(self, row):
        return {
            k: (row[k]["completed"], row[k]["total"]) for k in ("fc", "sc", "total")
        }

    def test_zone_separates_fc_and_sc(self):
        for field, value in [("departement", "10"), ("arrondissement", "12")]:
            with self.subTest(field=field):
                data = self.ask(field, value)
                self.assertEqual(
                    self.counts(data["rows"][0]),
                    {"fc": (6, 9), "sc": (1, 1), "total": (7, 10)},
                )
                self.assertEqual(data["nbr_villages"], 3)
                self.assertEqual(data["nbr_facilitators"], 3)

    def test_village(self):
        data = self.ask("village", "15")
        self.assertEqual(data["rows"][0]["name"], "SANSI")
        self.assertEqual(data["rows"][0]["total"]["percentage"], 66.67)

    def test_phase_activity_and_task_count_every_village(self):
        expected = {
            ("phase", self.phase.pk): {"BORGOU": (7, 10), "DONGA": (0, 3)},
            ("activity", self.activities[0].pk): {"BORGOU": (6, 7), "DONGA": (0, 2)},
            ("activity", self.activities[1].pk): {"BORGOU": (1, 3), "DONGA": (0, 1)},
            ("task", self.tasks[0].pk): {"BORGOU": (4, 4), "DONGA": (0, 1)},
            ("phase", self.phase2.pk): {"BORGOU": (0, 0), "DONGA": (0, 0)},
        }
        for (field, value), rows in expected.items():
            with self.subTest(field=field, value=value):
                data = self.ask(field, value)
                self.assertEqual(
                    {r["name"]: self.counts(r)["total"] for r in data["rows"]}, rows
                )
        self.assertEqual(self.ask("phase", self.phase.pk)["nbr_villages"], 4)

    def test_wrong_parameters(self):
        for field, value in [
            ("village", "99"),
            ("task", "x"),
            ("x", "1"),
            ("task", ""),
        ]:
            with self.subTest(field=field, value=value):
                self.ask(field, value, status=404)

    def test_page(self):
        response = self.client.get(reverse("dashboard:diagnostics:diagnostics"))
        context = response.context
        self.assertEqual((context["total_fc"], context["total_sc"]), (2, 1))
        self.assertEqual(context["percent_le_30"], 0)
        self.assertEqual(context["percent_in_30_50"], 1)
        self.assertEqual(context["percent_in_50_80"], 1)
        self.assertEqual(context["percent_at_100"], 1)
        months = dict(context["monthly_activity"])
        self.assertEqual(months[date(2025, 9, 1)], {"total": 2, "FC_M.": 1, "SC_M.": 1})
        self.assertContains(response, "octobre 2025")
        self.assertNotContains(response, "chiffres sont incomplets")

    def test_statistics_do_not_wait_for_the_map(self):
        html = self.client.get(
            reverse("dashboard:diagnostics:diagnostics")
        ).content.decode()
        # hidden from the start: only a request for statistics shows it
        self.assertIn('id="statistics-spin" style="display: none;"', html)
        map_script = html[html.index("function showMap()") : html.index("showMap();\n")]
        self.assertNotIn("statistics_spin", map_script)

    def test_page_says_when_figures_are_incomplete(self):
        broken = self.fc.no_sql_db_name
        read = statistics._read_agent

        def read_agent(client, name):
            return statistics.UNAVAILABLE if name == broken else read(client, name)

        with mock.patch.object(statistics, "_read_agent", read_agent):
            response = self.client.get(reverse("dashboard:diagnostics:diagnostics"))
        self.assertContains(response, "Les données de 1 agent(s)")


class AgentPagesTests(StatisticsTestCase):
    def setUp(self):
        super().setUp()
        self.login(admin=True)

    def agents(self, **params):
        response = self.client.get(
            reverse("dashboard:facilitators:facilitators_list"), params, **AJAX
        )
        return {
            f.username: f.task_completion_status
            for f in response.context["facilitators"]
        }

    def test_list(self):
        self.assertEqual(
            self.agents(),
            {"ALI_A": 66.67, "BIO_B": 33.33, "CHABI_C": 100, "testFC": 0},
        )

    def test_list_filters(self):
        for params, expected in [
            ({"id_village": "15"}, {"BIO_B"}),
            ({"id_village": "23"}, {"BIO_B"}),
            ({"id_departement": "20"}, {"BIO_B"}),
            ({"id_arrondissement": "12", "id_role": "SC"}, {"CHABI_C"}),
            ({"id_role": "SC"}, {"CHABI_C"}),
            ({"is_training": "True"}, set()),
        ]:
            with self.subTest(params=params):
                self.assertEqual(set(self.agents(**params)), expected)

    def task_list(self, **params):
        url = reverse("dashboard:facilitators:task_list", args=[self.fc.no_sql_db_name])
        return self.client.get(url, params, **AJAX)

    def test_task_list_counts_only_what_is_given_to_the_agent(self):
        response = self.task_list(index=0, offset=4)
        self.assertEqual(response.context["total_tasks"], 6)
        self.assertEqual(response.context["total_tasks_completed"], 4)
        self.assertEqual(len(response.context["tasks"]), 4)
        self.assertEqual(
            {
                i["name"]: (i["total_tasks_completed"], i["total_tasks_uncompleted"])
                for i in response.context["administrative_levels_with_infos"]
            },
            {"GAH": (3, 0), "TASSO": (1, 2)},
        )
        self.assertContains(response, "Octobre 2025")

    def test_task_list_filters(self):
        self.assertEqual(
            self.task_list(administrative_level="14").context["total_tasks"], 3
        )
        self.assertEqual(self.task_list(activity="A2").context["total_tasks"], 2)
        # a village of another agent
        self.assertEqual(
            self.task_list(administrative_level="15").context["total_tasks"], 0
        )

    def test_profile_shows_the_last_activity(self):
        url = reverse("dashboard:facilitators:detail", args=[self.fc.no_sql_db_name])
        activity = self.client.get(url).context["activity"]
        self.assertEqual(activity.last_work, datetime(2025, 10, 12, 18, 30, 2))

    def test_pages_never_write_to_couchdb(self):
        before = {
            name: {k: dict(v) for k, v in db.items()} for name, db in self.couch.items()
        }
        self.task_list()
        self.agents()
        self.client.get(reverse("dashboard:diagnostics:diagnostics"))
        after = {
            name: {k: dict(v) for k, v in db.items()} for name, db in self.couch.items()
        }
        for name in before:
            docs = after[name].values()
            for doc in docs:  # added in memory for the display only
                for key in ("phase_order", "activity_order"):
                    doc.pop(key, None)
        self.assertEqual({n: after[n] for n in before}, before)
        self.assertEqual([db.writes for db in self.couch.values() if db.writes], [])


class MoveTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.create_process()
        self.login(admin=True)

    def move(self, kind, obj, direction):
        self.client.post(reverse(f"dashboard:{kind}:Move{direction}", args=[obj.pk]))

    def orders(self, objects):
        design = self.couch["process_design"]
        result = []
        for obj in objects:
            obj.refresh_from_db()
            self.assertEqual(design[obj.couch_id]["order"], obj.order)
            result.append(obj.order)
        return result

    def test_other_phases_are_not_changed(self):
        others = []
        for order in (1, 2):
            other = Activity(
                name=f"B{order}",
                description="d",
                project=self.project,
                phase=self.phase2,
                total_tasks=0,
                order=order,
            )
            other.save()
            others.append(other)
        self.move("activities", self.activities[1], "Up")
        self.assertEqual(self.orders(self.activities), [2, 1])
        self.assertEqual(self.orders(others), [1, 2])

    def test_other_activities_are_not_changed(self):
        others = []
        for order in (1, 2):
            other = Task(
                name=f"U{order}",
                description="d",
                project=self.project,
                phase=self.phase,
                activity=self.activities[1],
                order=order,
            )
            other.save()
            others.append(other)
        self.move("tasks", self.tasks[0], "Down")
        self.assertEqual(self.orders(self.tasks), [2, 1])
        self.assertEqual(self.orders(others), [1, 2])

    def test_first_and_last_do_not_move(self):
        self.move("phases", self.phase, "Up")
        self.move("phases", self.phase2, "Down")
        self.assertEqual(self.orders([self.phase, self.phase2]), [1, 2])

    def test_gap_and_equal_orders(self):
        for before, after in [((1, 5), [5, 1]), ((3, 3), [2, 1])]:
            with self.subTest(before=before):
                for task, order in zip(self.tasks, before):
                    Task.objects.filter(pk=task.pk).update(order=order)
                    self.couch["process_design"][task.couch_id]["order"] = order
                self.move("tasks", self.tasks[1], "Up")
                self.assertEqual(self.orders(self.tasks), after)


class LocalityListTests(StatisticsTestCase):
    def setUp(self):
        super().setUp()
        self.login(admin=True)

    def test_choices_of_the_next_level(self):
        url = reverse(
            "dashboard:administrative_levels:get_choices_for_next_administrative_level"
        )

        def ask(**params):
            data = self.client.get(url, params, **AJAX).json()
            return [(d["administrative_id"], d["administrative_level"]) for d in data]

        self.assertEqual(ask(parent_id="11"), [("12", "arrondissement")])
        self.assertEqual(
            ask(parent_id="12"),
            [("13", "village"), ("15", "village"), ("14", "village")],
        )
        self.assertEqual(ask(parent_id="12", exclude_lower_level="1"), [])
        self.assertEqual(ask(parent_id="13"), [])
        self.assertEqual(ask(), [("1", "")])  # the country

    def test_ancestors(self):
        url = reverse(
            "dashboard:administrative_levels:get_ancestor_administrative_levels"
        )
        for value, expected in [("13", ["1", "10", "11", "12"]), ("", []), ("x", [])]:
            response = self.client.get(url, {"administrative_id": value}, **AJAX)
            self.assertEqual(response.json(), expected)

    def test_filters_of_an_agent(self):
        design = self.couch["process_design"]
        db = self.couch[self.fc.no_sql_db_name]
        for obj in [self.phase2, self.phase, *self.activities]:
            db.create_document(dict(design[obj.couch_id]))
        url = reverse("dashboard:facilitators:detail", args=[self.fc.no_sql_db_name])
        fields = self.client.get(url).context["form"].fields
        choices = {n: [c[0] for c in f.widget.choices][1:] for n, f in fields.items()}
        self.assertEqual(
            choices,
            {
                "administrative_level": ["13", "14"],
                "phase": ["Ph1", "Ph2"],
                "activity": ["A1", "A2"],
                "task": ["T1", "T2", "T3"],
            },
        )

    def test_creation_form_starts_with_the_departments(self):
        response = self.client.get(reverse("dashboard:facilitators:create"))
        field = response.context["form"].fields["administrative_level"]
        self.assertEqual(field.label, "DÉPARTEMENT")
        self.assertEqual(
            list(field.choices), [("", ""), ("10", "BORGOU"), ("20", "DONGA")]
        )

    def test_number_of_queries_does_not_grow(self):
        for name in ("tasks:tasks_list", "zones:list", "diagnostics:diagnostics"):
            with self.subTest(name=name), CaptureQueriesContext(connection) as queries:
                self.client.get(reverse(f"dashboard:{name}"))
                self.assertLess(len(queries), 10)
