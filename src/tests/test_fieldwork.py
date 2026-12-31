"""The copy of the work of the agents, from CouchDB to MySQL."""

import copy

from dashboard import statistics
from dashboard.maintenance.commands import COMMANDS
from fieldwork.couchdb import AgentCopy, copy_forms, copy_levels
from fieldwork.models import (
    AgentFile,
    AgentRecord,
    AgentTask,
    FormVersion,
    Level,
    OtherVersion,
)
from tests.test_maintenance import MaintenanceTestCase
from tests.test_statistics import StatisticsTestCase

SENT = "http://10.0.0.1:9000/b/proof_of_work/"


class CopyTestCase(StatisticsTestCase):
    def setUp(self):
        super().setUp()
        self.client.copy = None
        for model in (AgentRecord, AgentTask, FormVersion, Level):
            model.objects.all().delete()

    def copy(self, agent=None):
        plan = AgentCopy(agent or self.fc)
        plan.write()
        return plan

    @property
    def db(self):
        return self.couch[self.fc.no_sql_db_name]

    def edit(self, doc, **values):
        """A change sent by the phone."""
        doc.update(values)
        doc["_rev"] = f"{int(doc['_rev'].split('-')[0]) + 1}-a"

    def add_conflict(self, doc, rev="1-z", **values):
        other = {**copy.deepcopy(dict(doc)), "_rev": rev, **values}
        self.db.conflicts.setdefault(doc["_id"], {})[rev] = other


class CopyTests(CopyTestCase):
    def test_a_plan_writes_nothing(self):
        plan = AgentCopy(self.fc)
        self.assertEqual(plan.changes, 9)
        for model in (AgentTask, AgentRecord, FormVersion, AgentFile):
            self.assertFalse(model.objects.exists())

    def test_same_work_as_couchdb(self):
        doc = self.add_file(self.fc, f"{SENT}PV%20a.pdf?X-Amz-Signature=secret")
        self.add_file(self.fc, "file:///data/cache/b.jpg")
        self.add_file(self.fc, "")
        doc["form_response"] = [{"membres": [{"nom": "BIO"}], "present": False}]
        self.copy()
        tasks = AgentTask.objects.filter(agent=self.fc)
        self.assertEqual(tasks.count(), 9)
        # the old tasks of a village given to someone else are copied, not counted
        given = tasks.filter(level_id__in=self.fc.levels.values("level_id"))
        data = statistics.get_agents_data([self.fc])[self.fc.no_sql_db_name]
        self.assertEqual(
            (given.filter(completed=True).count(), given.count()), data.progress
        )
        task = tasks.get(couch_id=doc["_id"])
        self.assertEqual(task.answers, doc["form_response"])
        # 8:03 on the phone is 7:03 in universal time
        self.assertEqual(task.completed_at.utctimetuple()[3:5], (7, 3))
        files = [(f.status, f.path) for f in task.files.all()]
        self.assertEqual(
            files,
            [
                (AgentFile.RECEIVED, "proof_of_work/PV a.pdf"),
                (AgentFile.PHONE, "file:///data/cache/b.jpg"),
                (AgentFile.ABSENT, ""),
            ],
        )
        self.assertEqual(self.fc.record.name, "Agent")

    def test_only_the_changes_are_copied_again(self):
        self.copy()
        self.assertEqual(AgentCopy(self.fc).changes, 0)
        doc = self.add_file(self.fc, f"{SENT}a.jpg")
        self.edit(doc, form_response=[{"nombre": 3}])
        plan = self.copy()
        self.assertEqual((len(plan.new), len(plan.changed)), (0, 1))
        task = AgentTask.objects.get(couch_id=doc["_id"])
        self.assertEqual(task.answers, [{"nombre": 3}])
        self.assertEqual(task.files.count(), 1)
        self.assertEqual(AgentCopy(self.fc).changes, 0)

    def test_what_disappears_is_kept(self):
        self.copy()
        doc = next(d for d in self.db.values() if d["type"] == "task")
        del self.db[doc["_id"]]
        self.assertEqual(len(self.copy().removed), 1)
        self.assertTrue(AgentTask.objects.get(couch_id=doc["_id"]).removed)
        self.assertEqual(AgentCopy(self.fc).changes, 0)
        doc.save()
        self.copy()
        self.assertFalse(AgentTask.objects.get(couch_id=doc["_id"]).removed)

    def test_task_out_of_the_process_is_announced(self):
        doc = next(d for d in self.db.values() if d["type"] == "task")
        doc["sql_id"] = 9999
        plan = self.copy()
        self.assertEqual(plan.unknown, [doc["name"]])
        self.assertEqual(AgentTask.objects.count(), 8)

    def test_localities(self):
        self.assertEqual(copy_levels(write=False)[1], 0)
        self.assertFalse(Level.objects.exists())
        new, _ = copy_levels(write=True)
        self.assertEqual(Level.objects.count(), new)
        self.assertEqual(copy_levels(write=True), (0, 0))
        doc = next(iter(self.couch["administrative_levels"].values()))
        doc["name"] = "NOUVEAU"
        self.assertEqual(copy_levels(write=True), (0, 1))
        level = Level.objects.get(pk=doc["administrative_id"])
        self.assertEqual(level.name, "NOUVEAU")


class FormVersionTests(CopyTestCase):
    def test_questions_keep_their_order(self):
        form = [{"page": {"properties": {"zz": {}, "a": {}, "mmm": {}}}}]
        doc = next(d for d in self.db.values() if d["type"] == "task")
        doc["form"] = form
        self.copy()
        version = AgentTask.objects.get(couch_id=doc["_id"]).version
        self.assertEqual(
            list(version.form[0]["page"]["properties"]), ["zz", "a", "mmm"]
        )

    def test_an_old_form_stays_with_its_answers(self):
        design = self.couch["process_design"][self.tasks[0].couch_id]
        copy_forms(write=True)
        self.assertEqual(copy_forms(write=True), [])
        old = FormVersion.objects.get(task=self.tasks[0], current=True)
        self.copy()
        design["form"] = [{"page": {"properties": {"neuf": {}}}}]
        self.assertEqual(copy_forms(write=True), [self.tasks[0].name])
        new = FormVersion.objects.get(task=self.tasks[0], current=True)
        self.assertNotEqual(new, old)
        self.assertTrue(
            AgentTask.objects.filter(task=self.tasks[0], agent=self.fc).exists()
        )
        self.assertFalse(AgentTask.objects.filter(version=new).exists())


class OtherVersionTests(CopyTestCase):
    def test_hidden_work_is_found(self):
        doc = self.add_file(self.fc, "file:///data/a.jpg")
        done = {"name": "PV", "attachment": {"uri": f"{SENT}a.jpg?X-Amz=secret"}}
        self.add_conflict(doc, attachments=[done], form_response=[{"nombre": 3}])
        plan = self.copy()
        key = (doc["administrative_level_id"], doc["sql_id"])
        self.assertEqual(
            plan.to_review,
            {key: {"files": {"PV": "proof_of_work/a.jpg"}, "answers": ["0/nombre"]}},
        )
        version = OtherVersion.objects.get()
        self.assertEqual(version.status, OtherVersion.TO_REVIEW)
        self.assertNotIn("secret", str(version.content))
        self.assertEqual(AgentCopy(self.fc).changes, 0)

        # the phone sends the same work: nothing is missing any more
        self.edit(doc, attachments=[done], form_response=[{"nombre": 4}])
        self.copy()
        version.refresh_from_db()
        self.assertEqual(version.status, OtherVersion.NOTHING_MORE)

    def test_same_or_older_work_is_not_to_review(self):
        doc = self.add_file(self.fc, f"{SENT}a.jpg")
        self.add_conflict(doc, attachments=[], completed=False)
        self.assertEqual(self.copy().to_review, {})
        self.assertEqual(OtherVersion.objects.get().status, OtherVersion.NOTHING_MORE)

    def test_task_completed_in_the_hidden_version_only(self):
        doc = next(
            d for d in self.db.values() if d["type"] == "task" and not d["completed"]
        )
        self.add_conflict(doc, completed=True)
        self.assertEqual(list(self.copy().to_review.values()), [{"completed": True}])


class NewAppTests(CopyTestCase):
    def test_couchdb_no_longer_replaces_the_work(self):
        self.copy()
        AgentRecord.objects.update(source=AgentRecord.APP)
        task = AgentTask.objects.filter(agent=self.fc, completed=True).first()
        AgentTask.objects.filter(pk=task.pk).update(answers=[{"nombre": 9}])
        self.assertEqual(AgentCopy(self.fc).changes, 0)
        # an old phone, still in 1.0.0, connects
        doc = self.db[task.couch_id]
        self.edit(doc, form_response=[{"nombre": 1, "texte": "vu"}])
        plan = self.copy()
        self.assertEqual(plan.changes, 1)
        task.refresh_from_db()
        self.assertEqual(task.answers, [{"nombre": 9}])
        version = OtherVersion.objects.get()
        self.assertEqual(version.kind, OtherVersion.LATE)
        self.assertEqual(version.missing, {"answers": ["0/texte"]})
        self.assertEqual(AgentCopy(self.fc).changes, 0)


class CopyCommandTests(MaintenanceTestCase):
    key = "copier-couchdb"

    def setUp(self):
        super().setUp()
        self.client.copy = None
        for model in (AgentRecord, AgentTask, FormVersion):
            model.objects.all().delete()

    def test_trial_then_execution(self):
        doc = self.add_file(self.fc, "file:///data/a.jpg")
        other = {**dict(doc), "form_response": [{"nombre": 3}]}
        self.couch[self.fc.no_sql_db_name].conflicts[doc["_id"]] = {"1-z": other}
        before = self.snapshot()
        trial = self.try_(self.key)
        self.assertFalse(AgentTask.objects.exists())
        self.assertContains(self.page(trial), "À examiner, GAH")
        run = self.finish(self.execute(trial))
        self.assertEqual((run.errors, run.changes), (0, trial.changes))
        self.assertEqual(AgentTask.objects.count(), 19)
        self.assertEqual(self.try_(self.key).changes, 0)
        self.assertEqual(self.snapshot(), before)

    def test_an_agent_can_still_be_deleted(self):
        self.finish(self.execute(self.try_(self.key)))
        self.fc.delete()
        self.assertFalse(AgentTask.objects.filter(agent_id=self.fc.pk).exists())
        self.tasks[0].delete()
        self.assertFalse(FormVersion.objects.filter(task_id=self.tasks[0].pk).exists())
        self.assertIn(self.key, COMMANDS)
