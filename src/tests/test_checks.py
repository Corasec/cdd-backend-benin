from datetime import datetime
from io import BytesIO
from unittest import mock

from django.urls import reverse
from openpyxl import load_workbook

from dashboard import statistics
from tests.test_statistics import StatisticsTestCase


class ChecksTests(StatisticsTestCase):
    def setUp(self):
        super().setUp()
        self.login()

    def get(self, **params):
        response = self.client.get(
            reverse("dashboard:checks:results"),
            params,
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        self.assertEqual(response.status_code, 200)
        return response

    def rows(self, name, **params):
        return self.get(list=name, **params).context["rows"]

    def export(self, **params):
        response = self.client.get(reverse("dashboard:checks:export"), params)
        self.assertEqual(response.status_code, 200)
        return load_workbook(BytesIO(response.content))

    def share_gah(self):
        """GAH is also given to a second agent, who has done one task of two."""
        other = self.create_agent("DARI_D", "FC", "=1+1", ["13"])
        self.add_tasks(other, "13", [1, 0], "2025-9-7 8:0:0")
        return other

    def test_localities_without_an_agent(self):
        # PARTAGO is covered, not its arrondissement
        self.assertEqual([p.level.name for p in self.rows("uncovered")], ["ALEDJO"])
        place = self.rows("uncovered")[0]
        self.assertEqual((place.commune, place.departement), ("BASSILA", "DONGA"))
        self.assertEqual(self.rows("uncovered", departement="10"), [])

    def test_localities_with_several_agents(self):
        self.assertEqual(self.rows("shared"), [])  # a test account does not count
        other = self.share_gah()
        (place,) = self.rows("shared")
        self.assertEqual(place.level.name, "GAH")
        self.assertEqual(
            {(s.agent.pk, s.progress, s.last_work) for s in place.shares},
            {
                (self.fc.pk, (3, 3), datetime(2025, 9, 5, 8, 3, 12)),
                (other.pk, (1, 2), datetime(2025, 9, 7, 8, 0)),
            },
        )
        self.assertEqual(len(self.rows("shared", village="13")), 1)
        self.assertEqual(self.rows("shared", village="14"), [])

    def test_agents_to_contact(self):
        self.add_file(self.fc, "file:///photo.jpg")
        with mock.patch(
            "dashboard.activity.local_today", return_value=datetime(2026, 1, 10).date()
        ):
            inactive = self.rows("inactive")
            in_donga = self.rows("inactive", departement="20")
        # the SC has completed everything; M. ALI worked in October
        self.assertEqual([a.username for a in inactive], ["BIO_B"])
        self.assertEqual([a.username for a in in_donga], ["BIO_B"])
        self.assertEqual(
            [(a.username, a.not_sent) for a in self.rows("not_sent")], [("ALI_A", 1)]
        )
        self.assertEqual(self.rows("not_sent", departement="20"), [])

    def test_counts_and_pages(self):
        self.share_gah()
        self.add_file(self.fc, "file:///photo.jpg")
        for name in ("uncovered", "shared", "inactive", "not_sent", "unknown"):
            response = self.get(list=name)
            counts = {key: count for key, _, count, _ in response.context["lists"]}
            current = response.context["current"]
            self.assertEqual(counts[current], len(response.context["rows"]))
            self.assertGreater(counts[current], 0)
        self.assertEqual(
            self.client.get(reverse("dashboard:checks:list")).status_code, 200
        )

    def test_export_has_the_same_rows_as_the_page(self):
        self.share_gah()
        self.add_file(self.fc, "file:///photo.jpg")
        workbook = self.export()
        sizes = [sheet.max_row - 1 for sheet in workbook]
        lists = self.get().context["lists"]
        shared = [2]  # one line by agent
        self.assertEqual(
            sizes, [lists[0][2], *shared, *[count for _, _, count, _ in lists[2:]]]
        )
        self.assertEqual(workbook.worksheets[0]["A2"].value, "ALEDJO")
        cells = {c.value: c for row in workbook.worksheets[1] for c in row}
        self.assertEqual(cells["=1+1"].data_type, "s")  # not a formula
        self.assertEqual(self.export(departement="10").worksheets[0].max_row, 1)

    def test_incomplete_figures_are_announced(self):
        broken = self.fc.no_sql_db_name
        read = statistics._read_agent

        def read_agent(client, name):
            return statistics.UNAVAILABLE if name == broken else read(client, name)

        with mock.patch.object(statistics, "_read_agent", read_agent):
            self.assertContains(self.get(), "Les données de 1 agent(s)")
            workbook = self.export()
        self.assertEqual(len(workbook.worksheets), 6)
        self.assertIn("Les données de 1 agent(s)", workbook.worksheets[0]["A2"].value)
