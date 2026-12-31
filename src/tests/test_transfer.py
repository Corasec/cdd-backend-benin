from unittest import mock

from django.core.cache import caches
from django.urls import reverse

from dashboard import statistics
from dashboard.agents import create_tasks, get_agent_doc
from dashboard.maintenance.forms import level_choices
from dashboard.models import MaintenanceRun
from tests.fakes import FakeDatabase
from tests.test_maintenance import MaintenanceTestCase, file

KEY = "transferer-localite"
FIX = "corriger-localite"
SENT, NOT_SENT = "https://files/a.jpg", "file:///data/a.jpg"


class TransferTests(MaintenanceTestCase):
    """TASSO (14): one task of three done by M. ALI, given to Mme BIO."""

    def setUp(self):
        super().setUp()
        self.link_tasks(self.fc, "14")
        self.link_tasks(self.fc2, "15")

    def link_tasks(self, agent, level):
        """The same work, in documents attached to phases and activities."""
        db = self.couch[agent.no_sql_db_name]
        old = self.docs(agent, level)
        for doc in old.values():
            del db[doc["_id"]]
        create_tasks(agent, [{"id": level, "name": level}])
        for sql_id, doc in self.docs(agent, level).items():
            for field in ("completed", "completed_date", "last_updated"):
                doc[field] = old[sql_id][field]

    def transfer(self, level="14", source=None, target=None, **data):
        source, target = source or self.fc, target or self.fc2
        return self.try_(KEY, source=source.pk, target=target.pk, level=level, **data)

    def docs(self, agent, level="14"):
        return {
            doc["sql_id"]: doc
            for doc in self.agent_tasks(agent)
            if doc["administrative_level_id"] == level
        }

    def level_ids(self, agent):
        docs = self.couch[agent.no_sql_db_name].values()
        doc = next(doc for doc in docs if doc["type"] == "facilitator")
        return [str(level["id"]) for level in doc["administrative_levels"]]

    def do_work(self, agent, level="14", index=0, uri=SENT, answer="oui"):
        doc = self.docs(agent, level)[self.tasks[index].pk]
        doc["form_response"] = [{"q": answer}]
        doc["attachments"] = [{**file("PV", uri), "order": 0}]
        return doc

    def test_work_goes_with_the_locality(self):
        old = dict(self.do_work(self.fc))
        before = self.snapshot()
        trial = self.transfer()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((trial.errors, trial.changes), (0, 4))
        run = self.finish(self.execute(trial))
        self.assertEqual((run.errors, run.changes, run.user), (0, 4, self.admin))

        new = self.docs(self.fc2)
        self.assertEqual(len(new), 3)
        taken = new[old["sql_id"]]
        for field in ("form_response", "completed", "completed_date", "last_updated"):
            self.assertEqual(taken[field], old[field], field)
        self.assertEqual(taken["attachments"][0]["attachment"]["uri"], SENT)
        self.assertNotEqual(taken["_id"], old["_id"])
        self.assertEqual(sum(bool(t["completed"]) for t in new.values()), 1)
        # nothing is removed from the former agent, but the locality is no longer his
        self.assertEqual(len(self.docs(self.fc)), 3)
        self.assertNotIn("14", self.level_ids(self.fc))
        self.assertLessEqual({"13", "10", "11", "12"}, set(self.level_ids(self.fc)))
        self.assertLessEqual({"14", "12", "11", "10"}, set(self.level_ids(self.fc2)))

    def test_figures_of_the_country_do_not_change(self):
        def total():
            agents = list(statistics.real_agents())
            data = statistics.get_agents_data(agents)
            return statistics.Progress.of([t for d in data.values() for t in d.tasks])

        before = total()
        self.finish(self.execute(self.transfer()))
        self.assertEqual(total(), before)

    def test_counters_of_the_activities(self):
        self.finish(self.execute(self.transfer()))
        docs = self.couch[self.fc2.no_sql_db_name].values()
        counts = [
            doc["completed_tasks"]
            for doc in docs
            if doc["type"] == "activity" and doc["administrative_level_id"] == "14"
        ]
        self.assertEqual(sorted(counts), [0, 1])

    def test_work_of_the_new_agent_is_never_replaced(self):
        """SANSI (15) is given to both: only what Mme BIO did not start is taken."""
        other = self.create_agent("DARI_D", "FC", "M. DARI", ["15"])
        self.add_tasks(other, "15", [1, 1, 1], "2025-12-1 8:0:0")
        third = self.tasks[2].pk
        self.docs(self.fc2, "15")[third]["last_updated"] = None
        before = {k: dict(v) for k, v in self.docs(self.fc2, "15").items()}
        trial = self.transfer("15", source=other)
        self.assertEqual(trial.changes, 2)
        self.assertContains(self.page(trial), "Déjà commencée par BIO_B")
        self.finish(self.execute(trial))
        after = self.docs(self.fc2, "15")
        self.assertTrue(after[third]["completed"])
        for sql_id in set(before) - {third}:
            self.assertEqual(after[sql_id], before[sql_id])
        self.assertEqual(self.level_ids(other), [])

    def test_files_still_on_the_phone(self):
        self.do_work(self.fc, uri=NOT_SENT)
        trial = self.transfer()
        self.assertEqual((trial.errors, trial.changes), (1, 0))
        self.assertContains(self.page(trial), "1 pièce(s) jamais envoyée(s) par ALI_A")
        self.assertEqual(self.execute(trial).status_code, 302)
        self.assertIn("14", self.level_ids(self.fc))  # refused

        trial = self.transfer(without_files="on")
        self.assertContains(self.page(trial), "à refaire : T1")
        self.finish(self.execute(trial))
        taken = self.docs(self.fc2)[self.tasks[0].pk]
        self.assertTrue(taken["completed"])
        self.assertNotIn(NOT_SENT, repr(taken["attachments"]))

    def test_locality_given_back(self):
        """The most recent work wins over the copy left by the first stay."""
        self.finish(self.execute(self.transfer()))
        self.do_work(self.fc2, answer="nouveau")["last_updated"] = "2025-12-24 9:0:0"
        self.finish(self.execute(self.transfer(source=self.fc2, target=self.fc)))
        self.assertIn("14", self.level_ids(self.fc))
        self.assertNotIn("14", self.level_ids(self.fc2))
        doc = self.docs(self.fc)[self.tasks[0].pk]
        self.assertEqual(doc["form_response"], [{"q": "nouveau"}])
        self.assertEqual(len(self.docs(self.fc)), 3)

    def test_failure_never_leaves_the_locality_to_nobody(self):
        trial = self.transfer()
        write, calls = FakeDatabase.bulk_docs, []

        def fail_at_the_end(db, docs):
            calls.append(docs)
            return write(db, docs) if len(calls) < 3 else [{"error": "conflict"}]

        with mock.patch.object(FakeDatabase, "bulk_docs", fail_at_the_end):
            with self.assertLogs("dashboard.agents", "ERROR"):
                run = self.finish(self.execute(trial))
        self.assertEqual(run.errors, 1)
        self.assertIn("14", self.level_ids(self.fc))
        self.assertIn("14", self.level_ids(self.fc2))
        run = self.finish(self.execute(self.transfer()))  # started again
        self.assertEqual(run.errors, 0)
        self.assertNotIn("14", self.level_ids(self.fc))
        self.assertEqual(len(self.docs(self.fc2)), 3)

    def test_refused_choices(self):
        url = reverse("dashboard:maintenance:start", args=[KEY])
        for data, text in [
            ({"target": self.sc.pk}, "avec le même rôle"),
            ({"target": self.fc.pk}, "avec le même rôle"),
            ({"target": self.test_agent.pk}, "compte de test"),
            ({"level": "23"}, "pas confiée à cet agent"),
            ({"level": "12"}, "pas confiée à cet agent"),
        ]:
            with self.subTest(data=data):
                choice = {"source": self.fc.pk, "target": self.fc2.pk, "level": "14"}
                self.assertContains(self.client.post(url, {**choice, **data}), text)
        self.assertFalse(MaintenanceRun.objects.exists())

    def test_links_fill_the_form(self):
        page = self.client.get(
            reverse("dashboard:facilitators:detail", args=[self.fc.no_sql_db_name])
        )
        link = f"/{KEY}/?source={self.fc.pk}&amp;level=14"
        self.assertContains(page, link)
        url = reverse("dashboard:maintenance:start", args=[KEY])
        page = self.client.get(url, {"source": self.fc.pk, "level": "14"})
        self.assertContains(
            page, '<option value="14" selected>TASSO (village, NIKKI)</option>'
        )

    def test_level_is_shown_with_the_name(self):
        """A village often has the same name as its arrondissement."""
        self.couch["administrative_levels"].create_document(
            {
                "type": "administrative_level",
                "administrative_id": "16",
                "name": "OUENOU",
                "administrative_level": "village",
                "parent_id": "12",
            }
        )
        caches["statistics"].clear()
        names = dict(level_choices())
        self.assertEqual(names["12"], "OUENOU (arrondissement, NIKKI)")
        self.assertEqual(names["16"], "OUENOU (village, NIKKI)")
        self.assertEqual(names["11"], "NIKKI (commune)")
        page = self.client.get(
            reverse("dashboard:facilitators:detail", args=[self.fc.no_sql_db_name])
        )
        self.assertContains(
            page, '<option value="" selected>Tous les villages</option>'
        )


class NamesakeTests(MaintenanceTestCase):
    """An agent of BASSILA received TASSO of NIKKI instead of the one of ALEDJO."""

    def setUp(self):
        super().setUp()
        self.couch["administrative_levels"].create_document(
            {
                "type": "administrative_level",
                "administrative_id": "24",
                "name": "Tasso ",
                "administrative_level": "village",
                "parent_id": "22",
            }
        )
        self.wrong = self.create_agent("ERIC_E", "FC", "M. ERIC", ["14"])
        docs = self.couch[self.wrong.no_sql_db_name].values()
        doc = next(doc for doc in docs if doc["type"] == "facilitator")
        doc["administrative_levels"] = [
            {"id": id, "name": id} for id in ("14", "20", "21", "22")
        ]

    def test_transfer_is_refused_in_both_directions(self):
        for source, target in [(self.wrong, self.fc), (self.fc, self.wrong)]:
            trial = self.try_(KEY, source=source.pk, target=target.pk, level="14")
            self.assertEqual((trial.errors, trial.changes), (1, 0))
            self.assertIn("ERIC_E semble avoir reçu", trial.results[0]["error"])

    def test_shown_in_the_checks(self):
        response = self.client.get(
            reverse("dashboard:checks:results"),
            {"list": "shared"},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        (place,) = response.context["rows"]
        self.assertEqual(
            {s.agent.username: s.namesake_name for s in place.shares},
            {"ALI_A": "", "ERIC_E": "Tasso  (village, BASSILA)"},
        )
        self.assertContains(response, "Homonyme probable")
        self.assertContains(
            response, f"/{FIX}/?agent={self.wrong.pk}&amp;wrong=14&amp;right=24"
        )

    def correct(self, **data):
        choice = {"agent": self.wrong.pk, "wrong": "14", "right": "24"}
        return self.try_(FIX, **{**choice, **data})

    def docs(self, level):
        return {
            doc["_id"]: dict(doc)
            for doc in self.couch[self.wrong.no_sql_db_name].values()
            if str(doc.get("administrative_level_id")) == level
        }

    def give_work(self):
        create_tasks(self.wrong, [{"id": "14", "name": "TASSO"}])
        tasks = [
            d
            for d in self.couch[self.wrong.no_sql_db_name].values()
            if d["type"] == "task"
        ]
        tasks[0].update(
            completed=True,
            completed_date="2025-10-1 8:0:0",
            last_updated="2025-10-1 8:0:0",
            form_response=[{"q": "oui"}],
            attachments=[file("PV", SENT), file("Photo", NOT_SENT)],
        )

    def test_correction_keeps_all_the_work(self):
        self.give_work()
        before, everything = self.docs("14"), self.snapshot()
        others = {
            name: docs
            for name, docs in everything.items()
            if name != self.wrong.no_sql_db_name
        }
        trial = self.correct()
        self.assertEqual(self.snapshot(), everything)
        self.assertEqual((trial.errors, trial.changes), (0, 4))
        self.assertContains(self.page(trial), "1 pièce(s) encore sur le téléphone")
        run = self.finish(self.execute(trial))
        self.assertEqual((run.errors, run.changes), (0, 4))

        self.assertEqual(self.docs("14"), {})
        after = self.docs("24")
        self.assertEqual(set(after), set(before))
        changed = {"administrative_level_id", "administrative_level_name", "_rev"}
        for id, doc in before.items():
            for field in set(doc) - changed:
                self.assertEqual(after[id][field], doc[field], field)
        doc = get_agent_doc(self.wrong)
        ids = [str(level["id"]) for level in doc["administrative_levels"]]
        self.assertEqual(sorted(ids), ["20", "21", "22", "24"])
        self.assertEqual(statistics.read_agent(self.wrong).progress, (1, 3))
        now = self.snapshot()  # nobody else changes
        self.assertEqual({name: now[name] for name in others}, others)

    def test_correction_started_again_moves_what_is_left(self):
        """A task changed on the phone at the same moment comes back unchanged."""
        self.give_work()
        self.finish(self.execute(self.correct()))
        db = self.couch[self.wrong.no_sql_db_name]
        doc = next(d for d in db.values() if d["type"] == "task")
        doc["administrative_level_id"] = "14"
        run = self.finish(self.execute(self.correct()))
        self.assertEqual((run.errors, run.changes), (0, 2))
        self.assertEqual(self.docs("14"), {})

    def test_parents_are_added_and_removed(self):
        self.give_work()
        docs = self.couch[self.wrong.no_sql_db_name].values()
        doc = next(doc for doc in docs if doc["type"] == "facilitator")
        doc["administrative_levels"] = [
            {"id": id, "name": id} for id in ("14", "10", "11", "12")
        ]
        self.finish(self.execute(self.correct()))
        doc = get_agent_doc(self.wrong)
        ids = {str(level["id"]) for level in doc["administrative_levels"]}
        self.assertEqual(ids, {"20", "21", "22", "24"})

    def test_correction_refused(self):
        trial = self.correct()
        self.assertIn("aucune tâche", trial.results[0]["error"])
        self.give_work()
        create_tasks(self.wrong, [{"id": "24", "name": "Tasso"}])
        trial = self.correct()
        self.assertIn("déjà des tâches", trial.results[0]["error"])
        trial = self.correct(right="13")
        self.assertIn("déjà confiée à ALI_A", trial.results[0]["error"])
        trial = self.correct(wrong="15", right="24")
        self.assertIn("plus confiée", trial.results[0]["error"])
        url = reverse("dashboard:maintenance:start", args=[FIX])
        for data, text in [
            ({"right": "14"}, "autre localité du même type"),
            ({"right": "12"}, "autre localité du même type"),
            ({"wrong": "12"}, "pas confiée à cet agent"),
        ]:
            choice = {"agent": self.wrong.pk, "wrong": "14", "right": "24"}
            self.assertContains(self.client.post(url, {**choice, **data}), text)
