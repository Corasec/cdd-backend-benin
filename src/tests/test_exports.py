"""The Excel files give the figures of the pages, with the same filters."""

from datetime import date
from io import BytesIO
from unittest import mock

from django.urls import reverse
from openpyxl import load_workbook

from dashboard import statistics
from tests.test_statistics import AJAX, StatisticsTestCase


class ExportTests(StatisticsTestCase):
    def setUp(self):
        super().setUp()
        self.login()

    def export(self, page, /, **params):
        """{sheet: rows}, without the line of the titles."""
        response = self.client.get(reverse(f"dashboard:{page}:export"), params)
        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(BytesIO(response.content))
        return {
            sheet.title: list(sheet.iter_rows(min_row=2, values_only=True))
            for sheet in workbook
        }

    def page(self, name, **params):
        return self.client.get(reverse(f"dashboard:{name}"), params, **AJAX).context

    def test_agents(self):
        rows = {row[1]: row for row in self.export("facilitators")["Agents"]}
        self.assertEqual(set(rows), {"ALI_A", "BIO_B", "CHABI_C"})  # no test account
        # only the work of the localities given to the agent
        self.assertEqual(rows["ALI_A"][4:8], (2, 4, 6, 66.67))
        self.assertEqual(rows["ALI_A"][8].date(), date(2025, 10, 12))

    def test_agents_have_the_filters_and_the_order_of_the_list(self):
        for params in [
            {"sort": "name"},
            {"sort": "-progress"},
            {"role": "SC"},
            {"departement": "20"},
            {"state": "done"},
            {"state": "test"},
            {"q": "gah"},
        ]:
            with self.subTest(params=params):
                context = self.page("facilitators:facilitators_list", **params)
                rows = self.export("facilitators", **params)["Agents"]
                names = [agent.username for agent in context["facilitators"]]
                self.assertTrue(names)
                self.assertEqual([row[1] for row in rows], names)

    def test_agents_of_every_page(self):
        with mock.patch("dashboard.facilitators.views.AGENTS_BY_PAGE", 1):
            self.assertEqual(len(self.export("facilitators", page="2")["Agents"]), 3)

    def test_diagnostics(self):
        for params in [
            {},
            {"departement": "10"},
            {"arrondissement": "12", "task": self.tasks[0].pk},
            {"phase": self.phase2.pk},
        ]:
            with self.subTest(params=params):
                context = self.page("diagnostics:results", **params)
                sheets = self.export("diagnostics", **params)
                summary = dict(sheets["Résumé"])
                total = context["summary"]["total"]
                self.assertEqual(
                    (summary["Tâches terminées"], summary["Tâches"]), total
                )
                self.assertEqual(summary["Agents"], context["nbr_agents"])
                self.assertEqual(
                    [(r[0], r[7], r[8]) for r in sheets["Progression par localité"]],
                    [(g["name"], *g["total"]) for g in context["groups"]],
                )
                self.assertEqual(
                    [row[5] for row in sheets["Agents actifs par mois"]],
                    [count["total"] for _, count in context["months"]],
                )

    def test_diagnostics_say_what_was_chosen(self):
        sheets = self.export("diagnostics", arrondissement="12", task=self.tasks[0].pk)
        summary = dict(sheets["Résumé"])
        self.assertEqual(summary["Zone"], "OUENOU (arrondissement)")
        self.assertEqual(summary["Tâche"], self.tasks[0].name)
        self.assertIn(
            ("Septembre 2025", 1, 0, 1, 0, 2), sheets["Agents actifs par mois"]
        )

    def test_incomplete_figures_are_announced(self):
        with mock.patch.object(
            statistics, "_read_agent", return_value=statistics.UNAVAILABLE
        ):
            for page in ("facilitators", "diagnostics"):
                with self.subTest(page=page):
                    sheets = self.export(page)
                    self.assertIn("3 agent(s)", sheets["Attention"][0][0])
            # even when the chosen state leaves these agents aside
            self.assertIn("Attention", self.export("facilitators", state="low"))

    def test_unknown_filter(self):
        for page in ("facilitators", "diagnostics", "checks"):
            url = reverse(f"dashboard:{page}:export")
            self.assertEqual(self.client.get(url, {"village": "99"}).status_code, 404)
