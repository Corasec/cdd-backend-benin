from datetime import timedelta
from unittest import mock

from django.contrib.auth.hashers import check_password
from django.contrib.auth.models import User
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from authentication.models import Facilitator
from cdd.constants import AGENT_ROLE
from dashboard.maintenance import runs
from dashboard.maintenance.commands import COMMANDS, missing_files
from dashboard.models import MaintenanceRun
from process_manager.models import Task
from process_manager.task_forms import repair_form
from tests.fakes import FakeDatabase
from tests.test_statistics import StatisticsTestCase


def file(name, uri):
    return {"name": name, "attachment": {"uri": uri} if uri else None}


class MaintenanceTestCase(StatisticsTestCase):
    def setUp(self):
        super().setUp()
        self.admin = self.login(admin=True)

    def snapshot(self):
        return {
            name: {id: repr(sorted(doc.items())) for id, doc in db.items()}
            for name, db in self.couch.items()
        }

    def finish(self, response):
        """Do what the page does until the end of the run."""
        self.assertEqual(response.status_code, 302, response.content[:2000])
        pk = int(response["Location"].rstrip("/").rsplit("/", 1)[1])
        for _ in range(50):
            answer = self.client.post(reverse("dashboard:maintenance:step", args=[pk]))
            if not answer.json()["running"]:
                return MaintenanceRun.objects.get(pk=pk)
        self.fail("the run never ends")

    def try_(self, key, **data):
        url = reverse("dashboard:maintenance:start", args=[key])
        return self.finish(self.client.post(url, data))

    def execute(self, trial):
        url = reverse("dashboard:maintenance:execute", args=[trial.pk])
        return self.client.post(url)

    def page(self, run):
        return self.client.get(reverse("dashboard:maintenance:run", args=[run.pk]))

    def agent_tasks(self, agent):
        docs = self.couch[agent.no_sql_db_name].values()
        return [doc for doc in docs if doc["type"] == "task"]


class RunTests(MaintenanceTestCase):
    key = "completer-taches"

    def test_trial_writes_nothing_then_execution_does_the_same(self):
        before = self.snapshot()
        trial = self.try_(self.key, agents=[self.fc2.pk])
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(trial.changes)
        self.assertContains(self.page(trial), "Essai : rien n'a été écrit")
        run = self.finish(self.execute(trial))
        self.assertEqual((run.changes, run.errors), (trial.changes, 0))
        self.assertNotEqual(self.snapshot(), before)
        self.assertContains(self.page(run), "changement(s) enregistré(s)")
        # nothing left to do
        self.assertEqual(self.try_(self.key, agents=[self.fc2.pk]).changes, 0)

    def test_every_real_agent_by_default(self):
        trial = self.try_(self.key)
        labels = [result["label"] for result in trial.results]
        self.assertEqual(labels, ["ALI_A (FC)", "BIO_B (FC)", "CHABI_C (SC)"])

    def test_a_trial_is_executed_once_and_not_too_late(self):
        trial = self.try_(self.key, agents=[self.fc2.pk])
        old = timezone.now() - timedelta(hours=2)
        MaintenanceRun.objects.filter(pk=trial.pk).update(updated_at=old)
        self.assertIn(f"/run/{trial.pk}/", self.execute(trial)["Location"])
        self.assertContains(self.page(trial), "plus d&#x27;une heure")
        MaintenanceRun.objects.filter(pk=trial.pk).update(updated_at=timezone.now())
        self.finish(self.execute(trial))
        self.execute(trial)
        self.assertEqual(MaintenanceRun.objects.count(), 2)

    def test_unfinished_trial_or_trial_of_someone_else(self):
        trial = runs.start_trial(
            COMMANDS[self.key],
            self.admin,
            {"agents": [], "tasks": [], "update": False},
        )
        self.execute(trial)
        self.assertEqual(MaintenanceRun.objects.count(), 1)
        while runs.step(trial.pk).status == MaintenanceRun.RUNNING:
            pass
        self.client.force_login(User.objects.create_superuser("chef"))
        self.execute(trial)
        self.assertEqual(MaintenanceRun.objects.count(), 1)

    def test_one_execution_at_a_time(self):
        first = self.try_(self.key, agents=[self.fc2.pk])
        second = self.try_(self.key, agents=[self.fc2.pk])
        self.execute(first)
        running = MaintenanceRun.objects.get(trial=first)
        self.assertRedirects(
            self.execute(second),
            reverse("dashboard:maintenance:run", args=[second.pk]),
        )
        self.assertFalse(MaintenanceRun.objects.filter(trial=second).exists())
        # a closed page does not block the others forever
        old = timezone.now() - timedelta(minutes=11)
        MaintenanceRun.objects.filter(pk=running.pk).update(updated_at=old)
        self.finish(self.execute(second))
        running.refresh_from_db()
        self.assertEqual(running.status, MaintenanceRun.STOPPED)
        # and cannot start again by itself
        before = self.snapshot()
        self.client.post(reverse("dashboard:maintenance:step", args=[running.pk]))
        self.assertEqual(self.snapshot(), before)

    def test_an_agent_in_error_does_not_stop_the_others(self):
        db = self.couch[self.fc.no_sql_db_name]
        doc = next(d for d in db.values() if d["type"] == "facilitator")
        del db[doc["_id"]]
        trial = self.try_(self.key)
        self.assertEqual((trial.treated, trial.errors), (3, 1))
        self.assertContains(self.page(trial), "absente de CouchDB")

    def test_refused_write_is_reported(self):
        trial = self.try_(self.key, agents=[self.fc2.pk])
        refused = mock.patch.object(
            FakeDatabase, "bulk_docs", return_value=[{"error": "conflict"}]
        )
        with refused, self.assertLogs("dashboard.agents", "ERROR"):
            run = self.finish(self.execute(trial))
        self.assertEqual((run.changes, run.errors), (0, 1))

    def test_log(self):
        self.try_("verifier-donnees")
        response = self.client.get(reverse("dashboard:maintenance:list"))
        self.assertContains(response, "Vérifier les données", 2)
        self.assertContains(response, self.admin.username)

    def test_accounts_which_can_only_read_are_refused(self):
        trial = self.try_(self.key, agents=[self.fc2.pk])
        self.login()
        self.assertEqual(self.execute(trial).status_code, 404)
        self.assertEqual(self.page(trial).status_code, 404)


class CompleteTasksTests(MaintenanceTestCase):
    key = "completer-taches"

    def test_existing_tasks_change_only_when_asked(self):
        Task.objects.filter(pk=self.tasks[0].pk).update(name="Nouveau nom")
        first = self.try_(self.key, agents=[self.fc.pk])
        self.finish(self.execute(first))
        # the fixture has no phase: its tasks are created again with their parents
        Task.objects.filter(pk=self.tasks[0].pk).update(name="Encore un nom")
        self.assertEqual(self.try_(self.key, agents=[self.fc.pk]).changes, 0)
        trial = self.try_(self.key, agents=[self.fc.pk], update="on")
        lines = trial.results[0]["lines"]
        self.assertEqual(len(lines), 2)
        self.assertIn("mettre à jour « T1 » (nom)", lines[0])
        self.finish(self.execute(trial))
        names = [task["name"] for task in self.tasks_of_process(self.fc)]
        self.assertEqual(names.count("Encore un nom"), 2)

    def tasks_of_process(self, agent):
        return [task for task in self.agent_tasks(agent) if task.get("activity_id")]

    def test_only_the_chosen_tasks(self):
        trial = self.try_(self.key, agents=[self.fc.pk], tasks=[self.tasks[0].pk])
        self.assertEqual(trial.changes, 2)  # one for each village


class ReopenTasksTests(MaintenanceTestCase):
    key = "rouvrir-taches"

    def setUp(self):
        super().setUp()
        for task in self.agent_tasks(self.fc):
            task.update(
                support_attachments=True,
                form_response=[{"a": 1}],
                attachments=[file("PV", "https://s/pv.jpg")],
            )

    def test_missing_files(self):
        task = {
            "attachments": [
                file("A", "https://s/a.jpg"),
                file("B", "file:///data/b.jpg"),
                file("C", None),
                {"name": "D", "attachment": {"uri": None}},
            ]
        }
        self.assertEqual(
            missing_files(task),
            ["B (restée sur le téléphone)", "C (absente)", "D (absente)"],
        )
        self.assertEqual(missing_files(task, False), ["B (restée sur le téléphone)"])
        self.assertEqual(missing_files({}), [])

    def test_optional_files_are_not_missing(self):
        optional = [
            "Si d'autres groupes, photo de leurs résultats ici",
            "Télécharger la liste des membres du CDA si existant",
            "Liste de présence jour 3 ",
            "Fiche d’évaluation",
            "Photo des résultats pour le groupe des minorités ethniques",
        ]
        required = ["Liste de présence jour 2", "Signature du PV", "Photo des CC"]
        task = {"attachments": [file(name, None) for name in optional + required]}
        self.assertEqual(
            missing_files(task), [f"{name} (absente)" for name in required]
        )
        # added, but still on the phone
        task = {"attachments": [file(optional[0], "file:///data/a.jpg")]}
        self.assertEqual(len(missing_files(task)), 1)

    def test_repeated_file_is_not_missing(self):
        sent, empty = file("Photo", "https://s/a.jpg"), file("Photo", None)
        self.assertEqual(missing_files({"attachments": [empty, sent]}), [])
        self.assertEqual(len(missing_files({"attachments": [empty, empty]})), 1)

    def test_only_the_tasks_without_file(self):
        t1, t2, t3 = [
            t for t in self.agent_tasks(self.fc) if t["administrative_level_id"] == "13"
        ]
        t1["attachments"] = [file("PV", "file:///data/pv.jpg")]
        t2["attachments"] = [file("PV", None)]
        # no longer in a locality of the agent
        for task in self.agent_tasks(self.fc):
            if task["administrative_level_id"] == "15":
                task["attachments"] = [file("PV", None)]
        self.assertEqual(self.try_(self.key).changes, 1)
        excluded = self.try_(self.key, absent="on", tasks=[t2["sql_id"]])
        self.assertEqual(excluded.changes, 1)
        trial = self.try_(self.key, absent="on")
        self.assertEqual(trial.changes, 2)
        self.finish(self.execute(trial))
        docs = self.couch[self.fc.no_sql_db_name]
        t1, t2, t3 = (docs[t["_id"]] for t in (t1, t2, t3))
        self.assertEqual([t["completed"] for t in (t1, t2, t3)], [False, False, True])
        self.assertEqual(t1["completed_date"], "0000-00-00 00:00:00")
        self.assertEqual(t1["form_response"], [{"a": 1}])
        self.assertEqual(t1["attachments"], [file("PV", "file:///data/pv.jpg")])
        self.assertEqual(self.try_(self.key, absent="on").changes, 0)


class TrainingAccountsTests(MaintenanceTestCase):
    def create(self, **data):
        data = {"model": self.fc.pk, "number": 2, "password": "Zk4-tulipe", **data}
        return self.try_("creer-comptes-formation", **data)

    def test_create_then_delete(self):
        Task.objects.update(manager_role=AGENT_ROLE.FC)
        databases = set(self.couch)
        trial = self.create()
        self.assertEqual(set(self.couch), databases)
        self.assertNotContains(self.page(trial), "tulipe")
        self.finish(self.execute(trial))
        accounts = Facilitator.objects.filter(training_mode=True).order_by("pk")
        names = [account.username for account in accounts]
        self.assertEqual(names, ["formation1", "formation2"])
        self.assertTrue(check_password("Zk4-tulipe", accounts[0].password))
        self.assertEqual(len(self.agent_tasks(accounts[0])), 6)
        for run in MaintenanceRun.objects.all():
            self.assertNotIn("password_hash", run.options)
        self.assertEqual(self.create(number=1).results[0]["label"], "formation3")

        pks = [account.pk for account in accounts]
        trial = self.try_("supprimer-comptes-formation", agents=pks)
        self.assertIn("6 tâche(s), dont 0 commencée(s)", trial.results[0]["lines"][0])
        self.assertEqual(accounts.all().count(), 2)
        self.finish(self.execute(trial))
        self.assertEqual(accounts.all().count(), 0)
        self.assertEqual(set(self.couch) - databases - {"_users"}, set())
        self.assertFalse(self.couch["_users"])

    def test_a_real_agent_cannot_be_deleted(self):
        url = reverse(
            "dashboard:maintenance:start", args=["supprimer-comptes-formation"]
        )
        response = self.client.post(url, {"agents": [self.fc.pk]})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(MaintenanceRun.objects.exists())
        command = COMMANDS["supprimer-comptes-formation"]
        self.assertEqual(command.targets({"agents": [self.fc.pk]}), [])
        with self.assertRaisesMessage(Exception, "n'existe plus"):
            command.run(self.fc.pk, {}, write=True)

    def test_account_is_kept_when_couchdb_fails(self):
        self.finish(self.execute(self.create(number=1)))
        agent = Facilitator.objects.get(training_mode=True)
        trial = self.try_("supprimer-comptes-formation", agents=[agent.pk])
        failure = mock.patch.object(
            type(self.couch), "delete_database", side_effect=OSError
        )
        with failure, self.assertLogs("no_sql_client", "ERROR"):
            run = self.finish(self.execute(trial))
        self.assertEqual(run.errors, 1)
        self.assertTrue(Facilitator.objects.filter(pk=agent.pk).exists())


def broken_form():
    """A list with an incomplete i18n, and a label among the texts of its buttons."""
    return [
        {
            "page": {
                "type": "object",
                "required": ["membres"],
                "properties": {
                    "membres": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "nomComplet": {"type": "string"},
                                "genre": {"type": "string"},
                            },
                        },
                    },
                },
            },
            "options": {
                "fields": {
                    "membres": {
                        "label": "Membres",
                        "i18n": {
                            "add": "Ajouter un membre",
                            "required": "*",
                            "genre": {"label": "Sexe", "help": ""},
                        },
                    },
                    "ancien": {"label": "Ancien champ"},
                }
            },
        }
    ]


class RepairFormTests(SimpleTestCase):
    def test_repair(self):
        form = broken_form()
        fixed, fixes, remarks = repair_form(form)
        self.assertEqual(form, broken_form())
        options = fixed[0]["options"]["fields"]["membres"]
        self.assertEqual(
            options["i18n"],
            {
                "add": "Ajouter un membre",
                "remove": "x",
                "up": "",
                "down": "",
                "required": "*",
                "optional": "",
            },
        )
        self.assertEqual(
            options["item"], {"fields": {"genre": {"label": "Sexe", "help": ""}}}
        )
        self.assertEqual(fixed[0]["page"], form[0]["page"])
        self.assertEqual(len(fixes), 2)
        self.assertIn("ancien", remarks[0])
        self.assertEqual(repair_form(fixed), (fixed, [], remarks))

    def test_other_forms_do_not_change(self):
        form = broken_form()
        del form[0]["options"]["fields"]["membres"]["i18n"]
        form[0]["page"]["properties"]["membres"]["items"] = {"type": "string"}
        for value in ([], form, [{"page": {"type": "object"}}]):
            self.assertEqual(repair_form(value)[:2], (value, []))
        self.assertEqual(repair_form(None)[0], [])

    def test_optional_in_french(self):
        text, number = {"type": "string"}, {"type": "number"}
        schema = {
            "type": "object",
            "required": ["nom", "groupe"],
            "properties": {
                "nom": text,
                "age": number,
                "vu": {"type": "boolean"},
                "groupe": {"type": "object", "properties": {"note": text}},
                "suite": {"type": "array", "items": text},
                "deja": text,
            },
        }
        given = {"optional": "", "required": "*"}
        fields = {
            "nom": {"label": "Nom"},
            "age": {"label": "Âge"},
            "groupe": {"fields": {"note": {"label": "Note"}}},
            "deja": {"i18n": given},
        }
        form = [{"page": schema, "options": {"fields": fields}}]
        fixed, fixes, _ = repair_form(form)
        self.assertEqual(len(fixes), 3)
        fields = fixed[0]["options"]["fields"]
        french = {"required": "", "optional": " (facultatif)"}
        self.assertEqual(fields["age"], {"label": "Âge", "i18n": french})
        self.assertEqual(fields["groupe"]["fields"]["note"]["i18n"], french)
        self.assertEqual(fields["suite"]["i18n"]["add"], "Ajouter")
        self.assertEqual(fields["suite"]["i18n"]["optional"], " (facultatif)")
        self.assertEqual(fields["deja"]["i18n"], given)
        self.assertNotIn("i18n", fields["nom"])
        self.assertNotIn("vu", fields)
        self.assertEqual(repair_form(fixed)[1], [])

    def test_label_at_the_right_place_is_kept(self):
        form = broken_form()
        form[0]["options"]["fields"]["membres"]["item"] = {
            "fields": {"genre": {"label": "Genre"}}
        }
        item = repair_form(form)[0][0]["options"]["fields"]["membres"]["item"]
        self.assertEqual(item["fields"]["genre"], {"label": "Genre", "help": ""})


class RepairFormsTests(MaintenanceTestCase):
    key = "corriger-formulaires"

    def setUp(self):
        super().setUp()
        for agent in (self.fc, self.test_agent):
            for doc in self.agent_tasks(agent):
                if doc["sql_id"] == self.tasks[0].pk:
                    doc.update(form=broken_form(), form_response=[{"membres": []}])
        self.get_model()["form"] = broken_form()

    def get_model(self):
        return self.couch["process_design"][self.tasks[0].couch_id]

    def broken(self, agent):
        docs = self.agent_tasks(agent)
        return sum(1 for doc in docs if repair_form(doc["form"])[1])

    def run_all(self, **data):
        before = self.snapshot()
        trial = self.try_(self.key, **data)
        self.assertEqual(self.snapshot(), before)
        run = self.finish(self.execute(trial))
        self.assertEqual((run.changes, run.errors), (trial.changes, 0))
        self.assertEqual(self.try_(self.key, **data).changes, 0)
        return trial

    def test_test_accounts_only(self):
        before = self.snapshot()
        trial = self.run_all(scope="test")
        self.assertEqual([r["label"] for r in trial.results], ["testFC (FC)"])
        self.assertIn("Sexe", trial.results[0]["lines"][0])
        self.assertEqual(self.broken(self.test_agent), 0)
        after = self.snapshot()
        changed = {name for name in before if after[name] != before[name]}
        self.assertEqual(changed, {self.test_agent.no_sql_db_name})

    def test_everyone(self):
        completed = [d for d in self.agent_tasks(self.fc) if d["form"]]
        self.assertTrue(all(d["completed"] for d in completed))
        self.run_all(scope="all")
        self.assertEqual(repair_form(self.get_model()["form"])[1], [])
        self.assertEqual(self.broken(self.test_agent), 0)
        # the completed tasks are only sent again when asked
        self.assertEqual(self.broken(self.fc), len(completed))
        work = [
            {k: v for k, v in d.items() if k not in ("form", "_rev")}
            for d in self.agent_tasks(self.fc)
        ]
        self.run_all(scope="all", completed="on")
        self.assertEqual(self.broken(self.fc), 0)
        self.assertEqual(
            [
                {k: v for k, v in d.items() if k not in ("form", "_rev")}
                for d in self.agent_tasks(self.fc)
            ],
            work,
        )

    def test_form_in_mysql(self):
        Task.objects.filter(pk=self.tasks[1].pk).update(form=broken_form())
        self.run_all(scope="all")
        self.assertEqual(repair_form(Task.objects.get(pk=self.tasks[1].pk).form)[1], [])

    def test_check_shows_what_is_left(self):
        def lines():
            results = self.try_("verifier-donnees").results
            result = next(r for r in results if r["label"] == "Formulaires des tâches")
            return " ".join(result["lines"])

        self.assertIn("défaut(s) d'affichage", lines())
        self.run_all(scope="all")
        self.assertNotIn("défaut(s) d'affichage", lines())
        self.assertIn("« ancien »", lines())
