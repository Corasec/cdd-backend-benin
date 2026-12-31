from unittest import mock

from django.urls import reverse

from dashboard import statistics
from dashboard.utils import strip_accents
from tests.test_statistics import StatisticsTestCase


class ZoneProgressTests(StatisticsTestCase):
    def setUp(self):
        super().setUp()
        self.login()

    def get(self, level_id=None, status=200, **params):
        if level_id:
            level_type = statistics.get_levels()[level_id].type
            params[strip_accents(level_type)] = level_id
        response = self.client.get(
            reverse("dashboard:zones:results"),
            params,
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(response.status_code, status)
        return response

    def rows(self, response):
        return {
            row["level"].name: (tuple(row["fc"]), tuple(row["sc"]))
            for row in response.context["rows"]
        }

    def test_every_level_gives_the_same_total(self):
        borgou = ((6, 9), (1, 1))
        response = self.get()
        self.assertEqual(
            self.rows(response), {"BORGOU": borgou, "DONGA": ((0, 3), (0, 0))}
        )
        self.assertEqual(response.context["summary"]["total"], (7, 13))
        self.assertTrue(response.context["split"])
        self.assertFalse(self.get("12").context["split"])  # villages
        self.assertEqual(self.rows(self.get("10")), {"NIKKI": borgou})
        self.assertEqual(self.rows(self.get("11")), {"OUENOU": borgou})
        self.assertEqual(
            self.rows(self.get("12")),
            {
                "GAH": ((3, 3), (0, 0)),
                "SANSI": ((2, 3), (0, 0)),
                "TASSO": ((1, 3), (0, 0)),
            },
        )

    def test_agents_in_charge(self):
        response = self.get("12")
        self.assertEqual([a.username for a in response.context["agents"]], ["CHABI_C"])
        self.assertEqual(
            {
                row["level"].name: [a.username for a in row["agents"]]
                for row in response.context["rows"]
            },
            # neither the test account nor the former agent of SANSI
            {"GAH": ["ALI_A"], "SANSI": ["BIO_B"], "TASSO": ["ALI_A"]},
        )
        # the task of the SC, done for the arrondissement itself
        self.assertEqual(
            [t["agent"].username for t in response.context["tasks"]], ["CHABI_C"]
        )

    def test_localities_to_check(self):
        self.assertEqual(self.get("10").context["warnings"], [])
        self.assertEqual(
            self.get("20").context["warnings"], ["1 arrondissement sans agent"]
        )
        self.assertContains(self.get("21"), "Aucun agent")
        self.create_agent("ZIME", "FC", "M. ZIME", ["13", "14"])
        self.assertEqual(
            self.get("10").context["warnings"], ["2 villages avec plusieurs agents"]
        )
        self.assertContains(self.get("12"), "2 agents")

    def test_tasks_of_a_village(self):
        response = self.get("14")
        self.assertEqual(
            [
                (t["model"].name, t["completed"], t["agent"].username)
                for t in response.context["tasks"]
            ],
            [("T1", True, "ALI_A"), ("T2", False, "ALI_A"), ("T3", False, "ALI_A")],
        )
        self.assertContains(response, "12/10/2025")
        self.assertContains(
            response,
            reverse("dashboard:facilitators:detail", args=[self.fc.no_sql_db_name]),
        )

    def test_filters(self):
        activity = self.activities[1].pk
        self.assertEqual(
            self.get(activity=activity).context["summary"]["total"], (1, 4)
        )
        self.assertEqual(
            self.get(phase=self.phase2.pk).context["summary"]["total"], (0, 0)
        )
        by_task = [
            self.get(task=task.pk).context["summary"]["total"].completed
            for task in self.tasks
        ]
        self.assertEqual(sum(by_task), 7)
        self.assertEqual(by_task[2], 1)
        url = reverse("dashboard:zones:results") + "?village=14&status="
        for status, names in [("completed", ["T1"]), ("remaining", ["T2", "T3"])]:
            response = self.client.get(
                url + status, headers={"X-Requested-With": "XMLHttpRequest"}
            )
            tasks = response.context["tasks"]
            self.assertEqual([t["model"].name for t in tasks], names)
            self.assertContains(response, "Toutes (3)")
        # the filters follow the user from one level to the next
        row = self.get("10", activity=activity).context["rows"][0]
        self.assertTrue(row["url"].endswith(f"/zones/?commune=11&activity={activity}"))
        self.get(phase="x", status=404)

    def test_page_and_former_address(self):
        response = self.client.get(reverse("dashboard:zones:list"), {"village": "14"})
        self.assertEqual(response.context["form"].initial, {"village": "14"})
        response = self.client.get(
            reverse("dashboard:zones:detail", args=["14"]), {"phase": "1"}
        )
        self.assertRedirects(
            response, reverse("dashboard:zones:list") + "?phase=1&village=14"
        )
        for level_id in ("99", "1"):  # unknown, and the country
            url = reverse("dashboard:zones:detail", args=[level_id])
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_task_missing_from_the_process(self):
        self.tasks[0].id = 987
        self.add_tasks(self.fc, "13", [1], "2025-9-5 8:3:12")
        self.assertContains(self.get("13"), "Tâche 987 (absente du modèle)")

    def test_incomplete_figures_are_announced(self):
        with mock.patch.object(
            statistics, "_read_agent", return_value=statistics.UNAVAILABLE
        ):
            self.assertContains(self.get(), "Les données de 3 agent(s)")
