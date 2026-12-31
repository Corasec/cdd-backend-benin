from io import StringIO

from django.core.management import call_command
from django.urls import reverse

from dashboard import statistics
from dashboard.geo import places
from dashboard.geo.map import MEASURES
from dashboard.geo.places import Place
from dashboard.models import LevelPosition
from dashboard.statistics import Level
from tests.test_maintenance import MaintenanceTestCase
from tests.test_statistics import AJAX


def place(name, latitude=10.0, longitude=3.0, rank=1):
    return Place(latitude, longitude, "GeoNames", rank, [name])


def village(name, type="village"):
    return Level("1", name, type, "0")


class SearchTests(MaintenanceTestCase):
    def find(self, level, *found, **kwargs):
        return places.find_place(level, list(found), **kwargs)

    def test_sure(self):
        for name, public in [
            ("GAH", "Gah"),
            ("SÈMÈRE", "Sémèrè"),
            ("KANDI 2", "Kandi"),
            ("KANDI III", "Kandi"),
            ("OUENOU", "Wénou"),
            ("N’DALI", "Ndali"),
        ]:
            with self.subTest(name=name):
                self.assertIsNotNone(self.find(village(name), place(public)).place)

    def test_not_sure(self):
        near, far = place("Gah"), place("Gah", latitude=10.2)
        for reason, args, kwargs in [
            ("introuvable", [place("Tasso")], {}),
            ("ressemblant", [place("Gahin Peul")], {}),
            ("2 lieux", [near, far], {}),
            ("plusieurs localités", [near], {"same_names": 2}),
            ("trop loin", [near], {"arrondissement": place("X", latitude=11)}),
        ]:
            name = "GAHI PEUL" if reason == "ressemblant" else "GAH"
            with self.subTest(reason=reason):
                match = self.find(village(name), *args, **kwargs)
                self.assertIsNone(match.place)
                self.assertIn(reason, match.reason)

    def test_close_places_are_the_same_one(self):
        match = self.find(village("GAH"), place("Gah"), place("Gah", latitude=10.02))
        self.assertIsNotNone(match.place)

    def test_chief_town_before_a_hamlet(self):
        hamlet, town = place("Nikki"), place("Nikki", latitude=10.5, rank=2)
        match = self.find(village("NIKKI", "commune"), hamlet, town)
        self.assertEqual(match.place, town)
        self.assertIsNone(self.find(village("NIKKI"), hamlet, town).place)

    def test_distance(self):
        a, b = place("A", 10, 3), place("B", 11, 3)
        self.assertAlmostEqual(places.get_distance(a, b), 111.2, delta=0.1)

    def test_file(self):
        communes = places.read_file()["communes"]
        self.assertEqual(len(communes), 27)
        for name, commune in communes.items():
            with self.subTest(name=name):
                self.assertTrue(commune["rings"] and commune["places"])
                for item in commune["places"]:
                    self.assertTrue(8.4 < item.latitude < 12.6)
                    self.assertTrue(0.7 < item.longitude < 3.9)


class CommandTests(MaintenanceTestCase):
    key = "remplir-positions"

    def test_trial_then_execution(self):
        before = self.snapshot()
        trial = self.try_(self.key)
        self.assertEqual(LevelPosition.objects.count(), 0)
        self.assertGreaterEqual(trial.changes, 3)
        run = self.finish(self.execute(trial))
        self.assertEqual((run.changes, run.errors), (trial.changes, 0))
        self.assertEqual(LevelPosition.objects.count(), trial.changes)
        nikki = LevelPosition.objects.get(level_id="11")
        self.assertAlmostEqual(nikki.latitude, 9.94, delta=0.1)
        self.assertAlmostEqual(nikki.longitude, 3.21, delta=0.1)
        self.assertEqual(nikki.status, LevelPosition.APPROXIMATE)
        self.assertEqual(self.try_(self.key).changes, 0)
        # nothing goes to the phones
        self.assertEqual(self.snapshot(), before)

    def test_known_position_is_kept(self):
        LevelPosition.objects.create(
            level_id="11",
            latitude=1,
            longitude=2,
            source="x",
            status=LevelPosition.VALIDATED,
        )
        self.execute(trial := self.try_(self.key))
        self.assertTrue(trial.changes)
        self.assertEqual(LevelPosition.objects.get(level_id="11").latitude, 1)

    def test_command_of_the_start(self):
        for added in (True, False):
            with self.subTest(added=added):
                output = StringIO()
                before = LevelPosition.objects.count()
                call_command("fill_positions", stdout=output)
                count = LevelPosition.objects.count() - before
                self.assertEqual(count > 0, added)
                self.assertIn(f"ajoutées : {count}", output.getvalue())

    def test_list_of_what_is_missing(self):
        total = sum(
            1
            for level in statistics.get_levels().values()
            if level.type in places.LEVEL_TYPES
        )
        self.assertEqual(self.try_("localites-sans-position").changes, total)
        found = self.finish(self.execute(self.try_(self.key))).changes
        self.assertEqual(self.try_("localites-sans-position").changes, total - found)


class MapTests(MaintenanceTestCase):
    def ask(self, **params):
        response = self.client.get(
            reverse("dashboard:diagnostics:results"), params, **AJAX
        )
        self.assertEqual(response.status_code, 200)
        return response

    def test_communes(self):
        response = self.ask()
        shown = {c["name"]: c for c in response.context["map"]["communes"]}
        self.assertEqual(set(shown), {"NIKKI", "BASSILA"})
        self.assertEqual(
            (shown["NIKKI"]["progress"], shown["NIKKI"]["agents"]), (70, 3)
        )
        self.assertEqual(shown["NIKKI"]["class"], "green1")
        self.assertEqual(shown["BASSILA"]["class"], "green0")
        self.assertEqual(response.context["map"]["points"], [])
        # a comma would break the drawing
        self.assertNotRegex(response.content.decode(), r'(?:x|y|r|font-size)="-?\d+,')

    def test_zone_without_task(self):
        context = self.ask(commune="21", phase=self.phase2.pk).context
        self.assertEqual(context["map"]["communes"][0]["class"], "none")

    def test_villages_of_a_zone(self):
        LevelPosition.objects.create(
            level_id="13", latitude=9.9, longitude=3.2, source="x"
        )
        response = self.ask(commune="11")
        drawn = response.context["map"]
        self.assertEqual([p["name"] for p in drawn["points"]], ["GAH"])
        self.assertEqual(drawn["missing"], 2)
        self.assertContains(response, "2 villages sans position connue")
        self.assertContains(response, "OpenStreetMap")

    def test_measures(self):
        self.add_file(self.fc, "file:///data/photo.jpg")
        for key in MEASURES:
            drawn = self.ask(measure=key).context["map"]
            self.assertEqual(
                [m["key"] for m in drawn["measures"] if m["current"]], [key]
            )
        nikki = next(c for c in drawn["communes"] if c["name"] == "NIKKI")
        self.assertEqual((nikki["not_sent"], nikki["class"]), (1, "red1"))
        self.assertEqual(
            self.ask(measure="x").context["map"]["measures"][0]["current"], True
        )
        self.assertEqual(MEASURES["inactive"].get_class(0), "red0")
        self.assertEqual(MEASURES["inactive"].get_class(9), "red4")
        self.assertEqual(MEASURES["progress"].get_class(100), "green4")
