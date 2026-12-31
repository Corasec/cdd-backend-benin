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

    def add_file(self, agent, uri):
        """A file on the first completed task of the agent."""
        docs = self.couch[agent.no_sql_db_name].values()
        doc = next(d for d in docs if d["type"] == "task" and d["completed"])
        doc["attachments"] = [
            *doc["attachments"],
            {"name": "PV", "attachment": {"uri": uri}},
        ]
        return doc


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

    def ask(self, status=200, **params):
        response = self.client.get(
            reverse("dashboard:diagnostics:results"), params, **AJAX
        )
        self.assertEqual(response.status_code, status)
        return response

    def groups(self, **params):
        return {
            group["name"]: tuple(tuple(group[k]) for k in ("fc", "sc", "total"))
            for group in self.ask(**params).context["groups"]
        }

    def test_groups_are_the_localities_just_below(self):
        nikki = ((6, 9), (1, 1), (7, 10))
        for params, expected in [
            ({}, {"BORGOU": nikki, "DONGA": ((0, 3), (0, 0), (0, 3))}),
            ({"departement": "10"}, {"NIKKI": nikki}),
            ({"departement": "10", "commune": "11"}, {"OUENOU": nikki}),
            (
                # the work of the SC belongs to the arrondissement itself
                {"arrondissement": "12"},
                {
                    "GAH": ((3, 3), (0, 0), (3, 3)),
                    "TASSO": ((1, 3), (0, 0), (1, 3)),
                    "SANSI": ((2, 3), (0, 0), (2, 3)),
                    "OUENOU (arrondissement)": ((0, 0), (1, 1), (1, 1)),
                },
            ),
            ({"village": "15"}, {"SANSI (village)": ((2, 3), (0, 0), (2, 3))}),
        ]:
            with self.subTest(params=params):
                self.assertEqual(self.groups(**params), expected)

    def test_filters_on_the_tasks(self):
        for params, borgou, donga in [
            ({"phase": self.phase.pk}, (7, 10), (0, 3)),
            ({"activity": self.activities[0].pk}, (6, 7), (0, 2)),
            ({"activity": self.activities[1].pk}, (1, 3), (0, 1)),
            ({"task": self.tasks[0].pk}, (4, 4), (0, 1)),
            ({"phase": self.phase2.pk}, (0, 0), (0, 0)),
        ]:
            with self.subTest(params=params):
                groups = self.groups(**params)
                self.assertEqual(groups["BORGOU"][2], borgou)
                self.assertEqual(groups["DONGA"][2], donga)

    def test_zone_and_tasks_together(self):
        context = self.ask(arrondissement="12", task=self.tasks[0].pk).context
        self.assertEqual(context["summary"]["total"], (4, 4))
        self.assertEqual((context["nbr_agents"], context["nbr_villages"]), (3, 3))

    def test_unknown_values(self):
        for params in [{"village": "99"}, {"task": "x"}, {"phase": "999"}]:
            with self.subTest(params=params):
                self.ask(status=404, **params)

    def test_figures(self):
        response = self.ask(year="2025")
        context = response.context
        self.assertEqual(context["roles"], {"FC": 2, "SC": 1})
        self.assertEqual([b["count"] for b in context["bands"]], [0, 1, 1, 1])
        self.assertEqual((context["low"], context["done"]), (0, 1))
        months = dict(context["months"])
        september = months[date(2025, 9, 1)]
        self.assertEqual(
            (september["total"], september["FC_M."], september["SC_M."]), (2, 1, 1)
        )
        self.assertContains(response, "Octobre 2025")
        self.assertNotContains(response, "chiffres sont incomplets")
        column = context["columns"][8]
        self.assertEqual(column["month"], date(2025, 9, 1))
        self.assertEqual(column["parts"], [("fc", "FC", 1, 50), ("sc", "SC", 1, 50)])

    def test_figures_are_the_ones_of_the_list_behind_them(self):
        today = date(2026, 1, 8)
        self.add_file(self.fc, "file:///data/photo.jpg")
        with mock.patch("dashboard.activity.local_today", return_value=today):
            for params in [{}, {"departement": "10"}, {"village": "23"}]:
                context = self.ask(**params).context
                for state, number in [
                    ("inactive3", context["inactive"]["three"]),
                    ("inactive6", context["inactive"]["six"]),
                    ("low", context["low"]),
                    ("done", context["finished"]),
                ]:
                    with self.subTest(params=params, state=state):
                        url = context["links"][state]
                        query = url.partition("?")[2]
                        page = self.client.get(
                            reverse("dashboard:facilitators:facilitators_list")
                            + f"?{query}",
                            **AJAX,
                        )
                        self.assertEqual(page.context["page"].paginator.count, number)
            self.assertEqual(self.ask().context["inactive"], {"three": 1, "six": 0})
            self.assertEqual(self.ask().context["not_sent"], 1)

    def test_page_says_when_figures_are_incomplete(self):
        broken = self.fc.no_sql_db_name
        read = statistics._read_agent

        def read_agent(client, name):
            return statistics.UNAVAILABLE if name == broken else read(client, name)

        with mock.patch.object(statistics, "_read_agent", read_agent):
            self.assertContains(self.ask(), "Les données de 1 agent(s)")


class CascadeTests(StatisticsTestCase):
    def test_each_choice_knows_its_parent(self):
        self.login()
        for name in ("diagnostics:diagnostics", "facilitators:list"):
            html = self.client.get(reverse(f"dashboard:{name}")).content.decode()
            self.assertInHTML('<option value="13" data-parent="12">GAH</option>', html)
            self.assertInHTML(
                '<option value="21" data-parent="20">BASSILA</option>', html
            )
        html = self.client.get(reverse("dashboard:diagnostics:diagnostics"))
        task = self.tasks[2]
        self.assertContains(
            html,
            f'<option value="{task.pk}" data-parent="{task.activity_id}">T3</option>',
            html=True,
        )


class AgentPagesTests(StatisticsTestCase):
    def setUp(self):
        super().setUp()
        self.login(admin=True)

    def ask_list(self, **params):
        return self.client.get(
            reverse("dashboard:facilitators:facilitators_list"), params, **AJAX
        )

    def agents(self, **params):
        return {
            agent.username: agent.progress.percentage
            for agent in self.ask_list(**params).context["facilitators"]
        }

    def test_list(self):
        self.assertEqual(
            self.agents(), {"ALI_A": 66.67, "BIO_B": 33.33, "CHABI_C": 100}
        )
        self.assertEqual(self.agents(state="test"), {"testFC": 0})

    def test_list_filters(self):
        for params, expected in [
            ({"village": "15"}, {"BIO_B"}),
            ({"village": "23"}, {"BIO_B"}),
            ({"departement": "20"}, {"BIO_B"}),
            ({"departement": "10", "village": "13"}, {"ALI_A"}),
            ({"arrondissement": "12", "role": "SC"}, {"CHABI_C"}),
            ({"role": "SC"}, {"CHABI_C"}),
            ({"q": "bio"}, {"BIO_B"}),
            ({"q": "tasso"}, {"ALI_A"}),
            ({"q": "rien"}, set()),
            ({"state": "done"}, {"CHABI_C"}),
            ({"state": "low"}, set()),
            ({"is_training": "True"}, set()),
        ]:
            with self.subTest(params=params):
                self.assertEqual(set(self.agents(**params)), expected)

    def test_list_states(self):
        self.create_agent("NEUF", "FC", "M. NEUF", ["14"])
        self.add_file(self.fc, "file:///data/photo.jpg")
        self.add_file(self.sc, "https://storage/photo.jpg")
        for day, three, six in [
            (date(2026, 1, 1), {"NEUF"}, {"NEUF"}),
            (date(2026, 1, 3), {"NEUF", "BIO_B"}, {"NEUF"}),
            (
                date(2026, 4, 5),
                {"NEUF", "BIO_B", "ALI_A"},
                {"NEUF", "BIO_B"},
            ),
        ]:
            with self.subTest(day=day):
                with mock.patch("dashboard.activity.local_today", return_value=day):
                    self.assertEqual(set(self.agents(state="inactive3")), three)
                    self.assertEqual(set(self.agents(state="inactive6")), six)
        self.assertEqual(set(self.agents(state="not_sent")), {"ALI_A"})

    def test_agent_who_has_finished_is_not_inactive(self):
        day = date(2027, 1, 1)
        with mock.patch("dashboard.activity.local_today", return_value=day):
            response = self.ask_list(village="", role="SC")
            self.assertContains(response, "✓ Terminé")
            self.assertNotContains(response, "Inactif 6 mois")
            url = reverse(
                "dashboard:facilitators:detail", args=[self.sc.no_sql_db_name]
            )
            response = self.client.get(url)
            self.assertContains(response, "✓ Terminé")
            self.assertNotContains(response, "Aucune activité depuis")

    def test_list_order_and_pages(self):
        for sort, expected in [
            ("name", ["ALI_A", "BIO_B", "CHABI_C"]),
            ("-name", ["CHABI_C", "BIO_B", "ALI_A"]),
            ("progress", ["BIO_B", "ALI_A", "CHABI_C"]),
            ("-activity", ["ALI_A", "BIO_B", "CHABI_C"]),
            ("levels", ["CHABI_C", "ALI_A", "BIO_B"]),
            ("x", ["ALI_A", "BIO_B", "CHABI_C"]),
        ]:
            with self.subTest(sort=sort):
                self.assertEqual(list(self.agents(sort=sort)), expected)
        with mock.patch("dashboard.facilitators.views.AGENTS_BY_PAGE", 2):
            self.assertEqual(list(self.agents(sort="name", page=2)), ["CHABI_C"])

    def task_list(self, **params):
        url = reverse("dashboard:facilitators:task_list", args=[self.fc.no_sql_db_name])
        return self.client.get(url, params, **AJAX)

    def count_tasks(self, **params):
        return self.task_list(**params).context["page"].paginator.count

    def test_task_list_counts_only_what_is_given_to_the_agent(self):
        self.assertEqual(self.count_tasks(), 6)
        with mock.patch("dashboard.facilitators.views.TASKS_BY_PAGE", 4):
            self.assertEqual(len(self.task_list().context["rows"]), 4)
            response = self.task_list(page=2)
            self.assertEqual(len(response.context["rows"]), 2)
            self.assertContains(response, "2 / 2")

    def test_task_list_filters(self):
        self.add_file(self.fc, "file:///data/photo.jpg")
        for params, number in [
            ({"administrative_level": "14"}, 3),
            ({"activity": "A2"}, 2),
            ({"phase": self.phase.name, "activity": "A2"}, 2),
            ({"administrative_level": "15"}, 0),  # a village of another agent
            ({"status": "completed"}, 4),
            ({"status": "remaining"}, 2),
            ({"status": "not_sent"}, 1),
        ]:
            with self.subTest(params=params):
                self.assertEqual(self.count_tasks(**params), number)

    def test_received_files_are_counted(self):
        for uri in ("file:///data/photo.jpg", ""):
            self.add_file(self.fc, uri)
        self.assertEqual(self.count_tasks(status="with_files"), 0)
        self.add_file(self.fc, "https://storage/cdd/proof_of_work/PV.pdf?signature=1")
        self.assertEqual(self.count_tasks(status="with_files"), 1)
        self.assertEqual(self.count_tasks(status="with_photos"), 0)
        self.add_file(self.fc, "https://storage/cdd/proof_of_work/a.JPG?signature=1")
        self.add_file(self.fc, "https://storage/cdd/proof_of_work/b.docx?signature=1")
        self.assertEqual(self.count_tasks(status="with_photos"), 1)
        url = reverse("dashboard:facilitators:task_list", args=[self.fc.no_sql_db_name])
        response = self.client.get(url, {"status": "with_files"}, **AJAX)
        self.assertEqual(response.context["rows"][0]["files"], (1, 2))
        self.assertContains(response, 'title="1 photo"')
        self.assertContains(response, 'title="2 documents"')
        # in the list, then with the other files of the task
        self.assertContains(response, "/a.JPG/?small=1", count=2)
        self.assertContains(response, "<img", count=2)
        self.assertContains(response, "Ouvrir le PDF", count=1)
        self.assertContains(response, "Ouvrir le fichier", count=1)

    def test_thumbnails_of_a_task(self):
        for number in range(6):
            self.add_file(self.fc, f"https://storage/cdd/proof_of_work/{number}.jpg")
        row = self.task_list(status="with_photos").context["rows"][0]
        self.assertEqual(len(row["thumbnails"]), 4)
        self.assertEqual(row["more_photos"], 2)

    def test_last_photo_of_an_agent(self):
        url = reverse("dashboard:facilitators:detail", args=[self.fc.no_sql_db_name])
        self.assertIsNone(self.client.get(url).context["last_photo"])
        docs = self.couch[self.fc.no_sql_db_name].values()
        done = [d for d in docs if d["type"] == "task" and d["completed"]]
        given = [d for d in done if str(d["administrative_level_id"]) in ("13", "14")]
        for day, doc in enumerate(given[:3], 1):
            doc["completed_date"] = f"2026-03-0{day} 10:00:00"
            uri = f"https://storage/cdd/proof_of_work/{day}.jpg?signature=1"
            doc["attachments"] = [{"name": "Photo", "attachment": {"uri": uri}}]
        given[2]["attachments"][0]["attachment"]["uri"] = "file:///data/3.jpg"
        response = self.client.get(url)
        self.assertEqual(response.context["last_photo"]["uri"], "proof_of_work/2.jpg")
        self.assertContains(response, "proof_of_work/2.jpg/?small=1", count=1)
        self.assertNotContains(response, "signature")

    def test_task_shows_its_form_and_its_files(self):
        self.add_file(self.fc, "https://storage/a/photo.jpg?signature=1")
        doc = self.add_file(self.fc, "file:///data/photo.jpg")
        doc["form"] = [
            {
                "options": {
                    "fields": {
                        "membres": {"label": "Membres du comité", "fields": {}},
                    }
                }
            }
        ]
        doc["form_response"] = [
            {"membres": [{"nomComplet": "Orou <b>", "present": True}]}
        ]
        response = self.task_list()
        self.assertContains(response, "Membres du comité")
        self.assertContains(response, "Orou &lt;b&gt;")
        self.assertContains(response, "<dd>Oui</dd>")
        self.assertContains(response, "Restée sur le téléphone")
        self.assertNotContains(response, "signature=1")

    def test_profile(self):
        url = reverse("dashboard:facilitators:detail", args=[self.fc.no_sql_db_name])
        response = self.client.get(url)
        context = response.context
        self.assertEqual(
            context["activity"].last_work, datetime(2025, 10, 12, 18, 30, 2)
        )
        self.assertEqual(
            context["levels"], [("TASSO", (1, 3), "14"), ("GAH", (3, 3), "13")]
        )
        self.assertEqual(context["zones"], ["NIKKI (BORGOU)"])
        self.assertContains(response, "Octobre 2025")
        # the bars need a dot, whatever the language of the page
        self.assertContains(response, "width: 66.7%")

    def test_pages_never_write_to_couchdb(self):
        before = {
            name: {k: dict(v) for k, v in db.items()} for name, db in self.couch.items()
        }
        self.task_list()
        self.agents()
        self.client.get(reverse("dashboard:diagnostics:results"), **AJAX)
        after = {
            name: {k: dict(v) for k, v in db.items()} for name, db in self.couch.items()
        }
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
                "status": [
                    "completed",
                    "remaining",
                    "with_photos",
                    "with_files",
                    "not_sent",
                ],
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
        names = "tasks:list tasks:results zones:list zones:results phases:list"
        names += " activities:list diagnostics:diagnostics"
        for name in names.split():
            with self.subTest(name=name), CaptureQueriesContext(connection) as queries:
                response = self.client.get(
                    reverse(f"dashboard:{name}"),
                    headers={"X-Requested-With": "XMLHttpRequest"},
                )
                self.assertEqual(response.status_code, 200)
                self.assertLess(len(queries), 10)
